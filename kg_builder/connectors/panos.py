"""Palo Alto PAN-OS connector: firewall, interfaces, zones, security
and NAT rules, and IPSec tunnels from a PAN-OS firewall or Panorama.

PAN-OS is the first firewall connector (ranked #1 of ~50 tools in the
Dec 10 market survey, ``docs/connectors.md``): the largest enterprise
NGFW share and the most complete documented read surface. It is also
the only vendor whose docs were verified live during that survey.

API (https://docs.paloaltonetworks.com/ngfw/api/get-started-with-the-pan-os-rest-api/access-the-rest-api):
auth is a key generated once for a read-only admin
(``POST /api/?type=keygen&user=<user>&password=<pass>``), sent as the
``X-PAN-KEY`` header on REST calls. REST base is
``/restapi/v<major.minor>/...`` — the version must match PAN-OS
(``v11.0`` for PAN-OS 11.1); the on-box resource list is at
``https://<fw>/restapi-doc``. REST is config-only, so device identity
comes from the XML API (``GET /api/?type=op&cmd=<show><system><info>``
with ``key=<key>`` as a query parameter).

Endpoints used:
- XML ``show system info`` — hostname, serial, model, sw-version
- ``GET /restapi/v11.0/Network/EthernetInterfaces`` — interfaces
  (``link-state``, ``ip/entry/@name``, ``tag``)
- ``GET /restapi/v11.0/Network/Zones?location=vsys&vsys=<vsys>`` —
  zones (``network/layer3/member`` lists the member interfaces)
- ``GET /restapi/v11.0/Policies/SecurityRules?location=vsys&vsys=...``
  — rules (``from/to/source/destination/application/service`` members,
  ``action``, ``disabled``, ``description``)
- ``GET /restapi/v11.0/Policies/NATRules?location=vsys&vsys=...`` —
  NAT rules (``source-translation``, ``destination-translation``)
- ``GET /restapi/v11.0/Network/IPSecTunnels`` — tunnels
  (``peer-address``, ``ike-gateway``)

Known gaps, stated so nobody has to discover them: exact JSON field
casing for PAN-OS 11.1 is unconfirmed — field names come from vendor
Web Help and community examples, and the entry/member parsing here
tolerates a string, a list, or a ``{"member": [...]}`` wrapper, but
confirm against a live device or the on-box ``/restapi-doc`` before
trusting a mapping. Address and service objects
(``/Objects/Addresses``, ``/Objects/Services``) are not carried: they
are named policy objects, not addresses assigned to an interface, and
the ontology has no landing place for them. Virtual routers / static
routes are not carried either (no Route class yet). Panorama-managed
fleets need ``location=device-group&device-group=<name>`` variants of
the policy calls; this connector reads one firewall/vsys. No live
device was available to test against; like the other connectors it is
tested here with a fake transport.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "PAN-OS API"


def _members(value) -> list[str]:
    """PAN-OS member lists arrive as a string, a list, or a
    ``{"member": [...]}`` wrapper. Normalize to a list of strings."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out.extend(_members(item))
        return out
    if isinstance(value, dict):
        if "@name" in value:
            return [str(value["@name"])]
        if "#text" in value:
            return [str(value["#text"])]
        if "member" in value:
            return _members(value["member"])
        # {"entry": [{"@name": "x"}]} shape
        if "entry" in value:
            return _members(value["entry"])
        return []
    return [str(value)]


def _entries(payload) -> list[dict]:
    """Unwrap a PAN-OS REST response to its list of ``entry`` dicts.
    Tolerates the ``{"response": {"result": {"entry": [...]}}}`` wrap,
    a bare ``{"result": ...}``, and a bare list."""
    if isinstance(payload, list):
        return [e for e in payload if isinstance(e, dict)]
    if not isinstance(payload, dict):
        return []
    node = payload.get("response", payload)
    if isinstance(node, dict):
        node = node.get("result", node)
    if isinstance(node, list):
        return [e for e in node if isinstance(e, dict)]
    if isinstance(node, dict):
        entries = node.get("entry", [])
        if isinstance(entries, dict):
            return [entries]
        if isinstance(entries, list):
            return [e for e in entries if isinstance(e, dict)]
        return []
    return []


def _name(entry: dict) -> str:
    return str(entry.get("@name") or entry.get("name") or "")


def _text(node, *names) -> str:
    for name in names:
        value = node.get(name)
        if isinstance(value, dict):
            value = value.get("#text") or value.get("@name")
        if value:
            return str(value)
    return ""


