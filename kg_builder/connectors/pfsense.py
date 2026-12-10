"""pfSense connector: firewall, interfaces, gateways, firewall rules,
NAT rules, static routes, IPsec SAs and WireGuard tunnels from a
pfSense firewall through the community REST API v2 (pfrest).

pfSense is the sixth firewall connector (ranked #6 of ~50 tools in
the Dec 10 market survey, ``docs/connectors.md``). Unlike OPNsense
(rank 3), pfSense has **no native API**: this connector needs the
community package **pfSense-pkg-RESTAPI** (pfrest, MIT), which is
**not** in Package Manager — install it from the shell with
``pkg-static add https://github.com/pfrest/pfSense-pkg-RESTAPI/
releases/latest/download/pfSense-2.8.1-pkg-RESTAPI.pkg`` (match the
``.pkg`` to your pfSense version). Then System > REST API >
Settings: enable **Key** auth, and create a key for a dedicated
read-only user. The key is sent as ``X-API-Key``. The package's
``read_only`` switch (System > REST API) forces the whole API
GET-only — pair it with a read-only key. **Reinstall the package
after every pfSense upgrade** — pfSense removes non-Netgate packages
on update. The package is community-maintained by pfrest, not
Netgate: no vendor support, no stability guarantee. Prefer OPNsense
where the user has a choice.

The arbitrary-command endpoint (``POST /api/v2/diagnostics/
command_prompt`` — a remote shell) is **never** called by this
connector.

API (secondary sources — the pfrest package docs are on-box and were
not opened live during the survey; NAT sub-paths were verified
against the Axonius pfSense adapter docs and the Varga Foundation
collector docs, which agree):
- ``GET /api/v2/status/system`` — ``hostname``, ``version``,
  ``platform``, ``serial``, uptime
- ``GET /api/v2/status/interfaces`` — per-interface state + byte
  counters (a dict keyed by interface name or a list)
- ``GET /api/v2/status/gateways`` — gateway ``name``, ``interface``,
  ``gateway`` (IP), ``status`` (online/down/loss/delay), ``delay``
  (latency ms), ``loss`` (%)
- ``GET /api/v2/firewall/rules`` — rules per interface: ``interface``,
  ``action`` (pass/block/reject), ``protocol``, ``src``, ``dst``,
  ``descr``, ``disabled``
- ``GET /api/v2/firewall/nat/port_forwards`` — ``interface``,
  ``protocol``, ``src``, ``dst``, ``dstport``, ``target``,
  ``localport``, ``descr``, ``disabled``
- ``GET /api/v2/firewall/nat/outbound/mappings`` — ``interface``,
  ``source``, ``target``, ``descr``, ``disabled``
- ``GET /api/v2/firewall/nat/one_to_one/mappings`` — ``interface``,
  ``internal``, ``external``, ``descr``, ``disabled``
- ``GET /api/v2/routing/static_routes`` — ``destination``,
  ``gateway``, ``interface``, ``descr``, ``disabled``
- ``GET /api/v2/status/ipsec/sas`` — live IPsec security
  associations (``status`` ESTABLISHED, local/remote peers)
- ``GET /api/v2/vpn/wireguard/tunnels`` — WireGuard tunnels with
  peers (404-tolerant: the endpoint is absent when WireGuard is not
  installed)

Responses are wrapped in the pfrest envelope
``{"status": "ok", "code": 200, "return": 0, "message": "...",
"data": ...}`` — the connector unwraps ``data`` and tolerates a bare
list or object too.

Known gaps, stated so nobody has to discover them: aliases
(``/api/v2/firewall/aliases``) are named objects with no landing
place in the ontology, so they are not carried — a rule's source or
destination may name an alias, and the name appears in the rule
description. DHCP leases and the ARP table are not carried (IP
inventory, not topology — same call as the OPNsense connector).
CARP/HA status and config history are not carried. OpenVPN servers
are not carried. No live device was available to test against; like
the other connectors it is tested here with a fake transport.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "pfSense API"

ACTION_TO_ACTION = {"pass": "allow", "block": "deny", "reject": "deny"}
GATEWAY_TO_STATUS = {"online": "up", "down": "down", "loss": "degraded",
                     "delay": "degraded"}


def _data(payload):
    """Unwrap the pfrest envelope; tolerate a bare list/object."""
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _rows(payload) -> list:
    """A list response, or a dict keyed by name (status/interfaces)
    turned into a list with the key as ``_key``."""
    data = _data(payload)
    if isinstance(data, list):
        return [e for e in data if isinstance(e, dict)]
    if isinstance(data, dict):
        out = []
        for key, value in data.items():
            if isinstance(value, dict):
                row = dict(value)
                row.setdefault("_key", key)
                out.append(row)
        return out
    return []


def _text(row: dict, *names) -> str:
    for name in names:
        value = row.get(name)
        if isinstance(value, dict):
            value = value.get("name")
        if value:
            return str(value)
    return ""


class PfSenseConnector:
    """pfSense REST API v2 (pfrest). Constructor accepts an injectable
    ``session`` so tests can pass a fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _session_or_default(self):
        if self._session is not None:
            return self._session
        import requests

        return requests.Session()

    def _get(self, base: str, key: str, path: str,
             tolerant_404: bool = False):
        session = self._session_or_default()
        resp = session.get(f"{base}{path}",
                           headers={"X-API-Key": key}, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"pfSense API key rejected ({resp.status_code})")
        if resp.status_code == 404 and tolerant_404:
            return None
        resp.raise_for_status()
        return resp.json()

    def discover(self, config: Config) -> Topology:
        url = require_env(config.pfsense_url, "PFSENSE_URL", "pfsense")
        key = require_env(config.pfsense_api_key, "PFSENSE_API_KEY",
                          "pfsense")
        base = url.rstrip("/")
        t = Topology()
        now = _now_iso()

        # --- System -----------------------------------------------------
        system = _data(self._get(base, key, "/api/v2/status/system"))
        if not isinstance(system, dict):
            system = {}
        hostname = str(system.get("hostname") or "")
        if not hostname:
            raise ConnectorError(
                "pfSense status/system returned no hostname")
        fw_id = f"device:{hostname}"
        props = {"hostname": hostname, "status": "up",
                 "discoverySource": SOURCE, "confidence": 0.95,
                 "lastSeen": now}
        platform = str(system.get("platform") or "")
        if platform:
            props["model"] = platform
        version = str(system.get("version") or "")
        if version:
            props["firmwareVersion"] = version
        serial = str(system.get("serial") or "")
        if serial:
            props["description"] = f"serial: {serial}"
        t.add_node("Firewall", fw_id, labels=["NetworkDevice"], **props)

        # --- Interfaces ---------------------------------------------------
        iface_ids: dict[str, str] = {}
        for row in _rows(self._get(base, key,
                                   "/api/v2/status/interfaces")):
            name = _text(row, "name", "_key")
            if not name:
                continue
            state = str(row.get("status") or "").lower()
            status = {"up": "up", "down": "down"}.get(state, "degraded")
            props = {"status": status,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            mtu = row.get("mtu")
            if isinstance(mtu, (int, float)) and mtu:
                props["mtu"] = int(mtu)
            iface_id = f"interface:{hostname}:{name}"
            iface_ids[name] = iface_id
            descr = str(row.get("descr") or "")
            if descr and descr != name:
                iface_ids[descr] = iface_id
            t.add_node("Interface", iface_id, **props)
            t.add_rel("HAS_INTERFACE", fw_id, iface_id)
            ip_addr = str(row.get("ipaddr") or "")
            if ip_addr and ip_addr != "0.0.0.0":
                ip_id = f"ip:{ip_addr}"
                t.add_node("IPAddress", ip_id,
                           ipAddressValue=ip_addr,
                           discoverySource=SOURCE, confidence=0.95,
                           lastSeen=now)
                t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Gateways (WAN health) -----------------------------------------
        for row in _rows(self._get(base, key,
                                   "/api/v2/status/gateways")):
            name = _text(row, "name")
            if not name:
                continue
            state = str(row.get("status") or "").lower()
            status = GATEWAY_TO_STATUS.get(state, "degraded")
            props = {"status": status,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            detail = []
            delay = row.get("delay")
            if delay is not None and str(delay) != "":
                detail.append(f"latency: {delay} ms")
            loss = row.get("loss")
            if loss is not None and str(loss) != "":
                detail.append(f"loss: {loss}%")
            gw_ip = str(row.get("gateway") or "")
            if gw_ip:
                detail.append(f"via {gw_ip}")
            if detail:
                props["description"] = "; ".join(detail)
            link_id = f"link:{name}"
            t.add_node("Link", link_id, **props)
            iface_name = str(row.get("interface") or "")
            iface_id = iface_ids.get(iface_name)
            if iface_id:
                t.add_rel("CONNECTS_TO", iface_id, link_id)

        # --- Firewall rules -------------------------------------------------
        policy_id = "policy:pfSense"
        t.add_node("FirewallPolicy", policy_id,
                   name="pfSense firewall rules",
                   discoverySource=SOURCE, confidence=0.95,
                   lastSeen=now)
        for row in _rows(self._get(base, key, "/api/v2/firewall/rules")):
            rule_name = str(row.get("descr") or row.get("id") or "")
            if not rule_name:
                continue
            rule_id = f"rule:pfSense:{rule_name}"
            action = ACTION_TO_ACTION.get(
                str(row.get("action", "")).lower(), "allow")
            props = {"action": action,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            props["name"] = rule_name
            desc = _rule_description(row)
            if desc:
                props["description"] = desc
            t.add_node("FirewallRule", rule_id, **props)
            t.add_rel("ENFORCED_BY", rule_id, policy_id)

        # --- NAT rules -------------------------------------------------------
        nat_policy_id = "policy:pfSense NAT"
        t.add_node("FirewallPolicy", nat_policy_id,
                   name="pfSense NAT", discoverySource=SOURCE,
                   confidence=0.95, lastSeen=now)
        for kind, path in (
                ("port-forward", "/api/v2/firewall/nat/port_forwards"),
                ("outbound", "/api/v2/firewall/nat/outbound/mappings"),
                ("one-to-one",
                 "/api/v2/firewall/nat/one_to_one/mappings")):
            for row in _rows(self._get(base, key, path)):
                nat_name = str(row.get("descr") or row.get("id") or "")
                if not nat_name:
                    continue
                nat_id = f"nat:pfSense:{kind}:{nat_name}"
                props = {"action": "nat",
                         "discoverySource": SOURCE, "confidence": 0.95,
                         "lastSeen": now}
                props["name"] = nat_name
                detail = _nat_description(kind, row)
                if detail:
                    props["description"] = detail
                t.add_node("NATRule", nat_id, **props)
                t.add_rel("ENFORCED_BY", nat_id, nat_policy_id)

        # --- Static routes ----------------------------------------------------
        for row in _rows(self._get(base, key,
                                   "/api/v2/routing/static_routes")):
            if row.get("disabled") in (True, "true"):
                continue
            dest = str(row.get("destination") or "")
            if not dest:
                continue
            route_name = str(row.get("descr") or dest)
            route_id = f"route:{hostname}:{route_name}"
            props = {"destination": dest,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            if row.get("descr"):
                props["name"] = str(row["descr"])
            gateway = str(row.get("gateway") or "")
            if gateway:
                props["nextHop"] = gateway
            t.add_node("Route", route_id, **props)
            t.add_rel("HAS_ROUTE", fw_id, route_id)
            iface_name = str(row.get("interface") or "")
            iface_id = iface_ids.get(iface_name)
            if iface_id:
                t.add_rel("ROUTES_VIA", route_id, iface_id)

        # --- IPsec SAs (live state) -------------------------------------------
        for row in _rows(self._get(base, key,
                                   "/api/v2/status/ipsec/sas")):
            remote = _text(row, "remote", "remote-id", "remote_id")
            sa_id = str(row.get("id") or remote or "")
            if not sa_id:
                continue
            state = str(row.get("status") or "").upper()
            status = "up" if state in ("ESTABLISHED", "UP") else "down"
            props = {"status": status,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            if remote:
                props["name"] = remote
            local = _text(row, "local", "local-id", "local_id")
            detail = []
            if local:
                detail.append(f"local: {local}")
            if remote:
                detail.append(f"remote: {remote}")
            if detail:
                props["description"] = "; ".join(detail)
            tunnel_id = f"vpn:ipsec:{sa_id}"
            t.add_node("VPNTunnel", tunnel_id, **props)
            t.add_rel("TERMINATES_AT", tunnel_id, fw_id)

        # --- WireGuard tunnels (404-tolerant: absent without WireGuard) -------
        payload = self._get(base, key, "/api/v2/vpn/wireguard/tunnels",
                            tolerant_404=True)
        if payload is not None:
            for row in _rows(payload):
                name = _text(row, "name")
                if not name:
                    continue
                enabled = row.get("enabled")
                status = ("down" if enabled in (False, "false")
                          else "up")
                props = {"status": status,
                         "discoverySource": SOURCE, "confidence": 0.95,
                         "lastSeen": now}
                props["name"] = name
                peers = _names(row.get("peers"))
                if peers:
                    props["description"] = (
                        "peers: " + ", ".join(peers))
                tunnel_id = f"vpn:wireguard:{name}"
                t.add_node("VPNTunnel", tunnel_id, **props)
                t.add_rel("TERMINATES_AT", tunnel_id, fw_id)
        return t


def _names(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out.extend(_names(item))
        return out
    if isinstance(value, dict):
        name = value.get("name")
        if name is not None:
            return [str(name)]
        return []
    return [str(value)]


def _rule_description(rule: dict) -> str:
    """One readable line: interface, source -> destination, port."""
    parts: list[str] = []
    iface = str(rule.get("interface") or "")
    if iface:
        parts.append(f"interface: {iface}")
    src = str(rule.get("src") or rule.get("source") or "")
    dst = str(rule.get("dst") or rule.get("destination") or "")
    if src or dst:
        parts.append(f"{src or '*'} -> {dst or '*'}")
    protocol = str(rule.get("protocol") or "")
    port = str(rule.get("dport") or rule.get("dstport") or "")
    if protocol or port:
        parts.append(
            f"{protocol or 'any'} {port}".strip())
    if rule.get("disabled") in (True, "true"):
        parts.append("[disabled]")
    return "; ".join(parts)


def _nat_description(kind: str, rule: dict) -> str:
    """One readable line from the NAT mapping's fields."""
    parts: list[str] = [f"type: {kind}"]
    iface = str(rule.get("interface") or "")
    if iface:
        parts.append(f"interface: {iface}")
    if kind == "port-forward":
        src = str(rule.get("src") or "")
        dst = str(rule.get("dst") or "")
        dstport = str(rule.get("dstport") or "")
        target = str(rule.get("target") or "")
        localport = str(rule.get("localport") or "")
        if src or dst:
            parts.append(f"{src or '*'} -> {dst or '*'}")
        if dstport:
            parts.append(f"port: {dstport}")
        if target:
            parts.append(f"target: {target}"
                         + (f":{localport}" if localport else ""))
    elif kind == "outbound":
        source = str(rule.get("source") or "")
        target = str(rule.get("target") or "")
        if source:
            parts.append(f"source: {source}")
        if target:
            parts.append(f"target: {target}")
    else:  # one-to-one
        internal = str(rule.get("internal") or "")
        external = str(rule.get("external") or "")
        if internal:
            parts.append(f"internal: {internal}")
        if external:
            parts.append(f"external: {external}")
    if rule.get("disabled") in (True, "true"):
        parts.append("[disabled]")
    return "; ".join(parts)


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
