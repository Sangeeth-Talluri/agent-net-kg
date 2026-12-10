"""Check Point Management API connector: gateways, interfaces, access
+ NAT rulebases, and VPN communities from a Check Point management
server (Smart-1 / Security Management Server).

Check Point is the fifth firewall connector (ranked #5 of ~50 tools in
the Dec 10 market survey, ``docs/connectors.md``): the top-4 enterprise
firewall, and the one JSON-RPC surface that covers the whole rulebase
— gateways, interfaces, access rules, NAT rules and VPN communities —
from a single management server.

API (R80+ Management API, verified live against Check Point's own API
reference on Dec 10, 2026 — the ``show-access-rulebase`` example with
its section-nested rulebase, rule fields and ``from``/``to``/``total``
pagination — plus Check Point CheckMates community posts for the
gateway shapes): auth is a session id. Create an API administrator in
SmartConsole (Manage & Settings > Users & Administrators, API checkbox)
with a read-only profile, then ``POST /web_api/login`` with JSON
``{"user": ..., "password": ...}`` → ``{"sid": ...}``. Send
``X-chkp-sid: <sid>`` on every call and ``POST /web_api/logout`` when
done (best-effort — a logout failure never fails discovery). All
commands are ``POST /web_api/<command>`` with a JSON body; there are no
GET endpoints.

Endpoints used:
- ``show-packages {limit: 500, details-level: standard}`` — policy
  packages; the package name is needed for the rulebases. The
  configured ``CHECKPOINT_PACKAGE`` wins; otherwise the first package
  with ``access: true``; otherwise the first package.
- ``show-gateways-and-servers {limit: 500, offset, details-level:
  full}`` — gateways. Response ``objects[]`` carry ``name``,
  ``type``, ``ipv4-address``, ``version``, ``hardware`` and
  ``interfaces[]``. Interface entries use ``interface-name`` (not
  ``name``), ``ipv4-address`` and ``topology`` — that field name comes
  from the CheckMates community, not the map, which said ``name``.
  Only real gateways become devices (``simple-gateway``,
  ``CpmiGateway``, ``cluster-member`` and other ``*gateway*`` types);
  cluster containers (``CpmiGatewayCluster``), VSX cluster objects,
  the management/log hosts (``checkpoint-host``) and interoperable
  devices are skipped. Default page size is 50, max 500, so the call
  is paginated on ``offset`` until ``total`` is reached.
- ``show-access-rulebase {name: <layer>, package: <package>,
  details-level: full, use-object-dictionary: false, limit: 500,
  offset}`` — the access rulebase. The layer name defaults to
  ``Network`` (``CHECKPOINT_LAYER``). Rules arrive nested inside
  ``section`` entries, so the rulebase is flattened recursively; each
  rule has ``rule-number``, ``name``, ``enabled``, ``source[]`` /
  ``destination[]`` / ``service[]`` as objects with ``name``,
  ``action`` as an object with ``name`` (Accept/Drop), ``track`` as
  an object with ``name``, and ``comments``.
- ``show-nat-rulebase {package: <package>, details-level: full,
  limit: 500, offset}`` — NAT rules, same section nesting. Fields are
  ``original-source`` / ``original-destination`` / ``original-service``
  and ``translated-source`` / ``translated-destination`` /
  ``translated-service`` (single objects with ``name``), plus
  ``rule-number``, ``enabled``, ``comments`` and ``method``. The
  field names come from the vendor ``add nat-rule`` reference and a
  CheckMates thread showing the same section flattening and the
  ``auto-generated`` flag. Automatically generated NAT rules are
  skipped — they are derived from object settings, not policy the
  operator wrote.
- ``show-vpn-communities-star`` / ``show-vpn-communities-meshed``
  — VPN communities. Participants are read from ``center-gateways``
  / ``satellite-gateways`` (star) and ``participant-gateways``
  (meshed); each community becomes a ``VPNTunnel`` terminating at
  the participant gateways found in the graph.

Known gaps, stated so nobody has to discover them: the rulebase
returned is the *management* copy — a gateway may run an older
installed package until ``install-policy`` runs, so a rule here means
"configured", and interfaces carry no live up/down state (the
management API reports configuration, not link state), so Interface
nodes carry no status rather than an invented one. The VPN
community participant keys were not verified against the vendor
reference — a community whose participants the connector cannot
identify is skipped, never invented. SMB locally-managed devices
(e.g. 1590) do not use ``/web_api`` at all (base64 clish REST API)
and are not covered. Networks, hosts, groups and services are not
carried as nodes: like FortiGate's address objects they are named
policy objects, not addresses assigned to an interface, and the
ontology has no landing place for them — their names appear in the
rule descriptions instead. No live device was available to test
against; like the other connectors it is tested here with a fake
transport.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "Check Point Management API"

# Gateway object types that are real devices. Cluster containers,
# VSX cluster objects, management/log hosts and interoperable devices
# are filtered out in _is_gateway.
_GATEWAY_TYPES = {
    "simple-gateway",
    "CpmiGateway",
    "cluster-member",
    "CpmiVsxGateway",
    "vsx-gateway",
}

_CLUSTER_CONTAINER_TYPES = {
    "CpmiGatewayCluster",
    "CpmiVsClusterNetobj",
    "CpmiVsxClusterNetobj",
}

_PAGE_SIZE = 500


def _names(value) -> list[str]:
    """Check Point object references arrive as ``[{"name": "x"}]``, a
    list of strings, a single object with ``name``, or a single
    string. Normalize to a list of strings."""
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


def _is_gateway(obj: dict) -> bool:
    """True for objects that are a real gateway device. Cluster
    containers hold the cluster VIP, not a device; management/log
    hosts and interoperable devices are not firewalls."""
    obj_type = str(obj.get("type") or "")
    if obj_type in _CLUSTER_CONTAINER_TYPES:
        return False
    if obj_type in _GATEWAY_TYPES:
        return True
    lowered = obj_type.lower()
    if "cluster" in lowered or "host" in lowered:
        return False
    return "gateway" in lowered


def _flatten_rulebase(entries) -> list[dict]:
    """Sections nest their rules under ``rulebase``; flatten
    recursively so a rule list is a rule list."""
    out: list[dict] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "section" and "rulebase" in entry:
            out.extend(_flatten_rulebase(entry.get("rulebase")))
        elif entry.get("type") in ("rule", None) or "rule-number" in entry:
            out.append(entry)
    return out


class CheckPointConnector:
    """Check Point Management API (``POST /web_api/<command>``).
    Constructor accepts an injectable ``session`` so tests can pass a
    fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _post(self, base: str, sid: str | None, command: str,
              body: dict | None = None):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        headers = {"Content-Type": "application/json"}
        if sid:
            headers["X-chkp-sid"] = sid
        resp = session.post(f"{base}/web_api/{command}", headers=headers,
                            json=body or {}, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"Check Point credentials rejected ({resp.status_code})")
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, dict) and payload.get("code"):
            raise ConnectorError(
                f"Check Point {command} failed: "
                f"{payload.get('message', payload.get('code'))}")
        return payload

    def _objects(self, base: str, sid: str, command: str,
                 body: dict | None = None) -> list[dict]:
        """Paginate a ``show-*`` command that returns ``objects`` /
        ``total`` (default page is 50, max 500)."""
        out: list[dict] = []
        offset = 0
        while True:
            page_body = dict(body or {})
            page_body.update({"limit": _PAGE_SIZE, "offset": offset})
            payload = self._post(base, sid, command, page_body)
            rows = payload.get("objects") or []
            if not isinstance(rows, list):
                break
            out.extend(r for r in rows if isinstance(r, dict))
            total = payload.get("total")
            offset += len(rows)
            if not rows or (isinstance(total, int) and offset >= total):
                break
        return out

    def _rulebase(self, base: str, sid: str, command: str,
                  body: dict | None = None) -> list[dict]:
        """Paginate a rulebase command (``rulebase`` / ``total``) and
        flatten its sections."""
        out: list[dict] = []
        offset = 0
        while True:
            page_body = dict(body or {})
            page_body.update({"limit": _PAGE_SIZE, "offset": offset})
            payload = self._post(base, sid, command, page_body)
            before = len(out)
            out.extend(_flatten_rulebase(payload.get("rulebase")))
            added = len(out) - before
            if added == 0:
                break
            # ``total`` counts flattened rules, so advancing by the
            # rules fetched this page lines up with the next offset.
            offset += added
            total = payload.get("total")
            if isinstance(total, int) and offset >= total:
                break
        return out

    def _logout(self, base: str, sid: str):
        try:
            self._post(base, sid, "logout", {})
        except Exception:  # noqa: BLE001, S110 - best-effort logout
            pass

    def discover(self, config: Config) -> Topology:
        url = require_env(config.checkpoint_url, "CHECKPOINT_URL",
                          "checkpoint")
        user = require_env(config.checkpoint_user, "CHECKPOINT_USER",
                           "checkpoint")
        password = require_env(config.checkpoint_password,
                               "CHECKPOINT_PASSWORD", "checkpoint")
        package_name = config.checkpoint_package or ""
        layer = config.checkpoint_layer or "Network"
        base = url.rstrip("/")
        t = Topology()
        now = _now_iso()

        sid = str(self._post(base, None, "login",
                             {"user": user, "password": password}
                             ).get("sid") or "")
        if not sid:
            raise ConnectorError("Check Point login returned no sid")
        try:
            return self._discover(base, sid, package_name, layer, t, now)
        finally:
            self._logout(base, sid)

    def _discover(self, base: str, sid: str, package_name: str,
                  layer: str, t: Topology, now: str) -> Topology:
        # --- Gateways (devices + their interfaces) --------------------
        gateway_ids: dict[str, str] = {}
        for obj in self._objects(
                base, sid, "show-gateways-and-servers",
                {"details-level": "full"}):
            if not _is_gateway(obj):
                continue
            name = str(obj.get("name") or "")
            if not name:
                continue
            gw_id = f"device:{name}"
            gateway_ids[name] = gw_id
            props = {"hostname": name,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            hardware = obj.get("hardware")
            if hardware:
                props["model"] = str(hardware)
            version = obj.get("version")
            if version:
                props["firmwareVersion"] = str(version)
            mgmt_ip = str(obj.get("ipv4-address") or "")
            if mgmt_ip:
                props["description"] = f"management IP {mgmt_ip}"
            t.add_node("Firewall", gw_id, labels=["NetworkDevice"],
                       **props)
            for iface in obj.get("interfaces") or []:
                if not isinstance(iface, dict):
                    continue
                if_name = str(iface.get("interface-name")
                              or iface.get("name") or "")
                if not if_name:
                    continue
                iface_id = f"interface:{name}:{if_name}"
                iface_props = {"discoverySource": SOURCE,
                               "confidence": 0.95, "lastSeen": now}
                topology = iface.get("topology")
                if isinstance(topology, str) and topology:
                    iface_props["description"] = f"topology: {topology}"
                t.add_node("Interface", iface_id, **iface_props)
                t.add_rel("HAS_INTERFACE", gw_id, iface_id)
                ip_addr = str(iface.get("ipv4-address") or "")
                if ip_addr and ip_addr != "0.0.0.0":
                    ip_id = f"ip:{ip_addr}"
                    t.add_node("IPAddress", ip_id,
                               ipAddressValue=ip_addr,
                               discoverySource=SOURCE, confidence=0.95,
                               lastSeen=now)
                    t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Policy package --------------------------------------------
        if not package_name:
            packages = self._objects(
                base, sid, "show-packages",
                {"details-level": "standard"})
            for pkg in packages:
                if pkg.get("access") is True:
                    package_name = str(pkg.get("name") or "")
                    break
            if not package_name and packages:
                package_name = str(packages[0].get("name") or "")
        if not package_name:
            return t

        policy_id = f"policy:{package_name}"
        t.add_node("FirewallPolicy", policy_id, name=package_name,
                   discoverySource=SOURCE, confidence=0.95,
                   lastSeen=now)
        for gw_id in gateway_ids.values():
            t.add_rel("APPLIES_TO", policy_id, gw_id)

        # --- Access rules ----------------------------------------------
        rules = self._rulebase(
            base, sid, "show-access-rulebase",
            {"name": layer, "package": package_name,
             "details-level": "full", "use-object-dictionary": False})
        for row in rules:
            number = row.get("rule-number")
            name = str(row.get("name") or "")
            if number is None and not name:
                continue
            rule_id = (f"rule:{package_name}:{number}"
                       if number is not None
                       else f"rule:{package_name}:{name}")
            action = _text(row, "action").lower() or "accept"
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

        # --- NAT rules (manual only; auto-generated are derived) ------
        nat_rules = self._rulebase(
            base, sid, "show-nat-rulebase",
            {"package": package_name, "details-level": "full"})
        for row in nat_rules:
            if row.get("auto-generated") is True:
                continue
            number = row.get("rule-number")
            name = str(row.get("name") or "")
            if number is None and not name:
                continue
            nat_id = (f"nat-rule:{package_name}:{number}"
                      if number is not None
                      else f"nat-rule:{package_name}:{name}")
            props = {"action": "nat",
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            if name:
                props["name"] = name
            desc = _nat_description(row)
            if desc:
                props["description"] = desc
            t.add_node("NATRule", nat_id, labels=["FirewallRule"],
                       **props)
            t.add_rel("ENFORCED_BY", nat_id, policy_id)

        # --- VPN communities -------------------------------------------
        for command, kind in (("show-vpn-communities-star", "star"),
                              ("show-vpn-communities-meshed", "meshed")):
            for community in self._objects(
                    base, sid, command, {"details-level": "standard"}):
                name = str(community.get("name") or "")
                if not name:
                    continue
                members: list[str] = []
                for key in ("center-gateways", "satellite-gateways",
                            "participant-gateways"):
                    members.extend(_names(community.get(key)))
                targets = [gateway_ids[m] for m in dict.fromkeys(members)
                           if m in gateway_ids]
                if not targets:
                    continue
                tunnel_id = f"link:{name}"
                t.add_node("VPNTunnel", tunnel_id, labels=["Link"],
                           status="up", discoverySource=SOURCE,
                           confidence=0.95, lastSeen=now,
                           description=(
                               f"Check Point VPN community '{name}' "
                               f"({kind}); participants: "
                               f"{', '.join(dict.fromkeys(members))}; "
                               "management copy, not live state"))
                for gw_id in targets:
                    t.add_rel("TERMINATES_AT", tunnel_id, gw_id)
        return t


def _rule_description(row: dict) -> str:
    """One readable line: source -> destination, service, track,
    install targets, comments, and a disabled marker."""
    parts: list[str] = []
    sources = _names(row.get("source"))
    dests = _names(row.get("destination"))
    if sources or dests:
        parts.append(
            f"{', '.join(sources) or '*'} -> "
            f"{', '.join(dests) or '*'}")
    services = _names(row.get("service"))
    if services:
        parts.append(f"service: {', '.join(services)}")
    track = _text(row, "track")
    if track:
        parts.append(f"track: {track}")
    targets = _names(row.get("install-on"))
    if targets:
        parts.append(f"install-on: {', '.join(targets)}")
    if row.get("comments"):
        parts.append(str(row["comments"]))
    if row.get("enabled") is False:
        parts.append("[disabled]")
    return "; ".join(parts)


def _nat_description(row: dict) -> str:
    """One readable line: original -> translated, plus method,
    comments, and a disabled marker."""
    parts: list[str] = []
    orig_src = _names(row.get("original-source"))
    orig_dst = _names(row.get("original-destination"))
    orig_svc = _names(row.get("original-service"))
    trans_src = _names(row.get("translated-source"))
    trans_dst = _names(row.get("translated-destination"))
    trans_svc = _names(row.get("translated-service"))
    orig = " ".join(p for p in
                    [", ".join(orig_src) or "*",
                     f"-> {', '.join(orig_dst)}" if orig_dst else "",
                     f"({', '.join(orig_svc)})" if orig_svc else ""]
                    if p)
    trans = " ".join(p for p in
                     [", ".join(trans_src) or "*",
                      f"-> {', '.join(trans_dst)}" if trans_dst else "",
                      f"({', '.join(trans_svc)})" if trans_svc else ""]
                     if p)
    parts.append(f"{orig} => {trans}")
    method = str(row.get("method") or "")
    if method:
        parts.append(f"method: {method}")
    if row.get("comments"):
        parts.append(str(row["comments"]))
    if row.get("enabled") is False:
        parts.append("[disabled]")
    return "; ".join(parts)


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
