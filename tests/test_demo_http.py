"""Demo HTTP tests: the combined app (MCP over Streamable HTTP +
thin demo API) against the real sample datasets in memory.

No network, no container: the demo API is exercised with Starlette's
TestClient and the MCP endpoint with the MCP SDK's streamable-HTTP
client over httpx2's ASGI transport, both in-process.
"""

import asyncio
import json

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from kg_builder.config import Config
from kg_builder.demo_app import MAX_GRAPH_NODES, create_app
from kg_builder.loader import ensure_memory_loaded
from kg_builder.store import MemoryStore


def _app():
    cfg = Config(backend="memory",
                 connectors=["demo", "campus", "datacenter"])
    store = MemoryStore(cfg)
    ensure_memory_loaded(cfg, store)
    return create_app(store)


@pytest.fixture(scope="module")
def client():
    with TestClient(_app()) as c:
        yield c


def test_app_builds_with_both_surfaces():
    app = _app()
    paths = {getattr(r, "path", None) for r in app.routes}
    assert "/mcp" in paths
    assert "/api/health" in paths
    assert "/api/troubleshoot" in paths
    assert "/api/blast-radius" in paths
    assert "/api/graph" in paths


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_root_is_a_landing_page_not_a_404(client):
    # The bare service URL is the first thing a visitor tries; it
    # used to 404 because the app had no root route.
    resp = client.get("/")
    assert resp.status_code == 200
    assert "demo.html" in resp.text
    assert "/api/health" in resp.text
    assert "/mcp" in resp.text


def test_blast_radius(client):
    out = client.get("/api/blast-radius",
                     params={"id": "link:dx-ash-10g"}).json()
    assert out["node"] == "link:dx-ash-10g"
    assert "svc:checkout" in out["services"]
    assert "app:payment-api" in out["things"]


def test_blast_radius_requires_id(client):
    resp = client.get("/api/blast-radius")
    assert resp.status_code == 400
    assert "id" in resp.json()["error"]


def test_troubleshoot(client):
    resp = client.post("/api/troubleshoot",
                       json={"symptom": "checkout latency"})
    assert resp.status_code == 200
    out = resp.json()
    assert out["service"] == "svc:checkout"
    assert any("dx-ash-10g" in h for h in out["hypotheses"])
    assert "er-ash-10g" in out["recommended_action"]


def test_troubleshoot_requires_symptom(client):
    assert client.post("/api/troubleshoot", json={}).status_code == 400
    assert client.post("/api/troubleshoot",
                       json={"symptom": "  "}).status_code == 400
    assert client.post("/api/troubleshoot",
                       json={"symptom": 42}).status_code == 400


def test_graph(client):
    out = client.get("/api/graph").json()
    assert out["node_count"] > 0
    assert out["relationship_count"] > 0
    assert len(out["nodes"]) <= MAX_GRAPH_NODES
    assert len(out["nodes"]) == out["node_count"]  # datasets are tiny
    assert out["truncated"] is False
    ids = {n["id"] for n in out["nodes"]}
    assert "link:dx-ash-10g" in ids
    assert "svc:checkout" in ids
    assert all("type" in r and "from" in r and "to" in r
               for r in out["relationships"])
    assert any(r["type"] == "DEPENDS_ON"
               for r in out["relationships"])


def test_cors_allows_pages_origin(client):
    resp = client.get(
        "/api/health",
        headers={"Origin": "https://sangeeth-talluri.github.io"},
    )
    assert resp.headers["access-control-allow-origin"] == \
        "https://sangeeth-talluri.github.io"
    preflight = client.options(
        "/api/troubleshoot",
        headers={
            "Origin": "https://sangeeth-talluri.github.io",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight.status_code == 200


def test_mcp_over_http():
    """initialize + tools/call over Streamable HTTP, via the SDK client."""
    app = _app()

    async def run():
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            http_client = httpx2.AsyncClient(
                transport=transport, base_url="http://testserver")
            async with streamable_http_client(
                    "http://testserver/mcp",
                    http_client=http_client) as (read, write), \
                    ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {t.name for t in tools.tools} == {
                    "blast_radius", "bridge_path", "bgp_flaps", "spof",
                    "what_changed", "troubleshoot", "verify_failover",
                    "change_impact"}
                result = await session.call_tool("spof", {})
                assert not result.is_error
                sites = [json.loads(c.text)["site"]
                         for c in result.content]
                assert "site:Branch201" in sites
                result = await session.call_tool(
                    "blast_radius", {"node_id": "link:dx-ash-10g"})
                assert not result.is_error
                out = json.loads(result.content[0].text)
                assert "svc:checkout" in out["services"]

    asyncio.run(run())