def _translation_text(value) -> str:
    """Summarize a PAN-OS translation block into one readable string,
    e.g. ``dynamic-ip-and-port: 203.0.113.10`` or ``static-ip:
    10.1.0.5``. Returns "" when there is no translation."""
    if not value:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        parts: list[str] = []
        for key, sub in value.items():
            if isinstance(sub, dict):
                addr = _members(sub.get("translated-address"))
                port = sub.get("translated-port")
                detail = ", ".join(addr)
                if port:
                    detail = f"{detail}:{port}" if detail else str(port)
                parts.append(f"{key}: {detail}" if detail else key)
            elif isinstance(sub, str):
                parts.append(f"{key}: {sub}")
            else:
                members = _members(sub)
                if members:
                    parts.append(f"{key}: {', '.join(members)}")
        return "; ".join(parts)
    return ", ".join(_members(value))


class PANOSConnector:
    """PAN-OS REST + XML API. Constructor accepts an injectable
    ``session`` so tests can pass a fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _get(self, base: str, key: str, path: str, **params):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        resp = session.get(f"{base}{path}",
                           headers={"X-PAN-KEY": key},
                           params=params or None, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"PAN-OS key rejected ({resp.status_code})")
        resp.raise_for_status()
        return resp.json()

    def _xml_op(self, base: str, key: str, cmd: str) -> ET.Element:
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        resp = session.get(f"{base}/api/",
                           params={"type": "op", "cmd": cmd, "key": key},
                           timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"PAN-OS key rejected ({resp.status_code})")
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        if root.get("status") != "success":
            raise ConnectorError(
                f"PAN-OS XML API failed: {root.get('status')}")
        return root

    def discover(self, config: Config) -> Topology:
        url = require_env(config.panos_url, "PANOS_URL", "panos")
        key = require_env(config.panos_api_key, "PANOS_API_KEY", "panos")
        vsys = config.panos_vsys or "vsys1"
        version = config.panos_api_version or "11.0"
        base = url.rstrip("/")
        rest = f"/restapi/v{version}"
        t = Topology()
        now = _now_iso()

        # --- Device identity (XML API: REST is config-only) -----------
        system = self._xml_op(
            base, key, "<show><system><info></info></system></show>")
        hostname = _find_text(system, "hostname") or _host_from_url(base)
        serial = _find_text(system, "serial")
        model = _find_text(system, "model")
        sw_version = _find_text(system, "sw-version")
        fw_id = f"device:{hostname}"
        fw_props = {"hostname": hostname, "status": "up",
                    "discoverySource": SOURCE, "confidence": 0.95,
                    "lastSeen": now}
        if model:
            fw_props["model"] = model
        if serial:
            fw_props["serialNumber"] = serial
        if sw_version:
            fw_props["firmwareVersion"] = sw_version
        t.add_node("Firewall", fw_id, labels=["NetworkDevice"],
                   **fw_props)

        policy_id = f"policy:{hostname}:{vsys}"
        t.add_node("FirewallPolicy", policy_id, name=vsys,
                   discoverySource=SOURCE, confidence=0.95, lastSeen=now)
        t.add_rel("APPLIES_TO", policy_id, fw_id)

        # --- Interfaces -------------------------------------------------
        iface_entries = _entries(self._get(
            base, key, f"{rest}/Network/EthernetInterfaces"))
        iface_ids: dict[str, str] = {}
        for entry in iface_entries:
            name = _name(entry)
            if not name:
                continue
            link_state = str(entry.get("link-state", "")).lower()
            status = {"up": "up", "down": "down"}.get(link_state,
                                                     "degraded")
            props = {"status": status, "discoverySource": SOURCE,
                     "confidence": 0.95, "lastSeen": now}
            if entry.get("tag"):
                props["description"] = f"VLAN {entry['tag']}"
            iface_id = f"interface:{hostname}:{name}"
            iface_ids[name] = iface_id
            t.add_node("Interface", iface_id, **props)
            t.add_rel("HAS_INTERFACE", fw_id, iface_id)
            for ip in _members((entry.get("ip") or {}).get("entry")):
                ip_addr = str(ip).split("/")[0]
                ip_id = f"ip:{ip_addr}"
                t.add_node("IPAddress", ip_id, ipAddressValue=ip_addr,
                           discoverySource=SOURCE, confidence=0.95,
                           lastSeen=now)
                t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Zones (layer3 members are interface names) ---------------
        zone_entries = _entries(self._get(
            base, key, f"{rest}/Network/Zones",
            location="vsys", vsys=vsys))
        for entry in zone_entries:
            name = _name(entry)
            if not name:
                continue
            zone_id = f"zone:{hostname}:{name}"
            props = {"name": name, "discoverySource": SOURCE,
                     "confidence": 0.95, "lastSeen": now}
            if entry.get("zone-protection-profile"):
                props["description"] = (
                    "zone-protection-profile: "
                    f"{entry['zone-protection-profile']}")
            t.add_node("SecurityZone", zone_id, **props)
            network = entry.get("network") or {}
            for member in _members(network.get("layer3")):
                iface_id = iface_ids.get(str(member))
                if iface_id:
                    t.add_rel("IN_ZONE", iface_id, zone_id)

        # --- Security rules --------------------------------------------
        rule_entries = _entries(self._get(
            base, key, f"{rest}/Policies/SecurityRules",
            location="vsys", vsys=vsys))
        for entry in rule_entries:
            name = _name(entry)
            if not name:
                continue
            rule_id = f"rule:{hostname}:{name}"
            action = str(entry.get("action", "")).lower() or "allow"
            props = {"action": action, "name": name,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            props["description"] = _rule_description(entry)
            t.add_node("FirewallRule", rule_id, **props)
            t.add_rel("ENFORCED_BY", rule_id, policy_id)

        # --- NAT rules ---------------------------------------------------
        nat_entries = _entries(self._get(
            base, key, f"{rest}/Policies/NATRules",
            location="vsys", vsys=vsys))
        for entry in nat_entries:
            name = _name(entry)
            if not name:
                continue
            nat_id = f"nat:{hostname}:{name}"
            props = {"action": "nat", "name": name,
                     "discoverySource": SOURCE, "confidence": 0.95,
                     "lastSeen": now}
            src = _translation_text(entry.get("source-translation"))
            dst = _translation_text(entry.get("destination-translation"))
            if src:
                props["sourceTranslation"] = src
            if dst:
                props["destinationTranslation"] = dst
            desc = _rule_description(entry)
            if entry.get("disabled"):
                desc = f"{desc} [disabled]" if desc else "[disabled]"
            if desc:
                props["description"] = desc
            # A NATRule is a FirewallRule (same Policies tree), so the
            # firewall_rules query answers it too.
            t.add_node("NATRule", nat_id, labels=["FirewallRule"],
                       **props)
            t.add_rel("ENFORCED_BY", nat_id, policy_id)

        # --- IPSec tunnels ----------------------------------------------
        tunnel_entries = _entries(self._get(
            base, key, f"{rest}/Network/IPSecTunnels"))
        for entry in tunnel_entries:
            name = _name(entry)
            if not name:
                continue
            tunnel_id = f"link:{hostname}:{name}"
            peer = _text(entry, "peer-address")
            gateway = _text(entry, "ike-gateway")
            props = {"status": "up", "discoverySource": SOURCE,
                     "confidence": 0.95, "lastSeen": now}
            detail = " ".join(p for p in
                              [f"peer {peer}" if peer else "",
                               f"via {gateway}" if gateway else ""]
                              if p)
            if detail:
                props["description"] = detail
            t.add_node("VPNTunnel", tunnel_id, labels=["Link"], **props)
            t.add_rel("TERMINATES_AT", tunnel_id, fw_id)
        return t


def _rule_description(entry: dict) -> str:
    """One readable line: from zones to zones, sources to
    destinations, with applications/services and the rule's own text."""
    parts: list[str] = []
    src_zones = _members(entry.get("from"))
    dst_zones = _members(entry.get("to"))
    if src_zones or dst_zones:
        parts.append(
            f"{', '.join(src_zones) or '*'} -> "
            f"{', '.join(dst_zones) or '*'}")
    sources = _members(entry.get("source"))
    dests = _members(entry.get("destination"))
    if sources or dests:
        parts.append(
            f"{', '.join(sources) or '*'} -> "
            f"{', '.join(dests) or '*'}")
    apps = _members(entry.get("application"))
    services = _members(entry.get("service"))
    if apps:
        parts.append(f"app: {', '.join(apps)}")
    if services:
        parts.append(f"service: {', '.join(services)}")
    if entry.get("description"):
        parts.append(str(entry["description"]))
    if entry.get("disabled"):
        parts.append("[disabled]")
    return "; ".join(parts)


def _find_text(root: ET.Element, tag: str) -> str:
    el = root.find(f".//{tag}")
    return (el.text or "").strip() if el is not None and el.text else ""


def _host_from_url(base: str) -> str:
    return base.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
