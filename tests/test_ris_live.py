"""RIPE RIS Live connector tests, against a fake websocket.

The fake transport is a list of raw messages (JSON strings or
dicts) passed to the connector's constructor. The live test at the
bottom is skipped unless RIS_LIVE_TEST=1 — it subscribes to rrc00
for ~60s and asserts at least one real announcement parses.
"""

import json
import os
import sys

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.ris_live import RISLiveConnector
from kg_builder.export import export_topology

# Sample payload received live 2026-12-10 (research report,
# "First build 1"); community field omitted, it is not carried.
ANNOUNCEMENT = {
    "timestamp": 1796943370.4, "peer": "193.160.39.1",
    "peer_asn": 57821,
    "id": "193.160.39.1-01a2622bd8a00001", "host": "rrc00.ripe.net",
    "type": "UPDATE",
    "path": [57821, 12586, 3257, 6762, 8529, 43766, 210275],
    "origin": "IGP",
    "announcements": [{"next_hop": "193.160.39.1",
                       "prefixes": ["185.35.79.0/24"]}],
    "withdrawals": [],
}

WITHDRAWAL = {
    "timestamp": 1796943400.0, "peer": "193.160.39.1",
    "peer_asn": 57821, "id": "193.160.39.1-01a2622bd8a00002",
    "host": "rrc00.ripe.net", "type": "UPDATE",
    "path": [57821, 12586, 3257],
    "announcements": [],
    "withdrawals": ["185.35.79.0/24"],
}


def _config(**overrides):
    kwargs = {"ris_live_rrc": "rrc00", "ris_live_duration": 60,
              "ris_live_max_updates": 200}
    kwargs.update(overrides)
    return Config(**kwargs)


def test_ris_live_announcement_maps_peer_route_and_update():
    t = RISLiveConnector([ANNOUNCEMENT]).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    peer = by_id["bgppeer:193.160.39.1"]
    assert peer.label == "BGPPeer"
    assert peer.props["asn"] == 57821
    assert peer.props["status"] == "up"
    assert "rrc00" in peer.props["description"]

    route = by_id["route:ris:185.35.79.0/24"]
    assert route.label == "Route"
    assert route.props["destination"] == "185.35.79.0/24"
    assert route.props["nextHop"] == "193.160.39.1"

    update = by_id["bgpupdate:193.160.39.1-01a2622bd8a00001"]
    assert update.label == "BGPUpdate"
    assert update.props["type"] == "announce"
    assert update.props["timestamp"] == 1796943370.4
    assert update.props["asPath"] == "57821 12586 3257 6762 8529 43766 210275"
    assert update.props["prefixes"] == "185.35.79.0/24"
    assert update.props["nextHop"] == "193.160.39.1"
    assert all(n.props.get("discoverySource") == "RIPE RIS Live"
               for n in t.nodes)

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_BGP_PEER",
            "bgpupdate:193.160.39.1-01a2622bd8a00001",
            "bgppeer:193.160.39.1") in rels
    assert ("HAS_ROUTE",
            "bgpupdate:193.160.39.1-01a2622bd8a00001",
            "route:ris:185.35.79.0/24") in rels


def test_ris_live_announcement_accepts_json_string_messages():
    t = RISLiveConnector([json.dumps(ANNOUNCEMENT)]).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert "route:ris:185.35.79.0/24" in by_id
    assert by_id["bgpupdate:193.160.39.1-01a2622bd8a00001"].props[
        "type"] == "announce"


