"""PRTG connector: groups, devices, sensors and alarms from a
Paessler PRTG core server over its HTTP API.

PRTG is rank #24 in the connector map (``docs/connectors.md``,
grouped there with SolarWinds NPM and Icinga; PRTG built first as
the largest SMB/mid-market installed base of the three). Like
Zabbix and LibreNMS it is an observed-state source: it polls
devices and keeps which are up, what their sensors last read, and
which alarms are firing. It does not know intended state or the
service graph.

API: ``GET /api/table.json`` with ``content=groups|devices|sensors``
and a ``columns=`` list. Auth is stateless and rides in the query
string — either ``apitoken=<key>`` (Setup > Account Settings >
API Keys) or ``username=<user>&passhash=<hash>``. The passhash is
password-equivalent, so treat it as a credential: use HTTPS and a
read-only user. The default table limit is 500 rows; ``count=``
raises it (documented range 1-50000). Columns read:
- groups: ``objid,name,parentid,status`` (+ ``status_raw``)
- devices: ``objid,name,host,group,parentid,status``
- sensors: ``objid,name,device,parentid,status,lastvalue,message,
  lastcheck``

Sensor pull is bounded by ``PRTG_MAX_SENSORS`` (default 5000 —
large PRTG installs run tens of thousands of sensors) and done in
two passes merged by objid: alarm-state sensors first
(``filter_status`` 4/5/10/13/14), then all sensors up to the cap,
so a truncated metric pull cannot silently drop the alarms a
troubleshooting agent needs most. Sensors past the cap (objid
order) are not carried; raise the cap if the graph must hold them.

Status mapping (codes verified against the Paessler manual,
"Multiple Object Property or Status"): 3 Up -> up; 4 Warning and
10 Unusual -> degraded; 5 Down, 13 Down Acknowledged and 14 Down
Partial -> down. Paused states (7 by user, 8 by dependency, 9 by
schedule, 11 not licensed, 12 paused until) and unknown states
(0 None, 1 Unknown, 2 Scanning, 6 No Probe) carry NO status —
paused is not down and unknown is not up; the PRTG state is named
in the description instead. Alarm states (PRTG's own alarms list:
Down, Down Partial, Down Acknowledged, Warning, Unusual) mint
Alert nodes; sensors in paused/unknown states mint neither Metric
nor Alert, because they are not observing anything. Groups become
Site nodes (a PRTG group is a monitoring grouping, not
necessarily a physical site) and carry no status — Site is
outside the ontology's status domain; the summarized group state
is in the description.

Known gaps, stated so nobody has to discover them: historic data,
channel-level detail (a sensor's channels collapse to its
``lastvalue``), maps, notification triggers, tickets, and sensor
dependencies beyond the parent group/device are not carried.
Device identity is the PRTG ``host`` when it is a hostname
(merging with LibreNMS/Zabbix device nodes), else the device
name; the host IP, when ``host`` is an address, becomes an
Interface + IPAddress. No live PRTG server was available to test
against; like the other connectors it is tested here with a fake
transport, and the field shapes and status codes come from the
vendor docs.
"""

from __future__ import annotations

import html
import ipaddress
import re
from datetime import datetime, timedelta, timezone

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "PRTG API"

# Paessler manual, "Multiple Object Property or Status": the
# status column's integer codes (status_raw in table output).
STATUS_LABELS = {
    0: "None",
    1: "Unknown",
    2: "Scanning",
    3: "Up",
    4: "Warning",
    5: "Down",
    6: "No Probe",
    7: "Paused by User",
    8: "Paused by Dependency",
    9: "Paused by Schedule",
    10: "Unusual",
    11: "Not Licensed",
    12: "Paused Until",
    13: "Down Acknowledged",
    14: "Down Partial",
}

# Only these states assert health. Paused and unknown states are
# deliberately absent: they carry no status rather than a lie.
STATUS_MAP = {3: "up", 4: "degraded", 10: "degraded",
              5: "down", 13: "down", 14: "down"}

# PRTG's own alarms list (glossary): Down, Down (Partial),
# Down (Acknowledged), Warning, Unusual.
ALARM_STATES = (4, 5, 10, 13, 14)

# States in which a sensor is actually observing; the rest
# (paused, unknown, scanning, no probe) mint no Metric.
OBSERVING_STATES = frozenset(STATUS_MAP)

