"""Zabbix connector tests, against a fake JSON-RPC API."""

from datetime import datetime, timezone

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.zabbix import ZabbixConnector
from kg_builder.export import export_topology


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
    """Fake Zabbix JSON-RPC API. Payloads are keyed by method.
    ``status`` applies to every call (401 proves the token is sent,
    since the fake rejects a wrong token). ``error_method`` makes
    that method return a JSON-RPC error object."""

    def __init__(self, payloads, status=200, error_method=None):
        self._payloads = payloads
        self._status = status
        self._error_method = error_method

    def post(self, url, json=None, headers=None, timeout=None):
        if (headers or {}).get("Authorization") != "Bearer token-123":
            return _FakeResponse({}, status=401)
        method = (json or {}).get("method")
        if method == self._error_method:
            return _FakeResponse(
                {"jsonrpc": "2.0",
                 "error": {"code": -32602, "message": "Invalid params.",
                           "data": "Wrong parameter."},
                 "id": (json or {}).get("id")}, self._status)
        return _FakeResponse(
            {"jsonrpc": "2.0", "result": self._payloads.get(method, []),
             "id": (json or {}).get("id")}, self._status)


def _payloads():
    return {
        "host.get": [
            {"hostid": "10101", "host": "core-sw-01",
             "name": "Core Switch 01", "status": "0", "available": "1",
             "interfaces": [
                 {"interfaceid": "1", "type": "2", "main": "1",
                  "ip": "10.0.0.1", "dns": "", "port": "161",
                  "useip": "1"},
                 {"interfaceid": "2", "type": "2", "main": "0",
                  "ip": "10.0.0.2", "dns": "", "port": "161",
                  "useip": "1"},
             ]},
            {"hostid": "10102", "host": "edge-rtr-01",
             "name": "edge-rtr-01", "status": "0", "available": "2",
             "interfaces": [
                 {"interfaceid": "3", "type": "2", "main": "1",
                  "ip": "", "dns": "edge-rtr-01.example", "port": "161",
                  "useip": "0"},
             ]},
            {"hostid": "10103", "host": "old-srv", "name": "Old Server",
             "status": "1", "available": "0", "interfaces": []},
        ],
        "item.get": [
            {"itemid": "20101", "hostid": "10101",
             "name": "Incoming traffic on eth0",
             "key_": "net.if.in[ifHCInOctets.2]", "value_type": "3",
             "units": "bps", "lastvalue": "125000000",
             "lastclock": "1796943600", "status": "0"},
            {"itemid": "20102", "hostid": "10101",
             "name": "Outgoing traffic on eth0",
             "key_": "net.if.out[ifHCOutOctets.2]", "value_type": "3",
             "units": "bps", "lastvalue": "98000000",
             "lastclock": "1796943600", "status": "0"},
            {"itemid": "20103", "hostid": "10102",
             "name": "Interface speed",
             "key_": "net.if.speed[ifHighSpeed.1]", "value_type": "3",
             "units": "bps", "lastvalue": "1000000000",
             "lastclock": "1796943600", "status": "0"},
            {"itemid": "20104", "hostid": "10101",
             "name": "Disabled item",
             "key_": "net.if.in[ifHCInOctets.3]", "value_type": "3",
             "units": "bps", "lastvalue": "1",
             "lastclock": "1796943600", "status": "1"},
            {"itemid": "20105", "hostid": "10101",
             "name": "No value yet",
             "key_": "net.if.in[ifHCInOctets.4]", "value_type": "3",
             "units": "bps", "lastvalue": "",
             "lastclock": "1796943600", "status": "0"},
        ],
        "trigger.get": [
            {"triggerid": "30101",
             "description": "High interface utilization",
             "priority": "4", "value": "1",
             "lastchange": "1796943500",
             "hosts": [{"hostid": "10101"}]},
            {"triggerid": "30102", "description": "Host unreachable",
             "priority": "5", "value": "1",
             "lastchange": "1796943400",
             "hosts": [{"hostid": "10102"}]},
            {"triggerid": "30103", "description": "Orphan trigger",
             "priority": "3", "value": "1",
             "lastchange": "1796943400",
             "hosts": [{"hostid": "99999"}]},
        ],
        "problem.get": [
            {"eventid": "40101", "objectid": "30101",
             "name": "High interface utilization on core-sw-01",
             "severity": "4", "clock": "1796943500",
             "acknowledged": "0"},
            {"eventid": "40102", "objectid": "30102",
             "name": "Host edge-rtr-01 unreachable",
             "severity": "5", "clock": "1796943400",
             "acknowledged": "0"},
            {"eventid": "40103", "objectid": "30103",
             "name": "Orphan problem", "severity": "3",
             "clock": "1796943400", "acknowledged": "0"},
            {"eventid": "40104", "objectid": "30101",
             "name": "Resolved problem", "severity": "2",
             "clock": "1796943300", "acknowledged": "0",
             "r_eventid": "40100"},
        ],
    }