def test_ris_live_unwraps_ris_message_envelope_and_string_asn():
    """The live stream wraps UPDATEs in a ris_message envelope and
    sends peer_asn as a string — both confirmed live 2026-12-10
    (the research report's sample showed the bare inner UPDATE
    with an integer ASN)."""
    live_shape = {
        "type": "ris_message",
        "data": {
            "timestamp": 1796946004.05, "peer": "94.247.111.254",
            "peer_asn": "49673",
            "id": "94.247.111.254-01a2625408520001",
            "host": "rrc00.ripe.net", "type": "UPDATE",
            "path": [49673, 57976], "origin": "IGP",
            "announcements": [{"next_hop": "94.247.111.254",
                               "prefixes": ["5.42.164.0/24"]}],
            "withdrawals": [],
        },
    }
    t = RISLiveConnector([live_shape]).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    peer = by_id["bgppeer:94.247.111.254"]
    assert peer.props["asn"] == 49673
    assert isinstance(peer.props["asn"], int)
    update = by_id["bgpupdate:94.247.111.254-01a2625408520001"]
    assert update.props["type"] == "announce"
    assert update.props["asPath"] == "49673 57976"
    assert "route:ris:5.42.164.0/24" in by_id


def test_ris_live_withdrawal_has_update_but_no_route():
    t = RISLiveConnector([WITHDRAWAL]).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    update = by_id["bgpupdate:193.160.39.1-01a2622bd8a00002"]
    assert update.label == "BGPUpdate"
    assert update.props["type"] == "withdraw"
    assert update.props["prefixes"] == "185.35.79.0/24"
    assert "nextHop" not in update.props
    assert update.props["asPath"] == "57821 12586 3257"
    assert [n for n in t.nodes if n.label == "Route"] == []
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_BGP_PEER",
            "bgpupdate:193.160.39.1-01a2622bd8a00002",
            "bgppeer:193.160.39.1") in rels
    assert not [r for r in t.rels if r.type == "HAS_ROUTE"]


def test_ris_live_unparseable_updates_are_skipped():
    messages = [
        "not json at all",
        {"type": "ris_subscribe_ok", "data": {"host": "rrc00"}},
        {"type": "UPDATE", "peer": "193.160.39.1",
         "timestamp": 1796943370.4, "path": [57821],
         "announcements": [{"next_hop": "193.160.39.1",
                            "prefixes": ["185.35.79.0/24"]}],
         "withdrawals": []},  # no peer_asn
        {"type": "UPDATE", "peer": "193.160.39.1", "peer_asn": "AS57821",
         "timestamp": 1796943370.4, "path": [57821],
         "announcements": [{"next_hop": "193.160.39.1",
                            "prefixes": ["185.35.79.0/24"]}],
         "withdrawals": []},  # peer_asn is not a plain integer string
        {"type": "UPDATE", "peer": "193.160.39.1", "peer_asn": 57821,
         "timestamp": "yesterday", "path": [57821],
         "announcements": [{"next_hop": "193.160.39.1",
                            "prefixes": ["185.35.79.0/24"]}],
         "withdrawals": []},  # non-numeric timestamp
        {"type": "UPDATE", "peer": "193.160.39.1", "peer_asn": 57821,
         "timestamp": 1796943370.4, "path": [57821, "oops"],
         "announcements": [{"next_hop": "193.160.39.1",
                            "prefixes": ["185.35.79.0/24"]}],
         "withdrawals": []},  # malformed AS path
        {"type": "UPDATE", "peer": "193.160.39.1", "peer_asn": 57821,
         "timestamp": 1796943370.4, "path": [57821],
         "announcements": [], "withdrawals": []},  # nothing announced
        {"type": "UPDATE", "peer": "193.160.39.1", "peer_asn": 57821,
         "timestamp": 1796943370.4, "path": [57821],
         "announcements": [{"next_hop": "193.160.39.1",
                            "prefixes": ["not-a-prefix"]}],
         "withdrawals": []},  # prefix fails the shape check
        ANNOUNCEMENT,
    ]
    t = RISLiveConnector(messages).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    # Only the one valid announcement survives.
    assert [n.id for n in t.nodes if n.label == "BGPUpdate"] == [
        "bgpupdate:193.160.39.1-01a2622bd8a00001"]
    assert "route:ris:185.35.79.0/24" in by_id


