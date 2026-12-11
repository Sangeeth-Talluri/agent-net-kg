"""Juniper SRX connector: firewall, interfaces, security zones,
security policies, NAT rules, IPsec VPNs, static routes and BGP
neighbours from a Junos OS SRX via the Junos REST API.

Juniper SRX is rank #18 in the connector map (``docs/connectors.md``;
rank #17 Nautobot is skipped per the map's own guidance — it
duplicates NetBox/Infrahub). NETCONF/REST gives everything, but the
API is RPC/XML-shaped, not REST resources, so this connector speaks
RPC over HTTPS and normalizes Junos's two JSON encodings.

API (Junos OS REST API Guide, verified Dec 11, 2026): the REST
service is off until configured under ``[edit system services
rest]`` — HTTPS on port 3443 by default (``set system services rest
https port 3443`` plus a server certificate). RPCs are submitted as
``POST https://<srx>:3443/rpc/<rpc-name>`` with HTTP Basic auth (use
a read-only user — a login class with ``view``/``view-configuration``
permissions), ``Content-Type: application/xml`` carrying the Junos
XML request tag, and ``Accept: application/json`` for JSON output.
Only read RPCs are ever sent; nothing here can change configuration.

RPCs used:
- ``get-system-information`` — hostname, product model, Junos
  version, serial number (device identity).
- ``get-interface-information`` with ``<terse/>`` — physical and
  logical interfaces with admin/oper status and addresses. This is
  live state, so Interface status comes from the reported
  oper-status (admin-down reads ``down``; an unrecognized state
  reads ``degraded``, never an invented ``up``).
- ``get-configuration`` with ``format="json"`` and a subtree filter
  for ``security``, ``routing-options`` and ``protocols`` — the
  committed configuration: security zones (with member interfaces),
  security policies (from-zone/to-zone/global), source/destination/
  static NAT rule-sets, IKE gateways and IPsec VPNs, static routes,
  and BGP groups/neighbours. Configuration is desired state, so
  policy/NAT/tunnel/route nodes carry no live status unless an
  operational RPC below reports one; a configured BGP neighbour
  follows the FMC precedent (``up`` = configured and not shut down,
  described as config presence, not session state — SHACL requires
  a BGPPeer status).
- ``get-ipsec-security-associations-information`` (failure-tolerant)
  — active IPsec SAs. A configured VPN named in the SA list reads
  ``up``; a VPN absent from an answered SA list reads ``down`` (no
  established tunnel — an idle route-based VPN may re-establish on
  traffic, but until then it carries nothing); if the RPC is
  unavailable on the Junos release, tunnels read ``degraded``
  (unknown — Link nodes must carry a status, and unknown is never
  dressed up as ``up``).

The two Junos JSON encodings, both normalized here: operational
output wraps every leaf as ``[{"data": value}]``; configuration
output uses plain leaves, lists for multi-value statements, and
``[null]`` for presence statements (``then { permit; }`` arrives as
``"permit": [null]``). Inactive configuration statements are marked
with an ``@`` attributes object and are described as ``[inactive]``,
never silently treated as active policy.

Known gaps, stated so nobody has to discover them: no live SRX was
available to test against — like the other firewall connectors this
is tested with a fake transport, and the RPC names/field shapes come
from Juniper's REST API Guide, NETCONF and CLI references (the
IPsec SA RPC name and its exact field names are the least certain
part, hence the tolerant, name-matching parse). The REST service
must be enabled on the device first and is not on by default.
Address books, applications/services, screens, UTM/AppFW/IDP
profiles, logical systems/tenants, chassis cluster state, flow
sessions and logs are not carried — address/application names
appear in rule descriptions instead. Routing instances (VRFs) and
dynamic routing state beyond configured BGP neighbours are not
carried; the map notes BGP on SRX is via ``show route`` /
routing-instance RPCs, not a session list, so session state is not
invented from configuration.
"""

from __future__ import annotations

from urllib.parse import urlparse

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "Juniper SRX Junos REST API"


