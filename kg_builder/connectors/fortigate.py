"""Fortinet FortiGate connector: firewall, interfaces, zones, firewall
policies (with hit counts), and IPSec tunnels from a FortiGate.

FortiGate is the second firewall connector (ranked #2 of ~50 tools in
the Dec 10 market survey, ``docs/connectors.md``): the largest
unit-volume NGFW, and its clean ``cmdb`` / ``monitor`` split gives
both the configured policy and its live hit counts in two GETs.

API (FortiOS 7.6/8.0, secondary sources — the vendor schema was not
opened live during the survey): auth is a REST API Admin key, created
once (System > Administrators > Create New > REST API Admin, with a
read-only admin profile and Trusted Hosts set to the collector IP;
``config system api-user`` + ``execute api-user generate-key`` on the
CLI), sent as ``Authorization: Bearer <key>``. Base is
``https://<fortigate>[:<admin-port>]/api/v2/`` — no version in the
path. All calls are scoped to a VDOM (default ``root``).

Endpoints used:
- ``GET /api/v2/monitor/system/status`` — hostname, model, FortiOS
  version, serial, uptime
- ``GET /api/v2/monitor/system/interface`` — interfaces (``name``,
  ``alias``, ``ip`` as "address mask", ``mac``, ``link`` up/down,
  ``speed``, ``status``)
- ``GET /api/v2/cmdb/system/zone?vdom=<vdom>`` — zones (``name``,
  ``interface[]`` member names)
- ``GET /api/v2/cmdb/firewall/policy?vdom=<vdom>&start=0&count=1000``
  — policies (``policyid``, ``name``, ``srcintf[]`` / ``dstintf[]`` /
  ``srcaddr[]`` / ``dstaddr[]`` / ``service[]`` as ``{"name": ...}``
  members, ``action`` accept/deny, ``status`` enable/disable,
  ``schedule``, ``comments``)
- ``GET /api/v2/monitor/firewall/policy`` — per-``policyid`` hit
  count / bytes, joined to the cmdb policy on ``policyid`` and folded
  into the rule description (the ontology has no hit-count property,
  and the export drops unknown properties)
- ``GET /api/v2/cmdb/vpn.ipsec/phase1-interface?vdom=<vdom>`` —
  tunnels (``name``, ``remote-gw``, ``interface``)
- ``GET /api/v2/monitor/vpn/ipsec`` — tunnel up/down, joined by name

Known gaps, stated so nobody has to discover them: exact JSON field
casing and the monitor/policy stats field names (``hits``/``bytes``)
come from Fortinet Community and Axonius adapter docs, not a live
device — confirm against a live FortiGate before trusting a mapping.
Address objects (``/cmdb/firewall/address``), address groups, VIPs and
custom services are not carried: they are named policy objects, not
addresses assigned to an interface, and the ontology has no landing
place for them. Routing (``/monitor/router/ipv4``), resource usage and
live sessions are not carried either (no Route class yet; sessions are
sampled, not a flow store). Event logs need FortiAnalyzer — the
memory-log endpoint is only a 200-row window. FortiManager-managed
fleets need the JSON-RPC API (``POST /jsonrpc``); this connector reads
one FortiGate/VDOM. No live device was available to test against;
like the other connectors it is tested here with a fake transport.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "FortiOS API"


def _results(payload) -> list:
    """Unwrap a FortiOS response to its ``results`` list. Tolerates
    the ``{"results": [...], "status": "success"}`` wrap, a
    ``results`` dict (single-object monitor calls), and a bare list."""
    if isinstance(payload, list):
        return [e for e in payload if isinstance(e, dict)]
    if not isinstance(payload, dict):
        return []
    results = payload.get("results", payload)
    if isinstance(results, list):
        return [e for e in results if isinstance(e, dict)]
    if isinstance(results, dict):
        return [results]
    return []


def _result_dict(payload) -> dict:
    """The single-object form of a FortiOS monitor response."""
    rows = _results(payload)
    return rows[0] if rows else {}


def _names(value) -> list[str]:
    """FortiOS member lists arrive as ``[{"name": "x"}]``, a list of
    strings, or a single string. Normalize to a list of strings."""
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


def _text(node, *names) -> str:
    for name in names:
        value = node.get(name)
        if isinstance(value, dict):
            value = value.get("name")
        if value:
            return str(value)
    return ""


class FortiGateConnector:
    """FortiOS REST API (``/api/v2/cmdb`` + ``/api/v2/monitor``).
    Constructor accepts an injectable ``session`` so tests can pass a
    fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _get(self, base: str, key: str, path: str, **params):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        resp = session.get(f"{base}{path}",
                           headers={"Authorization": f"Bearer {key}"},
                           params=params or None, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"FortiGate key rejected ({resp.status_code})")
        resp.raise_for_status()
        return resp.json()

    def discover(self, config: Config) -> Topology:
        url = require_env(config.fortigate_url, "FORTIGATE_URL",
                          "fortigate")
        key = require_env(config.fortigate_api_key, "FORTIGATE_API_KEY",
                          "fortigate")
        vdom = config.fortigate_vdom or "root"
        base = url.rstrip("/")
        t = Topology()
        now = _now_iso()

        # --- Device identity (monitor: config calls have no identity)
        status = _result_dict(self._get(
            base, key, "/api/v2/monitor/system/status"))
        hostname = _text(status, "hostname") or _host_from_url(base)
        fw_id = f"device:{hostname}"
        fw_props = {"hostname": hostname, "status": "up",
                    "discoverySource": SOURCE, "confidence": 0.95,
                    "lastSeen": now}
        if status.get("model"):
            fw_props["model"] = str(status["model"])
        if status.get("serial"):
            fw_props["serialNumber"] = str(status["serial"])
        if status.get("version"):
            fw_props["firmwareVersion"] = str(status["version"])
        t.add_node("Firewall", fw_id, labels=["NetworkDevice"],
                   **fw_props)

        policy_id = f"policy:{hostname}:{vdom}"
        t.add_node("FirewallPolicy", policy_id, name=vdom,
                   discoverySource=SOURCE, confidence=0.95, lastSeen=now)
        t.add_rel("APPLIES_TO", policy_id, fw_id)

        # --- Interfaces (monitor: live state + addresses) -------------
        iface_rows = _results(self._get(
            base, key, "/api/v2/monitor/system/interface"))
        iface_ids: dict[str, str] = {}
        for row in iface_rows:
            name = str(row.get("name") or "")
            if not name:
                continue
            link = row.get("link")
            state = str(row.get("status") or "").lower()
            if state not in ("up", "down"):
                state = ("up" if link in (True, "up", "1", 1)
                         else "down" if link in (False, "down", "0", 0)
                         else "degraded")
            props = {"status": state, "discoverySource": SOURCE,
                     "confidence": 0.95, "lastSeen": now}
            alias = str(row.get("alias") or "")
            if alias:
                props["description"] = alias
            speed = row.get("speed")
            if isinstance(speed, (int, float)) and speed:
                props["speedMbps"] = speed
            iface_id = f"interface:{hostname}:{name}"
            iface_ids[name] = iface_id
            t.add_node("Interface", iface_id, **props)
            t.add_rel("HAS_INTERFACE", fw_id, iface_id)
            ip_field = str(row.get("ip") or "")
            ip_addr = ip_field.split()[0] if ip_field else ""
            if ip_addr and ip_addr != "0.0.0.0":
                ip_id = f"ip:{ip_addr}"
                t.add_node("IPAddress", ip_id, ipAddressValue=ip_addr,
                           discoverySource=SOURCE, confidence=0.95,
                           lastSeen=now)
                t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Zones (cmdb: interface members) --------------------------
        zone_rows = _results(self._get(
            base, key, "/api/v2/cmdb/system/zone", vdom=vdom))
        for row in zone_rows:
            name = str(row.get("name") or "")
            if not name:
                continue
            zone_id = f"zone:{hostname}:{name}"
            t.add_node("SecurityZone", zone_id, name=name,
                       discoverySource=SOURCE, confidence=0.95,
                       lastSeen=now)
            for member in _names(row.get("interface")):
                iface_id = iface_ids.get(str(member))
                if iface_id:
                    t.add_rel("IN_ZONE", iface_id, zone_id)

        # --- Policy hit counts (monitor), joined on policyid ----------
        stats: dict[str, dict] = {}
        for row in _results(self._get(
                base, key, "/api/v2/monitor/firewall/policy")):
            pid = row.get("policyid")
            if pid is None:
                continue
            stats[str(pid)] = row

        # --- Firewall policies (cmdb) ----------------------------------
        policy_rows = _results(self._get(
            base, key, "/api/v2/cmdb/firewall/policy",
            vdom=vdom, start=0, count=1000))
        for row in policy_rows:
            pid = row.get("policyid")
            name = str(row.get("name") or "")
            if pid is None and not name:
                continue
            rule_id = f"rule:{hostname}:{pid}" if pid is not None \
                else f"rule:{hostname}:{name}"
            action = str(row.get("action", "")).lower() or "accept"
            props = {"action": action,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            if name:
                props["name"] = name
            desc = _rule_description(row, stats.get(str(pid), {}))
            if desc:
                props["description"] = desc
            t.add_node("FirewallRule", rule_id, **props)
            t.add_rel("ENFORCED_BY", rule_id, policy_id)

        # --- IPSec tunnels (cmdb phase1 + monitor status) --------------
        tunnel_status: dict[str, str] = {}
        for row in _results(self._get(
                base, key, "/api/v2/monitor/vpn/ipsec")):
            name = str(row.get("name") or "")
            if not name:
                continue
            state = str(row.get("status") or "").lower()
            tunnel_status[name] = ("up" if state == "up"
                                   else "down" if state == "down"
                                   else "up")
        phase1_rows = _results(self._get(
            base, key, "/api/v2/cmdb/vpn.ipsec/phase1-interface",
            vdom=vdom))
        for row in phase1_rows:
            name = str(row.get("name") or "")
            if not name:
                continue
            tunnel_id = f"link:{hostname}:{name}"
            peer = _text(row, "remote-gw")
            gateway_iface = _text(row, "interface")
            props = {"status": tunnel_status.get(name, "up"),
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            detail = " ".join(p for p in
                              [f"peer {peer}" if peer else "",
                               f"via {gateway_iface}"
                               if gateway_iface else ""]
                              if p)
            if detail:
                props["description"] = detail
            t.add_node("VPNTunnel", tunnel_id, labels=["Link"], **props)
            t.add_rel("TERMINATES_AT", tunnel_id, fw_id)
        return t


def _rule_description(row: dict, stat: dict) -> str:
    """One readable line: interfaces, addresses, services, schedule,
    hit counts, and the rule's own comments."""
    parts: list[str] = []
    src_if = _names(row.get("srcintf"))
    dst_if = _names(row.get("dstintf"))
    if src_if or dst_if:
        parts.append(
            f"{', '.join(src_if) or '*'} -> "
            f"{', '.join(dst_if) or '*'}")
    sources = _names(row.get("srcaddr"))
    dests = _names(row.get("dstaddr"))
    if sources or dests:
        parts.append(
            f"{', '.join(sources) or '*'} -> "
            f"{', '.join(dests) or '*'}")
    services = _names(row.get("service"))
    if services:
        parts.append(f"service: {', '.join(services)}")
    schedule = str(row.get("schedule") or "")
    if schedule and schedule != "always":
        parts.append(f"schedule: {schedule}")
    hits = stat.get("hits", stat.get("hit_count"))
    byte_count = stat.get("bytes", stat.get("byte_count"))
    if hits is not None or byte_count is not None:
        parts.append(
            f"hits: {hits if hits is not None else '?'}"
            f", bytes: {byte_count if byte_count is not None else '?'}")
    if row.get("comments"):
        parts.append(str(row["comments"]))
    if str(row.get("status") or "").lower() == "disable":
        parts.append("[disabled]")
    return "; ".join(parts)


def _host_from_url(base: str) -> str:
    return base.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
