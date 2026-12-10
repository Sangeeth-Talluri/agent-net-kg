"""RIPE Atlas connector tests, against fake transports.

The fake REST session answers the results endpoint with canned
payloads; the fake stream transport is a list of raw messages
(JSON strings, dicts, or ``["atlas_result", {...}]`` lists) passed
to the constructor. The live tests at the bottom are skipped unless
ATLAS_LIVE_TEST=1 — one fetches a day of measurement 5001 results,
the other streams measurement 1001 for ~30s.
"""

import ipaddress
import json
import os
import sys

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.atlas import AtlasConnector
from kg_builder.connectors.base import ConnectorError
from kg_builder.export import export_topology

# Sample REST traceroute result, measurement 5001, one probe
# (research report, "First build 2"). Hop 4 is all "*" — no reply.
TRACEROUTE = {
    "fw": 5120, "dst_name": "193.0.14.129",
    "dst_addr": "193.0.14.129", "src_addr": "10.0.60.16",
    "proto": "UDP", "af": 4,
    "result": [
        {"hop": 1, "result": [{"from": "240.64.131.129", "ttl": 251,
                               "size": 28, "rtt": 13.058}]},
        {"hop": 2, "result": [{"from": "100.100.4.20", "ttl": 249,
                               "size": 28, "rtt": 13.281}]},
        {"hop": 4, "result": [{"x": "*"}, {"x": "*"}, {"x": "*"}]},
    ],
}

# Sample streaming ping result, measurement 1001 (research report,
# "First build 2").
PING = ["atlas_result",
        {"fw": 5130, "dst_name": "193.0.14.129",
         "dst_addr": "193.0.14.129", "src_addr": "10.143.10.40",
         "proto": "ICMP",
         "result": [{"rtt": 9.1127}, {"rtt": 9.124182},
                    {"rtt": 9.13}]}]


class _FakeResponse:
    def __init__(self, payload, status=200, chunk_size=65536):
        self._payload = payload
        self.status_code = status
        self._chunk_size = chunk_size

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=65536):
        data = json.dumps(self._payload).encode()
        step = min(chunk_size, self._chunk_size)
        for i in range(0, len(data), step):
            yield data[i:i + step]

    def close(self):
        pass


class _FakeSession:
    """Fake Atlas REST API: URL substring -> payload."""

    def __init__(self, payloads, status=200, chunk_size=65536):
        self._payloads = payloads
        self._status = status
        self._chunk_size = chunk_size
        self.calls = []

    def get(self, url, params=None, timeout=None, stream=None):
        self.calls.append((url, params))
        for needle, payload in self._payloads.items():
            if needle in url:
                return _FakeResponse(payload, self._status,
                                     self._chunk_size)
        return _FakeResponse({}, status=404)


def _config(**overrides):
    kwargs = {"atlas_measurement": "5001",
              "atlas_ping_measurement": "1001",
              "atlas_stream_seconds": 0, "atlas_max_results": 100}
    kwargs.update(overrides)
    return Config(**kwargs)


def _rest_only(payloads):
    """A connector whose REST half returns `payloads` and whose
    stream is disabled (stream_seconds=0 in the config)."""
    return AtlasConnector(session=_FakeSession(payloads))