# Readable status strings, for rows where status_raw is absent.
STATUS_BY_LABEL = {label.lower(): code
                   for code, label in STATUS_LABELS.items()}
STATUS_BY_LABEL.update({
    "collecting": 2,
    "paused by license": 11,
    "down (acknowledged)": 13,
    "down (partial)": 14,
})

_TAG_RE = re.compile(r"<[^>]+>")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _int(value) -> int | None:
    try:
        return int(str(value).strip().strip('"'))
    except (TypeError, ValueError):
        return None


def _status_code(row: dict) -> int | None:
    code = _int(row.get("status_raw"))
    if code is not None:
        return code
    label = str(row.get("status") or "").strip().lower()
    return STATUS_BY_LABEL.get(label)


def _clean_message(value) -> str:
    """PRTG messages contain HTML; the graph carries plain text."""
    text = _TAG_RE.sub(" ", str(value or ""))
    return " ".join(html.unescape(text).split())


def _ole_to_iso(value, fallback: str) -> str:
    """PRTG RAW datetimes are days since 1899-12-30 (documented);
    in JSON they arrive as quoted strings."""
    try:
        days = float(str(value).strip().strip('"'))
    except (TypeError, ValueError):
        return fallback
    if days <= 0:
        return fallback
    moment = datetime(1899, 12, 30, tzinfo=timezone.utc) + timedelta(
        days=days)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


