"""Demo HTTP deployment: MCP over Streamable HTTP + a thin demo API.

One uvicorn process serves both surfaces, so the Render demo container
needs a single web service:

- ``/mcp`` — the MCP server (``kg_builder.mcp_server.create_server``)
  over Streamable HTTP (``stateless_http=True``: no session affinity,
  which is what a single-instance free-tier host wants). This is the
  remote form of ``kg-mcp``; the stdio entrypoint is untouched.
- ``/api/*`` — a thin read-only JSON API over the same in-process
  graph, for the GitHub Pages demo front-end: health, troubleshoot,
  blast-radius, and the graph itself.

The demo runs the rule-based agent only — no LLM key is needed or
read — on the memory backend with the three sample datasets
(``KG_BACKEND=memory KG_CONNECTORS=demo,campus,datacenter`` by
default; both overridable from the environment).

Run it locally::

    KG_BACKEND=memory KG_CONNECTORS=demo,campus,datacenter \\
        PORT=8000 python -m kg_builder.demo_app
    # or, once installed: kg-demo
    # or via the MCP entrypoint: kg-mcp --http

Needs the ``http`` extra (uvicorn)::

    pip install -e ".[http]"
"""

from __future__ import annotations

import json
import os
import sys

from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from agent.troubleshoot import troubleshoot as _troubleshoot

from . import queries as q
from .config import Config
from .loader import ensure_memory_loaded
from .mcp_server import create_server
from .store import GraphStore, get_store

# The demo front-end lives on GitHub Pages; localhost is for local
# testing. Nothing else may call the API from a browser.
ALLOWED_ORIGIN_REGEX = (
    r"https://sangeeth-talluri\.github\.io"
    r"|http://localhost(:\d+)?"
    r"|http://127\.0\.0\.1(:\d+)?"
)