def test_atlas_traceroute_maps_ips_link_metric_trace_and_path():
    t = _rest_only({"/measurements/5001/results/": [TRACEROUTE]}
                   ).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    for addr in ("10.0.60.16", "193.0.14.129", "240.64.131.129",
                 "100.100.4.20"):
        ip = by_id[f"ip:{addr}"]
        assert ip.label == "IPAddress"
        assert ip.props["ipAddressValue"] == addr
        assert ip.props["discoverySource"] == "RIPE Atlas"
        assert ip.props["confidence"] == 0.9

    link = by_id["link:atlas:5001:240.64.131.129:100.100.4.20"]
    assert link.label == "Link"
    assert link.props["status"] == "up"
    # The far hop's RTT is the link latency.
    assert link.props["latencyMs"] == 13.281

    metric = by_id["metric:atlas:5001:100.100.4.20"]
    assert metric.label == "Metric"
    assert metric.props["name"] == "RTT to 100.100.4.20 (hop 2)"
    assert "13.281 ms" in metric.props["description"]

    path = by_id["path:atlas:5001:10.0.60.16:193.0.14.129"]
    assert path.label == "NetworkPath"

    trace = by_id["trace:atlas:5001:1"]
    assert trace.label == "Trace"
    assert "10.0.60.16 -> 193.0.14.129" in trace.props["name"]
    # Hop 1's RTT has no link to hang a Metric on; it is kept in
    # the Trace description.
    assert "hop 1: 240.64.131.129 13.058 ms" in trace.props["description"]
    assert "hop 2: 100.100.4.20 13.281 ms" in trace.props["description"]

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("CONSISTS_OF",
            "path:atlas:5001:10.0.60.16:193.0.14.129",
            "link:atlas:5001:240.64.131.129:100.100.4.20") in rels
    assert ("GENERATES",
            "link:atlas:5001:240.64.131.129:100.100.4.20",
            "metric:atlas:5001:100.100.4.20") in rels
    assert ("MEASURES", "trace:atlas:5001:1",
            "path:atlas:5001:10.0.60.16:193.0.14.129") in rels
    # The "*" hop produced no node.
    assert len([n for n in t.nodes if n.label == "IPAddress"]) == 4
    assert all(n.props.get("discoverySource") == "RIPE Atlas"
               for n in t.nodes)


def test_atlas_traceroute_first_reply_with_ip_wins():
    multi = dict(TRACEROUTE)
    multi["result"] = [
        {"hop": 1, "result": [{"x": "*"},
                              {"from": "192.0.2.1", "rtt": 5.0}]},
        {"hop": 2, "result": [{"from": "192.0.2.2", "rtt": 6.0}]},
    ]
    t = _rest_only({"/measurements/5001/results/": [multi]}
                   ).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert "ip:192.0.2.1" in by_id
    assert "link:atlas:5001:192.0.2.1:192.0.2.2" in by_id
    assert by_id["link:atlas:5001:192.0.2.1:192.0.2.2"].props[
        "latencyMs"] == 6.0


def test_atlas_all_star_hops_are_skipped_entirely():
    silent = dict(TRACEROUTE)
    silent["result"] = [
        {"hop": 1, "result": [{"x": "*"}, {"x": "*"}]},
        {"hop": 2, "result": [{"x": "*"}]},
    ]
    t = _rest_only({"/measurements/5001/results/": [silent]}
                   ).discover(_config())
    assert t.nodes == []
    assert t.rels == []


def test_atlas_single_hop_run_yields_ips_but_no_link():
    one_hop = dict(TRACEROUTE)
    one_hop["result"] = [
        {"hop": 1, "result": [{"from": "240.64.131.129", "rtt": 13.058}]},
    ]
    t = _rest_only({"/measurements/5001/results/": [one_hop]}
                   ).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert {n.label for n in t.nodes} == {"IPAddress"}
    assert {"ip:10.0.60.16", "ip:193.0.14.129",
            "ip:240.64.131.129"} <= set(by_id)
    assert [n for n in t.nodes if n.label == "Link"] == []
    assert [n for n in t.nodes if n.label == "NetworkPath"] == []
    assert [n for n in t.nodes if n.label == "Trace"] == []


