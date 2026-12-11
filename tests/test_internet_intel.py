"""Internet-intel connector tests, against fake transports.

The fake session answers the three sources' endpoints with canned
payloads modeled on the live responses fetched 2026-12-10 (see the
connector docstring for the corrections to the research report's
samples: the IX has no net_set of its own, disco has no asn filter).
The live test at the bottom is skipped unless
INTERNET_INTEL_LIVE_TEST=1.
"""

import os

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.internet_intel import InternetIntelConnector
from kg_builder.export import export_topology

# PeeringDB IX 1, live shape (2026-12-10): the IX object has a
# name/city/country but NO net_set — membership comes from netixlan.
PDB_IX = {"data": [{"id": 1, "name": "Equinix Ashburn",
                    "name_long": "Equinix Internet Exchange Ashburn",
                    "city": "Ashburn", "country": "US",
                    "org": {"id": 2, "name": "Equinix, Inc."}}]}

PDB_NETIXLAN = {"data": [
    {"id": 1821, "net_id": 510, "ix_id": 1, "asn": 33419,
     "ipaddr4": "206.126.236.11", "operational": True},
    {"id": 1898, "net_id": 530, "ix_id": 1, "asn": 5462,
     "ipaddr4": "206.126.236.231", "operational": True},
    {"id": 2290, "net_id": 690, "ix_id": 1, "asn": 2497,
     "ipaddr4": "206.126.236.23", "operational": True},
    {"id": 3001, "net_id": 433, "ix_id": 1, "asn": 15169,
     "ipaddr4": "206.126.236.100", "operational": True},
    # Unparseable rows are skipped, never invented.
    {"id": 3002, "net_id": 999, "ix_id": 1, "asn": "not-an-asn"},
    {"id": 3003, "net_id": 998, "ix_id": 1},
]}

PDB_NET = {"data": [{"id": 433, "name": "Google LLC", "asn": 15169}]}

# CAIDA AS Rank, live shape (2026-12-10): rank 1629, cone 20 ASNs.
ASRANK = {"data": {"asn": {"asn": "15169", "asnName": "GOOGLE",
                           "rank": 1629,
                           "cone": {"numberAsns": 20}}}}

# IHR hegemony, live shape (2026-12-10): one row per origin AS at a
# timebin. The older timebin carries a huge hege that must be
# ignored — only the latest timebin counts.
IHR_HEGEMONY = {"count": 8, "next": None, "previous": None, "results": [
    {"timebin": "2026-12-10T17:45:00Z", "originasn": 1111,
     "asn": 15169, "hege": 999.0, "af": 4,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "STALE - Stale Networks, ZZ"},
    {"timebin": "2026-12-10T18:00:00Z", "originasn": 45566,
     "asn": 15169, "hege": 1.0, "af": 6,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "GSPL-AS-AP - Google Singapore Pte. Ltd., SG"},
    {"timebin": "2026-12-10T18:00:00Z", "originasn": 139190,
     "asn": 15169, "hege": 1.0, "af": 6,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "GOOGLE-AS-AP - Google Asia Pacific Pte. Ltd., SG"},
    {"timebin": "2026-12-10T18:00:00Z", "originasn": 396178,
     "asn": 15169, "hege": 1.0, "af": 4,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "G-CLOUD-AGENT-TRAFFIC - Google LLC, US"},
    {"timebin": "2026-12-10T18:00:00Z", "originasn": 394089,
     "asn": 15169, "hege": 1.0, "af": 4,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "GCP-ENTERPRISE-USER-TRAFFIC - Google LLC, US"},
    {"timebin": "2026-12-10T18:00:00Z", "originasn": 36411,
     "asn": 15169, "hege": 1.0, "af": 4,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "GEN-AS2 - Google LLC, US"},
    {"timebin": "2026-12-10T18:00:00Z", "originasn": 1234,
     "asn": 15169, "hege": 0.5, "af": 4,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "HALF - Half Networks, ZZ"},
    {"timebin": "2026-12-10T18:00:00Z", "originasn": 9999,
     "asn": 15169, "hege": 0.0079, "af": 4,
     "asn_name": "GOOGLE - Google LLC, US",
     "originasn_name": "TINY - Tiny Networks, ZZ"},
]}

