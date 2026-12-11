"""phpIPAM connector — the free IPAM in shops without Infoblox/NetBox.

Rank 13 in the connector map (``docs/connectors.md``): free, simple,
and the IPAM most likely to already hold the address plan in a shop
that runs neither Infoblox nor NetBox — cheap to build after Infoblox
because the graph shape is the same.

Needs ``PHPIPAM_URL`` (e.g. https://ipam.example.com) and
``PHPIPAM_APP_ID`` (the API application id created in phpIPAM under
Administration -> API; give the app Read permissions — this connector
never writes). Auth is either ``PHPIPAM_TOKEN`` (the app's static
token, "SSL with app code token" security) or ``PHPIPAM_USERNAME`` +
``PHPIPAM_PASSWORD`` (a read-only phpIPAM user; the connector POSTs
to ``/api/<app>/user/`` once to mint a session token, then only
GETs). Optional ``PHPIPAM_VERIFY_TLS=false`` for an instance with a
self-signed certificate (verification is on by default, like DNA
Center). The API also needs URL rewriting enabled on the phpIPAM
server, per the vendor docs.

What it pulls (read-only GETs under ``/api/<app>/``):
- ``sections/`` -> LogicalNetwork nodes (a section is an
  organisational container — Customers, IPv4, IPv6 — not a physical
  site), nested sections PART_OF their master section
- ``subnets/`` -> IPPrefix nodes, id ``prefix:<cidr>`` — the same id
  the NetBox and Infoblox connectors mint, so IPAMs merge on one node
  and disagreement between them is visible as drift; PART_OF their
  section (and master subnet when nested), MEMBER_OF their VLAN/VRF.
  Folder subnets (``isFolder=1``) are skipped: they carry no CIDR.
- ``addresses/all/`` -> IPAddress nodes, id ``ip:<addr>``, PART_OF
  their subnet's prefix, ASSIGNED_TO their device's interface when
  phpIPAM links one; hostname, MAC, owner, gateway flag and the
  address tag ride along. On phpIPAM < 1.5 (no ``addresses/all/``)
  it falls back to per-subnet ``subnets/{id}/addresses/``.
- ``vlan/`` -> VLAN nodes, ``vrf/`` -> VRF nodes (the plural
  ``vlans/``/``vrfs/`` spellings are tried if the singular 404s)
- ``devices/`` -> NetworkDevice nodes with a management Interface +
  IPAddress when phpIPAM reports ``ip_addr``

Reconcile-first, like NetBox/Infoblox: ``discoverySource``
"phpIPAM API", ``confidence`` 0.9 (authored IPAM intent, not live
observation), ``lastSeen`` on every node.

Status honesty: a phpIPAM address tag (Used / Reserved / Offline /
DHCP, resolved via ``addresses/tags/``) is IPAM bookkeeping, not
live health, so it is carried in the description and no up/down
``status`` is ever invented for addresses, prefixes, VLANs, VRFs or
devices. SNMP fields on device records (community strings,
v3 passphrases) are never read into the graph.

Honest limits: no live phpIPAM instance was available, so this is
fake-transport tested against the vendor API documentation shapes
(phpipam.net/api). Custom fields, NAT, racks/locations, circuits,
L2 domains beyond the VLAN's domain id, and DNS/DHCP enforcement
(phpIPAM does not enforce either) are not carried. Overlapping
address space (the same CIDR/IP in two VRFs or sections) merges
onto one ``prefix:``/``ip:`` node by design, as with the other
IPAM connectors — the MEMBER_OF/PART_OF edges keep both contexts.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "phpIPAM API"


def _slug(name: str) -> str:
    slug = "".join(
        ch if ch.isalnum() else "-" for ch in str(name).lower()
    ).strip("-")
    return slug or "unnamed"


def _truthy(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes")


def _cidr(subnet: str, mask) -> str:
    """Canonical CIDR so prefix ids merge across IPAMs."""
    try:
        return str(ipaddress.ip_network(f"{subnet}/{mask}",
                                        strict=False))
    except ValueError:
        return ""


def _ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return ""


class PhpIPAMConnector(Connector):
    name = "phpipam"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.phpipam_url, "PHPIPAM_URL",
                           "phpipam").rstrip("/")
        app = require_env(config.phpipam_app_id, "PHPIPAM_APP_ID",
                          "phpipam").strip("/")
        session = self._session or requests.Session()
        verify = config.phpipam_verify_tls
        token = self._authenticate(session, base, app, config, verify)
        headers = {"Accept": "application/json",
                   "phpipam-token": token}
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()

        def node(label, node_id, labels=None, **props):
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.9,
                       lastSeen=seen, **props)

        def get(path, tolerant=False):
            return self._get(session, f"{base}/api/{app}/{path}",
                             headers, verify, tolerant=tolerant)

        # --- Sections -> LogicalNetwork ------------------------------
        section_ids = {}  # phpIPAM id -> node id
        sections = get("sections/")
        for section in sections:
            name = section.get("name") or f"section-{section.get('id')}"
            node_id = f"section:{_slug(name)}"
            section_ids[str(section.get("id"))] = node_id
            props = {"name": name}
            if section.get("description"):
                props["description"] = section["description"]
            node("LogicalNetwork", node_id, **props)
        for section in sections:
            master = str(section.get("masterSection") or "0")
            if master != "0" and master in section_ids:
                t.add_rel("PART_OF",
                          section_ids[str(section.get("id"))],
                          section_ids[master])

        # --- VLANs / VRFs --------------------------------------------
        vlan_ids = {}
        for vlan in self._get_first(session, base, app, headers,
                                    verify, ("vlan/", "vlans/")):
            number = vlan.get("number")
            if number is None:
                continue
            domain = vlan.get("domainId") or 1
            node_id = f"vlan:{domain}/{number}"
            vlan_ids[str(vlan.get("id"))] = node_id
            name = vlan.get("name") or f"VLAN {number}"
            bits = [f"phpIPAM VLAN {number} (L2 domain {domain})"]
            if vlan.get("description"):
                bits.append(str(vlan["description"]))
            node("VLAN", node_id, labels=["LogicalNetwork"], name=name,
                 description="; ".join(bits))

        vrf_ids = {}
        for vrf in self._get_first(session, base, app, headers,
                                   verify, ("vrf/", "vrfs/")):
            name = vrf.get("name") or f"vrf-{vrf.get('id')}"
            node_id = f"vrf:{_slug(name)}"
            vrf_ids[str(vrf.get("id"))] = node_id
            bits = [f"phpIPAM VRF {name}"]
            if vrf.get("rd"):
                bits.append(f"RD {vrf['rd']}")
            if vrf.get("description"):
                bits.append(str(vrf["description"]))
            node("VRF", node_id, labels=["LogicalNetwork"], name=name,
                 description="; ".join(bits))
            for section_id in str(vrf.get("sections") or "").split(";"):
                if section_id.strip() in section_ids:
                    t.add_rel("PART_OF", node_id,
                              section_ids[section_id.strip()])

        # --- Devices -> NetworkDevice --------------------------------
        # SNMP community/passphrase fields on the record are never
        # read into the graph.
        device_ids = {}  # phpIPAM id -> (device node id, iface id)
        seen_ips = set()
        for device in get("devices/", tolerant=True):
            hostname = device.get("hostname") or \
                f"phpipam-device-{device.get('id')}"
            device_id = f"device:{hostname}"
            iface_id = f"interface:{hostname}:phpipam"
            device_ids[str(device.get("id"))] = (device_id, iface_id)
            bits = []
            dtype = device.get("type")
            if dtype and not str(dtype).isdigit():
                bits.append(f"type {dtype}")
            if device.get("description"):
                bits.append(str(device["description"]))
            props = {"hostname": hostname}
            if bits:
                props["description"] = "; ".join(bits)
            node("NetworkDevice", device_id, **props)
            node("Interface", iface_id)
            t.add_rel("HAS_INTERFACE", device_id, iface_id)
            mgmt_ip = _ip(device.get("ip_addr") or "")
            if mgmt_ip:
                if mgmt_ip not in seen_ips:
                    seen_ips.add(mgmt_ip)
                    node("IPAddress", f"ip:{mgmt_ip}",
                         ipAddressValue=mgmt_ip)
                t.add_rel("HAS_IP_ADDRESS", iface_id, f"ip:{mgmt_ip}")
            for section_id in str(device.get("sections")
                                  or "").split(";"):
                if section_id.strip() in section_ids:
                    t.add_rel("PART_OF", device_id,
                              section_ids[section_id.strip()])

        # --- Subnets -> IPPrefix -------------------------------------
        subnets = get("subnets/")
        prefix_by_subnet = {}  # phpIPAM subnet id -> prefix node id
        seen_prefixes = set()
        for subnet in subnets:
            if _truthy(subnet.get("isFolder")):
                continue  # folder: organisational, carries no CIDR
            cidr = _cidr(subnet.get("subnet") or "",
                         subnet.get("mask"))
            if not cidr:
                continue
            prefix_id = f"prefix:{cidr}"
            prefix_by_subnet[str(subnet.get("id"))] = prefix_id
            if prefix_id not in seen_prefixes:
                seen_prefixes.add(prefix_id)
                bits = []
                if subnet.get("description"):
                    bits.append(str(subnet["description"]))
                if _truthy(subnet.get("isFull")):
                    bits.append("marked full in phpIPAM")
                props = {"cidr": cidr}
                if bits:
                    props["description"] = "; ".join(bits)
                node("IPPrefix", prefix_id, **props)
            section_id = str(subnet.get("sectionId") or "")
            if section_id in section_ids:
                t.add_rel("PART_OF", prefix_id,
                          section_ids[section_id])
            vlan_id = str(subnet.get("vlanId") or "0")
            if vlan_id != "0" and vlan_id in vlan_ids:
                t.add_rel("MEMBER_OF", prefix_id, vlan_ids[vlan_id])
            vrf_id = str(subnet.get("vrfId") or "0")
            if vrf_id != "0" and vrf_id in vrf_ids:
                t.add_rel("MEMBER_OF", prefix_id, vrf_ids[vrf_id])
        # Nested subnets PART_OF their master (second pass: the
        # master may be listed after the child, or be a folder).
        for subnet in subnets:
            child = prefix_by_subnet.get(str(subnet.get("id")))
            master = prefix_by_subnet.get(
                str(subnet.get("masterSubnetId") or "0"))
            if child and master and child != master:
                t.add_rel("PART_OF", child, master)

        # --- Address tags (Used/Reserved/Offline/...) ----------------
        tag_names = {}
        for tag in get("addresses/tags/", tolerant=True):
            if tag.get("id") is not None and tag.get("type"):
                tag_names[str(tag["id"])] = str(tag["type"])

        # --- Addresses -> IPAddress ----------------------------------
        addresses = get("addresses/all/", tolerant=True)
        if not addresses:
            # phpIPAM < 1.5 has no addresses/all/ (404 -> [] above);
            # fall back to per-subnet address lists. An instance
            # with genuinely no addresses just re-checks each subnet.
            for subnet in subnets:
                if str(subnet.get("id")) not in prefix_by_subnet:
                    continue
                addresses.extend(get(
                    f"subnets/{subnet['id']}/addresses/",
                    tolerant=True))
        for addr in addresses:
            ip = _ip(addr.get("ip") or "")
            if not ip:
                continue
            if ip not in seen_ips:
                seen_ips.add(ip)
                bits = []
                tag = tag_names.get(str(addr.get("tag")))
                if tag:
                    bits.append(f"phpIPAM state: {tag}")
                elif addr.get("tag") is not None:
                    bits.append(f"phpIPAM tag {addr['tag']}")
                if _truthy(addr.get("is_gateway")):
                    bits.append("gateway")
                if addr.get("description"):
                    bits.append(str(addr["description"]))
                if addr.get("owner"):
                    bits.append(f"owner {addr['owner']}")
                if addr.get("port"):
                    bits.append(f"port {addr['port']}")
                if addr.get("note"):
                    bits.append(str(addr["note"]))
                if addr.get("lastSeen"):
                    bits.append(
                        f"last seen by phpIPAM scan {addr['lastSeen']}")
                props = {"ipAddressValue": ip}
                if addr.get("hostname"):
                    props["name"] = addr["hostname"]
                if addr.get("mac"):
                    props["macAddress"] = addr["mac"]
                if bits:
                    props["description"] = "; ".join(bits)
                node("IPAddress", f"ip:{ip}", **props)
            prefix_id = prefix_by_subnet.get(
                str(addr.get("subnetId") or ""))
            if prefix_id:
                t.add_rel("PART_OF", f"ip:{ip}", prefix_id)
            device = device_ids.get(str(addr.get("deviceId") or "0"))
            if device:
                t.add_rel("ASSIGNED_TO", f"ip:{ip}", device[1])

        return t

    def _authenticate(self, session, base, app, config, verify):
        """Static app token, or mint a session token via /user/."""
        if config.phpipam_token:
            return config.phpipam_token
        if not (config.phpipam_username and config.phpipam_password):
            raise ConnectorError(
                "phpipam needs PHPIPAM_TOKEN (the API app's static "
                "token) or PHPIPAM_USERNAME + PHPIPAM_PASSWORD set "
                "in the environment")
        resp = session.post(
            f"{base}/api/{app}/user/",
            auth=(config.phpipam_username, config.phpipam_password),
            headers={"Accept": "application/json"},
            timeout=30, verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "phpIPAM credentials rejected "
                f"({resp.status_code}) — check PHPIPAM_USERNAME / "
                "PHPIPAM_PASSWORD and that the API app allows "
                "user-token auth")
        resp.raise_for_status()
        data = (resp.json() or {}).get("data") or {}
        token = data.get("token") if isinstance(data, dict) else None
        if not token:
            raise ConnectorError(
                "phpIPAM auth response carried no token — check "
                "PHPIPAM_APP_ID and the app's security setting")
        return token

    def _get_first(self, session, base, app, headers, verify, paths):
        """First spelling that answers; 404 on all means none exist.

        The vendor docs list singular ``vlan/``/``vrf/`` controllers
        but plural ``vlans``/``vrfs`` in the controller table, so try
        both rather than betting on one.
        """
        for path in paths:
            items = self._get(session, f"{base}/api/{app}/{path}",
                              headers, verify, tolerant=True)
            if items:
                return items
        return []

    def _get(self, session, url, headers, verify, tolerant=False):
        """GET one list endpoint, unwrapping the phpIPAM envelope.

        phpIPAM answers an empty collection with 404 ("No ... found"),
        so a tolerant 404 is an empty list, not an error.
        """
        resp = session.get(url, headers=headers, timeout=30,
                           verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"phpIPAM token rejected ({resp.status_code}) on "
                f"{url} — check PHPIPAM_TOKEN / credentials and that "
                "the API app has Read permissions")
        if tolerant and resp.status_code == 404:
            return []
        resp.raise_for_status()
        payload = resp.json() or {}
        if payload.get("success") is False:
            if tolerant and payload.get("code") == 404:
                return []
            raise ConnectorError(
                f"phpIPAM error on {url}: "
                f"{payload.get('message') or payload.get('code')}")
        data = payload.get("data")
        if data is None:
            return []
        return data if isinstance(data, list) else [data]