def test_atlas_streaming_ping_parses_into_metric():
    session = _FakeSession({"/measurements/5001/results/": []})
    t = AtlasConnector(
        session=session, stream_transport=[PING]).discover(
            _config(atlas_stream_seconds=30))
    by_id = {n.id: n for n in t.nodes}

    for addr in ("10.143.10.40", "193.0.14.129"):
        assert by_id[f"ip:{addr}"].label == "IPAddress"
    link = by_id["link:atlas:1001:10.143.10.40:193.0.14.129"]
    assert link.label == "Link"
    assert link.props["status"] == "up"
    mean = (9.1127 + 9.124182 + 9.13) / 3
    assert link.props["latencyMs"] == pytest.approx(mean)
    assert "not a single physical hop" in link.props["description"]
    metric = by_id["metric:atlas:1001:10.143.10.40:193.0.14.129"]
    assert metric.label == "Metric"
    assert "3 replies" in metric.props["description"]
    assert "min 9.1127 ms" in metric.props["description"]
    assert "max 9.13 ms" in metric.props["description"]
    path = by_id["path:atlas:1001:10.143.10.40:193.0.14.129"]
    assert path.label == "NetworkPath"
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("CONSISTS_OF", path.id, link.id) in rels
    assert ("GENERATES", link.id, metric.id) in rels


def test_atlas_stream_accepts_json_strings_and_bare_dicts():
    session = _FakeSession({"/measurements/5001/results/": []})
    ping_dict = PING[1]
    t = AtlasConnector(
        session=session,
        stream_transport=[json.dumps(PING), ping_dict]).discover(
            _config(atlas_stream_seconds=30))
    # Both messages describe the same ping; the link/metric/path
    # are deduplicated to one each.
    assert len([n for n in t.nodes if n.label == "Link"]) == 1
    assert len([n for n in t.nodes if n.label == "Metric"]) == 1
    assert len([n for n in t.nodes if n.label == "NetworkPath"]) == 1


def test_atlas_unparseable_results_are_skipped():
    bad = [
        "not json at all",  # handled by the stream path; REST below
        42,
        {"fw": 5120},  # no result list
        {"src_addr": "10.0.60.16", "dst_addr": "193.0.14.129",
         "result": []},  # empty result list
        {"src_addr": "not-an-ip", "dst_addr": "193.0.14.129",
         "result": [{"hop": 1, "result": [
             {"from": "240.64.131.129", "rtt": 1.0}]}]},
        {"src_addr": "10.0.60.16", "dst_addr": "193.0.14.129",
         "result": [{"hop": 1, "result": [
             {"from": "also-not-an-ip", "rtt": 1.0}]}]},
        {"src_addr": "10.0.60.16", "dst_addr": "193.0.14.129",
         "result": [{"hop": 1, "result": [
             {"from": "240.64.131.129", "rtt": "fast"}]},
                    {"hop": 2, "result": [
                        {"from": "100.100.4.20", "rtt": 2.0}]}]},
        TRACEROUTE,
    ]
    t = _rest_only({"/measurements/5001/results/": bad}
                   ).discover(_config())
    # Only the valid traceroute survives — and the run whose hop-1
    # RTT was non-numeric still parses (the RTT is dropped, the hop
    # is kept), so it contributes a second link/metric set.
    traces = [n for n in t.nodes if n.label == "Trace"]
    assert len(traces) == 2
    assert "link:atlas:5001:240.64.131.129:100.100.4.20" in {
        n.id for n in t.nodes}


def test_atlas_rest_parses_a_chunked_stream():
    """The REST body is parsed incrementally; 13-byte chunks end
    mid-element constantly, and the parse must still be exact."""
    session = _FakeSession({"/measurements/5001/results/": [TRACEROUTE]},
                           chunk_size=13)
    t = AtlasConnector(session=session).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert "link:atlas:5001:240.64.131.129:100.100.4.20" in by_id
    assert "trace:atlas:5001:1" in by_id


def test_atlas_max_results_bounds_rest_ingestion():
    runs = []
    for i in range(5):
        run = json.loads(json.dumps(TRACEROUTE))
        run["src_addr"] = f"10.0.60.{i + 1}"
        runs.append(run)
    t = _rest_only({"/measurements/5001/results/": runs}
                   ).discover(_config(atlas_max_results=2))
    assert len([n for n in t.nodes if n.label == "Trace"]) == 2