def test_ris_live_mixed_announce_and_withdraw_in_one_update():
    both = dict(ANNOUNCEMENT)
    both["id"] = "193.160.39.1-01a2622bd8a00003"
    both["withdrawals"] = ["203.0.113.0/24"]
    t = RISLiveConnector([both]).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    update = by_id["bgpupdate:193.160.39.1-01a2622bd8a00003"]
    assert update.props["type"] == "announce"
    assert update.props["prefixes"] == (
        "185.35.79.0/24, 203.0.113.0/24")
    assert "route:ris:185.35.79.0/24" in by_id
    # A withdrawn prefix gets no Route node.
    assert "route:ris:203.0.113.0/24" not in by_id


def test_ris_live_max_updates_bounds_ingestion():
    messages = []
    for i in range(5):
        msg = dict(ANNOUNCEMENT)
        msg["id"] = f"193.160.39.1-0000000000000{i}"
        msg["announcements"] = [
            {"next_hop": "193.160.39.1",
             "prefixes": [f"185.35.{i}.0/24"]}]
        messages.append(msg)
    t = RISLiveConnector(messages).discover(
        _config(ris_live_max_updates=2))
    assert len([n for n in t.nodes if n.label == "BGPUpdate"]) == 2
    assert len([n for n in t.nodes if n.label == "Route"]) == 2
    # The peer is deduplicated across updates.
    assert len([n for n in t.nodes if n.label == "BGPPeer"]) == 1


def test_ris_live_subscribe_message_carries_filters():
    connector = RISLiveConnector([])
    sub = connector._subscribe(
        _config(ris_live_prefix="185.35.79.0/24",
                ris_live_peer="193.160.39.1"))
    assert sub == {"type": "ris_subscribe",
                   "data": {"host": "rrc00", "type": "UPDATE",
                            "require": "announcements",
                            "prefix": "185.35.79.0/24",
                            "peer": "193.160.39.1"}}
    sub = connector._subscribe(_config())
    assert sub == {"type": "ris_subscribe",
                   "data": {"host": "rrc00", "type": "UPDATE",
                            "require": "announcements"}}


def test_ris_live_ris_error_is_a_clean_failure():
    try:
        RISLiveConnector([{"type": "ris_error",
                           "data": "bad subscribe"}]).discover(_config())
    except ConnectorError as exc:
        assert "RIS Live" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_ris_live_bad_duration_or_max_updates():
    for kwargs in ({"ris_live_duration": 0},
                   {"ris_live_duration": -5},
                   {"ris_live_max_updates": 0}):
        try:
            RISLiveConnector([ANNOUNCEMENT]).discover(_config(**kwargs))
        except ConnectorError:
            pass
        else:  # pragma: no cover - the connector must raise
            raise AssertionError(f"expected ConnectorError for {kwargs}")


def test_ris_live_missing_websocket_library_is_clean(
        monkeypatch):
    monkeypatch.setitem(sys.modules, "websocket", None)
    try:
        RISLiveConnector().discover(_config())
    except ConnectorError as exc:
        assert "websocket-client" in str(exc)
        assert "ris-live" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_ris_live_export_conforms():
    t = RISLiveConnector([ANNOUNCEMENT, WITHDRAWAL]).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes)
    assert conforms, text


@pytest.mark.skipif(os.environ.get("RIS_LIVE_TEST") != "1",
                    reason="live test: set RIS_LIVE_TEST=1 to subscribe "
                           "to RIPE RIS Live for ~60s")
def test_ris_live_live_subscribe():
    """Live test (run once, not in CI): subscribe ~60s to rrc00 and
    assert >=1 real announcement parses into BGPPeer + Route and
    the exported graph passes SHACL."""
    t = RISLiveConnector().discover(
        _config(ris_live_duration=60, ris_live_max_updates=200))
    updates = [n for n in t.nodes if n.label == "BGPUpdate"]
    assert updates, "no BGP UPDATEs received in 60s on rrc00"
    announces = [n for n in updates
                 if n.props.get("type") == "announce"]
    assert announces, "no announcements among received UPDATEs"
    assert [n for n in t.nodes if n.label == "BGPPeer"]
    assert [n for n in t.nodes if n.label == "Route"]
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes)
    assert conforms, text
