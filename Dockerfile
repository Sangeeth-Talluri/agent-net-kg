# kg-mcp server image: the agent-net-kg MCP server over stdio.
# Built by the llm-on-a-stick service (services/agent-net-kg/compose.yaml)
# and by anyone who wants to run the MCP server in a container.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY kg_builder/ ./kg_builder/
COPY agent/ ./agent/
RUN pip install --no-cache-dir -e ".[mcp]"
# The demo graph plus a canary topology file, when one is mounted.
ENV KG_BACKEND=memory KG_CONNECTORS=demo,file KG_TOPOLOGY_FILE=/canary/topology.json
ENTRYPOINT ["kg-mcp"]
