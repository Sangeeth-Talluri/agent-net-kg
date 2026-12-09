"""File connector tests: a JSON topology file becomes a graph."""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.file import FileConnector
from kg_builder.export import export_topology


def test_file_connector_loads_fixture():
    topo = FileConnector().discover(
        Config(topology_file="tests/fixtures/canary-topology.json"))
    by_id = {n.id: n for n in topo.nodes}
    assert by_id["device:canary-rtr"].props["hostname"] == "canary-rtr"
    assert by_id["link:canary-uplink"].props["status"] == "degraded"
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert ("svc:CanaryService", "DEPENDS_ON", "app:canary-api") in rels
    assert ("device:canary-rtr", "DEPENDS_ON", "link:canary-uplink") in rels


def test_file_connector_export_conforms():
    topo = FileConnector().discover(
        Config(topology_file="tests/fixtures/canary-topology.json"))
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo), shacl_graph=shapes)
    assert conforms, text


def test_file_connector_rejects_bad_files(tmp_path):
    missing = tmp_path / "nope.json"
    with pytest.raises(ConnectorError, match="not found"):
        FileConnector().discover(Config(topology_file=str(missing)))
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ConnectorError, match="not valid JSON"):
        FileConnector().discover(Config(topology_file=str(bad)))
    incomplete = tmp_path / "incomplete.json"
    incomplete.write_text('{"nodes": [{"id": "x"}]}')
    with pytest.raises(ConnectorError, match="needs id and label"):
        FileConnector().discover(Config(topology_file=str(incomplete)))
    with pytest.raises(ConnectorError, match="KG_TOPOLOGY_FILE"):
        FileConnector().discover(Config())
