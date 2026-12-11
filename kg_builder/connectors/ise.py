"""Cisco ISE connector — identity/policy context via ERS + MnT.

Rank 23 in the connector map (``docs/connectors.md``, paired there
with Aruba ClearPass; ISE built as the more widely deployed of
the two). ISE is not topology inventory — it is the bridge
between identity and topology: which network access devices
(NADs) authenticate against it, which endpoint identity groups
and TrustSec security group tags (SGTs) an endpoint lands in,
which authorization profile a policy hands back (VLAN, dACL,
SGT), and — from active sessions — which endpoint is on which
NAD right now. That is the context an agent needs for "this
printer / user / IoT device can't reach X": is it on the right
segment at all?

Needs ``ISE_URL`` (the Primary Admin Node, e.g.
https://ise.example.com:9060 — ERS historically on 9060, also
reachable on 443 through the API gateway in ISE 3.x),
``ISE_USERNAME`` and ``ISE_PASSWORD``. Auth is HTTP Basic on
every GET. ERS must be enabled (Administration > System >
Settings > API Settings) and the user needs the ERS Operator
(read-only) or ERS Admin role. Optional: ``ISE_MNT_URL`` for a
separate Monitoring node (defaults to ``ISE_URL``; MnT APIs do
not work on a dedicated PAN, so session pulling is
failure-tolerant), ``ISE_MAX_SESSIONS`` (default 500, ``0``
disables session pulling — ActiveList can return tens of
thousands of sessions and is never ingested unbounded), and
``ISE_VERIFY_TLS=false`` for a self-signed admin certificate
(verification is on by default, like DNA Center and F5).

What it pulls (read-only GETs):
- ERS ``/ers/config/networkdevice`` (+ detail per NAD) ->
  NetworkDevice nodes (Switch / WirelessController / Firewall /
  Router only where the Device Type group says so plainly),
  LOCATED_AT Site nodes minted from Location groups, management
  host IPs as Interface + IPAddress (subnet entries are
  described, not minted as a host)
- ERS ``/ers/config/endpointgroup`` -> SecurityZone nodes (the
  identity segment an authorization rule matches on)
- ERS ``/ers/config/sgt`` -> SecurityZone nodes with the
  numeric tag in the description (the TrustSec segment traffic
  is classified into)
- ERS ``/ers/config/authorizationprofile`` -> FirewallPolicy
  nodes describing what a matched endpoint is handed (access
  type, VLAN, dACL); an SGT named by the profile APPLIES_TO
  that zone. Policy *sets* / authorization rules themselves
  are not in ERS (OpenAPI territory) and are not carried.
- MnT ``/admin/API/mnt/Session/ActiveList`` (XML, bounded by
  ``ISE_MAX_SESSIONS``) -> endpoint Server nodes (MAC-keyed)
  with their framed IP, DEPENDS_ON the NAD their session is on
  (matched by NAS IP; an unmatched NAS IP mints a referenced
  stub device rather than dropping the edge), MEMBER_OF their
  endpoint identity group / SGT where the session reports one.

SECURITY: ISE detail payloads carry credentials — RADIUS/TACACS
shared secrets, SNMP community strings, key-wrap keys live
inside ``authenticationSettings`` / ``tacacsSettings`` /
``snmpSettings`` on every NAD. This connector whitelists the
fields it reads (name, description, model, IP list, group list,
protocol/coaPort flags) and never copies secret-bearing fields
into the graph; a test pins that secret strings in the payload
appear in no node property. Endpoint MACs/IPs and session user
names are identity data and are carried the way the graph
already carries clients (UniFi/Aruba); no passwords or secrets
ever.

No new ontology class was needed: NADs, identity groups, SGTs,
authorization profiles and session endpoints map onto
NetworkDevice / SecurityZone / FirewallPolicy / Server, which
already carry them.

Status honesty: ERS is configured policy, not enforcement
state — a NAD being registered does not mean it is up, and an
authorization profile existing does not mean any endpoint
matched it. So no node here carries an up/down status, not
even a session endpoint (an active session is an observation
with a timestamp, described as such, not dressed up as device
health).

Reconcile-first, like the other connectors: ``discoverySource``
"Cisco ISE ERS API", ``confidence`` 0.9 (the policy node's
declared config plus MnT session observation), ``lastSeen`` on
every node.

Honest limits: no live ISE was available, so this is
fake-transport tested against vendor-documented shapes (ERS
``SearchResult`` paging at size<=100, detail envelopes, MnT
ActiveList XML field names from Cisco community examples).
Full policy sets and authorization rules (OpenAPI), endpoint
profiling detail, posture, guest/BYOD, pxGrid context sharing,
TrustSec egress matrix / SGACLs, and certificate material are
not carried. Session identity-group/SGT fields vary by ISE
version and are read tolerantly — absent means no membership
edge, never an invented one. Aruba ClearPass (the map's other
half of rank 23) is not covered.
"""