class PRTGConnector:
    """PRTG HTTP API. Constructor accepts an injectable ``session``
    so tests can pass a fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _session_or_default(self):
        if self._session is not None:
            return self._session
        import requests

        return requests.Session()

    def _table(self, base: str, auth: dict, verify: bool,
               content: str, columns: str, count: int,
               extra: list[tuple[str, str]] | None = None) -> list:
        params = [("content", content), ("columns", columns),
                  ("count", str(count))]
        params.extend(extra or [])
        params.extend(auth.items())
        resp = self._session_or_default().get(
            f"{base}/api/table.json", params=params, timeout=60,
            verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"PRTG credentials rejected ({resp.status_code})")
        if resp.status_code >= 400:
            detail = ""
            try:
                payload = resp.json()
                if isinstance(payload, dict):
                    detail = str(payload.get("error") or "")
            except ValueError:
                detail = ""
            raise ConnectorError(
                f"PRTG {content} query failed "
                f"({resp.status_code})"
                + (f": {detail}" if detail else ""))
        try:
            payload = resp.json()
        except ValueError:
            raise ConnectorError(
                f"PRTG {content} query returned non-JSON") from None
        rows = payload.get(content) if isinstance(payload, dict) \
            else None
        if not isinstance(rows, list):
            raise ConnectorError(
                f"PRTG {content} query returned no {content} list")
        return rows

    def discover(self, config: Config) -> Topology:
        url = require_env(config.prtg_url, "PRTG_URL", "prtg")
        if config.prtg_api_token:
            auth = {"apitoken": config.prtg_api_token}
        elif config.prtg_username and config.prtg_passhash:
            auth = {"username": config.prtg_username,
                    "passhash": config.prtg_passhash}
        else:
            raise ConnectorError(
                "prtg needs PRTG_API_TOKEN, or PRTG_USERNAME + "
                "PRTG_PASSHASH, set in the environment")
        base = url.rstrip("/")
        verify = config.prtg_verify_tls
        max_sensors = max(1, min(config.prtg_max_sensors, 50000))
        t = Topology()
        now = _now_iso()
        emitted: set[str] = set()

        def node(label: str, node_id: str, **props) -> str:
            if node_id not in emitted:
                emitted.add(node_id)
                props.setdefault("lastSeen", now)
                t.add_node(label, node_id, discoverySource=SOURCE,
                           confidence=0.9, **props)
            return node_id

        def unique(base_id: str, discriminator: str) -> str:
            if base_id not in emitted:
                return base_id
            return f"{base_id}-{discriminator}"

        # --- Groups -------------------------------------------------
        groups = self._table(
            base, auth, verify, "groups",
            "objid,name,parentid,status", 10000)
        group_ids: set[str] = set()
        group_rows = []
        for row in groups:
            objid = str(row.get("objid") or "")
            name = str(row.get("name") or "")
            if not objid or not name:
                continue
            group_ids.add(objid)
            group_rows.append((objid, name, row))
        for objid, name, row in group_rows:
            code = _status_code(row)
            label = STATUS_LABELS.get(code, "Unknown")
            node("Site", f"site:prtg-{objid}", name=name,
                 description=(
                     f"PRTG group {name} (monitoring grouping, not "
                     f"necessarily a physical site); summarized "
                     f"state: {label}"))
        for objid, _name, row in group_rows:
            parent = str(row.get("parentid") or "")
            if parent in group_ids and parent != objid:
                t.add_rel("PART_OF", f"site:prtg-{objid}",
                          f"site:prtg-{parent}")

        # --- Devices --------------------------------------------------
        devices = self._table(
            base, auth, verify, "devices",
            "objid,name,host,group,parentid,status", 10000)
        device_by_objid: dict[str, str] = {}
        for row in devices:
            objid = str(row.get("objid") or "")
            name = str(row.get("name") or "")
            if not objid or not name:
                continue
            host = str(row.get("host") or "").strip()
            # Identity is the hostname when PRTG monitors by name
            # (merging with LibreNMS/Zabbix); a device monitored by
            # bare IP keeps its display name as identity.
            identity = host if host and not _is_ip(host) else name
            device_id = unique(f"device:{identity}", objid)
            device_by_objid[objid] = device_id
            code = _status_code(row)
            props: dict = {"hostname": identity}
            if name != identity:
                props["name"] = name
            status = STATUS_MAP.get(code)
            if status:
                props["status"] = status
            label = STATUS_LABELS.get(code, "Unknown")
            group_name = str(row.get("group") or "")
            description = f"PRTG device {objid}; state: {label}"
            if group_name:
                description += f"; group: {group_name}"
            props["description"] = description
            node("NetworkDevice", device_id, **props)
            parent = str(row.get("parentid") or "")
            if parent in group_ids:
                t.add_rel("LOCATED_AT", device_id,
                          f"site:prtg-{parent}")
            if host:
                iface_id = f"interface:{identity}:{host}"
                node("Interface", iface_id)
                t.add_rel("HAS_INTERFACE", device_id, iface_id)
                if _is_ip(host):
                    ip_id = f"ip:{host}"
                    node("IPAddress", ip_id, ipAddressValue=host)
                    t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Sensors: alarms first, then the bounded full pull -------
        sensor_columns = ("objid,name,device,parentid,status,"
                          "lastvalue,message,lastcheck")
        alarm_rows = self._table(
            base, auth, verify, "sensors", sensor_columns,
            max_sensors,
            extra=[("filter_status", str(code))
                   for code in ALARM_STATES])
        all_rows = self._table(
            base, auth, verify, "sensors", sensor_columns,
            max_sensors)
        sensors: dict[str, dict] = {}
        for row in all_rows + alarm_rows:
            objid = str(row.get("objid") or "")
            if objid:
                sensors[objid] = row
        for objid, row in sensors.items():
            name = str(row.get("name") or "")
            device_id = device_by_objid.get(
                str(row.get("parentid") or ""))
            if not name or not device_id:
                continue  # Unattributable sensors are not invented.
            code = _status_code(row)
            if code not in OBSERVING_STATES:
                continue  # Paused/unknown: not observing anything.
            label = STATUS_LABELS[code]
            device_name = str(row.get("device") or "")
            message = _clean_message(row.get("message"))
            lastvalue = str(row.get("lastvalue") or "").strip()
            seen = _ole_to_iso(row.get("lastcheck_raw"), now)
            if lastvalue:
                description = (f"status: {label}; "
                               f"last value: {lastvalue}")
                if message:
                    description += f"; {message}"
                metric_id = node("Metric", f"metric:prtg-{objid}",
                                 name=name,
                                 description=description,
                                 lastSeen=seen)
                t.add_rel("GENERATES", device_id, metric_id)
            if code in ALARM_STATES:
                description = f"PRTG status: {label} ({code})"
                if message:
                    description += f"; {message}"
                if lastvalue:
                    description += f"; last value: {lastvalue}"
                alert_name = (f"{device_name}: {name}"
                              if device_name else name)
                alert_id = node("Alert", f"alert:prtg-{objid}",
                                name=alert_name,
                                description=description,
                                lastSeen=seen)
                t.add_rel("MONITORS", alert_id, device_id)
        return t
