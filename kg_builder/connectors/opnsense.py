"""OPNsense connector: firewall, interfaces, filter rules, outbound
NAT rules, and WireGuard peers from an OPNsense firewall.

OPNsense is the third firewall connector (ranked #3 of ~50 tools in
the Dec 10 market survey, ``docs/connectors.md``): fully open source,
no licence, no extra module — every GUI page is an API endpoint.

API (secondary sources — the vendor docs are per-module/on-box and
were not opened live during the survey): auth is an API key + secret,
created in System > Access > Users > edit user > API Keys, sent as
HTTP Basic ``Authorization: Basic base64(<key>:<secret>)``. Privileges
are per-user (a missing privilege returns 403). Base is
``https://<host>/api/<module>/<controller>/<command>``.

Endpoints used:
- ``GET /api/core/system/status`` — CPU, memory, disk, uptime
  (device liveness; no hostname is returned, so the hostname comes
  from the URL)
- ``GET /api/core/firmware/status`` — ``product_version`` (kept as
  the firewall's ``firmwareVersion``)
- ``GET /api/interfaces/overview/interfacesInfo`` — interfaces
  (``name``, ``status``, ``addr``, ``mtu``; the exact sub-path is
  uncertain — ``/api/interfaces/overview`` is also cited — and the
  response shape is unverified, so the connector tolerates both a
  dict keyed by interface name and a list)
- ``POST /api/firewall/filter/searchRule`` — the automation rule set
  (``rows[]`` with ``uuid``, ``enabled``, ``action`` pass/block/reject,
  ``interface``, ``ipprotocol``, ``protocol``, ``source_net``,
  ``destination_net``, ``destination_port``, ``description``,
  ``sequence``)
- ``GET /api/firewall/source_nat/searchItem`` — outbound NAT rules
  (unverified endpoint and field shape; 404-tolerant, skipped when
  the module is absent)
- ``GET /api/wireguard/client/searchClient`` — WireGuard peers
  (unverified field shape; 404-tolerant, skipped when the module is
  absent)

Known gaps, stated so nobody has to discover them: the *automation*
rule set (``/api/firewall/filter/*``) is separate from per-interface
rules — this connector reads the automation set only and documents
the gap. Aliases (``/api/firewall/alias/searchItem``) are named
objects with no landing place in the ontology, so they are not
carried. IPsec and OpenVPN tunnels are not carried — their exact
controller names are unverified. Routes, gateways and DHCP leases are
not carried (no Route class yet). The pf state table and firewall log
are flow/log data, not topology. No live device was available to test
against; like the other connectors it is tested here with a fake
transport.
"""

from __future__ import annotations

import base64

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "OPNsense API"


def _rows(payload) -> list:
    """OPNsense search endpoints return ``{"rows": [...]}``; the
    interfaces overview may return a dict keyed by interface name or
    a list. Normalize to a list of dicts."""
    if isinstance(payload, list):
        return [e for e in payload if isinstance(e, dict)]
    if not isinstance(payload, dict):
        return []
    rows = payload.get("rows")
    if isinstance(rows, list):
        return [e for e in rows if isinstance(e, dict)]
    # Dict keyed by name (interfacesInfo): merge the key in as a
    # fallback name.
    out = []
    for key, value in payload.items():
        if isinstance(value, dict):
            row = dict(value)
            row.setdefault("name", key)
            out.append(row)
    return out


def _text(row: dict, *names) -> str:
    for name in names:
        value = row.get(name)
        if value:
            return str(value)
    return ""


