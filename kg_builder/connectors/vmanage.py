"""Cisco SD-WAN (vManage) connector — overlay tunnels + control plane.

Rank 15 in the connector map (``docs/connectors.md``): the BFD
sessions between WAN edges *are* the overlay graph edges, and the
control connections to vSmart/vBond/vManage are the edges that
explain why an edge stopped learning routes. This is a different
controller from DNA Center (campus) — vManage is the WAN.

Needs ``VMANAGE_URL`` (e.g. https://vmanage.example.com),
``VMANAGE_USERNAME`` and ``VMANAGE_PASSWORD``. Auth is the
vManage session flow: form POST to ``/j_security_check``
(``j_username``/``j_password``) for a ``JSESSIONID`` cookie, then
``GET /dataservice/client/token`` for the XSRF token sent as
``X-XSRF-TOKEN`` on later calls; best-effort ``POST /logout`` at
the end. A failed login returns HTTP 200 with the HTML login page
as the body, so success is an *empty* body — checked explicitly.
Optional ``VMANAGE_VERIFY_TLS=false`` for a vManage with a
self-signed certificate (verification is on by default, like DNA
Center, F5, ACI and NSX). Use a read-only user (a user group with
read tasks only): every call here is a read — the alarms query is
a POST because vManage takes the filter as a JSON body, but it
mutates nothing.

What it pulls:
- ``GET /dataservice/device`` -> every fabric device: WAN edges
  (``personality`` vedge) as SDWANEdge nodes (labels Router +
  NetworkDevice), controllers (vsmart/vbond/vmanage) as
  NetworkDevice nodes with their role in the description, each
  LOCATED_AT a Site node minted from ``site-id`` (named from
  ``site-name`` when reported)
- ``GET /dataservice/device/bfd/sessions?deviceId=<system-ip>``
  per WAN edge -> VPNTunnel nodes TERMINATES_AT both edges: one
  tunnel per (edge pair, colour pair, encapsulation), deduplicated
  across the two directions BFD reports it from, with the worst
  reported state winning; ``latencyMs`` when the session record
  carries latency, loss/jitter in the description when reported
- ``GET /dataservice/device/control/connections?deviceId=...``
  per WAN edge -> Link nodes TERMINATES_AT the edge and the
  controller peer (vSmart/vBond/vManage), so "edge lost its
  control connection" is a graph fact, not a GUI hunt
- ``POST /dataservice/alarms`` (active alarms, last 7 days) ->
  Alert nodes, MONITORS their device when the alarm identifies
  one by system IP or hostname

No new ontology class was needed: SDWANEdge / NetworkDevice /
Site / VPNTunnel / Link / Alert already carry everything.

Status honesty: device status maps from reported
``reachability`` + ``status`` — reachable+normal is ``up``,
reachable with warning/error is ``degraded``, unreachable is
``down``, anything unrecognised (or no reachability reported)
carries no status. BFD/control link status maps from the
reported session ``state`` (up/down, init -> degraded); a session
whose state does not map mints no link rather than an invented
one (the Link shape requires a status). Per-edge real-time
queries are failure-tolerant: an unreachable edge answers
nothing, and its tunnels still appear from the peer side.

Reconcile-first, like the other connectors: ``discoverySource``
"Cisco SD-WAN vManage", ``confidence`` 0.95 (the controller
reporting fabric state, like DNA Center/ACI), ``lastSeen`` on
every node.

Honest limits: no live vManage was available, so this is
fake-transport tested against the vendor-documented shapes
(``{"data": [...]}`` envelopes, hyphenated field names like
``system-ip``/``host-name``/``local-color``). Templates and
centralized/localized policy detail, application-aware routing
statistics (the ``/statistics/approute`` aggregates — per-tunnel
latency/loss/jitter history lives there, not on the BFD session
record), DPI/app visibility, OMP peers/routes, interface detail,
events and audit log are not carried. Alarms are the active set
from a 7-day query window, so a still-active alarm raised
earlier is missed. Multi-tenancy (provider/tenant views) is read
as whichever tenant the user belongs to. Newer releases
(20.18.1+) also offer JWT login (``/jwt/login``); this connector
uses the classic session flow, which remains supported.
"""

from __future__ import annotations

from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "Cisco SD-WAN vManage"

_ROLE = {
    "vedge": "WAN edge",
    "vsmart": "vSmart controller (SD-WAN Controller)",
    "vbond": "vBond orchestrator (SD-WAN Validator)",
    "vmanage": "vManage manager (SD-WAN Manager)",
}

