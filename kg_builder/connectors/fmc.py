"""Cisco Firepower Management Center (FMC) / FTD connector: managed
firewalls, interfaces, security zones, access policies and rules, and
NAT rules from an FMC.

FMC is the fourth firewall connector (ranked #4 of ~50 tools in the
Dec 10 market survey, ``docs/connectors.md``): the management plane
for Firepower Threat Defense devices, with a verified REST API.

API (verified against the FMC REST API guide during the survey):
enable the REST API (System > Configuration > REST API Preferences),
then ``POST /api/fmc_platform/v1/auth/generatetoken`` with HTTP Basic
auth and an empty body. The response body is blank; the token and
domain come back as response headers: ``X-auth-access-token``,
``X-auth-refresh-token``, ``DOMAIN_UUID``. Every config call goes to
``https://<fmc>/api/fmc_config/v1/domain/{domainUUID}/...`` with the
``X-auth-access-token`` header. A token is valid 30 minutes and is
refreshable up to 3 times — a single discovery run is far inside
that, so this connector never refreshes. One session per user: logging
in as a GUI user logs that user out, so use a dedicated API user.
Rate limit 120 requests/min, 10 simultaneous connections per source
IP (429 beyond).

Endpoints used (all paginated ``{"items": [...], "paging": {...}}``,
default 25/page, ``limit`` up to 1000 — this connector requests
``limit=1000`` and follows ``paging``):
- ``GET /devices/devicerecords`` — ``name``, ``hostName``, ``model``,
  ``sw_version``, ``healthStatus`` (green/yellow/red), ``deviceGroup``
- ``GET /devices/devicerecords/{uuid}/physicalinterfaces``,
  ``.../subinterfaces``, ``.../etherchannelinterfaces`` —
  ``name``, ``ifName``, ``enabled``, ``MTU``,
  ``ipv4/static/address``, ``securityZone``
- ``GET /object/securityzones`` — ``name``, ``interfaceMode``
- ``GET /policy/accesspolicies`` (+
  ``/{uuid}/accessrules?limit=1000&expanded=true``) — rule ``name``,
  ``action`` (ALLOW/BLOCK/TRUST/MONITOR), ``sourceNetworks``,
  ``destinationNetworks``, ``sourcePorts``, ``destinationPorts``,
  ``sourceZones``, ``destinationZones``, ``enabled``,
  ``rulePosition``, ``hitCounts``
- ``GET /policy/natpolicies`` (+ ``/{uuid}/natmanualrules``,
  ``/{uuid}/autonatrules``) — manual/auto NAT rules

Known gaps, stated so nobody has to discover them: routing and BGP
(``/routing/virtualrouters`` sub-paths are unverified) and VPN
policies (exact paths unverified) are not carried. Health alerts and
deployment status are not carried. Policy-to-device assignment is not
carried — the access-policy list does not expose it in the surveyed
fields. Standalone FTD (FDM, the on-box API) is a different API and
is not covered; neither is legacy ASA. No live device was available
to test against; like the other connectors it is tested here with a
fake transport.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "FMC API"
PAGE_LIMIT = 1000

HEALTH_TO_STATUS = {"green": "up", "yellow": "degraded", "red": "down"}


def _items(payload) -> list:
    """FMC list responses are ``{"items": [...], "paging": {...}}``;
    tolerate a bare list too."""
    if isinstance(payload, list):
        return [e for e in payload if isinstance(e, dict)]
    if not isinstance(payload, dict):
        return []
    items = payload.get("items")
    if isinstance(items, list):
        return [e for e in items if isinstance(e, dict)]
    return []


def _names(value) -> list[str]:
    """FMC object references arrive as ``{"name": ...}`` dicts, lists
    of them, or plain strings. Normalize to a list of names."""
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


def _text(row: dict, *names) -> str:
    for name in names:
        value = row.get(name)
        if isinstance(value, dict):
            value = value.get("name")
        if value:
            return str(value)
    return ""


class FMCConnector:
    """FMC REST API. Constructor accepts an injectable ``session`` so
    tests can pass a fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _session_or_default(self):
        if self._session is not None:
            return self._session
        import requests

        return requests.Session()

    def _auth(self, base: str, username: str, password: str):
        session = self._session_or_default()
        resp = session.post(
            f"{base}/api/fmc_platform/v1/auth/generatetoken",
            auth=(username, password), data={}, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"FMC credentials rejected ({resp.status_code})")
        resp.raise_for_status()
        headers = getattr(resp, "headers", {}) or {}
        token = headers.get("X-auth-access-token")
        domain = headers.get("DOMAIN_UUID")
        if not token or not domain:
            raise ConnectorError(
                "FMC token response missing X-auth-access-token "
                "or DOMAIN_UUID")
        return token, domain

    def _get(self, base: str, token: str, domain: str, path: str,
             params=None):
        session = self._session_or_default()
        resp = session.get(
            f"{base}/api/fmc_config/v1/domain/{domain}{path}",
            headers={"X-auth-access-token": token},
            params=params or None, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"FMC token rejected ({resp.status_code})")
        if resp.status_code == 429:
            raise ConnectorError(
                "FMC rate limit (429) — 120 requests/min per source IP")
        resp.raise_for_status()
        return resp.json()

    def _list(self, base: str, token: str, domain: str, path: str,
              params=None) -> list:
        """Fetch every page of an FMC list endpoint."""
        out: list = []
        offset = 0
        while True:
            query = dict(params or {})
            query["limit"] = PAGE_LIMIT
            query["offset"] = offset
            payload = self._get(base, token, domain, path, query)
            items = _items(payload)
            if not items:
                break
            out.extend(items)
            paging = payload.get("paging", {}) \
                if isinstance(payload, dict) else {}
            count = paging.get("count")
            if count is not None:
                if len(out) >= count:
                    break
            elif len(items) < PAGE_LIMIT:
                break
            offset += len(items)
        return out

    def discover(self, config: Config) -> Topology:
        url = require_env(config.fmc_url, "FMC_URL", "fmc")
        username = require_env(config.fmc_username, "FMC_USERNAME",
                               "fmc")
        password = require_env(config.fmc_password, "FMC_PASSWORD",
                               "fmc")
        base = url.rstrip("/")
        token, domain = self._auth(base, username, password)
        t = Topology()
        now = _now_iso()

        # --- Managed devices -------------------------------------------
        devices = self._list(base, token, domain,
                             "/devices/devicerecords")
        fw_ids: dict[str, str] = {}
        for row in devices:
            uuid = str(row.get("id") or "")
            hostname = _text(row, "hostName", "name")
            if not hostname:
                continue
            fw_id = f"device:{hostname}"
            fw_ids[uuid] = fw_id
            health = str(row.get("healthStatus") or "").lower()
            props = {"hostname": hostname,
                     "status": HEALTH_TO_STATUS.get(health, "degraded"),
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            model = str(row.get("model") or "")
            if model:
                props["model"] = model
            version = str(row.get("sw_version") or "")
            if version:
                props["firmwareVersion"] = version
            group = str(row.get("deviceGroup") or "")
            if group:
                props["description"] = f"device group: {group}"
            t.add_node("Firewall", fw_id, labels=["NetworkDevice"],
                       **props)

        # --- Security zones ---------------------------------------------
        zone_rows = self._list(base, token, domain,
                               "/object/securityzones")
        zone_ids: dict[str, str] = {}
        for row in zone_rows:
            name = str(row.get("name") or "")
            if not name:
                continue
            zone_id = f"zone:{name}"
            zone_ids[name] = zone_id
            props = {"discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            mode = str(row.get("interfaceMode") or "")
            if mode:
                props["description"] = f"interface mode: {mode}"
            t.add_node("SecurityZone", zone_id, name=name, **props)

        # --- Interfaces, per device --------------------------------------
        for uuid, fw_id in fw_ids.items():
            hostname = fw_id.split("device:", 1)[1]
            iface_ids: dict[str, str] = {}
            for collection in ("physicalinterfaces", "subinterfaces",
                               "etherchannelinterfaces"):
                rows = self._list(
                    base, token, domain,
                    f"/devices/devicerecords/{uuid}/{collection}")
                for row in rows:
                    name = _text(row, "ifName", "name")
                    if not name:
                        continue
                    enabled = row.get("enabled")
                    state = ("up" if enabled in (True, "true", "True")
                             else "down" if enabled in (False, "false")
                             else "degraded")
                    props = {"status": state,
                             "discoverySource": SOURCE,
                             "confidence": 0.95, "lastSeen": now}
                    mtu = row.get("MTU")
                    if isinstance(mtu, (int, float)) and mtu:
                        props["mtu"] = int(mtu)
                    iface_id = f"interface:{hostname}:{name}"
                    iface_ids[name] = iface_id
                    t.add_node("Interface", iface_id, **props)
                    t.add_rel("HAS_INTERFACE", fw_id, iface_id)
                    ipv4 = row.get("ipv4") or {}
                    static = ipv4.get("static") or {} \
                        if isinstance(ipv4, dict) else {}
                    ip_addr = str(static.get("address") or "")
                    if ip_addr and ip_addr != "0.0.0.0":
                        ip_id = f"ip:{ip_addr}"
                        t.add_node("IPAddress", ip_id,
                                   ipAddressValue=ip_addr,
                                   discoverySource=SOURCE,
                                   confidence=0.95, lastSeen=now)
                        t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)
                    zone = _text(row, "securityZone")
                    zone_id = zone_ids.get(zone)
                    if zone_id:
                        t.add_rel("IN_ZONE", iface_id, zone_id)

        # --- Access policies + rules --------------------------------------
        for row in self._list(base, token, domain,
                              "/policy/accesspolicies"):
            policy_uuid = str(row.get("id") or "")
            policy_name = str(row.get("name") or policy_uuid)
            if not policy_name:
                continue
            policy_id = f"policy:{policy_name}"
            t.add_node("FirewallPolicy", policy_id, name=policy_name,
                       discoverySource=SOURCE, confidence=0.95,
                       lastSeen=now)
            rule_rows = self._list(
                base, token, domain,
                f"/policy/accesspolicies/{policy_uuid}/accessrules",
                params={"expanded": "true"})
            for rule in rule_rows:
                rule_uuid = str(rule.get("id") or "")
                rule_name = str(rule.get("name") or rule_uuid)
                if not rule_name:
                    continue
                rule_id = f"rule:{policy_name}:{rule_name}"
                action = str(rule.get("action", "")).lower() or "allow"
                props = {"action": action,
                         "discoverySource": SOURCE, "confidence": 0.95,
                         "lastSeen": now}
                if rule.get("name"):
                    props["name"] = str(rule["name"])
                desc = _rule_description(rule)
                if desc:
                    props["description"] = desc
                t.add_node("FirewallRule", rule_id, **props)
                t.add_rel("ENFORCED_BY", rule_id, policy_id)

        # --- NAT policies + manual/auto rules ------------------------------
        for row in self._list(base, token, domain,
                              "/policy/natpolicies"):
            policy_uuid = str(row.get("id") or "")
            policy_name = str(row.get("name") or policy_uuid)
            if not policy_name:
                continue
            policy_id = f"policy:{policy_name}"
            t.add_node("FirewallPolicy", policy_id, name=policy_name,
                       discoverySource=SOURCE, confidence=0.95,
                       lastSeen=now)
            for collection in ("natmanualrules", "autonatrules"):
                for rule in self._list(
                        base, token, domain,
                        f"/policy/natpolicies/{policy_uuid}/{collection}"):
                    rule_uuid = str(rule.get("id") or "")
                    rule_name = str(rule.get("name") or rule_uuid)
                    if not rule_name:
                        continue
                    nat_id = f"nat:{policy_name}:{rule_name}"
                    props = {"action": "nat",
                             "discoverySource": SOURCE,
                             "confidence": 0.95, "lastSeen": now}
                    if rule.get("name"):
                        props["name"] = str(rule["name"])
                    detail = _nat_description(rule)
                    if detail:
                        props["description"] = detail
                    t.add_node("NATRule", nat_id, **props)
                    t.add_rel("ENFORCED_BY", nat_id, policy_id)
        return t


def _rule_description(rule: dict) -> str:
    """One readable line: zones, networks, ports, position, hits."""
    parts: list[str] = []
    src_zones = _names(rule.get("sourceZones"))
    dst_zones = _names(rule.get("destinationZones"))
    if src_zones or dst_zones:
        parts.append(
            f"{', '.join(src_zones) or '*'} -> "
            f"{', '.join(dst_zones) or '*'}")
    sources = _names(rule.get("sourceNetworks"))
    dests = _names(rule.get("destinationNetworks"))
    if sources or dests:
        parts.append(
            f"{', '.join(sources) or '*'} -> "
            f"{', '.join(dests) or '*'}")
    src_ports = _names(rule.get("sourcePorts"))
    dst_ports = _names(rule.get("destinationPorts"))
    if src_ports or dst_ports:
        parts.append(
            f"ports: {', '.join(src_ports) or '*'} -> "
            f"{', '.join(dst_ports) or '*'}")
    position = rule.get("rulePosition")
    if position is not None and str(position) != "":
        parts.append(f"position: {position}")
    hits = rule.get("hitCounts")
    if hits is not None:
        parts.append(f"hits: {hits}")
    if rule.get("enabled") in (False, "false"):
        parts.append("[disabled]")
    return "; ".join(parts)


def _nat_description(rule: dict) -> str:
    """One readable line from whatever NAT fields are present."""
    parts: list[str] = []
    for key in ("sourceInterface", "destinationInterface",
                "originalSource", "translatedSource",
                "originalDestination", "translatedDestination"):
        value = rule.get(key)
        names = _names(value)
        if names:
            parts.append(f"{key}: {', '.join(names)}")
    if rule.get("enabled") in (False, "false"):
        parts.append("[disabled]")
    return "; ".join(parts)


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