# IHR disco event, OpenAPI shape (DiscoEventsDTO): a real event's
# fields, with a live-shape id/streamname. The live disco dataset
# is stale (latest event 2025-01-17), so this mapping is covered
# here by fakes, not by the live test.
IHR_DISCO = {"count": 1, "next": None, "previous": None, "results": [
    {"id": 130597, "streamtype": "asn", "streamname": "15169",
     "starttime": "2026-12-10T10:00:00Z",
     "endtime": "2026-12-10T10:00:00Z", "avglevel": 42.0,
     "nbdiscoprobes": 12, "totalprobes": 150, "ongoing": False,
     "discoprobes": None},
]}

IHR_DISCO_EMPTY = {"count": 0, "next": None, "previous": None,
                   "results": []}


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeSession:
    """Fake internet-intel session: URL substring -> payload, with
    `fail` a set of substrings that answer HTTP 500."""

    def __init__(self, payloads, fail=frozenset()):
        self._payloads = payloads
        self._fail = fail
        self.calls = []

    def _answer(self, url, payload=None):
        self.calls.append(url)
        for needle in self._fail:
            if needle in url:
                return _FakeResponse({}, status=500)
        for needle, data in self._payloads.items():
            if needle in url:
                return _FakeResponse(data)
        return _FakeResponse({}, status=404)

    def get(self, url, params=None, timeout=None):
        return self._answer(url)

    def post(self, url, json=None, timeout=None):
        return self._answer(url, json)


def _full_payloads(**overrides):
    payloads = {
        "/api/ix/1": PDB_IX,
        "/api/netixlan": PDB_NETIXLAN,
        "/api/net": PDB_NET,
        "asrank.caida.org": ASRANK,
        "/hegemony/": IHR_HEGEMONY,
        "/disco/events/": IHR_DISCO,
    }
    payloads.update(overrides)
    return payloads


def _config(**overrides):
    kwargs = {"internet_intel_asn": "15169", "internet_intel_ix": "1",
              "internet_intel_max_members": 200}
    kwargs.update(overrides)
    return Config(**kwargs)


def _discover(payloads=None, fail=frozenset(), **config_overrides):
    session = _FakeSession(payloads if payloads is not None
                           else _full_payloads(), fail=fail)
    connector = InternetIntelConnector(session=session)
    return connector, connector.discover(_config(**config_overrides))


def test_peeringdb_maps_ix_members_and_rels():
    _, t = _discover()
    by_id = {n.id: n for n in t.nodes}

    ix = by_id["ix:peeringdb-1"]
    assert ix.label == "InternetExchange"
    assert ix.props["name"] == "Equinix Ashburn"
    assert "Ashburn, US" in ix.props["description"]
    assert ix.props["discoverySource"] == "PeeringDB"

    # Every netixlan member becomes an AutonomousSystem with its
    # ASN and a peersAt rel; the two unparseable rows are skipped.
    for asn in (33419, 5462, 2497, 15169):
        node = by_id[f"as:{asn}"]
        assert node.label == "AutonomousSystem"
        assert node.props["asn"] == asn
    assert "as:not-an-asn" not in by_id
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    for asn in (33419, 5462, 2497, 15169):
        assert ("PEERS_AT", f"as:{asn}", "ix:peeringdb-1") in rels
    # Members are known only by ASN — no invented names.
    assert "name" not in by_id["as:33419"].props
    # The configured ASN is named from /api/net.
    assert by_id["as:15169"].props["name"] == "Google LLC"