def _normalize(value):
    """Collapse Junos's two JSON encodings into plain Python.

    Operational leaves arrive as ``[{"data": value}]`` (sometimes
    with an ``attributes`` sibling); configuration leaves are plain,
    multi-value statements are lists, and presence statements are
    ``[null]``. Containers are lists of dicts and stay lists.
    """
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        if value and all(
                isinstance(item, dict) and "data" in item
                and set(item) <= {"data", "attributes"}
                for item in value):
            leaves = [_normalize(item["data"]) for item in value]
            return leaves[0] if len(leaves) == 1 else leaves
        return [_normalize(item) for item in value]
    return value


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _dicts(value) -> list[dict]:
    return [v for v in _as_list(value) if isinstance(v, dict)]


def _str(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = value.get("name") or ""
    return str(value)


def _strs(value) -> list[str]:
    out = []
    for item in _as_list(value):
        text = _str(item)
        if text:
            out.append(text)
    return out


def _inactive(entry: dict) -> bool:
    attrs = entry.get("@")
    if isinstance(attrs, dict) and attrs.get("inactive"):
        return True
    return bool(entry.get("inactive"))


class JuniperSRXConnector:
    """Juniper SRX via the Junos REST API (``POST /rpc/<name>``,
    Basic auth). Constructor accepts an injectable ``session`` so
    tests can pass a fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _rpc(self, base: str, auth: tuple, verify: bool, name: str,
             body: str):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        resp = session.post(
            f"{base}/rpc/{name}",
            auth=auth,
            headers={"Accept": "application/json",
                     "Content-Type": "application/xml"},
            data=body,
            timeout=30,
            verify=verify,
        )
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "Juniper SRX credentials rejected "
                f"({resp.status_code}) — check the read-only user "
                "and that the REST service is enabled")
        resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError as exc:
            raise ConnectorError(
                f"Juniper SRX {name} returned non-JSON output; "
                "the REST service may not honour "
                "Accept: application/json on this Junos release"
            ) from exc
        return _normalize(payload)

    def discover(self, config: Config) -> Topology:
        url = require_env(config.juniper_srx_url, "JUNIPER_SRX_URL",
                          "juniper_srx")
        user = require_env(config.juniper_srx_username,
                           "JUNIPER_SRX_USERNAME", "juniper_srx")
        password = require_env(config.juniper_srx_password,
                               "JUNIPER_SRX_PASSWORD", "juniper_srx")
        base = url.rstrip("/")
        auth = (user, password)
        verify = config.juniper_srx_verify_tls
        t = Topology()
        now = _now_iso()
        common = {"discoverySource": SOURCE, "confidence": 0.95,
                  "lastSeen": now}

        # --- Device identity ------------------------------------------
        system = self._rpc(base, auth, verify,
                           "get-system-information",
                           "<get-system-information/>")
        info = {}
        if isinstance(system, dict):
            info = system.get("system-information") or {}
            if isinstance(info, list):
                info = info[0] if info else {}
        hostname = _str(info.get("host-name")) or _host_from_url(base)
        fw_id = f"device:{hostname}"
        fw_props = {"hostname": hostname, "status": "up", **common}
        model = _str(info.get("product-model"))
        if model:
            fw_props["model"] = model
        version = _str(info.get("os-version"))
        if version:
            fw_props["firmwareVersion"] = version
        serial = _str(info.get("serial-number"))
        if serial:
            fw_props["serialNumber"] = serial
        t.add_node("Firewall", fw_id, labels=["NetworkDevice"],
                   **fw_props)

        policy_id = f"policy:{hostname}:security"
        t.add_node("FirewallPolicy", policy_id, name="security",
                   description="Junos security policies (committed "
                               "configuration)",
                   **common)
        t.add_rel("APPLIES_TO", policy_id, fw_id)

        # --- Interfaces (operational state) ---------------------------
        iface_ids: dict[str, str] = {}
        interfaces = self._rpc(
            base, auth, verify, "get-interface-information",
            "<get-interface-information><terse/>"
            "</get-interface-information>")
        phys_list = []
        if isinstance(interfaces, dict):
            container = interfaces.get("interface-information") or {}
            if isinstance(container, list):
                container = container[0] if container else {}
            phys_list = _dicts(container.get("physical-interface"))
        for phys in phys_list:
            phys_name = _str(phys.get("name"))
            if not phys_name:
                continue
            oper = _str(phys.get("oper-status")).lower()
            admin = _str(phys.get("admin-status")).lower()
            if admin == "down" or oper == "down":
                status = "down"
            elif oper == "up":
                status = "up"
            else:
                # Unknown/absent oper state is not "up".
                status = "degraded"
            logicals = _dicts(phys.get("logical-interface"))
            if not logicals:
                logicals = [{"name": phys_name}]
            for logical in logicals:
                name = _str(logical.get("name")) or phys_name
                iface_id = f"interface:{hostname}:{name}"
                if iface_id in iface_ids.values():
                    continue
                iface_ids[name] = iface_id
                props = {"status": status, **common}
                mtu = _str(phys.get("mtu"))
                if mtu.isdigit():
                    props["mtu"] = int(mtu)
                t.add_node("Interface", iface_id, **props)
                t.add_rel("HAS_INTERFACE", fw_id, iface_id)
                for family in _dicts(logical.get("address-family")):
                    for addr in _dicts(
                            family.get("interface-address")):
                        local = _str(addr.get("ifa-local"))
                        ip_addr = local.split("/")[0].strip()
                        if not ip_addr or ip_addr == "0.0.0.0":
                            continue
                        ip_id = f"ip:{ip_addr}"
                        t.add_node("IPAddress", ip_id,
                                   ipAddressValue=ip_addr, **common)
                        t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Committed configuration ----------------------------------
        config_payload = self._rpc(
            base, auth, verify, "get-configuration",
            '<get-configuration format="json"><configuration>'
            "<security/><routing-options/><protocols/>"
            "</configuration></get-configuration>")
        cfg = {}
        if isinstance(config_payload, dict):
            cfg = config_payload.get("configuration") or config_payload
            if isinstance(cfg, list):
                cfg = cfg[0] if cfg else {}
        security = cfg.get("security") or {}

        # --- Security zones -------------------------------------------
        zones = security.get("zones") or {}
        for zone in _dicts(zones.get("security-zone")):
            name = _str(zone.get("name"))
            if not name:
                continue
            zone_id = f"zone:{hostname}:{name}"
            props = {"name": name, **common}
            if _inactive(zone):
                props["description"] = "[inactive]"
            t.add_node("SecurityZone", zone_id, **props)
            for member in _strs(zone.get("interfaces")):
                # Zone members are logical names (ge-0/0/1.0); a
                # physical name covers all its logical units.
                targets = [iface_ids[member]] if member in iface_ids \
                    else [iid for iname, iid in iface_ids.items()
                          if iname.startswith(member + ".")]
                for iface_id in targets:
                    t.add_rel("IN_ZONE", iface_id, zone_id)

        # --- Security policies ----------------------------------------
        policies = security.get("policies") or {}
        contexts = []
        for ctx in _dicts(policies.get("policy")):
            contexts.append((_str(ctx.get("from-zone-name")),
                             _str(ctx.get("to-zone-name")),
                             _dicts(ctx.get("policy"))))
        global_ctx = policies.get("global") or {}
        if isinstance(global_ctx, dict):
            contexts.append(("global", "global",
                             _dicts(global_ctx.get("policy"))))
        for from_zone, to_zone, rules in contexts:
            for rule in rules:
                name = _str(rule.get("name"))
                if not name:
                    continue
                then = rule.get("then") or {}
                action = next(
                    (a for a in ("permit", "deny", "reject")
                     if a in then), "")
                props = {"name": name, **common}
                if action:
                    props["action"] = action
                desc = _policy_description(from_zone, to_zone, rule)
                if desc:
                    props["description"] = desc
                rule_id = (f"rule:{hostname}:{from_zone}-to-{to_zone}"
                           f":{name}")
                t.add_node("FirewallRule", rule_id, **props)
                t.add_rel("ENFORCED_BY", rule_id, policy_id)

        # --- NAT rule-sets ---------------------------------------------
        nat = security.get("nat") or {}
        for kind in ("source", "destination", "static"):
            section = nat.get(kind) or {}
            if not isinstance(section, dict):
                continue
            for rule_set in _dicts(section.get("rule-set")):
                set_name = _str(rule_set.get("name"))
                for rule in _dicts(rule_set.get("rule")):
                    name = _str(rule.get("name"))
                    if not name:
                        continue
                    props = {"action": "nat", "name": name, **common}
                    translation = _nat_translation(kind, rule)
                    if kind == "source" and translation:
                        props["sourceTranslation"] = translation
                    elif translation:
                        props["destinationTranslation"] = translation
                    desc = _nat_description(kind, rule_set, rule)
                    if desc:
                        props["description"] = desc
                    nat_id = (f"nat:{hostname}:{kind}:{set_name}"
                              f":{name}")
                    t.add_node("NATRule", nat_id,
                               labels=["FirewallRule"], **props)
                    t.add_rel("ENFORCED_BY", nat_id, policy_id)

        # --- IPsec VPNs (config + tolerant SA state) -------------------
        gateways = {}
        ike = security.get("ike") or {}
        for gw in _dicts(ike.get("gateway")):
            gw_name = _str(gw.get("name"))
            if gw_name:
                gateways[gw_name] = gw
        active_vpns = self._active_ipsec_vpns(base, auth, verify)
        ipsec = security.get("ipsec") or {}
        for vpn in _dicts(ipsec.get("vpn")):
            name = _str(vpn.get("name"))
            if not name:
                continue
            props = dict(common)
            if active_vpns and name in active_vpns:
                props["status"] = "up"
            elif active_vpns is not None:
                # The SA list answered and this VPN is not in it:
                # no established tunnel. (An idle route-based VPN
                # may re-establish on traffic; until then it carries
                # nothing, which is what "down" means in the graph.)
                props["status"] = "down"
            else:
                # SA state unavailable: unknown, not up. Link nodes
                # must carry a status (SHACL), so unknown reads
                # degraded rather than an invented up/down.
                props["status"] = "degraded"
            detail = []
            gw_name = _str((vpn.get("ike") or {}).get("gateway"))
            gateway = gateways.get(gw_name) or {}
            peer = _str(gateway.get("address"))
            if peer:
                detail.append(f"peer {peer}")
            if gw_name:
                detail.append(f"via IKE gateway {gw_name}")
            bind = _str(vpn.get("bind-interface"))
            if bind:
                detail.append(f"bind-interface {bind}")
            if _inactive(vpn):
                detail.append("[inactive]")
            if props["status"] != "up":
                detail.append(
                    "configured; no active SA reported" if active_vpns
                    is not None else
                    "configured; SA state not available")
            if detail:
                props["description"] = "; ".join(detail)
            tunnel_id = f"link:{hostname}:{name}"
            t.add_node("VPNTunnel", tunnel_id, labels=["Link"], **props)
            t.add_rel("TERMINATES_AT", tunnel_id, fw_id)

        # --- Static routes ----------------------------------------------
        routing = cfg.get("routing-options") or {}
        static = routing.get("static") or {}
        for route in _dicts(static.get("route")):
            destination = _str(route.get("name"))
            if not destination:
                continue
            props = {"destination": destination, **common}
            next_hops = _strs(route.get("next-hop"))
            if next_hops:
                props["nextHop"] = ", ".join(next_hops)
            if _inactive(route):
                props["description"] = "[inactive]"
            route_id = f"route:{hostname}:{destination}"
            t.add_node("Route", route_id, **props)
            t.add_rel("HAS_ROUTE", fw_id, route_id)
            for hop in next_hops:
                if hop in iface_ids:
                    t.add_rel("ROUTES_VIA", route_id, iface_ids[hop])

        # --- BGP neighbours (configured) --------------------------------
        protocols = cfg.get("protocols") or {}
        bgp = protocols.get("bgp") or {}
        for group in _dicts(bgp.get("group")):
            group_name = _str(group.get("name"))
            group_as = _str(group.get("peer-as"))
            for neighbor in _dicts(group.get("neighbor")):
                address = _str(neighbor.get("name"))
                if not address:
                    continue
                shutdown = ("shutdown" in neighbor
                            or _inactive(neighbor)
                            or "shutdown" in group)
                props = {
                    "status": "down" if shutdown else "up",
                    "description": (
                        f"BGP group {group_name}; configured "
                        "neighbour, session state not pulled"
                        + ("; [shutdown]" if shutdown else "")),
                    **common,
                }
                peer_as = _str(neighbor.get("peer-as")) or group_as
                if peer_as.isdigit():
                    props["asn"] = int(peer_as)
                peer_id = f"bgp:{hostname}:{address}"
                t.add_node("BGPPeer", peer_id, **props)
                t.add_rel("HAS_BGP_SESSION", fw_id, peer_id)
        return t

    def _active_ipsec_vpns(self, base, auth, verify):
        """Names of VPNs with an active IPsec SA, or None when the
        SA RPC is unavailable on this Junos release. Presence in the
        SA list is the only tunnel state claimed; absence proves
        nothing (idle tunnels may hold no SA)."""
        try:
            payload = self._rpc(
                base, auth, verify,
                "get-ipsec-security-associations-information",
                "<get-ipsec-security-associations-information/>")
        except Exception:  # noqa: BLE001 - tolerant by design
            return None
        names: set[str] = set()

        def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if "vpn" in key and isinstance(item, str) and item:
                        names.add(item)
                    else:
                        walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        walk(payload)
        return names


def _policy_description(from_zone: str, to_zone: str,
                        rule: dict) -> str:
    match = rule.get("match") or {}
    parts = []
    if from_zone or to_zone:
        parts.append(f"{from_zone or '*'} -> {to_zone or '*'}")
    sources = _strs(match.get("source-address"))
    dests = _strs(match.get("destination-address"))
    if sources or dests:
        parts.append(f"{', '.join(sources) or 'any'} -> "
                     f"{', '.join(dests) or 'any'}")
    apps = _strs(match.get("application"))
    if apps:
        parts.append(f"application: {', '.join(apps)}")
    if _inactive(rule):
        parts.append("[inactive]")
    return "; ".join(parts)


def _nat_translation(kind: str, rule: dict) -> str:
    then = rule.get("then") or {}
    if kind == "source":
        source_nat = then.get("source-nat") or {}
        if "interface" in source_nat:
            return "interface"
        pool = source_nat.get("pool") or {}
        return _str(pool.get("pool-name"))
    if kind == "destination":
        dest_nat = then.get("destination-nat") or {}
        pool = dest_nat.get("pool") or {}
        return _str(pool.get("pool-name"))
    static_nat = then.get("static-nat") or {}
    prefix = static_nat.get("prefix") or {}
    return _str(prefix.get("addr-prefix")) or _str(
        static_nat.get("prefix"))


def _nat_description(kind: str, rule_set: dict, rule: dict) -> str:
    parts = [f"{kind} NAT rule-set {_str(rule_set.get('name'))}"]
    for direction in ("from", "to"):
        scope = rule_set.get(direction) or {}
        if isinstance(scope, dict):
            zones = _strs(scope.get("zone"))
            ifaces = _strs(scope.get("interface"))
            label = zones or ifaces
            if label:
                parts.append(f"{direction} {', '.join(label)}")
    match = rule.get("match") or {}
    sources = _strs(match.get("source-address"))
    dests = _strs(match.get("destination-address"))
    if sources or dests:
        parts.append(f"{', '.join(sources) or 'any'} -> "
                     f"{', '.join(dests) or 'any'}")
    if _inactive(rule) or _inactive(rule_set):
        parts.append("[inactive]")
    return "; ".join(parts)


def _host_from_url(url: str) -> str:
    return urlparse(url).hostname or "srx"


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
