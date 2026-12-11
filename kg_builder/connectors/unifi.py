"""Ubiquiti UniFi Network connector — sites, devices, clients, VLANs,
firewall zones and policies via the official Network Integration API.

Rank 11 in the connector map (``docs/connectors.md``): UniFi estates
are the SMB/branch default, and the official API finally exists.
This is the layer where "the branch wifi is down" becomes "the AP is
offline, its clients moved, and the guest VLAN is isolated by this
firewall policy" — access-layer context a troubleshooting agent
otherwise escalates for.

Needs ``UNIFI_URL`` (the console, e.g. https://192.168.1.1 — the
``/proxy/network/integration/v1`` prefix is appended; a URL that
already ends in ``/proxy/network/integration`` or ``.../v1`` is used
as given, and the Site Manager cloud-connector base
``https://api.ui.com/v1/connector/consoles/<id>`` works the same
way) and ``UNIFI_API_KEY`` (created in UniFi Network > Integrations;
send a key from a read-only account — this connector only GETs).
Optional: ``UNIFI_VERIFY_TLS=false`` for a console with a self-signed
certificate (verification is on by default, like DNA Center, F5,
Infoblox and APIC; most local consoles need this until they have a
proper certificate).

API surface: the official Network Integration API (OpenAPI
v11.1.61), ``X-API-KEY`` auth, paged list envelopes
(``offset``/``limit``/``totalCount``/``data``). It requires recent
versions — Network >= 9.0.108 / UniFi OS >= 4.1.9 per the connector
map; older controllers only have the undocumented internal API,
which this connector deliberately does not use.

What it pulls (per site):
- ``/v1/sites`` -> Site nodes
- ``/sites/{id}/devices`` -> Firewall (gateway feature) /
  AccessSwitch (switching) / AccessPoint (accessPoint) /
  NetworkDevice nodes, LOCATED_AT their site, management IP as
  Interface + IPAddress
- ``/sites/{id}/networks`` -> VLAN nodes (labels LogicalNetwork),
  PART_OF their site; switch-managed networks name their managing
  device in the description
- ``/sites/{id}/firewall/zones`` -> SecurityZone nodes, with each
  member network IN_ZONE its zone
- ``/sites/{id}/firewall/policies`` -> one FirewallPolicy per site
  (APPLIES_TO the site's gateway) and a FirewallRule per policy,
  ENFORCED_BY it, action mapped ALLOW->allow, BLOCK/REJECT->deny
  (the raw action stays in the description)
- ``/sites/{id}/clients`` -> Server + Interface + IPAddress per
  connected client, DEPENDS_ON the uplink device (AP/switch) the
  API reports — the edge that makes an AP outage explain its
  clients

No new ontology class was needed: Site / Firewall / AccessSwitch /
AccessPoint / VLAN / SecurityZone / FirewallPolicy / FirewallRule /
Server already carry everything.

Status is mapped honestly from the device ``state`` enum, never
invented: ONLINE is ``up``; OFFLINE and DELETING are ``down``;
UPDATING, GETTING_READY, ADOPTING, PENDING_ADOPTION,
CONNECTION_INTERRUPTED, ISOLATED and U5G_INCORRECT_TOPOLOGY are
``degraded`` (present but not serving normally — never up);
anything unrecognised carries no status. Clients carry no status:
the list is "connected clients" with a ``connectedAt`` time, not a
health state. Disabled networks and firewall policies say so in
their descriptions (VLAN/FirewallRule carry no status in the
ontology).

Reconcile-first, like the other connectors: ``discoverySource``
"UniFi Network API", ``confidence`` 0.95 (the controller reporting
its own adopted devices and connected clients), ``lastSeen`` on
every node.

Honest limits: no live UniFi console was available, so this is
fake-transport tested against the official OpenAPI v11.1.61
schemas (developer.ui.com). The overview list shapes are used, not
the per-device detail endpoint, so port/radio interfaces, uplink
topology between devices, and device statistics are not carried;
client signal/channel/SSID/port binding is not in the Integration
API client schema and is not carried either. Firewall traffic
filters (IP/port/application/domain/region matching) are summarised
by type in rule descriptions, not modelled as nodes; zone
``networkIds`` that are not in the networks list (the External
zone's WAN/VPN ids) are skipped rather than stubbed. WiFi
broadcasts (SSIDs), ACL rules, VPN tunnels/servers, WANs, hotspot
guests and pending-adoption devices are not pulled yet. Firewall
zones/policies are 404-tolerant: older Network versions without
that API surface still yield sites/devices/networks/clients.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "UniFi Network API"
PAGE_SIZE = 200  # documented maximum for limit

_STATE_STATUS = {
    "ONLINE": "up",
    "OFFLINE": "down",
    "DELETING": "down",
    "UPDATING": "degraded",
    "GETTING_READY": "degraded",
    "ADOPTING": "degraded",
    "PENDING_ADOPTION": "degraded",
    "CONNECTION_INTERRUPTED": "degraded",
    "ISOLATED": "degraded",
    "U5G_INCORRECT_TOPOLOGY": "degraded",
}

_ACTION = {"ALLOW": "allow", "BLOCK": "deny", "REJECT": "deny"}


def _api_base(url: str) -> str:
    """Console/cloud-connector URL -> Integration API v1 base."""
    base = url.rstrip("/")
    if base.endswith("/proxy/network/integration/v1"):
        return base
    if base.endswith("/proxy/network/integration"):
        return f"{base}/v1"
    return f"{base}/proxy/network/integration/v1"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _filter_summary(side: dict | None) -> str:
    """One-line summary of a firewall source/destination filter."""
    if not isinstance(side, dict):
        return ""
    traffic = side.get("trafficFilter")
    if not isinstance(traffic, dict) or not traffic.get("type"):
        return ""
    bits = [str(traffic["type"]).lower().replace("_", " ")]
    for key in ("networkIds", "ipAddresses", "ports", "domains",
                "regions", "applicationIds", "applicationCategoryIds"):
        values = traffic.get(key)
        if isinstance(values, list) and values:
            bits.append(f"{key}={','.join(str(v) for v in values)}")
    if traffic.get("matchOpposite"):
        bits.append("matchOpposite")
    return " ".join(bits)


class UniFiConnector(Connector):
    name = "unifi"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        url = require_env(config.unifi_url, "UNIFI_URL", "unifi")
        key = require_env(config.unifi_api_key, "UNIFI_API_KEY", "unifi")
        base = _api_base(url)
        verify = config.unifi_verify_tls
        session = self._session or requests.Session()
        headers = {"X-API-KEY": key, "Accept": "application/json"}

        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()
        emitted: set[str] = set()

        def node(label, node_id, labels=None, **props):
            if node_id in emitted:
                return
            emitted.add(node_id)
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.95,
                       lastSeen=seen, **props)

        def unique(base_id: str, discriminator: str) -> str:
            """base_id, or base_id-<discriminator> if already taken
            by a different object (duplicate device names)."""
            if base_id not in emitted:
                return base_id
            return f"{base_id}-{discriminator}"

        seen_ips: set[str] = set()

        def add_ip(iface_id: str, address: str) -> None:
            bare = str(address or "").split("/", 1)[0].strip()
            try:
                ip = ipaddress.ip_address(bare)
            except ValueError:
                return
            if ip.is_unspecified:
                return  # no address reported: none invented
            if bare not in seen_ips:
                seen_ips.add(bare)
                node("IPAddress", f"ip:{bare}", ipAddressValue=bare)
            t.add_rel("HAS_IP_ADDRESS", iface_id, f"ip:{bare}")

        for site in self._list(session, base, headers, "/sites", verify):
            site_uuid = str(site.get("id") or "")
            if not site_uuid:
                continue
            site_ref = str(site.get("internalReference") or site_uuid)
            site_id = f"site:unifi-{site_ref}"
            site_name = site.get("name") or site_ref
            node("Site", site_id, name=site_name,
                 description=f"UniFi site {site_name} "
                             f"(internal reference {site_ref})")
            prefix = f"/sites/{site_uuid}"

            # --- Devices -------------------------------------------
            device_by_uuid: dict[str, str] = {}
            gateway_ids: list[str] = []
            for dev in self._list(session, base, headers,
                                  f"{prefix}/devices", verify):
                mac = str(dev.get("macAddress") or "").lower()
                name = dev.get("name") or mac or str(dev.get("id") or "")
                if not name:
                    continue
                features = [str(f) for f in dev.get("features") or []]
                if "gateway" in features:
                    label = "Firewall"
                    labels = ["Router", "NetworkDevice"]
                elif "accessPoint" in features and \
                        "switching" not in features:
                    label, labels = "AccessPoint", ["NetworkDevice"]
                elif "switching" in features:
                    label = "AccessSwitch"
                    labels = ["Switch", "NetworkDevice"]
                else:
                    label, labels = "NetworkDevice", []
                device_id = unique(f"device:{name}",
                                   mac.replace(":", "") or "dup")
                bits = [(f"UniFi {'/'.join(features) or 'device'} "
                         f"at {site_name}")]
                if mac:
                    bits.append(f"MAC {mac}")
                if dev.get("state"):
                    bits.append(f"state {dev['state']}")
                if dev.get("supported") is False:
                    bits.append("unsupported by this Network version")
                if dev.get("firmwareUpdatable"):
                    bits.append("firmware update available")
                if dev.get("interfaces"):
                    bits.append("interfaces: "
                                + ",".join(str(i)
                                           for i in dev["interfaces"]))
                props = {"hostname": name, "vendorName": "Ubiquiti",
                         "description": "; ".join(bits)}
                if dev.get("model"):
                    props["model"] = dev["model"]
                if dev.get("firmwareVersion"):
                    props["firmwareVersion"] = dev["firmwareVersion"]
                status = _STATE_STATUS.get(
                    str(dev.get("state") or "").upper())
                if status:
                    props["status"] = status
                node(label, device_id, labels=labels, **props)
                t.add_rel("LOCATED_AT", device_id, site_id)
                if dev.get("id"):
                    device_by_uuid[str(dev["id"])] = device_id
                if label == "Firewall":
                    gateway_ids.append(device_id)
                if dev.get("ipAddress"):
                    iface_id = f"interface:{name}:mgmt"
                    node("Interface", iface_id, name="mgmt",
                         description=f"management interface of {name} "
                                     "as reported by UniFi")
                    t.add_rel("HAS_INTERFACE", device_id, iface_id)
                    add_ip(iface_id, str(dev["ipAddress"]))

            # --- Networks / VLANs ----------------------------------
            network_by_uuid: dict[str, str] = {}
            for net in self._list(session, base, headers,
                                  f"{prefix}/networks", verify):
                vlan_id = net.get("vlanId")
                name = net.get("name") or ""
                if vlan_id is None or not name:
                    continue
                net_id = f"vlan:{site_ref}/{vlan_id}"
                bits = [(f"UniFi network {name} (VLAN {vlan_id}) "
                         f"at {site_name}")]
                if net.get("management"):
                    bits.append(f"management {net['management']}")
                if net.get("default"):
                    bits.append("default network")
                if net.get("enabled") is False:
                    bits.append("disabled")
                manager = device_by_uuid.get(str(net.get("deviceId")
                                                 or ""))
                if manager:
                    bits.append(f"managed by {manager.split(':', 1)[1]}")
                node("VLAN", net_id, labels=["LogicalNetwork"],
                     name=name, description="; ".join(bits))
                t.add_rel("PART_OF", net_id, site_id)
                if net.get("id"):
                    network_by_uuid[str(net["id"])] = net_id

            # --- Firewall zones ------------------------------------
            zone_by_uuid: dict[str, str] = {}
            for zone in self._list(session, base, headers,
                                   f"{prefix}/firewall/zones", verify,
                                   tolerant=True):
                name = zone.get("name") or ""
                if not name:
                    continue
                zone_id = unique(f"zone:{site_ref}/{_slug(name)}",
                                 str(zone.get("id") or "")[:8] or "dup")
                node("SecurityZone", zone_id, name=name,
                     description=f"UniFi firewall zone {name} "
                                 f"at {site_name}")
                t.add_rel("PART_OF", zone_id, site_id)
                if zone.get("id"):
                    zone_by_uuid[str(zone["id"])] = zone_id
                for net_uuid in zone.get("networkIds") or []:
                    net_id = network_by_uuid.get(str(net_uuid))
                    if net_id:
                        t.add_rel("IN_ZONE", net_id, zone_id)
                    # Unknown ids (External zone WAN/VPN ids) are
                    # skipped, never stubbed as networks.

            # --- Firewall policies ---------------------------------
            policies = self._list(session, base, headers,
                                  f"{prefix}/firewall/policies", verify,
                                  tolerant=True)
            if policies:
                policy_id = f"policy:{site_ref}/unifi-firewall"
                node("FirewallPolicy", policy_id,
                     name=f"UniFi firewall policies ({site_name})",
                     description=f"zone-based firewall policies at "
                                 f"{site_name}, in index order")
                t.add_rel("PART_OF", policy_id, site_id)
                for gateway_id in gateway_ids:
                    t.add_rel("APPLIES_TO", policy_id, gateway_id)
                for pol in policies:
                    name = pol.get("name") or ""
                    if not name:
                        continue
                    action_raw = str(
                        (pol.get("action") or {}).get("type") or "")
                    source = pol.get("source") or {}
                    dest = pol.get("destination") or {}
                    src_zone = zone_by_uuid.get(
                        str(source.get("zoneId") or ""), "")
                    dst_zone = zone_by_uuid.get(
                        str(dest.get("zoneId") or ""), "")
                    bits = [(f"UniFi firewall policy {name} "
                             f"at {site_name}")]
                    if pol.get("index") is not None:
                        bits.append(f"index {pol['index']}")
                    if pol.get("enabled") is False:
                        bits.append("disabled")
                    if action_raw:
                        bits.append(f"action {action_raw}")
                    src_name = (src_zone.rsplit("/", 1)[-1]
                                if src_zone else "")
                    dst_name = (dst_zone.rsplit("/", 1)[-1]
                                if dst_zone else "")
                    if src_name or dst_name:
                        bits.append(f"{src_name or '?'} -> "
                                    f"{dst_name or '?'}")
                    for label_, side in (("source", source),
                                         ("destination", dest)):
                        summary = _filter_summary(side)
                        if summary:
                            bits.append(f"{label_} filter: {summary}")
                    scope = (pol.get("ipProtocolScope") or {})
                    if scope.get("ipVersion"):
                        bits.append(f"ipVersion {scope['ipVersion']}")
                    if pol.get("connectionStateFilter"):
                        bits.append("connection states "
                                    + ",".join(
                                        str(s) for s in
                                        pol["connectionStateFilter"]))
                    schedule = pol.get("schedule") or {}
                    if schedule.get("mode"):
                        bits.append(f"schedule {schedule['mode']}")
                    if pol.get("description"):
                        bits.append(str(pol["description"]))
                    rule_id = unique(
                        f"rule:{site_ref}/{pol.get('index', '')}-"
                        f"{_slug(name)}",
                        str(pol.get("id") or "")[:8] or "dup")
                    props = {"name": name,
                             "description": "; ".join(bits)}
                    action = _ACTION.get(action_raw.upper())
                    if action:
                        props["action"] = action
                    node("FirewallRule", rule_id, **props)
                    t.add_rel("ENFORCED_BY", rule_id, policy_id)

            # --- Connected clients ---------------------------------
            for client in self._list(session, base, headers,
                                     f"{prefix}/clients", verify):
                mac = str(client.get("macAddress") or "").lower()
                name = client.get("name") or mac or \
                    str(client.get("id") or "")
                if not name:
                    continue
                server_id = f"server:{mac or name}"
                bits = [f"UniFi connected client {name} at {site_name}"]
                if client.get("type"):
                    bits.append(f"type {client['type']}")
                if mac:
                    bits.append(f"MAC {mac}")
                access = client.get("access") or {}
                if access.get("type"):
                    bits.append(f"access {access['type']}")
                if access.get("authorized") is False:
                    bits.append("guest not yet authorized")
                if client.get("connectedAt"):
                    bits.append(f"connected at {client['connectedAt']}")
                # No status: connectedAt is not a health state.
                node("Server", server_id, name=name,
                     description="; ".join(bits))
                t.add_rel("LOCATED_AT", server_id, site_id)
                iface_id = f"interface:{mac or name}:client"
                node("Interface", iface_id, name=mac or name,
                     description=f"client interface for {name}")
                t.add_rel("HAS_INTERFACE", server_id, iface_id)
                if client.get("ipAddress"):
                    add_ip(iface_id, str(client["ipAddress"]))
                uplink = device_by_uuid.get(
                    str(client.get("uplinkDeviceId") or ""))
                if uplink:
                    # The edge that makes an AP/switch outage explain
                    # its clients. No CONNECTS_TO port is invented:
                    # the API does not report the port/SSID here.
                    t.add_rel("DEPENDS_ON", server_id, uplink)

        return t

    def _list(self, session, base, headers, path, verify,
              tolerant=False) -> list[dict]:
        """All items of one paged Integration API list endpoint."""
        items: list[dict] = []
        offset = 0
        while True:
            resp = session.get(
                f"{base}{path}",
                params={"offset": offset, "limit": PAGE_SIZE},
                headers=headers, timeout=30, verify=verify)
            if resp.status_code in (401, 403):
                raise ConnectorError(
                    f"UniFi API key rejected ({resp.status_code}) on "
                    f"{path} — check UNIFI_API_KEY and the key's "
                    "account permissions")
            if tolerant and resp.status_code == 404:
                # Older Network versions have no firewall zones /
                # policies API; the rest of the site still counts.
                return items
            resp.raise_for_status()
            data = resp.json() or {}
            page = [o for o in data.get("data") or []
                    if isinstance(o, dict)]
            items.extend(page)
            try:
                total = int(data.get("totalCount"))
            except (TypeError, ValueError):
                total = len(items)
            if not page or len(items) >= total:
                return items
            offset += len(page)