from __future__ import annotations

import ipaddress
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "Cisco ISE ERS API"
PAGE_SIZE = 100

# Device Type group leaf -> ontology label, only where the group
# name says the role plainly. Anything else stays NetworkDevice.
_ROLE_HINTS = (
    ("wireless", "WirelessController"),
    ("wlc", "WirelessController"),
    ("firewall", "Firewall"),
    ("switch", "Switch"),
    ("router", "Router"),
)


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", str(name)).strip("-")


def _group_leaf(group: str, kind: str) -> str | None:
    """'Location#All Locations#Building1' -> 'Building1' for kind
    'Location'; None when the group is a different kind or is the
    catch-all root (no location information in it)."""
    parts = [p.strip() for p in str(group).split("#")]
    if len(parts) < 3 or parts[0].lower() != kind.lower():
        return None
    leaf = parts[-1]
    if not leaf or leaf.lower().startswith("all "):
        return None
    return leaf


def _unwrap(data: dict) -> dict:
    """ERS detail envelope ({'NetworkDevice': {...}}) -> the object.
    Tolerates an already-unwrapped object."""
    if not isinstance(data, dict):
        return {}
    for value in data.values():
        if isinstance(value, dict) and (
                "name" in value or "id" in value):
            return value
    return data


class ISEConnector(Connector):
    name = "ise"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.ise_url, "ISE_URL", "ise").rstrip("/")
        user = require_env(config.ise_username, "ISE_USERNAME", "ise")
        password = require_env(config.ise_password, "ISE_PASSWORD", "ise")
        verify = config.ise_verify_tls
        session = self._session or requests.Session()
        auth = (user, password)
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()
        emitted: set[str] = set()

        def node(label, node_id, labels=None, **props):
            if node_id in emitted:
                return
            emitted.add(node_id)
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.9,
                       lastSeen=seen, **props)

        def ip_node(address: str) -> str | None:
            bare = str(address).split("/", 1)[0].strip()
            try:
                ip = ipaddress.ip_address(bare)
            except ValueError:
                return None
            if ip.is_unspecified:
                return None
            node("IPAddress", f"ip:{bare}", ipAddressValue=bare)
            return f"ip:{bare}"

        # --- NADs (core surface: auth/ERS errors surface here) -----
        nad_by_ip: dict[str, str] = {}
        for summary in self._list(session, base, auth,
                                  "networkdevice", verify):
            detail = self._detail(session, base, auth,
                                  "networkdevice", summary, verify)
            name = str(detail.get("name") or summary.get("name") or "")
            if not name:
                continue
            device_id = f"device:ise/{_slug(name)}"
            groups = [str(g) for g in
                      detail.get("NetworkDeviceGroupList") or []]
            label = "NetworkDevice"
            for group in groups:
                leaf = _group_leaf(group, "Device Type")
                if not leaf:
                    continue
                for hint, role in _ROLE_HINTS:
                    if hint in leaf.lower():
                        label = role
                        break
                if label != "NetworkDevice":
                    break
            bits = [f"ISE network access device {name}"]
            if detail.get("description"):
                bits.insert(0, str(detail["description"]))
            # Whitelisted protocol flags only — authenticationSettings
            # also carries the RADIUS shared secret and key-wrap keys,
            # which must never enter the graph.
            auth_settings = detail.get("authenticationSettings") or {}
            if isinstance(auth_settings, dict) and \
                    auth_settings.get("networkProtocol"):
                bits.append(
                    f"auth {auth_settings['networkProtocol']}")
            if detail.get("tacacsSettings"):
                bits.append("TACACS+ device admin")
            if detail.get("coaPort"):
                bits.append(f"CoA port {detail['coaPort']}")
            subnets = []
            host_ips = []
            for entry in detail.get("NetworkDeviceIPList") or []:
                if not isinstance(entry, dict):
                    continue
                address = str(entry.get("ipaddress") or "")
                if not address:
                    continue
                try:
                    ip = ipaddress.ip_address(address)
                except ValueError:
                    continue
                mask = entry.get("mask")
                host_mask = 32 if ip.version == 4 else 128
                if mask is None or int(mask) >= host_mask:
                    host_ips.append(address)
                else:
                    subnets.append(f"{address}/{mask}")
            if subnets:
                bits.append("NAD subnet(s) " + ", ".join(subnets))
            props = {"hostname": name, "description": "; ".join(bits)}
            if detail.get("modelName"):
                props["model"] = str(detail["modelName"])
            node(label, device_id,
                 labels=["NetworkDevice"]
                 if label != "NetworkDevice" else [], **props)
            for group in groups:
                location = _group_leaf(group, "Location")
                if location:
                    site_id = f"site:{_slug(location)}"
                    node("Site", site_id, name=location,
                         description=f"ISE location group {location}")
                    t.add_rel("LOCATED_AT", device_id, site_id)
            if host_ips:
                iface_id = f"interface:ise/{_slug(name)}:mgmt"
                node("Interface", iface_id, name="mgmt",
                     description=f"management interface of {name} "
                                 "(as registered in ISE)")
                t.add_rel("HAS_INTERFACE", device_id, iface_id)
                for address in host_ips:
                    ip_id = ip_node(address)
                    if ip_id:
                        t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)
                        nad_by_ip[address] = device_id

        # --- Endpoint identity groups + SGTs -> SecurityZones ------
        group_zones: dict[str, str] = {}   # name -> zone id
        for summary in self._list(session, base, auth,
                                  "endpointgroup", verify,
                                  tolerant=True):
            detail = self._detail(session, base, auth,
                                  "endpointgroup", summary, verify,
                                  tolerant=True)
            name = str(detail.get("name") or summary.get("name") or "")
            if not name:
                continue
            zone_id = f"zone:ise/endpoint-group/{_slug(name)}"
            bits = [f"ISE endpoint identity group {name}"]
            if detail.get("description"):
                bits.insert(0, str(detail["description"]))
            if detail.get("systemDefined"):
                bits.append("system-defined")
            node("SecurityZone", zone_id, name=name,
                 description="; ".join(bits))
            group_zones[name] = zone_id

        sgt_zones: dict[str, str] = {}
        for summary in self._list(session, base, auth, "sgt", verify,
                                  tolerant=True):
            detail = self._detail(session, base, auth, "sgt",
                                  summary, verify, tolerant=True)
            name = str(detail.get("name") or summary.get("name") or "")
            if not name:
                continue
            zone_id = f"zone:ise/sgt/{_slug(name)}"
            bits = [f"ISE TrustSec security group {name}"]
            if detail.get("description"):
                bits.insert(0, str(detail["description"]))
            if detail.get("value") is not None:
                bits.append(f"SGT value {detail['value']}")
            node("SecurityZone", zone_id, name=name,
                 description="; ".join(bits))
            sgt_zones[name] = zone_id

        # --- Authorization profiles -> FirewallPolicy ---------------
        for summary in self._list(session, base, auth,
                                  "authorizationprofile", verify,
                                  tolerant=True):
            detail = self._detail(session, base, auth,
                                  "authorizationprofile", summary,
                                  verify, tolerant=True)
            name = str(detail.get("name") or summary.get("name") or "")
            if not name:
                continue
            policy_id = f"policy:ise/authz/{_slug(name)}"
            bits = [f"ISE authorization profile {name}"]
            if detail.get("description"):
                bits.insert(0, str(detail["description"]))
            if detail.get("accessType"):
                bits.append(str(detail["accessType"]))
            vlan = detail.get("vlan") or {}
            if isinstance(vlan, dict) and vlan.get("nameID"):
                bits.append(f"VLAN {vlan['nameID']}")
            if detail.get("daclName"):
                bits.append(f"dACL {detail['daclName']}")
            if detail.get("voiceDomainPermission"):
                bits.append("voice domain permission")
            node("FirewallPolicy", policy_id, name=name,
                 description="; ".join(bits))
            # An SGT named by the profile is the segment a matched
            # endpoint lands in. Field name varies by version; read
            # tolerantly, link only to a zone we actually listed.
            for key in ("securityGroup", "sgt", "securityGroupTag"):
                sgt_name = detail.get(key)
                if isinstance(sgt_name, dict):
                    sgt_name = sgt_name.get("name")
                if sgt_name and str(sgt_name) in sgt_zones:
                    t.add_rel("APPLIES_TO", policy_id,
                              sgt_zones[str(sgt_name)])
                    break

        # --- Active sessions (MnT, bounded, failure-tolerant) -------
        if config.ise_max_sessions > 0:
            mnt_base = (config.ise_mnt_url or base).rstrip("/")
            sessions = self._active_sessions(
                session, mnt_base, auth, verify,
                config.ise_max_sessions)
            for fields in sessions:
                mac = str(fields.get("calling_station_id") or "")
                if not mac:
                    continue
                mac_key = re.sub(r"[^0-9A-Fa-f]", "", mac).upper()
                endpoint_id = f"server:ise/endpoint/{mac_key or _slug(mac)}"
                bits = [f"ISE active session endpoint {mac}"]
                if fields.get("user_name"):
                    bits.append(f"user {fields['user_name']}")
                if fields.get("nas_port_id"):
                    bits.append(f"NAS port {fields['nas_port_id']}")
                if fields.get("authorization_rule"):
                    bits.append("authz rule "
                                f"{fields['authorization_rule']}")
                node("Server", endpoint_id, name=mac,
                     description="; ".join(bits))
                framed = (fields.get("framed_ip_address")
                          or fields.get("endpoint_ip_address")
                          or fields.get("framed_ip"))
                if framed:
                    iface_id = f"interface:ise/endpoint/{mac_key}"
                    node("Interface", iface_id, name=mac,
                         description=f"session interface for {mac}")
                    t.add_rel("HAS_INTERFACE", endpoint_id, iface_id)
                    ip_id = ip_node(str(framed))
                    if ip_id:
                        t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)
                nas_ip = str(fields.get("nas_ip_address") or "")
                if nas_ip:
                    nad_id = nad_by_ip.get(nas_ip)
                    if not nad_id:
                        nad_id = f"device:ise/nad/{nas_ip}"
                        node("NetworkDevice", nad_id, hostname=nas_ip,
                             description="network access device at "
                                         f"{nas_ip} (referenced by an "
                                         "ISE session; not returned "
                                         "by the NAD list)")
                    t.add_rel("DEPENDS_ON", endpoint_id, nad_id)
                for key, zones in (
                        ("identity_group", group_zones),
                        ("endpoint_identity_group", group_zones),
                        ("security_group", sgt_zones),
                        ("sgt", sgt_zones)):
                    zone_name = fields.get(key)
                    if zone_name and str(zone_name) in zones:
                        t.add_rel("MEMBER_OF", endpoint_id,
                                  zones[str(zone_name)])

        return t

    # --- ERS plumbing -------------------------------------------------

    def _get(self, session, url, auth, verify, accept="application/json"):
        return session.get(url, auth=auth, timeout=30, verify=verify,
                           headers={"Accept": accept})

    def _list(self, session, base, auth, resource, verify,
              tolerant=False) -> list[dict]:
        """All summaries at one ERS collection, SearchResult-paged."""
        objects: list[dict] = []
        page = 1
        while True:
            resp = self._get(
                session,
                f"{base}/ers/config/{resource}"
                f"?size={PAGE_SIZE}&page={page}",
                auth, verify)
            if resp.status_code in (401, 403) and not tolerant:
                raise ConnectorError(
                    f"ISE credentials rejected ({resp.status_code}) "
                    f"on /ers/config/{resource} — check "
                    "ISE_USERNAME / ISE_PASSWORD, that ERS is "
                    "enabled (Administration > System > Settings > "
                    "API Settings), and that the user has the ERS "
                    "Operator or ERS Admin role")
            if resp.status_code >= 400:
                if tolerant:
                    return objects
                resp.raise_for_status()
            data = resp.json() or {}
            result = data.get("SearchResult") or {}
            resources = [r for r in result.get("resources") or []
                         if isinstance(r, dict)]
            objects.extend(resources)
            total = result.get("total")
            if len(resources) < PAGE_SIZE or (
                    total is not None and len(objects) >= int(total)):
                return objects
            page += 1

    def _detail(self, session, base, auth, resource, summary, verify,
                tolerant=False) -> dict:
        """One ERS object's detail; the summary alone on failure.

        Detail payloads can carry secrets (NAD shared secrets);
        callers whitelist the fields they read.
        """
        obj_id = summary.get("id")
        if not obj_id:
            return summary
        resp = self._get(
            session,
            f"{base}/ers/config/{resource}/{quote(str(obj_id), safe='')}",
            auth, verify)
        if resp.status_code >= 400:
            if tolerant:
                return summary
            resp.raise_for_status()
        return _unwrap(resp.json() or {}) or summary

    def _active_sessions(self, session, base, auth, verify,
                         limit) -> list[dict]:
        """MnT ActiveList (XML), bounded; [] when MnT is absent.

        MnT does not run on a dedicated PAN, so any failure here
        means "no session overlay", never a failed discovery.
        """
        try:
            resp = self._get(
                session, f"{base}/admin/API/mnt/Session/ActiveList",
                auth, verify, accept="application/xml")
            if resp.status_code >= 400:
                return []
            root = ET.fromstring(resp.content)
        except Exception:  # noqa: BLE001 - tolerant by design
            return []
        sessions = []
        for element in root.iter("activeSession"):
            fields = {child.tag: (child.text or "").strip()
                      for child in element}
            sessions.append(fields)
            if len(sessions) >= limit:
                break
        return sessions