def test_asrank_enriches_rank_cone_and_name_fallback():
    _, t = _discover()
    target = {n.id: n for n in t.nodes}["as:15169"]
    assert target.props["rank"] == 1629
    assert target.props["cone"] == 20

    # PeeringDB /api/net fails: AS Rank's asnName still names it.
    payloads = _full_payloads()
    session = _FakeSession(payloads)
    orig_get = session.get

    def _get(url, params=None, timeout=None):
        if url.endswith("/api/net"):
            return _FakeResponse({}, status=500)
        return orig_get(url, params=params, timeout=timeout)

    session.get = _get
    connector = InternetIntelConnector(session=session)
    t3 = connector.discover(_config())
    assert {n.id: n for n in t3.nodes}["as:15169"].props["name"] == "GOOGLE"
    assert {n.id: n for n in t3.nodes}["as:15169"].props["rank"] == 1629


def test_ihr_hegemony_keeps_latest_timebin_top_five():
    _, t = _discover()
    by_id = {n.id: n for n in t.nodes}
    metrics = [n for n in t.nodes if n.label == "Metric"]
    # Five origins at hege 1.0 at the latest timebin (ties broken
    # by origin ASN ascending); the 0.5 / 0.0079 origins and the
    # stale timebin's hege-999 row are all left out.
    assert {n.id for n in metrics} == {
        f"metric:ihr-hegemony-15169-{origin}"
        for origin in (36411, 45566, 139190, 394089, 396178)}
    assert "metric:ihr-hegemony-15169-1111" not in by_id
    assert "metric:ihr-hegemony-15169-1234" not in by_id
    metric = by_id["metric:ihr-hegemony-15169-45566"]
    assert "hegemony 1.0" in metric.props["description"]
    assert "GSPL-AS-AP" in metric.props["description"]
    assert "2026-12-10T18:00:00Z" in metric.props["description"]
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    for origin in (36411, 45566, 139190, 394089, 396178):
        assert ("GENERATES", "as:15169",
                f"metric:ihr-hegemony-15169-{origin}") in rels


def test_ihr_disco_event_maps_to_alert():
    _, t = _discover()
    by_id = {n.id: n for n in t.nodes}
    alert = by_id["alert:ihr-disco-130597"]
    assert alert.label == "Alert"
    assert alert.props["name"] == (
        "IHR disconnection event 130597 in AS15169")
    assert "12 of 150" in alert.props["description"]
    assert "avglevel 42.0" in alert.props["description"]
    assert "2026-12-10T10:00:00Z" in alert.props["description"]
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("MONITORS", "alert:ihr-disco-130597", "as:15169") in rels


def test_empty_disco_result_is_not_a_failure():
    _, t = _discover(_full_payloads(**{"/disco/events/":
                                       IHR_DISCO_EMPTY}))
    assert [n for n in t.nodes if n.label == "Alert"] == []
    assert [n for n in t.nodes if n.label == "Metric"]


def test_member_list_bound_is_respected():
    rows = [{"id": i, "net_id": i, "ix_id": 1, "asn": 10000 + i}
            for i in range(250)]
    _, t = _discover(_full_payloads(**{"/api/netixlan": {"data": rows}}),
                     internet_intel_max_members=200)
    members = [n for n in t.nodes
               if n.label == "AutonomousSystem"
               and n.id != "as:15169"]
    assert len(members) == 200
    assert len([r for r in t.rels if r.type == "PEERS_AT"]) == 200


@pytest.mark.parametrize("fail_needle,source,missing", [
    ("/api/ix/", "peeringdb", "ix:peeringdb-1"),
    ("asrank.caida.org", "asrank", None),
    ("/hegemony/", "ihr", None),
])
def test_single_source_failing_still_yields_the_others(fail_needle,
                                                       source, missing):
    connector, t = _discover(fail=frozenset({fail_needle}))
    assert t.nodes, "a single source failure must not empty the graph"
    assert set(connector.last_failures) == {source}
    if missing:
        assert missing not in {n.id for n in t.nodes}
    if fail_needle == "asrank.caida.org":
        target = {n.id: n for n in t.nodes}["as:15169"]
        assert "rank" not in target.props
        assert "cone" not in target.props
        assert "ix:peeringdb-1" in {n.id for n in t.nodes}
        assert [n for n in t.nodes if n.label == "Metric"]
    if fail_needle == "/hegemony/":
        assert [n for n in t.nodes if n.label == "Metric"] == []
        assert "ix:peeringdb-1" in {n.id for n in t.nodes}
        assert {n.id: n for n in t.nodes}[
            "as:15169"].props["rank"] == 1629


