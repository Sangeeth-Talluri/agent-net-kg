"""VMware NSX connector — overlay + distributed firewall via Policy API.

Rank 14 in the connector map (``docs/connectors.md``): segments,
Tier-0/Tier-1 gateways and the distributed firewall are the
network layer for VM estates, and the Policy API exposes them as
one declarative tree under ``/policy/api/v1/infra``. This is where
"the VM can't reach its database" becomes "the segment's Tier-1
has no Tier-0 uplink" or "the DFW rule drops web -> db".

Needs ``NSX_URL`` (e.g. https://nsx-manager.example.com),
``NSX_USERNAME`` and ``NSX_PASSWORD``. Auth is HTTP Basic on every
GET (the Policy API also accepts X.509 client certificates, which
this connector does not use). Optional: ``NSX_DOMAIN`` to read one
domain's groups/policies instead of every domain the manager
lists, and ``NSX_VERIFY_TLS=false`` for an NSX Manager with a
self-signed certificate (verification is on by default, like DNA
Center, F5 and Infoblox). Use a read-only user (the Auditor role
or a custom read-only role) — this connector only ever GETs.

What it pulls (list endpoints, cursor-paged):
- ``infra/tier-0s`` / ``infra/tier-1s`` -> Router nodes (labels
  Firewall + NetworkDevice: gateways route *and* run the gateway
  firewall), Tier-1 DEPENDS_ON its Tier-0 via ``tier0_path``;
  locale-service interfaces become Interface nodes with their IPs,
  CONNECTS_TO the segment they attach to
- ``infra/segments`` -> LogicalNetwork nodes (VLAN when the
  segment carries ``vlan_ids``), DEPENDS_ON the gateway in
  ``connectivity_path``; segment subnets become IPPrefix nodes
  with the same ``prefix:<cidr>`` ids NetBox/Infoblox/phpIPAM
  mint, so IPAMs merge and drift shows
- ``infra/domains/{d}/groups`` -> SecurityZone nodes (a group is
  the set of VMs/IPs a DFW rule scopes to), with the membership
  criteria summarised in the description, not exploded into
  member nodes
- ``infra/domains/{d}/security-policies`` + ``.../rules`` ->
  FirewallPolicy / FirewallRule (the distributed firewall), rules
  ENFORCED_BY their policy; a rule's source/destination groups
  become the edge that matters — source zone DEPENDS_ON
  destination zone when the action is ALLOW, and the policy
  APPLIES_TO its scope groups
- ``infra/lb-virtual-servers`` / ``infra/lb-pools`` /
  ``infra/lb-services`` -> ServiceEndpoint / ServerPool / member
  Server nodes, the same VIP -> pool -> member edge the F5
  connector mints; the LB service's Tier-1 attachment is a
  DEPENDS_ON from the virtual server to that gateway

No new ontology class was needed: gateways, segments, groups,
DFW policies/rules and LB objects map onto Router /
LogicalNetwork / SecurityZone / FirewallPolicy / FirewallRule /
ServiceEndpoint / ServerPool, which already carry them.

Status honesty: the Policy API is *desired* state, not realized
state. It says what the operator asked for, not what the data
plane is doing — so no node here carries an up/down status, not
even a disabled rule, a disabled virtual server or a pool member
with ``admin_state`` DISABLED. Those desired-state flags land in
descriptions ("disabled (desired state)") rather than being
dressed up as observed health. Realized state (the
``.../state`` / realized-state endpoints, alarms, edge/transport
node health) is a different API surface and is not pulled.

Reconcile-first, like the other connectors: ``discoverySource``
"VMware NSX Policy API", ``confidence`` 0.9 (the manager's
declared intent, one step removed from the data plane — lower
than a device reporting its own state), ``lastSeen`` on every
node.

Honest limits: no live NSX Manager was available, so this is
fake-transport tested against the Policy API documentation
shapes (``results`` envelopes, cursor paging, ``/infra/...``
paths). Transport zones, edge clusters/nodes, transport nodes,
BGP/static-route config, NAT rules, gateway firewall policies,
VPN, DHCP/DNS services, segment ports and VM inventory are not
carried; group membership criteria are summarised, not resolved
to members. Federation (``/global-infra``) and multi-tenancy
projects (``/orgs/.../projects/...``) are not read — this is the
single-site ``/infra`` tree. NSX is now licensed only as part of
VMware Cloud Foundation, which shrinks the estate this can read.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime, timezone
from urllib.parse import quote

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "VMware NSX Policy API"
PAGE_SIZE = 1000
INFRA = "/policy/api/v1/infra"

_ACTION = {"ALLOW": "allow", "DROP": "deny", "REJECT": "deny"}


def _name(obj: dict) -> str:
    return str(obj.get("display_name") or obj.get("id") or "")


def _path_id(path: str) -> str:
    """'/infra/tier-1s/app-t1' -> 'app-t1' ('' when unrecognised)."""
    parts = [p for p in (path or "").split("/") if p]
    return parts[-1] if parts else ""


def _gateway_id(path: str) -> str | None:
    """NSX gateway path -> graph device id, or None if not a gateway."""
    parts = [p for p in (path or "").split("/") if p]
    if len(parts) >= 3 and parts[-2] in ("tier-0s", "tier-1s"):
        return f"device:nsx/{parts[-2]}/{parts[-1]}"
    return None


def _group_id(path: str) -> str | None:
    """'/infra/domains/default/groups/web' -> zone id, or None."""
    parts = [p for p in (path or "").split("/") if p]
    if len(parts) >= 5 and parts[-4] == "domains" and \
            parts[-2] == "groups":
        return f"zone:nsx/{parts[-3]}/{parts[-1]}"
    return None


def _segment_id(path: str) -> str | None:
    parts = [p for p in (path or "").split("/") if p]
    if len(parts) >= 3 and parts[-2] == "segments":
        return f"segment:{parts[-1]}"
    return None


def _describe(obj: dict, bits: list[str]) -> str:
    if obj.get("description"):
        bits.insert(0, str(obj["description"]))
    return "; ".join(b for b in bits if b)


def _group_criteria(group: dict) -> str:
    """One-line summary of a group's membership criteria."""
    bits = []
    for expr in group.get("expression") or []:
        if not isinstance(expr, dict):
            continue
        kind = str(expr.get("resource_type") or "")
        if kind == "IPAddressExpression":
            addrs = expr.get("ip_addresses") or []
            bits.append("IPs " + ", ".join(str(a) for a in addrs))
        elif kind == "Condition":
            bits.append(
                f"{expr.get('key', '')} {expr.get('operator', '')} "
                f"{expr.get('value', '')}".strip())
        elif kind:
            bits.append(kind)
    return "; ".join(bits)