# The sample datasets are tiny (hundreds of nodes), but cap the
# response defensively so a bigger graph can never flood the client.
MAX_GRAPH_NODES = 2000
MAX_GRAPH_RELS = 5000


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def create_demo_app(store: GraphStore) -> Starlette:
    """The thin demo API as a Starlette app (no MCP routes)."""

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def index(request: Request) -> HTMLResponse:
        # The bare service URL used to 404 — the first thing a visitor
        # tries. Give them a landing page instead: where the demo lives
        # and what this service exposes.
        return HTMLResponse(
            "<!doctype html><title>agent-net-kg demo</title>"
            "<h1>agent-net-kg demo</h1>"
            "<p>The interactive demo lives on GitHub Pages:</p>"
            "<p><a href=\"https://sangeeth-talluri.github.io/agent-net-kg/demo.html\">"
            "sangeeth-talluri.github.io/agent-net-kg/demo.html</a></p>"
            "<p>This service exposes the MCP server and the demo API:</p>"
            "<ul>"
            "<li><a href=\"/api/health\">/api/health</a></li>"
            "<li><code>POST /mcp</code> — MCP over Streamable HTTP</li>"
            "<li><code>POST /api/troubleshoot</code></li>"
            "<li><code>GET /api/blast-radius?id=link:dx-ash-10g</code></li>"
            "<li><a href=\"/api/graph\">/api/graph</a></li>"
            "</ul>"
            "<p><a href=\"https://github.com/Sangeeth-Talluri/agent-net-kg\">"
            "github.com/Sangeeth-Talluri/agent-net-kg</a></p>")

    async def troubleshoot_endpoint(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return _error("request body must be JSON with a 'symptom' string")
        if not isinstance(body, dict):
            return _error("request body must be a JSON object")
        symptom = body.get("symptom")
        if not isinstance(symptom, str) or not symptom.strip():
            return _error("JSON body must include a non-empty 'symptom' string")
        # Rule-based agent only: troubleshoot() never calls an LLM.
        return JSONResponse(_troubleshoot(store, symptom.strip()))

    async def blast_radius_endpoint(request: Request) -> JSONResponse:
        node_id = request.query_params.get("id")
        if not node_id:
            return _error("query parameter 'id' is required, "
                          "e.g. /api/blast-radius?id=link:dx-ash-10g")
        return JSONResponse(q.blast_radius(store, node_id))

    async def graph_endpoint(request: Request) -> JSONResponse:
        nodes = getattr(store, "nodes", None)
        rels = getattr(store, "rels", None)
        if nodes is None or rels is None:
            # Only the memory backend exposes its graph in-process.
            return _error(
                "/api/graph needs the memory backend "
                "(KG_BACKEND=memory)",
                status=501,
            )
        node_list = list(nodes.values())
        rel_list = list(rels)
        truncated = (
            len(node_list) > MAX_GRAPH_NODES or len(rel_list) > MAX_GRAPH_RELS
        )
        payload_nodes = [
            {
                "id": node_id,
                "labels": node.get("labels", []),
                "status": node.get("props", {}).get("status"),
                **({"name": node["props"]["name"]}
                   if "name" in node.get("props", {}) else {}),
            }
            for node_id, node in
            list(nodes.items())[:MAX_GRAPH_NODES]
        ]
        payload_rels = [
            {"type": rel["type"], "from": rel["start"], "to": rel["end"]}
            for rel in rel_list[:MAX_GRAPH_RELS]
        ]
        return JSONResponse({
            "nodes": payload_nodes,
            "relationships": payload_rels,
            "node_count": len(node_list),
            "relationship_count": len(rel_list),
            "truncated": truncated,
        })

    return Starlette(routes=[
        Route("/", index, methods=["GET"]),
        Route("/api/health", health, methods=["GET"]),
        Route("/api/troubleshoot", troubleshoot_endpoint, methods=["POST"]),
        Route("/api/blast-radius", blast_radius_endpoint, methods=["GET"]),
        Route("/api/graph", graph_endpoint, methods=["GET"]),
    ])


def create_app(store: GraphStore) -> Starlette:
    """One app serving the MCP server and the demo API.

    The MCP app is the outer app (not a mount): its lifespan runs the
    Streamable HTTP session manager, and Starlette does not run the
    lifespan of a mounted sub-app, so mounting it would leave the
    session manager uninitialised and every ``/mcp`` request would
    fail. The demo routes are added to the same app, and CORS wraps
    both surfaces. ``host="0.0.0.0"`` matters: the SDK auto-enables
    DNS-rebinding protection only for localhost hosts, and a public
    demo must accept its public Host header (``<demo>.onrender.com``),
    not just 127.0.0.1.
    """
    server = create_server(store)
    app = server.streamable_http_app(
        stateless_http=True,
        host="0.0.0.0",
    )
    app.routes.extend(create_demo_app(store).routes)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=ALLOWED_ORIGIN_REGEX,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    return app


def create_app_from_env() -> Starlette:
    """Build the combined app from the environment.

    Demo defaults — memory backend, all three sample datasets — apply
    only when the matching env var is unset, so a deploy can still
    point the demo at a live backend with KG_BACKEND / KG_CONNECTORS.
    """
    backend = os.environ.get("KG_BACKEND", "memory")
    connectors = [
        c.strip()
        for c in os.environ.get(
            "KG_CONNECTORS", "demo,campus,datacenter").split(",")
        if c.strip()
    ]
    config = Config.from_env()
    config.backend = backend
    config.connectors = connectors
    store = get_store(config)
    ensure_memory_loaded(config, store)
    return create_app(store)


def serve_http(port: int | None = None) -> None:
    """Serve the combined app with uvicorn on $PORT (default 8000)."""
    try:
        import uvicorn
    except ImportError:
        print(
            "uvicorn is not installed: the HTTP demo needs the http extra:\n"
            "    pip install -e '.[http]'",
            file=sys.stderr,
        )
        raise SystemExit(2)
    if port is None:
        port = int(os.environ.get("PORT", "8000"))
    app = create_app_from_env()
    print(
        f"agent-net-kg demo HTTP server: http://0.0.0.0:{port} "
        "(/mcp + /api/*)",
        file=sys.stderr, flush=True,
    )
    uvicorn.run(app, host="0.0.0.0", port=port)


def main() -> None:
    serve_http()


if __name__ == "__main__":
    main()