def test_all_three_sources_failing_raises():
    connector = InternetIntelConnector(
        session=_FakeSession(
            _full_payloads(),
            fail=frozenset({"/api/ix/", "asrank.caida.org",
                            "/hegemony/", "/disco/events/"})))
    # PeeringDB fails on /api/ix/; AS Rank fails; IHR fails on both
    # its endpoints — every source records a failure.
    try:
        connector.discover(_config())
    except ConnectorError as exc:
        assert "peeringdb" in str(exc)
        assert "asrank" in str(exc)
        assert "ihr" in str(exc)
        assert set(connector.last_failures) == {
            "peeringdb", "asrank", "ihr"}
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_bad_config_is_a_clean_failure():
    for kwargs in ({"internet_intel_asn": "not-an-asn"},
                   {"internet_intel_asn": ""},
                   {"internet_intel_ix": "not-an-id"},
                   {"internet_intel_max_members": 0},
                   {"internet_intel_max_members": -5}):
        connector = InternetIntelConnector(
            session=_FakeSession(_full_payloads()))
        try:
            connector.discover(_config(**kwargs))
        except ConnectorError:
            pass
        else:  # pragma: no cover - the connector must raise
            raise AssertionError(f"expected ConnectorError for {kwargs}")


def test_internet_intel_export_conforms():
    _, t = _discover()
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes)
    assert conforms, text
    # Every AutonomousSystem in the export carries its ASN, and
    # the target AS carries the AS Rank rank and cone.
    for node in t.nodes:
        if node.label == "AutonomousSystem":
            assert isinstance(node.props["asn"], int)
    target = {n.id: n for n in t.nodes}["as:15169"]
    assert target.props["rank"] == 1629
    assert target.props["cone"] == 20


@pytest.mark.skipif(os.environ.get("INTERNET_INTEL_LIVE_TEST") != "1",
                    reason="live test: set INTERNET_INTEL_LIVE_TEST=1 "
                           "to fetch PeeringDB + AS Rank + IHR for "
                           "AS15169 from the live Internet")
def test_internet_intel_live():
    """Live test (run once, not in CI): for fixed ASN 15169 and IX
    1, all three sources return real data that parses into the KG
    and passes SHACL. Disco asserts nothing — the live disco
    dataset is stale (latest event 2025-01-17), so zero events for
    AS15169 in the last 24h is a valid empty result."""
    connector = InternetIntelConnector()
    t = connector.discover(_config())
    assert not connector.last_failures, connector.last_failures
    by_id = {n.id: n for n in t.nodes}
    ix = by_id["ix:peeringdb-1"]
    assert ix.label == "InternetExchange"
    assert ix.props["name"] == "Equinix Ashburn"
    target = by_id["as:15169"]
    assert target.label == "AutonomousSystem"
    assert target.props["asn"] == 15169
    assert isinstance(target.props.get("rank"), int)
    assert target.props["rank"] >= 1
    assert isinstance(target.props.get("cone"), int)
    assert target.props["cone"] >= 0
    assert target.props.get("name")
    members = [n for n in t.nodes
               if n.label == "AutonomousSystem" and n.id != "as:15169"]
    assert members, "no IX members parsed from PeeringDB"
    assert len(members) <= 200
    metrics = [n for n in t.nodes if n.label == "Metric"]
    assert metrics, "no IHR hegemony metrics parsed"
    assert len(metrics) <= 5
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes)
    assert conforms, text