def test_atlas_rest_window_is_sent_as_iso_datetimes():
    session = _FakeSession({"/measurements/5001/results/": []})
    AtlasConnector(session=session).discover(
        _config(atlas_start="2026-12-09", atlas_stop="2026-12-10"))
    url, params = session.calls[0]
    assert "/measurements/5001/results/" in url
    assert params["format"] == "json"
    assert params["start"] == "2026-12-09T00:00:00"
    assert params["stop"] == "2026-12-10T00:00:00"


def test_atlas_bad_window_or_limits_are_clean_failures():
    session = _FakeSession({"/measurements/5001/results/": []})
    for kwargs in ({"atlas_start": "2026-12-10",
                    "atlas_stop": "2026-12-09"},  # start after stop
                   {"atlas_start": "2026-12-01",
                    "atlas_stop": "2026-12-10"},  # over 7 days
                   {"atlas_start": "yesterday"},  # unparseable
                   {"atlas_max_results": 0},
                   {"atlas_stream_seconds": -1},
                   {"atlas_ping_measurement": "not-a-number"}):
        try:
            AtlasConnector(session=session).discover(_config(**kwargs))
        except ConnectorError:
            pass
        else:  # pragma: no cover - the connector must raise
            raise AssertionError(f"expected ConnectorError for {kwargs}")


def test_atlas_rest_failure_is_a_clean_failure():
    session = _FakeSession({"/measurements/5001/results/": []},
                           status=500)
    try:
        AtlasConnector(session=session).discover(_config())
    except ConnectorError as exc:
        assert "5001" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_atlas_missing_websocket_library_is_clean(monkeypatch):
    monkeypatch.setitem(sys.modules, "websocket", None)
    session = _FakeSession({"/measurements/5001/results/": []})
    try:
        AtlasConnector(session=session).discover(
            _config(atlas_stream_seconds=30))
    except ConnectorError as exc:
        assert "websocket-client" in str(exc)
        assert "ris-live" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_atlas_export_conforms():
    session = _FakeSession({"/measurements/5001/results/": [TRACEROUTE]})
    t = AtlasConnector(session=session, stream_transport=[PING]
                       ).discover(_config(atlas_stream_seconds=30))
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes)
    assert conforms, text
    # Every hop IP in the export is a real IP address.
    for node in t.nodes:
        if node.label == "IPAddress":
            ipaddress.ip_address(node.props["ipAddressValue"])


@pytest.mark.skipif(os.environ.get("ATLAS_LIVE_TEST") != "1",
                    reason="live test: set ATLAS_LIVE_TEST=1 to fetch "
                           "measurement 5001 results from RIPE Atlas")
def test_atlas_live_rest_fetch():
    """Live test (run once, not in CI): fetch the last 24h of
    measurement 5001 results and assert at least one real
    traceroute parses into IPAddress + Link + Metric + Trace and
    the exported graph passes SHACL."""
    t = AtlasConnector().discover(_config(atlas_stream_seconds=0))
    traces = [n for n in t.nodes if n.label == "Trace"]
    assert traces, "no traceroute runs parsed from measurement 5001"
    assert [n for n in t.nodes if n.label == "Link"]
    assert [n for n in t.nodes if n.label == "Metric"]
    for node in t.nodes:
        if node.label == "IPAddress":
            ipaddress.ip_address(node.props["ipAddressValue"])
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes)
    assert conforms, text


@pytest.mark.skipif(os.environ.get("ATLAS_LIVE_TEST") != "1",
                    reason="live test: set ATLAS_LIVE_TEST=1 to stream "
                           "measurement 1001 from RIPE Atlas for ~30s")
def test_atlas_live_stream():
    """Live test (run once, not in CI): stream measurement 1001 for
    ~30s and assert >=1 real ping result arrives and parses into a
    Metric."""
    session = _FakeSession({"/measurements/5001/results/": []})
    t = AtlasConnector(session=session).discover(
        _config(atlas_stream_seconds=30))
    metrics = [n for n in t.nodes if n.label == "Metric"]
    assert metrics, "no ping results arrived on the 1001 stream in 30s"
    assert [n for n in t.nodes if n.label == "Link"]
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes)
    assert conforms, text