# Worst state wins when both ends report the same session.
_STATE_RANK = {"up": 0, "degraded": 1, "down": 2}


def _session_status(state: object) -> str | None:
    value = str(state or "").strip().lower()
    if value in ("up", "down"):
        return value
    if value in ("init", "initializing", "connecting"):
        return "degraded"
    return None


def _device_status(device: dict) -> str | None:
    reachability = str(device.get("reachability") or "").lower()
    if reachability == "unreachable":
        return "down"
    if reachability != "reachable":
        return None
    status = str(device.get("status") or "").lower()
    if status == "normal":
        return "up"
    if status in ("warning", "error"):
        return "degraded"
    return "up"  # reachable, no adverse status reported


def _first(obj: dict, *keys: str) -> str:
    for key in keys:
        if obj.get(key) not in (None, ""):
            return str(obj[key])
    return ""


def _number(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class VManageConnector(Connector):
    name = "vmanage"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.vmanage_url, "VMANAGE_URL",
                           "vmanage").rstrip("/")
        user = require_env(config.vmanage_username,
                           "VMANAGE_USERNAME", "vmanage")
        password = require_env(config.vmanage_password,
                               "VMANAGE_PASSWORD", "vmanage")
        verify = config.vmanage_verify_tls
        session = self._session or requests.Session()
        headers = self._login(session, base, user, password, verify)
        try:
            return self._discover(session, base, headers, verify)
        finally:
            self._logout(session, base, headers, verify)

    def _discover(self, session, base, headers, verify) -> Topology:
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()
        emitted: set[str] = set()

        def node(label, node_id, labels=None, **props):
            if node_id in emitted:
                return
            emitted.add(node_id)
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.95,
                       lastSeen=seen, **props)

        devices = self._get(session, base, headers, verify,
                            "/dataservice/device")
        by_system_ip: dict[str, str] = {}
        by_hostname: dict[str, str] = {}
        edges: list[str] = []  # system IPs of WAN edges

        for device in devices:
            system_ip = _first(device, "system-ip", "deviceId")
            if not system_ip:
                continue
            device_id = f"device:sdwan/{system_ip}"
            personality = _first(
                device, "personality", "device-type").lower()
            hostname = _first(device, "host-name") or system_ip
            role = _ROLE.get(personality, personality or "device")
            bits = [f"Cisco SD-WAN {role} {hostname}",
                    f"system IP {system_ip}"]
            if device.get("site-id") not in (None, ""):
                bits.append(f"site-id {device['site-id']}")
            if device.get("bfdSessions") not in (None, ""):
                bits.append(
                    f"BFD sessions {device.get('bfdSessionsUp', '?')}"
                    f"/{device['bfdSessions']} up")
            if device.get("controlConnections") not in (None, ""):
                bits.append("control connections "
                            f"{device['controlConnections']}")
            props: dict = {
                "hostname": hostname,
                "vendorName": "Cisco",
                "description": "; ".join(bits),
            }
            if device.get("device-model"):
                props["model"] = str(device["device-model"])
            if device.get("version"):
                props["firmwareVersion"] = str(device["version"])
            serial = _first(device, "board-serial", "serialNumber",
                            "chassis-serial-number")
            if serial:
                props["serialNumber"] = serial
            status = _device_status(device)
            if status:
                props["status"] = status
            if personality == "vedge":
                node("SDWANEdge", device_id,
                     labels=["Router", "NetworkDevice"], **props)
                edges.append(system_ip)
            else:
                node("NetworkDevice", device_id, **props)
            by_system_ip[system_ip] = device_id
            by_hostname[hostname.lower()] = device_id

            site_id = device.get("site-id")
            if site_id not in (None, ""):
                site_node = f"site:sdwan/{site_id}"
                site_name = _first(device, "site-name") or \
                    f"site {site_id}"
                node("Site", site_node, name=site_name,
                     description=f"Cisco SD-WAN site-id {site_id}")
                t.add_rel("LOCATED_AT", device_id, site_node)

        def ensure_device(system_ip: str, role: str = "") -> str:
            device_id = by_system_ip.get(system_ip)
            if device_id:
                return device_id
            device_id = f"device:sdwan/{system_ip}"
            bits = [(f"Cisco SD-WAN {_ROLE.get(role, role or 'device')}"
                     f" {system_ip} (referenced; not returned by "
                     "the device list)")]
            node("SDWANEdge" if role == "vedge" else "NetworkDevice",
                 device_id,
                 labels=["Router", "NetworkDevice"]
                 if role == "vedge" else [],
                 hostname=system_ip, vendorName="Cisco",
                 description="; ".join(bits))
            by_system_ip[system_ip] = device_id
            return device_id

        # --- BFD sessions -> overlay tunnels -------------------------
        # Collect first: both ends report the same session, and the
        # worst reported state is the honest one.
        tunnels: dict[tuple, dict] = {}
        for system_ip in edges:
            sessions = self._get(
                session, base, headers, verify,
                "/dataservice/device/bfd/sessions",
                params={"deviceId": system_ip}, tolerant=True)
            for entry in sessions:
                remote_ip = _first(entry, "system-ip")
                status = _session_status(entry.get("state"))
                if not remote_ip or remote_ip == system_ip \
                        or status is None:
                    continue
                local_color = _first(entry, "local-color") or "default"
                remote_color = _first(entry, "remote-color") \
                    or "default"
                encap = _first(entry, "encap", "encapsulation") \
                    or "ipsec"
                pair = tuple(sorted((system_ip, remote_ip)))
                colors = tuple(sorted((local_color, remote_color)))
                key = (pair, colors, encap)
                current = tunnels.get(key)
                if current is None:
                    tunnels[key] = {"status": status, "entry": entry,
                                    "pair": pair, "colors": colors,
                                    "encap": encap}
                elif _STATE_RANK[status] > \
                        _STATE_RANK[current["status"]]:
                    current["status"] = status
                    current["entry"] = entry

        for tunnel in tunnels.values():
            pair, colors, encap = (tunnel["pair"], tunnel["colors"],
                                   tunnel["encap"])
            entry = tunnel["entry"]
            tunnel_id = (f"link:sdwan-bfd/{pair[0]}-{pair[1]}/"
                         f"{colors[0]}-{colors[1]}/{encap}")
            bits = [f"Cisco SD-WAN BFD tunnel {pair[0]} <-> {pair[1]}",
                    f"colours {colors[0]}/{colors[1]}",
                    f"encapsulation {encap}"]
            props = {"name": f"{pair[0]} <-> {pair[1]} "
                             f"({colors[0]}/{colors[1]})",
                     "status": tunnel["status"]}
            latency = _number(entry.get("latency"))
            if latency is not None:
                props["latencyMs"] = latency
                bits.append(f"latency {latency:g} ms")
            loss = _number(entry.get("loss-percentage"))
            if loss is not None:
                bits.append(f"loss {loss:g}%")
            elif _number(entry.get("loss")) is not None:
                bits.append(f"loss {_number(entry.get('loss')):g}")
            jitter = _number(entry.get("jitter"))
            if jitter is not None:
                bits.append(f"jitter {jitter:g} ms")
            props["description"] = "; ".join(bits)
            node("VPNTunnel", tunnel_id, labels=["Link"], **props)
            for system_ip in pair:
                t.add_rel("TERMINATES_AT", tunnel_id,
                          ensure_device(system_ip, "vedge"))

        # --- Control connections -> edge-to-controller links ---------
        controls: dict[tuple, dict] = {}
        for system_ip in edges:
            connections = self._get(
                session, base, headers, verify,
                "/dataservice/device/control/connections",
                params={"deviceId": system_ip}, tolerant=True)
            for entry in connections:
                peer_ip = _first(entry, "system-ip")
                status = _session_status(entry.get("state"))
                if not peer_ip or peer_ip == system_ip \
                        or status is None:
                    continue
                local_color = _first(entry, "local-color") or "default"
                key = (system_ip, peer_ip, local_color)
                current = controls.get(key)
                if current is None or _STATE_RANK[status] > \
                        _STATE_RANK[current["status"]]:
                    controls[key] = {
                        "status": status, "entry": entry,
                        "edge": system_ip, "peer": peer_ip,
                        "color": local_color}

        for control in controls.values():
            entry = control["entry"]
            peer_type = _first(entry, "peer-type").lower()
            link_id = (f"link:sdwan-control/{control['edge']}-"
                       f"{control['peer']}/{control['color']}")
            bits = [(f"Cisco SD-WAN control connection "
                     f"{control['edge']} -> {control['peer']}"),
                    f"peer {_ROLE.get(peer_type, peer_type or '?')}",
                    f"local colour {control['color']}"]
            if entry.get("protocol"):
                bits.append(f"protocol {entry['protocol']}")
            node("Link", link_id,
                 name=f"control {control['edge']} -> "
                      f"{control['peer']}",
                 status=control["status"],
                 description="; ".join(bits))
            t.add_rel("TERMINATES_AT", link_id,
                      ensure_device(control["edge"], "vedge"))
            t.add_rel("TERMINATES_AT", link_id,
                      ensure_device(control["peer"], peer_type))

        # --- Active alarms -> Alert ----------------------------------
        alarms = self._alarms(session, base, headers, verify)
        for index, alarm in enumerate(alarms):
            if alarm.get("active") is False:
                continue
            rule = _first(alarm, "rule_name_display",
                          "ruleNameDisplay", "rule_name", "ruleName",
                          "name") or "alarm"
            severity = _first(alarm, "severity")
            device_ip = _first(alarm, "system_ip", "system-ip",
                               "systemIP", "deviceId")
            hostname = _first(alarm, "host_name", "host-name",
                              "hostname")
            bits = [f"Cisco SD-WAN alarm {rule}"]
            if severity:
                bits.append(f"severity {severity}")
            if alarm.get("component"):
                bits.append(f"component {alarm['component']}")
            message = _first(alarm, "message", "alarm_message",
                             "description")
            if message:
                bits.append(message)
            if alarm.get("entry_time") not in (None, ""):
                bits.append(f"raised at {alarm['entry_time']}")
            alarm_key = _first(alarm, "uuid", "id", "_id") or \
                f"{rule}/{device_ip or hostname or index}/" \
                f"{alarm.get('entry_time', index)}"
            alert_id = f"alert:sdwan/{alarm_key}"
            node("Alert", alert_id, name=rule,
                 description="; ".join(bits))
            device_id = by_system_ip.get(device_ip) or \
                by_hostname.get(hostname.lower())
            if device_id:
                t.add_rel("MONITORS", alert_id, device_id)

        return t

    # --- vManage session plumbing -------------------------------------

    def _login(self, session, base, user, password, verify) -> dict:
        resp = session.post(
            f"{base}/j_security_check",
            data={"j_username": user, "j_password": password},
            timeout=30, verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"vManage credentials rejected ({resp.status_code}) "
                "— check VMANAGE_USERNAME / VMANAGE_PASSWORD")
        resp.raise_for_status()
        # A failed login is HTTP 200 with the HTML login page as the
        # body; success is an empty body plus the session cookie.
        if (resp.text or "").strip():
            raise ConnectorError(
                "vManage login failed — the login page came back, "
                "so VMANAGE_USERNAME / VMANAGE_PASSWORD were not "
                "accepted")
        token_resp = session.get(f"{base}/dataservice/client/token",
                                 timeout=30, verify=verify)
        token_resp.raise_for_status()
        token = (token_resp.text or "").strip()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-XSRF-TOKEN"] = token
        return headers

    def _logout(self, session, base, headers, verify) -> None:
        try:
            session.post(f"{base}/logout", headers=headers,
                         timeout=10, verify=verify)
        except Exception:  # noqa: BLE001, S110 - best-effort logout
            pass

    def _get(self, session, base, headers, verify, path,
             params=None, tolerant=False) -> list[dict]:
        resp = session.get(f"{base}{path}", params=params or {},
                           headers=headers, timeout=30, verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"vManage session rejected ({resp.status_code}) on "
                f"{path} — check VMANAGE_USERNAME / "
                "VMANAGE_PASSWORD and that the user has a "
                "read-only role")
        if tolerant and resp.status_code >= 400:
            # Real-time per-device queries fail for unreachable
            # edges; that edge's tunnels still show from the peer.
            return []
        resp.raise_for_status()
        data = resp.json() or {}
        rows = data.get("data") if isinstance(data, dict) else data
        return [row for row in rows or [] if isinstance(row, dict)]

    def _alarms(self, session, base, headers, verify) -> list[dict]:
        # Read-only query; vManage takes the filter as a JSON body.
        query = {"query": {"condition": "AND", "rules": [
            {"field": "active", "type": "boolean",
             "value": ["true"], "operator": "equal"},
            {"field": "entry_time", "type": "date",
             "operator": "last_n_hours", "value": ["168"]},
        ]}, "size": 1000}
        resp = session.post(f"{base}/dataservice/alarms",
                            json=query, headers=headers,
                            timeout=30, verify=verify)
        if resp.status_code >= 400:
            return []  # alarms are an overlay, not the topology
        data = resp.json() or {}
        rows = data.get("data") if isinstance(data, dict) else data
        return [row for row in rows or [] if isinstance(row, dict)]
