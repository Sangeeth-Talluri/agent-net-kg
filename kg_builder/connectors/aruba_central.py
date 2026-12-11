"""HPE Aruba Networking Central (Classic Central) connector — sites,
APs, switches, gateways, clients and open alerts via the REST API
Gateway monitoring APIs.

Rank 12 in the connector map (``docs/connectors.md``): the same
wireless/access value as UniFi for HPE estates. This is the layer
where "the branch wifi is down" becomes "the AP is down, its
clients have nowhere to associate, and Central already raised an
AP-disconnected alert" — access-layer context a troubleshooting
agent otherwise escalates for.

Needs ``ARUBA_CENTRAL_BASE_URL`` — the regional API gateway for
your tenant, e.g. ``https://apigw-uswest4.central.arubanetworks.com``
(copy it from Central > Organization > Platform Integration > REST
API; clusters differ, do not guess) — and credentials, either:

- ``ARUBA_CENTRAL_ACCESS_TOKEN``: a pre-generated OAuth2 access
  token from the API Gateway page (create the API client/token with
  read-only rights; this connector only GETs after auth), or
- ``ARUBA_CENTRAL_CLIENT_ID`` + ``ARUBA_CENTRAL_CLIENT_SECRET`` +
  ``ARUBA_CENTRAL_REFRESH_TOKEN``: the connector mints a fresh
  access token via ``POST /oauth2/token``
  (``grant_type=refresh_token``) at the start of the run. Access
  tokens live ~2 hours; the rotated refresh token Central returns
  is *not* persisted (this connector never writes config), so a
  long-lived deployment should inject a fresh refresh token or use
  the access-token form.

Classic Central has no plain client-credentials grant: the initial
token comes from the API Gateway page (or the user login ->
authorization code flow, which this connector deliberately does
not automate — SSO accounts cannot use it anyway). The New Central
(GreenLake) ``/network-monitoring/v1/...`` API is a different
surface and is not covered yet.

What it pulls:
- ``GET /central/v2/sites`` -> Site nodes
- ``GET /monitoring/v2/aps`` -> AccessPoint nodes LOCATED_AT their
  site, management IP as Interface + IPAddress, radios as
  Interface nodes with their reported status
- ``GET /monitoring/v1/switches`` -> AccessSwitch nodes
- ``GET /monitoring/v1/gateways`` -> Firewall nodes (labels Router,
  SDWANEdge, NetworkDevice)
- ``GET /monitoring/v1/clients/wireless`` + ``.../wired`` ->
  Server + Interface + IPAddress per client, DEPENDS_ON the
  AP/switch/gateway Central reports it associated with — the edge
  that makes an AP outage explain its clients
- ``GET /central/v1/notifications`` -> Alert nodes for open
  notifications, MONITORS the device when the alert identifies one
  (serial/MAC/name in the alert fields or description)

Lists are paged with ``limit``/``offset`` and fetched sequentially:
Central allows ~7 calls/sec/customer (and a daily call budget), so
this connector makes a handful of list calls, never per-device
calls. A 429 raises a clear ConnectorError rather than retrying
into the limit.

No new ontology class was needed: Site / AccessPoint /
AccessSwitch / Firewall / SDWANEdge / Server / Alert already carry
everything.

Status is mapped honestly from the reported device ``status``,
never invented: Up/Online is ``up``; Down/Offline is ``down``;
Degraded/Warning is ``degraded``; anything else (or no status)
carries no status. Clients carry no status — association is not a
health state. Closed notifications are skipped; acknowledged but
open ones are carried and say so.

Reconcile-first, like the other connectors: ``discoverySource``
"Aruba Central API", ``confidence`` 0.95 for devices/sites/clients
(Central reporting its own managed estate), 0.9 for alerts,
``lastSeen`` on every node.

Honest limits: no live Aruba Central tenant was available, so this
is fake-transport tested against the vendor-documented shapes
(developer.arubanetworks.com, the API reference guide, and
published example responses); exact field presence varies by
device type and firmware. Switch/gateway port interfaces, WLANs/
SSIDs and BSSIDs, gateway tunnels/SD-WAN overlay state, client
signal/channel/RSSI, rogue APs, topology/LLDP neighbours and
statistics/trends are not carried. Clients whose associated
device is not in the device lists keep no DEPENDS_ON edge rather
than a stub. The clients and notifications calls are 404-tolerant
(some tenants/licences lack them); sites and device lists are not.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "Aruba Central API"
PAGE_SIZE = 100

_STATUS = {
    "up": "up",
    "online": "up",
    "down": "down",
    "offline": "down",
    "degraded": "degraded",
    "warning": "degraded",
}

_MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")


def _norm_mac(mac: str) -> str:
    return re.sub(r"[^0-9a-f]", "", (mac or "").lower())


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _status(raw) -> str | None:
    return _STATUS.get(str(raw or "").strip().lower())


class ArubaCentralConnector(Connector):
    name = "aruba_central"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.aruba_central_base_url,
                           "ARUBA_CENTRAL_BASE_URL",
                           "aruba_central").rstrip("/")
        if "://" not in base:
            base = f"https://{base}"
        session = self._session or requests.Session()
        token = self._access_token(session, base, config)
        headers = {"Authorization": f"Bearer {token}",
                   "Accept": "application/json"}

        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()
        emitted: set[str] = set()

        def node(label, node_id, labels=None, confidence=0.95,
                 **props):
            if node_id in emitted:
                return
            emitted.add(node_id)
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=confidence,
                       lastSeen=seen, **props)

        def unique(base_id: str, discriminator: str) -> str:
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

        # --- Sites -------------------------------------------------
        site_by_key: dict[str, str] = {}

        def ensure_site(raw_id, raw_name, description=None) -> str | None:
            name = str(raw_name or "").strip()
            sid = str(raw_id or "").strip()
            if not name and not sid:
                return None
            for key in (sid, name.lower()):
                if key and key in site_by_key:
                    return site_by_key[key]
            site_id = f"site:aruba-{sid or _slug(name)}"
            node("Site", site_id, name=name or sid,
                 description=description
                 or f"Aruba Central site {name or sid}")
            for key in (sid, name.lower()):
                if key:
                    site_by_key[key] = site_id
            return site_id

        for site in self._list(session, base, headers,
                               "/central/v2/sites", "sites"):
            bits = []
            address = site.get("site_address") or site.get("address")
            if isinstance(address, dict):
                bits.append(", ".join(
                    str(address[k]) for k in
                    ("address", "city", "state", "country", "zipcode")
                    if address.get(k)))
            elif address:
                bits.append(str(address))
            ensure_site(site.get("site_id") or site.get("id"),
                        site.get("site_name") or site.get("name"),
                        "; ".join(b for b in bits if b) or None)

        def site_of(obj: dict) -> str | None:
            """Site id for a device/client, from id or reported name.

            A site name Central reports but the sites list did not
            carry still becomes a Site node — it was reported, not
            invented."""
            raw = obj.get("site")
            if isinstance(raw, dict):
                return ensure_site(raw.get("site_id") or raw.get("id"),
                                   raw.get("site_name")
                                   or raw.get("name"))
            return ensure_site(obj.get("site_id"), raw)

        # --- Devices -----------------------------------------------
        device_by_key: dict[str, str] = {}

        def add_device(dev: dict, label: str, labels: list,
                       kind: str) -> str | None:
            serial = str(dev.get("serial") or "").strip()
            mac = str(dev.get("macaddr") or dev.get("mac") or "")
            name = str(dev.get("name") or "").strip() \
                or serial or mac
            if not name:
                return None
            device_id = unique(f"device:{name}",
                               serial or _norm_mac(mac) or "dup")
            bits = [f"Aruba Central {kind} {name}"]
            if serial:
                bits.append(f"serial {serial}")
            if mac:
                bits.append(f"MAC {mac}")
            if dev.get("group_name"):
                bits.append(f"group {dev['group_name']}")
            if dev.get("status"):
                bits.append(f"status {dev['status']}")
            labels_list = dev.get("labels")
            if isinstance(labels_list, list) and labels_list:
                bits.append("labels " + ",".join(
                    str(x) for x in labels_list))
            for key in ("switch_type", "type", "role",
                        "gateway_role", "function"):
                if dev.get(key):
                    bits.append(f"{key} {dev[key]}")
            props = {"hostname": name, "vendorName": "HPE Aruba",
                     "description": "; ".join(bits)}
            if dev.get("model"):
                props["model"] = dev["model"]
            if serial:
                props["serialNumber"] = serial
            firmware = dev.get("firmware_version") \
                or dev.get("firmwareVersion")
            if firmware:
                props["firmwareVersion"] = firmware
            status = _status(dev.get("status"))
            if status:
                props["status"] = status
            node(label, device_id, labels=labels, **props)
            site_id = site_of(dev)
            if site_id:
                t.add_rel("LOCATED_AT", device_id, site_id)
            for key in (serial, _norm_mac(mac), name.lower()):
                if key:
                    device_by_key[key] = device_id
            ip = dev.get("ip_address") or dev.get("ipAddress")
            if ip:
                iface_id = f"interface:{name}:mgmt"
                node("Interface", iface_id, name="mgmt",
                     description=f"management interface of {name} "
                                 "as reported by Aruba Central")
                t.add_rel("HAS_INTERFACE", device_id, iface_id)
                add_ip(iface_id, str(ip))
            return device_id

        for ap in self._list(session, base, headers,
                             "/monitoring/v2/aps", "aps"):
            device_id = add_device(ap, "AccessPoint",
                                   ["NetworkDevice"], "access point")
            if not device_id:
                continue
            name = str(ap.get("name") or ap.get("serial") or "")
            for radio in ap.get("radios") or []:
                if not isinstance(radio, dict):
                    continue
                radio_name = str(radio.get("radio_name")
                                 or radio.get("name")
                                 or f"radio-{radio.get('index', '')}")
                iface_id = f"interface:{name}:{_slug(radio_name)}"
                bits = [f"radio of {name}"]
                for key in ("band", "radio_type", "channel",
                            "spatial_stream"):
                    if radio.get(key) is not None:
                        bits.append(f"{key} {radio[key]}")
                if radio.get("status"):
                    bits.append(f"status {radio['status']}")
                props = {"name": radio_name,
                         "description": "; ".join(bits)}
                status = _status(radio.get("status"))
                if status:
                    props["status"] = status
                node("Interface", iface_id, **props)
                t.add_rel("HAS_INTERFACE", device_id, iface_id)

        for sw in self._list(session, base, headers,
                             "/monitoring/v1/switches", "switches"):
            add_device(sw, "AccessSwitch",
                       ["Switch", "NetworkDevice"], "switch")

        for gw in self._list(session, base, headers,
                             "/monitoring/v1/gateways", "gateways"):
            add_device(gw, "Firewall",
                       ["Router", "SDWANEdge", "NetworkDevice"],
                       "gateway")

        # --- Clients -----------------------------------------------
        for path, kind in (("/monitoring/v1/clients/wireless",
                            "wireless"),
                           ("/monitoring/v1/clients/wired", "wired")):
            for client in self._list(session, base, headers, path,
                                     "clients", tolerant=True):
                mac = str(client.get("macaddr")
                          or client.get("mac") or "")
                name = str(client.get("name") or "").strip() or mac
                if not name:
                    continue
                server_id = f"server:{mac.lower() or name}"
                bits = [f"Aruba Central {kind} client {name}"]
                if mac:
                    bits.append(f"MAC {mac}")
                for key in ("network", "ssid", "vlan", "user_name",
                            "username", "os_type", "health"):
                    if client.get(key):
                        bits.append(f"{key} {client[key]}")
                assoc_name = client.get("associated_device_name")
                if assoc_name:
                    bits.append(f"associated with {assoc_name}")
                # No status: association is not a health state.
                node("Server", server_id, name=name,
                     description="; ".join(bits))
                site_id = site_of(client)
                if site_id:
                    t.add_rel("LOCATED_AT", server_id, site_id)
                iface_id = f"interface:{mac.lower() or name}:client"
                node("Interface", iface_id, name=mac or name,
                     description=f"client interface for {name}")
                t.add_rel("HAS_INTERFACE", server_id, iface_id)
                ip = client.get("ip_address") \
                    or client.get("ipAddress")
                if ip:
                    add_ip(iface_id, str(ip))
                uplink = None
                for key in (client.get("associated_device"),
                            _norm_mac(str(
                                client.get("associated_device_mac")
                                or "")),
                            str(assoc_name or "").lower()):
                    if key and str(key) in device_by_key:
                        uplink = device_by_key[str(key)]
                        break
                if uplink:
                    # The edge that makes an AP/switch outage
                    # explain its clients. No port/SSID edge is
                    # invented beyond what Central reports.
                    t.add_rel("DEPENDS_ON", server_id, uplink)

        # --- Open alerts -------------------------------------------
        for alert in self._list(session, base, headers,
                                "/central/v1/notifications",
                                "notifications", tolerant=True):
            state = str(alert.get("state") or "").strip().lower()
            if state and state != "open":
                continue  # closed: not an active alert
            alert_type = str(alert.get("type")
                             or alert.get("alert_type")
                             or "Aruba Central alert")
            alert_id = f"alert:aruba-{alert.get('id') or _slug(alert_type)}"
            bits = [str(alert.get("description") or alert_type)]
            if alert.get("severity"):
                bits.append(f"severity {alert['severity']}")
            if alert.get("group_name"):
                bits.append(f"group {alert['group_name']}")
            if alert.get("acknowledged"):
                bits.append("acknowledged")
            if alert.get("timestamp"):
                bits.append(f"raised at epoch {alert['timestamp']}")
            node("Alert", alert_id, confidence=0.9, name=alert_type,
                 description="; ".join(bits))
            device_id = None
            candidates = [alert.get("device_id"),
                          alert.get("serial"),
                          _norm_mac(str(alert.get("macaddr") or "")),
                          str(alert.get("device_name") or "").lower()]
            match = _MAC_RE.search(str(alert.get("description")
                                       or ""))
            if match:
                candidates.append(_norm_mac(match.group(0)))
            for key in candidates:
                if key and str(key) in device_by_key:
                    device_id = device_by_key[str(key)]
                    break
            if device_id:
                t.add_rel("MONITORS", alert_id, device_id)

        return t

    def _access_token(self, session, base: str,
                      config: Config) -> str:
        if config.aruba_central_access_token:
            return config.aruba_central_access_token
        client_id = require_env(config.aruba_central_client_id,
                                "ARUBA_CENTRAL_CLIENT_ID (or "
                                "ARUBA_CENTRAL_ACCESS_TOKEN)",
                                "aruba_central")
        client_secret = require_env(
            config.aruba_central_client_secret,
            "ARUBA_CENTRAL_CLIENT_SECRET", "aruba_central")
        refresh = require_env(config.aruba_central_refresh_token,
                              "ARUBA_CENTRAL_REFRESH_TOKEN",
                              "aruba_central")
        resp = session.post(
            f"{base}/oauth2/token",
            data={"client_id": client_id,
                  "client_secret": client_secret,
                  "grant_type": "refresh_token",
                  "refresh_token": refresh},
            headers={"Accept": "application/json"}, timeout=30)
        if resp.status_code in (400, 401, 403):
            raise ConnectorError(
                f"Aruba Central token refresh rejected "
                f"({resp.status_code}) — check "
                "ARUBA_CENTRAL_CLIENT_ID / "
                "ARUBA_CENTRAL_CLIENT_SECRET / "
                "ARUBA_CENTRAL_REFRESH_TOKEN and that "
                "ARUBA_CENTRAL_BASE_URL is your tenant's regional "
                "API gateway")
        resp.raise_for_status()
        token = (resp.json() or {}).get("access_token")
        if not token:
            raise ConnectorError(
                "Aruba Central token refresh returned no "
                "access_token")
        return token

    def _list(self, session, base, headers, path, key,
              tolerant=False) -> list[dict]:
        """All items of one paged Central list endpoint."""
        items: list[dict] = []
        offset = 0
        while True:
            resp = session.get(
                f"{base}{path}",
                params={"limit": PAGE_SIZE, "offset": offset},
                headers=headers, timeout=30)
            if resp.status_code in (401, 403):
                raise ConnectorError(
                    f"Aruba Central token rejected "
                    f"({resp.status_code}) on {path} — the access "
                    "token may have expired (they live ~2 hours) "
                    "or the API client lacks read rights")
            if resp.status_code == 429:
                raise ConnectorError(
                    f"Aruba Central rate limit hit (429) on {path} "
                    "— Central allows ~7 calls/sec/customer plus a "
                    "daily budget; retry later")
            if tolerant and resp.status_code == 404:
                # Some tenants/licences lack the clients or
                # notifications surface; devices still count.
                return items
            resp.raise_for_status()
            data = resp.json() or {}
            if isinstance(data, list):
                page = [o for o in data if isinstance(o, dict)]
                items.extend(page)
                return items
            page = [o for o in data.get(key) or data.get("data")
                    or [] if isinstance(o, dict)]
            items.extend(page)
            try:
                total = int(data.get("total",
                                     data.get("total_count")))
            except (TypeError, ValueError):
                total = None
            if not page or len(page) < PAGE_SIZE and total is None \
                    or total is not None and len(items) >= total:
                return items
            offset += len(page)
