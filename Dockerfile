# agent-net-kg demo image: the MCP server over Streamable HTTP plus the
# thin demo API, served by uvicorn on $PORT (Render demo stack).
#
# Default entrypoint is the HTTP demo (see docker-entrypoint.sh). The MCP
# server over stdio is still available: set KG_TRANSPORT=stdio, which is
# what the llm-on-a-stick service does
# (llm-on-a-stick/services/agent-net-kg/compose.yaml) — that service is
# unaffected by this change.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY kg_builder/ ./kg_builder/
COPY agent/ ./agent/
COPY docker-entrypoint.sh ./
# The `http` extra adds uvicorn (the `mcp` extra already pulls Starlette).
RUN pip install --no-cache-dir -e ".[mcp,http]" \
    && chmod +x docker-entrypoint.sh
# Demo defaults: in-process memory backend, all three sample datasets.
# Render overrides $PORT itself; demo_app listens on 0.0.0.0:$PORT.
ENV KG_BACKEND=memory KG_CONNECTORS=demo,campus,datacenter KG_TRANSPORT=http
# The demo graph plus a canary topology file, when one is mounted.
# Only used when the file connector is enabled (e.g. by llm-on-a-stick).
ENV KG_TOPOLOGY_FILE=/canary/topology.json
EXPOSE 8000
ENTRYPOINT ["/app/docker-entrypoint.sh"]
