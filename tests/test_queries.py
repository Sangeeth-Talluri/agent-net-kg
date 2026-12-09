"""Query tests: each query function maps Cypher rows to plain dicts,
and the stale-node filter works on dates, not on the database.
"""

from kg_builder import queries as q
from tests.conftest import FakeStore


def test_blast_radius():
    store = FakeStore()
    store.rows = {
        "MATCH (n)-[:DEPENDS_ON": [
            {"thing": "app:payment-api", "labels": ["PaymentGateway"]},
            {"thing": "cloud:vpc-prod", "labels": ["VPC"]},
        ],
        "BusinessService)-[:DEPENDS_ON": [
            {"service": "svc:checkout"},
        ],
    }
    result = q.blast_radius(store, "link:dx-ash-10g")
    assert result["services"] == ["svc:checkout"]
    assert "app:payment-api" in result["things"]


def test_service_path():
    store = FakeStore()
    store.rows = {
        "nodes(p)": [
            {"path": ["app:checkout-api", "app:payment-api"]},
        ],
    }
    assert q.service_path(store, "app:checkout-api", "app:payment-api") == [
        "app:checkout-api",
        "app:payment-api",
    ]


def test_service_path_empty():
    store = FakeStore()
    assert q.service_path(store, "app:a", "app:b") == []


def test_bridge_path():
    store = FakeStore()
    store.rows = {
        "HAS_NETWORK_PATH": [
            {"element": "device:fw-101", "labels": ["Firewall"],
             "status": "up"},
            {"element": "link:dx-ash-10g",
             "labels": ["DirectConnect", "Link"], "status": "degraded"},
        ],
    }
    hops = q.bridge_path(store, "dep:checkout-payment")
    assert hops[1]["element"] == "link:dx-ash-10g"
    assert hops[1]["status"] == "degraded"


def test_single_points_of_failure():
    store = FakeStore()
    store.rows = {
        "USES_CIRCUIT": [{"site": "site:branch-9", "circuits": 1}],
    }
    assert q.single_points_of_failure(store) == [
        {"site": "site:branch-9", "circuits": 1}
    ]


def test_what_changed_and_bgp_flaps():
    store = FakeStore()
    store.rows = {
        "CAUSED_BY": [{"change": "change:dx-maint", "lastSeen": None}],
        "BGPPeer": [
            {"peer": "bgp:eqx-aws", "router": "device:eqx-router-01",
             "prefix": "prefix:aws-prod"},
        ],
    }
    assert q.what_changed(store, "incident:1") == [
        {"change": "change:dx-maint", "lastSeen": None}
    ]
    assert q.bgp_flaps(store)[0]["peer"] == "bgp:eqx-aws"


def test_stale_nodes_filters_by_date():
    store = FakeStore()
    store.rows = {
        "lastSeen IS NOT NULL": [
            {"id": "device:old", "lastSeen": "2026-11-01T09:00:00Z"},
            {"id": "device:new", "lastSeen": "2026-12-09T09:00:00Z"},
            {"id": "device:bad", "lastSeen": "not-a-date"},
        ],
    }
    stale = q.stale_nodes(store, days=7)
    assert [row["id"] for row in stale] == ["device:old"]


def test_agent_session():
    store = FakeStore()
    store.rows = {
        "HAS_HYPOTHESIS": [
            {"hypothesis": "hyp:bgp-flap", "evidence": ["ev:bgp-flap"],
             "rootCause": "root:dx-bgp"},
        ],
    }
    rows = q.agent_session(store, "session:01")
    assert rows[0]["rootCause"] == "root:dx-bgp"