class OPNsenseConnector:
    """OPNsense REST API (``/api/<module>/<controller>/<command>``).
    Constructor accepts an injectable ``session`` so tests can pass a
    fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _call(self, method: str, base: str, auth: str, path: str,
              body=None):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        url = f"{base}{path}"
        headers = {"Authorization": f"Basic {auth}"}
        if method == "post":
            resp = session.post(url, headers=headers, json=body or {},
                                timeout=30)
        else:
            resp = session.get(url, headers=headers, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"OPNsense key rejected ({resp.status_code})")
        resp.raise_for_status()
        return resp.json()

    def _get_optional(self, base: str, auth: str, path: str):
        """A [U] endpoint: a 404 means the module is absent on this
        OPNsense version, so return an empty payload instead of
        failing the whole discovery. Any other failure still raises."""
        try:
            return self._call("get", base, auth, path)
        except Exception as exc:  # 404 check below
            if "404" in str(exc):
                return {}
            raise

    def discover(self, config: Config) -> Topology:
        url = require_env(config.opnsense_url, "OPNSENSE_URL",
                          "opnsense")
        key = require_env(config.opnsense_api_key, "OPNSENSE_API_KEY",
                          "opnsense")
        secret = require_env(config.opnsense_api_secret,
                             "OPNSENSE_API_SECRET", "opnsense")
        base = url.rstrip("/")
        auth = base64.b64encode(
            f"{key}:{secret}".encode()).decode()
        t = Topology()
        now = _now_iso()

        # --- Device identity (system status has no hostname) ----------
        hostname = _host_from_url(base)
        fw_id = f"device:{hostname}"
        fw_props = {"hostname": hostname, "status": "up",
                    "discoverySource": SOURCE, "confidence": 0.95,
                    "lastSeen": now}
        firmware = self._call("get", base, auth,
                              "/api/core/firmware/status")
        if isinstance(firmware, dict):
            version = firmware.get("product_version")
            if version:
                fw_props["firmwareVersion"] = str(version)
        # System status is a liveness check; its fields are not
        # carried (CPU/memory/disk/uptime are not topology).
        self._call("get", base, auth, "/api/core/system/status")
        t.add_node("Firewall", fw_id, labels=["NetworkDevice"],
                   **fw_props)

        policy_id = f"policy:{hostname}:filter"
        t.add_node("FirewallPolicy", policy_id, name="filter",
                   discoverySource=SOURCE, confidence=0.95, lastSeen=now)
        t.add_rel("APPLIES_TO", policy_id, fw_id)

        # --- Interfaces -------------------------------------------------
        iface_rows = _rows(self._call(
            "get", base, auth, "/api/interfaces/overview/interfacesInfo"))
        iface_ids: dict[str, str] = {}
        for row in iface_rows:
            name = _text(row, "name", "description")
            if not name:
                continue
            state = str(row.get("status") or "").lower()
            if state not in ("up", "down"):
                state = "degraded"
            props = {"status": state, "discoverySource": SOURCE,
                     "confidence": 0.95, "lastSeen": now}
            mtu = row.get("mtu")
            if isinstance(mtu, (int, float)) and mtu:
                props["mtu"] = int(mtu)
            iface_id = f"interface:{hostname}:{name}"
            iface_ids[name] = iface_id
            t.add_node("Interface", iface_id, **props)
            t.add_rel("HAS_INTERFACE", fw_id, iface_id)
            addr = str(row.get("addr") or row.get("address") or "")
            ip_addr = addr.split("/")[0].strip() if addr else ""
            if ip_addr and ip_addr != "0.0.0.0":
                ip_id = f"ip:{ip_addr}"
                t.add_node("IPAddress", ip_id, ipAddressValue=ip_addr,
                           discoverySource=SOURCE, confidence=0.95,
                           lastSeen=now)
                t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Filter rules (automation rule set) ------------------------
        rule_rows = _rows(self._call(
            "post", base, auth, "/api/firewall/filter/searchRule"))
        for row in rule_rows:
            uuid = str(row.get("uuid") or "")
            name = _text(row, "description")
            if not uuid and not name:
                continue
            rule_id = f"rule:{hostname}:{uuid}" if uuid \
                else f"rule:{hostname}:{name}"
            action = str(row.get("action", "")).lower() or "pass"
            props = {"action": action,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            if name:
                props["name"] = name
            desc = _rule_description(row)
            if desc:
                props["description"] = desc
            t.add_node("FirewallRule", rule_id, **props)
            t.add_rel("ENFORCED_BY", rule_id, policy_id)
            iface = _text(row, "interface")
            iface_id = iface_ids.get(iface)
            if iface_id:
                t.add_rel("APPLIES_TO", rule_id, iface_id)

        # --- Outbound NAT rules (unverified endpoint, 404-tolerant) ---
        nat_rows = _rows(self._get_optional(
            base, auth, "/api/firewall/source_nat/searchItem"))
        for row in nat_rows:
            uuid = str(row.get("uuid") or "")
            name = _text(row, "description")
            if not uuid and not name:
                continue
            nat_id = f"nat:{hostname}:{uuid}" if uuid \
                else f"nat:{hostname}:{name}"
            props = {"action": "nat",
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            if name:
                props["name"] = name
            detail = _nat_description(row)
            if detail:
                props["description"] = detail
            t.add_node("NATRule", nat_id, **props)
            t.add_rel("ENFORCED_BY", nat_id, policy_id)

        # --- WireGuard peers (unverified field shape, 404-tolerant) ---
        wg_rows = _rows(self._get_optional(
            base, auth, "/api/wireguard/client/searchClient"))
        for row in wg_rows:
            name = _text(row, "name")
            if not name:
                continue
            tunnel_id = f"link:{hostname}:{name}"
            props = {"status": "up",
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            detail = " ".join(p for p in
                              [f"endpoint {_text(row, 'endpoint')}"
                               if _text(row, "endpoint") else "",
                               f"address {_text(row, 'tunneladdress')}"
                               if _text(row, "tunneladdress") else ""]
                              if p)
            if detail:
                props["description"] = detail
            t.add_node("VPNTunnel", tunnel_id, labels=["Link"], **props)
            t.add_rel("TERMINATES_AT", tunnel_id, fw_id)
        return t


def _rule_description(row: dict) -> str:
    """One readable line: interface, networks, protocol, port, and
    the rule's own description is the name; sequence and disabled
    state are folded in."""
    parts: list[str] = []
    iface = str(row.get("interface") or "")
    if iface:
        parts.append(f"interface: {iface}")
    src = str(row.get("source_net") or "")
    dst = str(row.get("destination_net") or "")
    if src or dst:
        parts.append(f"{src or '*'} -> {dst or '*'}")
    proto = str(row.get("protocol") or "")
    ipproto = str(row.get("ipprotocol") or "")
    if proto or ipproto:
        parts.append(
            f"protocol: {proto or '*'}/{ipproto or '*'}")
    port = str(row.get("destination_port") or "")
    if port:
        parts.append(f"port: {port}")
    seq = row.get("sequence")
    if seq is not None and str(seq) != "":
        parts.append(f"sequence: {seq}")
    enabled = row.get("enabled")
    if enabled in ("0", 0, False, "false"):
        parts.append("[disabled]")
    return "; ".join(parts)


def _nat_description(row: dict) -> str:
    """One readable line: interface, source, destination, target."""
    parts: list[str] = []
    iface = str(row.get("interface") or "")
    if iface:
        parts.append(f"interface: {iface}")
    src = str(row.get("source") or row.get("source_net") or "")
    dst = str(row.get("destination")
              or row.get("destination_net") or "")
    if src or dst:
        parts.append(f"{src or '*'} -> {dst or '*'}")
    target = str(row.get("target") or "")
    if target:
        parts.append(f"target: {target}")
    enabled = row.get("enabled")
    if enabled in ("0", 0, False, "false"):
        parts.append("[disabled]")
    return "; ".join(parts)


def _host_from_url(base: str) -> str:
    return base.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
