#!/bin/sh
# Entrypoint for the agent-net-kg image.
#
# Default (KG_TRANSPORT=http): serve the demo over HTTP — the MCP server
# over Streamable HTTP at /mcp plus the thin demo API (/api/*) via uvicorn
# on $PORT. This is what the Render demo service runs.
#
# KG_TRANSPORT=stdio: run the MCP server over stdio instead. The
# llm-on-a-stick service uses this (see
# llm-on-a-stick/services/agent-net-kg/compose.yaml); it is also how to
# run the plain MCP server in a container by hand:
#   docker run -e KG_TRANSPORT=stdio -i <image>
# Any extra arguments are passed through to the chosen command.
set -e
if [ "${KG_TRANSPORT:-http}" = "stdio" ]; then
  exec kg-mcp "$@"
else
  exec kg-demo "$@"
fi
