"""PRTG connector tests, against a fake HTTP API."""

from datetime import datetime, timezone

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.prtg import PRTGConnector
from kg_builder.export import export_topology

EPOCH = 1796943600


def _ole(epoch: int) -> str:
    """PRTG RAW datetime: days since 1899-12-30, quoted in JSON."""
    return f'"{epoch / 86400 + 25569}"'


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


class _FakeResponse:
    def __init__(self, payload=None, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeSession:
    """Fake PRTG table API. Rows are keyed by ``content``; the
    sensors table returns ``alarm_sensors`` when the request
    carries filter_status parameters, ``sensors`` otherwise.
    Auth is checked the way PRTG does it: apitoken, or username +
    passhash, as query parameters."""

    def __init__(self, tables, status=200):
        self._tables = tables
        self._status = status
        self.calls = []

    def get(self, url, params=None, timeout=None, verify=None):
        pairs = list(params or [])
        self.calls.append(pairs)
        query = dict(pairs)
        token_ok = query.get("apitoken") == "token-123"
        passhash_ok = (query.get("username") == "reader"
                       and query.get("passhash") == "hash-123")
        if not (token_ok or passhash_ok):
            return _FakeResponse({}, status=401)
        if self._status >= 400:
            return _FakeResponse(
                {"error": "Sorry, there is no object with the "
                          "specified id."}, self._status)
        content = query.get("content")
        if content == "sensors" and "filter_status" in query:
            rows = self._tables.get("alarm_sensors", [])
        else:
            rows = self._tables.get(content, [])
        return _FakeResponse(
            {"prtg-version": "24.1.0", "treesize": len(rows),
             content: rows}, self._status)


def _sensor(objid, name, device, parentid, status, code,
            lastvalue="", message=""):
    return {"objid": objid, "name": name, "device": device,
            "parentid": parentid, "status": status,
            "status_raw": code, "lastvalue": lastvalue,
            "message": message, "lastcheck": "12/11/2026 6:00 PM",
            "lastcheck_raw": _ole(EPOCH)}


def _tables():
    sensors = [
        _sensor(300, "Ping", "core-sw-01", 200, "Up", 3,
                "1 msec", "OK"),
        _sensor(301, "SNMP Traffic", "core-sw-01", 200,
                "Warning", 4, "98 %",
                "Warning limit exceeded<br/>channel 1"),
        _sensor(302, "Ping", "Edge Router", 201, "Down", 5,
                "", "Request timed out"),
        _sensor(303, "Disk Free", "old-srv", 202,
                "Paused by User", 7, "40 %", "Paused"),
        _sensor(304, "CPU", "mystery", 203, "Unknown", 1, "", ""),
        _sensor(305, "HTTP", "warn-sw", 204, "Unusual", 10,
                "120 msec", "Unusual value"),
        _sensor(306, "Ping", "warn-sw", 204,
                "Down (Acknowledged)", 13, "", "Acknowledged"),
        _sensor(307, "Cluster Ping", "warn-sw", 204,
                "Down (Partial)", 14, "2 msec", "One node down"),
        _sensor(308, "Orphan", "ghost", 999, "Down", 5,
                "", "No device"),
    ]
    # 309 is past the bounded pull's cap: it only arrives via the
    # alarm-state pull, and its alert must still be minted.
    alarm_only = _sensor(309, "BGP Session", "core-sw-01", 200,
                         "Down", 5, "", "Peer down")
    alarms = [s for s in sensors
              if s["status_raw"] in (4, 5, 10, 13, 14)]
    return {
        "groups": [
            {"objid": 100, "name": "HQ", "parentid": 0,
             "status": "Up", "status_raw": 3},
            {"objid": 101, "name": "Branch", "parentid": 100,
             "status": "Down", "status_raw": 5},
        ],
        "devices": [
            {"objid": 200, "name": "core-sw-01",
             "host": "core-sw-01.example", "group": "HQ",
             "parentid": 100, "status": "Up", "status_raw": 3},
            {"objid": 201, "name": "Edge Router",
             "host": "10.0.0.1", "group": "Branch",
             "parentid": 101, "status": "Down", "status_raw": 5},
            {"objid": 202, "name": "old-srv", "host": "10.0.0.9",
             "group": "HQ", "parentid": 100,
             "status": "Paused by User", "status_raw": 7},
            {"objid": 203, "name": "mystery", "host": "",
             "group": "", "parentid": 999,
             "status": "Unknown", "status_raw": 1},
            {"objid": 204, "name": "warn-sw", "host": "10.0.0.2",
             "group": "HQ", "parentid": 100,
             "status": "Warning", "status_raw": 4},
        ],
        "sensors": sensors,
        "alarm_sensors": alarms + [alarm_only],
    }


def _config(**overrides):
    values = {"prtg_url": "https://prtg.example",
              "prtg_api_token": "token-123",
              "prtg_max_sensors": 2500}
    values.update(overrides)
    return Config(**values)


def test_prtg_maps_groups_devices_sensors_alerts():
    session = _FakeSession(_tables())
    t = PRTGConnector(session).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    hq = by_id["site:prtg-100"]
    assert hq.label == "Site"
    assert hq.props["name"] == "HQ"
    # Site is outside the status domain: state rides in the
    # description, never as a status prop.
    assert "status" not in hq.props
    branch = by_id["site:prtg-101"]
    assert "status" not in branch.props
    assert "summarized state: Down" in branch.props["description"]

    core = by_id["device:core-sw-01.example"]
    assert core.label == "NetworkDevice"
    assert core.props["hostname"] == "core-sw-01.example"
    assert core.props["name"] == "core-sw-01"
    assert core.props["status"] == "up"
    edge = by_id["device:Edge Router"]
    assert edge.props["status"] == "down"
    assert by_id["device:warn-sw"].props["status"] == "degraded"
    # Paused is not down and unknown is not up: no status at all.
    paused = by_id["device:old-srv"]
    assert "status" not in paused.props
    assert "state: Paused by User" in paused.props["description"]
    mystery = by_id["device:mystery"]
    assert "status" not in mystery.props
    assert "state: Unknown" in mystery.props["description"]

    # Hostname host: Interface node, no IPAddress (a DNS name is
    # not an address). IP host: Interface + IPAddress.
    assert "interface:core-sw-01.example:core-sw-01.example" \
        in by_id
    assert "ip:core-sw-01.example" not in by_id
    assert "interface:Edge Router:10.0.0.1" in by_id
    assert by_id["ip:10.0.0.1"].props["ipAddressValue"] == "10.0.0.1"

    metric = by_id["metric:prtg-300"]
    assert metric.label == "Metric"
    assert metric.props["name"] == "Ping"
    assert "status: Up" in metric.props["description"]
    assert "last value: 1 msec" in metric.props["description"]
    assert metric.props["lastSeen"] == _iso(EPOCH)
    warn_metric = by_id["metric:prtg-301"]
    assert "last value: 98 %" in warn_metric.props["description"]
    # HTML is stripped from PRTG messages.
    assert "<br" not in warn_metric.props["description"]
    assert "Warning limit exceeded channel 1" in (
        warn_metric.props["description"])
    # Down with no last value: alert only, no metric. Paused and
    # unknown sensors observe nothing: neither node.
    assert "metric:prtg-302" not in by_id
    assert "metric:prtg-303" not in by_id
    assert "alert:prtg-303" not in by_id
    assert "metric:prtg-304" not in by_id
    assert "alert:prtg-304" not in by_id
    # Orphan sensor (unknown device) is skipped, not invented.
    assert "alert:prtg-308" not in by_id
    assert "metric:prtg-308" not in by_id

    for objid, label in ((301, "Warning"), (302, "Down"),
                         (305, "Unusual"),
                         (306, "Down Acknowledged"),
                         (307, "Down Partial"), (309, "Down")):
        alert = by_id[f"alert:prtg-{objid}"]
        assert alert.label == "Alert"
        assert f"PRTG status: {label}" in alert.props["description"]
    assert by_id["alert:prtg-302"].props["name"] == (
        "Edge Router: Ping")
    assert "Request timed out" in (
        by_id["alert:prtg-302"].props["description"])
    # The alarm-only sensor past the cap still alerts.
    assert by_id["alert:prtg-309"].props["name"] == (
        "core-sw-01: BGP Session")

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("PART_OF", "site:prtg-101", "site:prtg-100") in rels
    assert ("LOCATED_AT", "device:core-sw-01.example",
            "site:prtg-100") in rels
    assert ("LOCATED_AT", "device:Edge Router",
            "site:prtg-101") in rels
    # Unknown parent group: no invented location.
    assert not any(r[0] == "LOCATED_AT"
                   and r[1] == "device:mystery" for r in rels)
    assert ("HAS_INTERFACE", "device:Edge Router",
            "interface:Edge Router:10.0.0.1") in rels
    assert ("HAS_IP_ADDRESS", "interface:Edge Router:10.0.0.1",
            "ip:10.0.0.1") in rels
    assert ("GENERATES", "device:core-sw-01.example",
            "metric:prtg-300") in rels
    assert ("MONITORS", "alert:prtg-302",
            "device:Edge Router") in rels
    assert ("MONITORS", "alert:prtg-309",
            "device:core-sw-01.example") in rels
    assert all(n.props.get("discoverySource") == "PRTG API"
               for n in t.nodes)

    # The sensor pull is bounded by the configured cap, and the
    # alarm pull filters to the alarm states.
    sensor_calls = [dict(c) for c in session.calls
                    if dict(c).get("content") == "sensors"]
    assert len(sensor_calls) == 2
    assert all(c["count"] == "2500" for c in sensor_calls)
    alarm_call = next(c for c in session.calls
                      if dict(c).get("content") == "sensors"
                      and "filter_status" in dict(c))
    assert [v for k, v in alarm_call
            if k == "filter_status"] == ["4", "5", "10", "13", "14"]


def test_prtg_username_passhash_auth():
    config = _config(prtg_api_token="", prtg_username="reader",
                     prtg_passhash="hash-123")
    t = PRTGConnector(_FakeSession(_tables())).discover(config)
    assert any(n.id == "device:core-sw-01.example" for n in t.nodes)


def test_prtg_export_conforms():
    t = PRTGConnector(_FakeSession(_tables())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_prtg_missing_credentials():
    try:
        PRTGConnector().discover(Config())
    except ConnectorError as exc:
        assert "PRTG_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
    try:
        PRTGConnector().discover(
            Config(prtg_url="https://prtg.example"))
    except ConnectorError as exc:
        assert "PRTG_API_TOKEN" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_prtg_rejected_credentials():
    try:
        PRTGConnector(_FakeSession(_tables())).discover(
            _config(prtg_api_token="wrong"))
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_prtg_api_error_surfaces_message():
    try:
        PRTGConnector(
            _FakeSession(_tables(), status=400)).discover(_config())
    except ConnectorError as exc:
        assert "no object with the specified id" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