class NSXConnector(Connector):
    name = "nsx"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.nsx_url, "NSX_URL", "nsx").rstrip("/")
        user = require_env(config.nsx_username, "NSX_USERNAME", "nsx")
        password = require_env(
            config.nsx_password, "NSX_PASSWORD", "nsx")
        verify = config.nsx_verify_tls
        session = self._session or requests.Session()
        auth = (user, password)
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()
        emitted: set[str] = set()
        seen_ips: set[str] = set()

        def node(label, node_id, labels=None, **props):
            if node_id in emitted:
                # A referenced-but-unlisted stub yields to the real
                # object when its own list returns it later.
                for existing in t.nodes:
                    if existing.id == node_id and "(referenced;" in \
                            str(existing.props.get("description", "")):
                        existing.label = label
                        existing.labels = list(labels or [])
                        existing.props.update(props)
                        break
                return
            emitted.add(node_id)
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.9,
                       lastSeen=seen, **props)

        def ip_node(address: str) -> str | None:
            bare = str(address).split("/", 1)[0]
            try:
                ip = ipaddress.ip_address(bare)
            except ValueError:
                return None
            if ip.is_unspecified:
                return None
            if bare not in seen_ips:
                seen_ips.add(bare)
                node("IPAddress", f"ip:{bare}", ipAddressValue=bare)
            return f"ip:{bare}"

        def ensure_gateway(path: str) -> str | None:
            gateway_id = _gateway_id(path)
            if not gateway_id:
                return None
            if gateway_id not in emitted:
                tier = "Tier-0" if "/tier-0s/" in path else "Tier-1"
                node("Router", gateway_id,
                     labels=["Firewall", "NetworkDevice"],
                     hostname=_path_id(path), vendorName="VMware",
                     description=f"NSX {tier} gateway "
                                 f"{_path_id(path)} (referenced; "
                                 "not returned by the gateway list)")
            return gateway_id

        def ensure_segment(path: str) -> str | None:
            segment_id = _segment_id(path)
            if not segment_id:
                return None
            if segment_id not in emitted:
                node("LogicalNetwork", segment_id,
                     name=_path_id(path),
                     description=f"NSX segment {_path_id(path)} "
                                 "(referenced; not returned by "
                                 "the segment list)")
            return segment_id

        def ensure_group(path: str) -> str | None:
            zone_id = _group_id(path)
            if not zone_id:
                return None
            if zone_id not in emitted:
                node("SecurityZone", zone_id, name=_path_id(path),
                     description=f"NSX group {_path_id(path)} "
                                 "(referenced; not returned by "
                                 "the group list)")
            return zone_id

        # --- Tier-0 / Tier-1 gateways -------------------------------
        gateways: list[tuple[str, str, dict]] = []  # (kind, id, obj)
        for kind, tier in (("tier-0s", "Tier-0"), ("tier-1s", "Tier-1")):
            for obj in self._list(session, base, auth,
                                  f"{INFRA}/{kind}", verify):
                gw_id = str(obj.get("id") or "")
                if not gw_id:
                    continue
                device_id = f"device:nsx/{kind}/{gw_id}"
                bits = [f"NSX {tier} gateway {_name(obj)}"]
                if obj.get("ha_mode"):
                    bits.append(f"HA {obj['ha_mode']}")
                if obj.get("failover_mode"):
                    bits.append(f"failover {obj['failover_mode']}")
                if obj.get("route_advertisement_types"):
                    bits.append("advertises " + ", ".join(
                        str(x) for x in
                        obj["route_advertisement_types"]))
                node("Router", device_id,
                     labels=["Firewall", "NetworkDevice"],
                     hostname=_name(obj), vendorName="VMware",
                     description=_describe(obj, bits))
                gateways.append((kind, gw_id, obj))
                if kind == "tier-1s" and obj.get("tier0_path"):
                    uplink = ensure_gateway(str(obj["tier0_path"]))
                    if uplink:
                        t.add_rel("DEPENDS_ON", device_id, uplink)

        # Gateway interfaces via locale services (uplinks/downlinks).
        for kind, gw_id, _obj in gateways:
            device_id = f"device:nsx/{kind}/{gw_id}"
            services = self._list(
                session, base, auth,
                f"{INFRA}/{kind}/{quote(gw_id, safe='')}"
                "/locale-services", verify, tolerant=True)
            for service in services:
                svc_id = str(service.get("id") or "")
                if not svc_id:
                    continue
                ifaces = self._list(
                    session, base, auth,
                    f"{INFRA}/{kind}/{quote(gw_id, safe='')}"
                    f"/locale-services/{quote(svc_id, safe='')}"
                    "/interfaces", verify, tolerant=True)
                for iface in ifaces:
                    iface_key = str(iface.get("id") or "")
                    if not iface_key:
                        continue
                    iface_id = (f"interface:nsx/{kind}/{gw_id}/"
                                f"{iface_key}")
                    bits = [f"NSX gateway interface {_name(iface)}"]
                    if iface.get("type"):
                        bits.append(str(iface["type"]).lower())
                    node("Interface", iface_id, name=_name(iface),
                         description=_describe(iface, bits))
                    t.add_rel("HAS_INTERFACE", device_id, iface_id)
                    segment_id = ensure_segment(
                        str(iface.get("segment_path") or ""))
                    if segment_id:
                        t.add_rel("CONNECTS_TO", iface_id, segment_id)
                    for subnet in iface.get("subnets") or []:
                        if not isinstance(subnet, dict):
                            continue
                        for address in subnet.get("ip_addresses") or []:
                            ip_id = ip_node(str(address))
                            if ip_id:
                                t.add_rel("HAS_IP_ADDRESS",
                                          iface_id, ip_id)

        # --- Segments -----------------------------------------------
        for obj in self._list(session, base, auth,
                              f"{INFRA}/segments", verify):
            seg_id = str(obj.get("id") or "")
            if not seg_id:
                continue
            segment_id = f"segment:{seg_id}"
            vlan_ids = obj.get("vlan_ids") or []
            bits = [f"NSX segment {_name(obj)}"]
            if vlan_ids:
                bits.append("VLAN " + ", ".join(
                    str(v) for v in vlan_ids))
            if obj.get("transport_zone_path"):
                bits.append("transport zone "
                            + _path_id(str(obj["transport_zone_path"])))
            if obj.get("admin_state"):
                bits.append(f"admin state {obj['admin_state']} "
                            "(desired state)")
            label = "VLAN" if vlan_ids else "LogicalNetwork"
            labels = ["LogicalNetwork"] if vlan_ids else []
            node(label, segment_id, labels=labels, name=_name(obj),
                 description=_describe(obj, bits))
            gateway_id = ensure_gateway(
                str(obj.get("connectivity_path") or ""))
            if gateway_id:
                t.add_rel("DEPENDS_ON", segment_id, gateway_id)
            for subnet in obj.get("subnets") or []:
                if not isinstance(subnet, dict):
                    continue
                cidr = str(subnet.get("network") or "")
                if not cidr and subnet.get("gateway_address"):
                    try:
                        cidr = str(ipaddress.ip_network(
                            str(subnet["gateway_address"]),
                            strict=False))
                    except ValueError:
                        cidr = ""
                if not cidr:
                    continue
                try:
                    network = ipaddress.ip_network(cidr, strict=False)
                except ValueError:
                    continue
                prefix_id = f"prefix:{network}"
                node("IPPrefix", prefix_id, cidr=str(network),
                     name=str(network),
                     description=f"subnet of NSX segment {_name(obj)}")
                t.add_rel("PART_OF", prefix_id, segment_id)

        # --- Domains: groups + distributed firewall ------------------
        if config.nsx_domain:
            domains = [config.nsx_domain]
        else:
            domains = [str(d.get("id")) for d in self._list(
                session, base, auth, f"{INFRA}/domains", verify,
                tolerant=True) if d.get("id")] or ["default"]

        for domain in domains:
            domain_path = f"{INFRA}/domains/{quote(domain, safe='')}"
            for obj in self._list(session, base, auth,
                                  f"{domain_path}/groups", verify,
                                  tolerant=True):
                group_id = str(obj.get("id") or "")
                if not group_id:
                    continue
                bits = [f"NSX group {_name(obj)} in domain {domain}"]
                criteria = _group_criteria(obj)
                if criteria:
                    bits.append(f"members: {criteria}")
                node("SecurityZone", f"zone:nsx/{domain}/{group_id}",
                     name=_name(obj),
                     description=_describe(obj, bits))

            policies = self._list(
                session, base, auth,
                f"{domain_path}/security-policies", verify,
                tolerant=True)
            for policy in policies:
                policy_key = str(policy.get("id") or "")
                if not policy_key:
                    continue
                policy_id = f"policy:nsx/{domain}/{policy_key}"
                bits = [(f"NSX distributed firewall policy "
                         f"{_name(policy)} in domain {domain}")]
                if policy.get("category"):
                    bits.append(f"category {policy['category']}")
                if policy.get("stateful") is not None:
                    bits.append("stateful" if policy["stateful"]
                                else "stateless")
                node("FirewallPolicy", policy_id, name=_name(policy),
                     description=_describe(policy, bits))
                for scope_path in policy.get("scope") or []:
                    zone_id = ensure_group(str(scope_path))
                    if zone_id:
                        t.add_rel("APPLIES_TO", policy_id, zone_id)

                rules = self._list(
                    session, base, auth,
                    f"{domain_path}/security-policies/"
                    f"{quote(policy_key, safe='')}/rules", verify,
                    tolerant=True)
                for rule in rules:
                    rule_key = str(rule.get("id") or "")
                    if not rule_key:
                        continue
                    rule_id = (f"rule:nsx/{domain}/{policy_key}/"
                               f"{rule_key}")
                    raw_action = str(rule.get("action") or "").upper()
                    bits = [f"NSX DFW rule {_name(rule)}"]
                    if rule.get("sequence_number") is not None:
                        bits.append(
                            f"sequence {rule['sequence_number']}")
                    if raw_action:
                        bits.append(f"action {raw_action}")
                    if rule.get("direction"):
                        bits.append(str(rule["direction"]).lower())
                    if rule.get("disabled"):
                        bits.append("disabled (desired state)")
                    sources = [ensure_group(str(p)) for p in
                               rule.get("source_groups") or []]
                    destinations = [ensure_group(str(p)) for p in
                                    rule.get("destination_groups")
                                    or []]
                    services = [str(s).rsplit("/", 1)[-1] for s in
                                rule.get("services") or []]
                    if services:
                        bits.append("services " + ", ".join(services))
                    props = {"name": _name(rule),
                             "description": _describe(rule, bits)}
                    if raw_action in _ACTION:
                        props["action"] = _ACTION[raw_action]
                    node("FirewallRule", rule_id, **props)
                    t.add_rel("ENFORCED_BY", rule_id, policy_id)
                    # An ALLOW rule is a dependency edge: the source
                    # zone's traffic depends on reaching the
                    # destination zone. A DROP/REJECT rule is the
                    # opposite of a dependency — no edge invented.
                    if raw_action == "ALLOW" and not rule.get("disabled"):
                        for source_id in sources:
                            for dest_id in destinations:
                                if source_id and dest_id and \
                                        source_id != dest_id:
                                    t.add_rel("DEPENDS_ON",
                                              source_id, dest_id)

        # --- Load balancer: services, pools, virtual servers ---------
        lb_services = {}
        for obj in self._list(session, base, auth,
                              f"{INFRA}/lb-services", verify,
                              tolerant=True):
            if obj.get("id"):
                lb_services[str(obj["id"])] = obj

        pool_ids: set[str] = set()
        for pool in self._list(session, base, auth,
                               f"{INFRA}/lb-pools", verify,
                               tolerant=True):
            pool_key = str(pool.get("id") or "")
            if not pool_key:
                continue
            pool_id = f"pool:nsx/{pool_key}"
            pool_ids.add(pool_key)
            members = [m for m in pool.get("members") or []
                       if isinstance(m, dict)]
            bits = [f"NSX load balancer pool {_name(pool)}",
                    f"{len(members)} member(s)"]
            if pool.get("algorithm"):
                bits.append(f"algorithm {pool['algorithm']}")
            node("ServerPool", pool_id, name=_name(pool),
                 description=_describe(pool, bits))
            for member in members:
                address = str(member.get("ip_address") or "")
                member_name = str(member.get("display_name") or
                                  address)
                if not member_name:
                    continue
                server_id = f"server:nsx/{pool_key}/{member_name}"
                bits = [f"NSX pool member {member_name}"]
                if member.get("port"):
                    bits.append(f"port {member['port']}")
                if member.get("admin_state") and \
                        str(member["admin_state"]).upper() != "ENABLED":
                    bits.append(f"admin state "
                                f"{member['admin_state']} "
                                "(desired state)")
                props = {"name": member_name,
                         "description": "; ".join(bits)}
                try:
                    ipaddress.ip_address(member_name)
                except ValueError:
                    props["hostname"] = member_name
                node("Server", server_id, **props)
                t.add_rel("MEMBER_OF", server_id, pool_id)
                iface_id = f"interface:nsx/{pool_key}/{member_name}:lb"
                node("Interface", iface_id, name=member_name,
                     description=f"pool member interface for "
                                 f"{member_name}")
                t.add_rel("HAS_INTERFACE", server_id, iface_id)
                if address:
                    ip_id = ip_node(address)
                    if ip_id:
                        t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        for vs in self._list(session, base, auth,
                             f"{INFRA}/lb-virtual-servers", verify,
                             tolerant=True):
            vs_key = str(vs.get("id") or "")
            if not vs_key:
                continue
            endpoint_id = f"endpoint:nsx/{vs_key}"
            bits = [f"NSX load balancer virtual server {_name(vs)}"]
            vip = str(vs.get("ip_address") or "")
            if vip:
                ports = vs.get("ports") or []
                bits.append("VIP " + vip + (
                    ":" + ",".join(str(p) for p in ports)
                    if ports else ""))
            if vs.get("enabled") is False:
                bits.append("disabled (desired state)")
            props = {"name": _name(vs),
                     "description": _describe(vs, bits)}
            if vip:
                try:
                    ipaddress.ip_address(vip)
                    props["ipAddressValue"] = vip
                except ValueError:
                    pass  # FQDN VIP: name carries it, no IP invented
            node("ServiceEndpoint", endpoint_id, **props)
            pool_path = str(vs.get("pool_path") or "")
            pool_key = _path_id(pool_path)
            if pool_key:
                if pool_key not in pool_ids:
                    node("ServerPool", f"pool:nsx/{pool_key}",
                         name=pool_key,
                         description="referenced by a virtual "
                                     "server; not returned by the "
                                     "pool list")
                    pool_ids.add(pool_key)
                t.add_rel("DEPENDS_ON", endpoint_id,
                          f"pool:nsx/{pool_key}")
            service = lb_services.get(
                _path_id(str(vs.get("lb_service_path") or "")))
            if service:
                gateway_id = ensure_gateway(
                    str(service.get("connectivity_path") or ""))
                if gateway_id:
                    t.add_rel("DEPENDS_ON", endpoint_id, gateway_id)

        return t

    # --- Policy API plumbing ------------------------------------------

    def _list(self, session, base, auth, path, verify,
              tolerant=False) -> list[dict]:
        """All objects at one Policy API list endpoint, cursor-paged."""
        objects: list[dict] = []
        params: dict = {"page_size": PAGE_SIZE}
        while True:
            resp = session.get(f"{base}{path}", params=params,
                               auth=auth, timeout=30, verify=verify)
            if resp.status_code in (401, 403):
                raise ConnectorError(
                    f"NSX credentials rejected ({resp.status_code}) "
                    f"on {path} — check NSX_USERNAME / NSX_PASSWORD "
                    "and that the user has a read-only role")
            if tolerant and resp.status_code >= 400:
                # Optional surfaces (LB, locale services, a domain
                # without policies) vary by licence/version; a
                # missing one means no objects of that kind.
                return objects
            resp.raise_for_status()
            data = resp.json() or {}
            results = [o for o in data.get("results") or []
                       if isinstance(o, dict)]
            objects.extend(results)
            cursor = data.get("cursor")
            if not cursor or not results:
                return objects
            params = {"page_size": PAGE_SIZE, "cursor": cursor}
