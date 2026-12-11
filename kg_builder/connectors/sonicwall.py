"""SonicWall connector: firewall, interfaces, zones, access /
security rules, NAT policies and site-to-site VPN policies from
the SonicOS REST API.

SonicWall is rank #21 in the connector map (``docs/connectors.md``):
real mid-market share, but a poor read-only citizen — the API is
disabled by default, allows one concurrent API session, and
exposes no REST logs/alerts. This connector is built around those
traps rather than despite them.

API (SonicWall KB articles + SonicOS API Reference, checked
Dec 11, 2026; endpoint/field detail cross-checked against the
community ``sonicapi`` client): base ``https://<host>/api/sonicos``.
Supported on Gen7 and on Gen6 running SonicOS 6.5.4+. The API
module must be enabled on the box (Device | Settings |
Administration | Audit/SonicOS API, plus "Enable RFC-2617 HTTP
Basic Access authentication"); while disabled every call is
403. Login is ``POST /auth`` with HTTP Basic credentials;
Gen7 is token-driven (the vendor KBs log in with
``{"override": true}`` to override older tokens). Logout is
``DELETE /auth``.

Config-mode trap, handled explicitly: on Gen7 only one user can
hold configuration mode (``POST /config-mode`` preempts;
``POST /non-config-mode`` releases). A read must never lock the
box, so this connector (a) never calls ``/config-mode`` and
never commits pending config, (b) logs in WITHOUT ``override``
so it never preempts another admin's session — if the single
API session is already taken, discovery fails with that
explanation instead of kicking them off, (c) immediately posts
``/non-config-mode`` after login (404-tolerant: Gen6 has no
such endpoint) so any config lock the login took is released
before the reads, and (d) always logs out (``DELETE /auth``,
best-effort) in a finally, so no session is left hanging.
Use a dedicated least-privilege admin; SonicOS has no true
read-only API role on most builds, so treat the credential as
sensitive even though only GETs are issued after login.

Collections read (read-only GETs only, after login):
- ``/version`` — firmware version (``firmware_version``) and
  model/hostname where reported.
- ``/reporting/interfaces/ipv4/status`` — live interface state:
  name (X0/X1/...), zone, IP/mask, link status string
  ("1 Gbps Full Duplex", "No Link", ...), enabled. Status is
  mapped from that reported state; an unrecognised string is
  degraded, never up, and a disabled interface is down.
- ``/zones`` — zones (``security_type``, trust flags) as
  SecurityZone nodes; interfaces join IN_ZONE.
- ``/security-policies/ipv4`` (Gen7) with fallback to
  ``/access-rules/ipv4`` (Gen6) — rules under one
  FirewallPolicy; an enabled allow rule mints zone-to-zone
  DEPENDS_ON (the NSX/Sophos precedent). Collections arrive
  wrapped (``security_policies`` / ``access_rules``, each entry
  under an ``ipv4`` key) and are unwrapped tolerantly.
- ``/nat-policies/ipv4`` — NAT policies (NATRule) with
  original/translated source, destination and service;
  ``{"original": true}`` reads as "original", object
  references by name.
- ``/vpn/policies/ipv4/site-to-site`` — site-to-site VPN
  policies as VPNTunnel nodes. SonicOS publishes no live
  tunnel-state call for policy-based VPNs, so an enabled
  policy is degraded (configured, state unknown — never an
  invented up), a disabled one is down, and up is carried
  only when a payload actually reports an active state.

Known gaps: no live SonicWall was available — fake-transport
tested against vendor-documented shapes (KB examples for auth,
NAT and interface status; the community client's endpoint map
for zones/rules/VPN), so exact field casing on a given build
is unconfirmed and parsing accepts the plausible aliases.
Each collection is 404/failure-tolerant on its own; discovery
raises only if every collection fails (API disabled / wrong
base). IPv6 policies/interfaces, address/service objects
(names appear in rule descriptions instead), route policies,
SSL VPN / GroupVPN, HA state, users, logs and alerts (not
exposed as REST endpoints) are not carried. NSM-managed
fleets are a different API and are not covered; this reads one
firewall.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "SonicWall SonicOS REST API"

_COLLECTIONS = {
    "version": "/version",
    "interfaces": "/reporting/interfaces/ipv4/status",
    "zones": "/zones",
    "nat": "/nat-policies/ipv4",
    "vpn": "/vpn/policies/ipv4/site-to-site",
}
_RULE_PATHS = ("/security-policies/ipv4", "/access-rules/ipv4")


def _unwrap(row):
    """SonicOS wraps each entry: {"ipv4": {...}} (or ipv6)."""
    if isinstance(row, dict):
        for key in ("ipv4", "ipv6"):
            inner = row.get(key)
            if isinstance(inner, dict):
                merged = dict(inner)
                for k, v in row.items():
                    if k not in (key, "ipv6", "ipv4"):
                        merged.setdefault(k, v)
                return merged
    return row if isinstance(row, dict) else {}


def _items(payload) -> list[dict]:
    """Unwrap a collection: bare list, or a dict wrapping the
    list under its collection key (zones, nat_policies,
    security_policies, access_rules, interfaces, ...). The
    status envelope ({"status": {...}}) is ignored."""
    if isinstance(payload, list):
        return [_unwrap(p) for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key == "status":
                continue
            if isinstance(value, list):
                return [_unwrap(p) for p in value
                        if isinstance(p, dict)]
            if isinstance(value, dict) and value:
                return [_unwrap(value)]
        return [_unwrap(payload)] if payload else []
    return []


def _text(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, dict):
            if value.get("any") is True:
                return "any"
            if value.get("original") is True:
                return "original"
            value = (value.get("name") or value.get("value")
                     or value.get("primary") or "")
        if isinstance(value, list):
            value = value[0] if value else ""
            if isinstance(value, dict):
                value = value.get("name") or value.get("value") or ""
        if value not in (None, ""):
            return str(value)
    return ""


def _enabled(row: dict) -> bool | None:
    for key in ("enable", "enabled", "is_enabled"):
        if isinstance(row.get(key), bool):
            return row[key]
    return None


def _find(payload, *keys: str) -> str:
    """First string value for any of keys, searched recursively
    (the /version shape varies by generation)."""
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
        for value in payload.values():
            found = _find(value, *keys)
            if found:
                return found
    if isinstance(payload, list):
        for item in payload:
            found = _find(item, *keys)
            if found:
                return found
    return ""


class SonicWallConnector:
    """SonicWall (SonicOS 6.5.4+ / Gen7) via the SonicOS REST
    API. Constructor accepts an injectable ``session``."""

    def __init__(self, session=None):
        self._session = session

    def _session_or_new(self):
        if self._session is None:
            import requests

            self._session = requests.Session()
        return self._session

    def discover(self, config: Config) -> Topology:
        url = require_env(config.sonicwall_url, "SONICWALL_URL",
                          "sonicwall")
        user = require_env(config.sonicwall_username,
                           "SONICWALL_USERNAME", "sonicwall")
        password = require_env(config.sonicwall_password,
                               "SONICWALL_PASSWORD", "sonicwall")
        base = url.rstrip("/")
        if not base.endswith("/api/sonicos"):
            base = f"{base}/api/sonicos"
        self._base = base
        self._auth = (user, password)
        self._verify = config.sonicwall_verify_tls
        hostname = urlparse(url).hostname or "sonicwall"
        session = self._session_or_new()

        self._login(session)
        try:
            # Release any config lock the login took before
            # reading; Gen6 has no such endpoint (404 = fine).
            self._post_quiet(session, "/non-config-mode")
            payloads = {}
            for name, path in _COLLECTIONS.items():
                payloads[name] = self._get(session, path)
            payloads["rules"] = None
            for path in _RULE_PATHS:
                payloads["rules"] = self._get(session, path)
                if payloads["rules"] is not None:
                    break
        finally:
            self._logout(session)

        if all(p is None for p in payloads.values()):
            raise ConnectorError(
                "SonicWall SonicOS API: every collection failed. "
                "The API module is disabled by default — enable "
                "SonicOS API and RFC-2617 HTTP Basic "
                "authentication under Device | Settings | "
                "Administration | Audit/SonicOS API, and check "
                "SONICWALL_URL points at the management "
                "interface")
        return self._build(hostname, payloads)

    # --- session handling -------------------------------------

    def _headers(self) -> dict:
        return {"Accept": "application/json",
                "Content-Type": "application/json"}

    def _login(self, session) -> None:
        # No "override": never preempt another admin's session.
        resp = session.post(f"{self._base}/auth",
                            json={"override": False},
                            auth=self._auth, headers=self._headers(),
                            timeout=60, verify=self._verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "SonicWall login rejected "
                f"({resp.status_code}) — check credentials, that "
                "the SonicOS API module and HTTP Basic "
                "authentication are enabled on the box, and that "
                "no other API session is active (SonicOS allows "
                "one concurrent API session; this connector "
                "never preempts it)")
        resp.raise_for_status()
        if not _succeeded(resp):
            raise ConnectorError(
                "SonicWall login did not succeed — the single "
                "API session may already be in use by another "
                "admin; this connector never preempts it, so "
                "retry when the box is free")

    def _post_quiet(self, session, path: str) -> None:
        try:
            session.post(f"{self._base}{path}", json={},
                         auth=self._auth, headers=self._headers(),
                         timeout=60, verify=self._verify)
        except Exception:  # noqa: BLE001, S110 - best-effort release
            pass

    def _logout(self, session) -> None:
        try:
            session.delete(f"{self._base}/auth", auth=self._auth,
                           headers=self._headers(), timeout=60,
                           verify=self._verify)
        except Exception:  # noqa: BLE001, S110 - best-effort logout
            pass

    def _get(self, session, path: str):
        """GET one collection; None when absent/failed on this
        build (the caller decides if that is fatal)."""
        try:
            resp = session.get(f"{self._base}{path}",
                               auth=self._auth,
                               headers=self._headers(), timeout=60,
                               verify=self._verify)
        except Exception:  # noqa: BLE001 - per-collection tolerance
            return None
        if resp.status_code != 200:
            return None
        try:
            payload = resp.json()
        except ValueError:
            return None
        if isinstance(payload, dict):
            status = payload.get("status")
            if isinstance(status, dict) \
                    and status.get("success") is False:
                return None
        return payload

    # --- graph -------------------------------------------------

    def _build(self, hostname: str, payloads: dict) -> Topology:
        t = Topology()
        common = {"discoverySource": SOURCE, "confidence": 0.9,
                  "lastSeen": _now_iso()}

        version = payloads.get("version")
        fw_name = _find(version, "hostname", "name",
                        "system_name") or hostname
        fw_id = f"device:{hostname}"
        props = {"hostname": fw_name, "status": "up", **common}
        firmware = _find(version, "firmware_version",
                         "firmwareVersion", "version")
        if firmware:
            props["firmwareVersion"] = firmware
        model = _find(version, "model", "platform", "product")
        if model:
            props["model"] = model
        props["description"] = (
            "SonicWall firewall (SonicOS REST API; read-only "
            "GETs, config mode never taken, session logged out)")
        t.add_node("Firewall", fw_id, labels=["NetworkDevice"],
                   **props)
        policy_id = f"policy:{hostname}:rules"
        t.add_node("FirewallPolicy", policy_id,
                   name="access / security rules",
                   description="SonicOS security policies (Gen7) "
                               "or access rules (Gen6), "
                               "configured state",
                   **common)
        t.add_rel("APPLIES_TO", policy_id, fw_id)

        # --- Zones ---------------------------------------------
        zone_ids: dict[str, str] = {}

        def zone_id(name: str, description: str = "") -> str:
            if name not in zone_ids:
                zid = f"zone:{hostname}:{name}"
                zone_ids[name] = zid
                zprops = {"name": name, **common}
                if description:
                    zprops["description"] = description
                t.add_node("SecurityZone", zid, **zprops)
            return zone_ids[name]

        for row in _items(payloads.get("zones")):
            zname = _text(row, "name")
            if not zname:
                continue
            detail = []
            stype = _text(row, "security_type", "securityType",
                          "type")
            if stype:
                detail.append(f"security type {stype}")
            if row.get("interface_trust") is True:
                detail.append("interface trust")
            zone_id(zname, "; ".join(detail))

        # --- Interfaces ------------------------------------------
        for row in _items(payloads.get("interfaces")):
            name = _text(row, "name", "interface_name")
            if not name:
                continue
            iface_id = f"interface:{hostname}:{name}"
            iprops = dict(common)
            status = _interface_status(row)
            if status:
                iprops["status"] = status
            speed = _speed_mbps(row)
            if speed:
                iprops["speedMbps"] = speed
            desc = []
            zone = _text(row, "zone")
            if zone:
                desc.append(f"zone {zone}")
            comment = _text(row, "comment", "description")
            if comment:
                desc.append(comment)
            if _enabled(row) is False:
                desc.append("[disabled]")
            if desc:
                iprops["description"] = "; ".join(desc)
            t.add_node("Interface", iface_id, **iprops)
            t.add_rel("HAS_INTERFACE", fw_id, iface_id)
            if zone:
                t.add_rel("IN_ZONE", iface_id, zone_id(zone))
            addr = _text(row, "ip_address", "ipAddress", "ip")
            if addr and addr not in ("0.0.0.0", "::"):
                ip_id = f"ip:{addr}"
                t.add_node("IPAddress", ip_id,
                           ipAddressValue=addr, **common)
                t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Access / security rules -----------------------------
        for row in _items(payloads.get("rules")):
            name = _text(row, "name") or _rule_fallback_name(row)
            if not name:
                continue
            action = (_text(row, "action") or "allow").lower()
            enabled = _enabled(row)
            src_zone = _zone_of(row, "from", "source_zone",
                                "source", "src_zone")
            dst_zone = _zone_of(row, "to", "destination_zone",
                                "destination", "dst_zone")
            desc = _rule_description(row, src_zone, dst_zone,
                                     enabled)
            rprops = {"action": action, "name": name, **common}
            if desc:
                rprops["description"] = desc
            rule_id = f"rule:{hostname}:{name}"
            t.add_node("FirewallRule", rule_id, **rprops)
            t.add_rel("ENFORCED_BY", rule_id, policy_id)
            if enabled is not False and action in (
                    "allow", "accept", "permit") \
                    and src_zone and dst_zone \
                    and src_zone.lower() != "any" \
                    and dst_zone.lower() != "any" \
                    and src_zone != dst_zone:
                t.add_rel("DEPENDS_ON", zone_id(src_zone),
                          zone_id(dst_zone))

        # --- NAT policies -----------------------------------------
        for row in _items(payloads.get("nat")):
            name = _text(row, "name")
            if not name:
                continue
            enabled = _enabled(row)
            nprops = {"action": "nat", "name": name, **common}
            src_t = _text(row, "translated_source",
                          "translatedSource")
            dst_t = _text(row, "translated_destination",
                          "translatedDestination")
            if src_t:
                nprops["sourceTranslation"] = src_t
            if dst_t:
                nprops["destinationTranslation"] = dst_t
            desc = _nat_description(row, enabled)
            if desc:
                nprops["description"] = desc
            nat_id = f"nat:{hostname}:{name}"
            t.add_node("NATRule", nat_id, labels=["FirewallRule"],
                       **nprops)
            t.add_rel("ENFORCED_BY", nat_id, policy_id)

        # --- Site-to-site VPN policies -----------------------------
        for row in _items(payloads.get("vpn")):
            name = _text(row, "name", "policy_name")
            if not name:
                continue
            enabled = _enabled(row)
            vprops = {"status": _vpn_status(row, enabled),
                      **common}
            detail = []
            peer = _text(row, "gateway", "peer", "remote_gateway",
                         "primary_gateway", "peer_gateway")
            if peer:
                detail.append(f"peer {peer}")
            local = _text(row, "local_network", "local_subnet",
                          "local_networks", "local")
            remote = _text(row, "remote_network",
                           "remote_subnet", "remote_networks",
                           "remote", "destination_network")
            if local or remote:
                detail.append(f"{local or 'any'} <-> "
                              f"{remote or 'any'}")
            if enabled is False:
                detail.append("[disabled]")
            elif vprops["status"] == "degraded":
                detail.append("configured; SonicOS publishes no "
                              "live tunnel state for "
                              "policy-based VPNs")
            if detail:
                vprops["description"] = "; ".join(detail)
            tunnel_id = f"link:{hostname}:{name}"
            t.add_node("VPNTunnel", tunnel_id, labels=["Link"],
                       **vprops)
            t.add_rel("TERMINATES_AT", tunnel_id, fw_id)
        return t


def _succeeded(resp) -> bool:
    try:
        payload = resp.json()
    except ValueError:
        return True  # empty/non-JSON 200: treat as logged in
    if isinstance(payload, dict):
        status = payload.get("status")
        if isinstance(status, dict) \
                and status.get("success") is False:
            return False
    return True


def _interface_status(row: dict) -> str:
    if _enabled(row) is False:
        return "down"
    state = _text(row, "status", "link_status", "state").lower()
    if not state:
        return ""
    if any(s in state for s in ("no link", "disconnected",
                                "down", "inactive")):
        return "down"
    if any(s in state for s in ("full duplex", "half duplex",
                                "connected", "up", "gbps",
                                "mbps")):
        return "up"
    return "degraded"


def _speed_mbps(row: dict) -> int:
    for key in ("link_isgigabit", "speed_mbps", "speedMbps"):
        value = row.get(key)
        if isinstance(value, (int, float)) and value:
            return int(value)
    match = re.search(r"([\d.]+)\s*(gbps|mbps)",
                      _text(row, "status").lower())
    if match:
        value = float(match.group(1))
        return int(value * 1000) if match.group(2) == "gbps" \
            else int(value)
    return 0


def _zone_of(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, dict):
            zone = value.get("zone")
            if isinstance(zone, str) and zone:
                return zone
    return ""


def _rule_fallback_name(row: dict) -> str:
    src = _zone_of(row, "from", "source_zone", "source")
    dst = _zone_of(row, "to", "destination_zone", "destination")
    uuid = _text(row, "uuid", "id")
    if src and dst:
        return f"{src} -> {dst}" + (f" ({uuid})" if uuid else "")
    return uuid


def _endpoint_text(row: dict, *keys: str) -> str:
    for key in keys:
        value = _text(row, key)
        if value:
            return value
    return ""


def _rule_description(row, src_zone, dst_zone, enabled) -> str:
    parts = []
    if src_zone or dst_zone:
        parts.append(f"{src_zone or 'any'} -> {dst_zone or 'any'}")
    source = _endpoint_text(row, "source", "source_network")
    dest = _endpoint_text(row, "destination",
                          "destination_network")
    if (source or dest) and (source, dest) != (src_zone, dst_zone):
        parts.append(f"{source or 'any'} -> {dest or 'any'}")
    service = _endpoint_text(row, "service", "services")
    if service:
        parts.append(f"service: {service}")
    comment = _text(row, "comment", "description")
    if comment:
        parts.append(comment)
    if enabled is False:
        parts.append("[disabled]")
    return "; ".join(parts)


def _nat_description(row, enabled) -> str:
    parts = []
    inbound = _text(row, "inbound")
    outbound = _text(row, "outbound")
    if inbound or outbound:
        parts.append(f"in {inbound or 'any'} / "
                      f"out {outbound or 'any'}")
    source = _endpoint_text(row, "source")
    dest = _endpoint_text(row, "destination")
    if source or dest:
        parts.append(f"{source or 'any'} -> {dest or 'any'}")
    service = _endpoint_text(row, "service")
    translated = _endpoint_text(row, "translated_service",
                                "translatedService")
    if service:
        parts.append(f"service: {service}"
                     + (f" -> {translated}" if translated
                        and translated != "original" else ""))
    comment = _text(row, "comment", "description")
    if comment:
        parts.append(comment)
    if enabled is False:
        parts.append("[disabled]")
    return "; ".join(parts)


def _vpn_status(row: dict, enabled) -> str:
    if enabled is False:
        return "down"
    state = _text(row, "status", "state", "tunnel_status",
                  "connection_status").lower()
    if state in ("active", "connected", "up", "established"):
        return "up"
    if state in ("inactive", "disconnected", "down"):
        return "down"
    return "degraded"


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