def _config():
    return Config(zabbix_url="https://zabbix.example",
                  zabbix_token="token-123")


def test_zabbix_maps_hosts_interfaces_metrics_problems():
    t = ZabbixConnector(_FakeSession(_payloads())).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    core = by_id["device:core-sw-01"]
    assert core.label == "NetworkDevice"
    assert core.props["hostname"] == "core-sw-01"
    assert core.props["name"] == "Core Switch 01"
    assert core.props["status"] == "up"
    edge = by_id["device:edge-rtr-01"]
    assert edge.props["status"] == "down"
    assert "name" not in edge.props  # Visible name == technical name.
    # Unmonitored hosts are skipped.
    assert "device:old-srv" not in by_id

    assert "interface:core-sw-01:10.0.0.1" in by_id
    assert "interface:core-sw-01:10.0.0.2" in by_id
    # DNS-only interface: an Interface node, but no IPAddress node —
    # a DNS name is not an address.
    assert "interface:edge-rtr-01:edge-rtr-01.example" in by_id
    assert "ip:edge-rtr-01.example" not in by_id
    # Interfaces carry no status — Zabbix reports none.
    assert "status" not in by_id["interface:core-sw-01:10.0.0.1"].props
    assert by_id["ip:10.0.0.1"].props["ipAddressValue"] == "10.0.0.1"

    metric = by_id["metric:core-sw-01:20101"]
    assert metric.label == "Metric"
    assert metric.props["name"] == "Incoming traffic on eth0"
    assert "125000000 bps" in metric.props["description"]
    assert "net.if.in[ifHCInOctets.2]" in metric.props["description"]
    assert metric.props["lastSeen"] == _iso(1796943600)
    assert by_id["metric:core-sw-01:20102"].label == "Metric"
    assert by_id["metric:edge-rtr-01:20103"].label == "Metric"
    # Disabled items and items with no value are skipped.
    assert "metric:core-sw-01:20104" not in by_id
    assert "metric:core-sw-01:20105" not in by_id

    alert = by_id["alert:zabbix-40101"]
    assert alert.label == "Alert"
    assert alert.props["name"] == (
        "High interface utilization on core-sw-01")
    assert "severity: High (4)" in alert.props["description"]
    assert alert.props["lastSeen"] == _iso(1796943500)
    assert by_id["alert:zabbix-40102"].props["name"] == (
        "Host edge-rtr-01 unreachable")
    assert "severity: Disaster (5)" in (
        by_id["alert:zabbix-40102"].props["description"])
    # Orphan problems (unknown host) and resolved problems are skipped.
    assert "alert:zabbix-40103" not in by_id
    assert "alert:zabbix-40104" not in by_id

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:core-sw-01",
            "interface:core-sw-01:10.0.0.1") in rels
    assert ("HAS_IP_ADDRESS", "interface:core-sw-01:10.0.0.1",
            "ip:10.0.0.1") in rels
    assert ("HAS_INTERFACE", "device:edge-rtr-01",
            "interface:edge-rtr-01:edge-rtr-01.example") in rels
    assert ("GENERATES", "device:core-sw-01",
            "metric:core-sw-01:20101") in rels
    assert ("MONITORS", "alert:zabbix-40101",
            "device:core-sw-01") in rels
    assert ("MONITORS", "alert:zabbix-40102",
            "device:edge-rtr-01") in rels
    assert all(n.props.get("discoverySource") == "Zabbix API"
               for n in t.nodes)


def test_zabbix_export_conforms():
    t = ZabbixConnector(_FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_zabbix_missing_credentials():
    try:
        ZabbixConnector().discover(Config())
    except ConnectorError as exc:
        assert "ZABBIX_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_zabbix_rejected_credentials():
    try:
        ZabbixConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_zabbix_jsonrpc_error():
    try:
        ZabbixConnector(
            _FakeSession(_payloads(),
                         error_method="host.get")).discover(_config())
    except ConnectorError as exc:
        assert "Invalid params" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
