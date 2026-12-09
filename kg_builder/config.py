"""Configuration for agent-net-kg. Everything comes from the environment
so the same code runs on a laptop, in CI, and in production.

Required for a live run: a graph backend (FalkorDB by default, Neo4j
optional, or ``memory`` for a zero-dependency demo) and at least one
connector. The `demo` connector needs nothing.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Config:
    # Graph backend: "falkor" (default), "neo4j", or "memory" (no database)
    backend: str = "falkor"

    # FalkorDB
    falkor_host: str = "localhost"
    falkor_port: int = 6379
    falkor_graph: str = "agent-net-kg"

    # Neo4j
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "agent-net-kg"

    # Comma-separated connector names, e.g. "demo,meraki,aws"
    connectors: list[str] = field(default_factory=lambda: ["demo"])

    # Connector credentials (only the ones you enable are needed)
    meraki_api_key: str = ""
    meraki_org_id: str = ""
    dnac_host: str = ""
    dnac_username: str = ""
    dnac_password: str = ""
    aws_region: str = "us-east-1"
    azure_subscription_id: str = ""
    equinix_client_id: str = ""
    equinix_client_secret: str = ""
    servicenow_instance: str = ""
    servicenow_username: str = ""
    servicenow_password: str = ""
    netbox_url: str = ""
    netbox_token: str = ""
    netbox_site: str = ""
    snmp_community: str = "public"
    snmp_hosts: list[str] = field(default_factory=list)
    bgp_file: str = ""

    # Optional LLM reasoning (Replicate). The rule-based agent works
    # without this; with it, the agent also writes a natural-language
    # summary of the evidence.
    replicate_api_token: str = ""
    replicate_model: str = "meta/meta-llama-3-70b-instruct"

    @classmethod
    def from_env(cls) -> Config:
        connectors = [
            c.strip()
            for c in os.environ.get("KG_CONNECTORS", "demo").split(",")
            if c.strip()
        ]
        return cls(
            backend=os.environ.get("KG_BACKEND", "falkor"),
            falkor_host=os.environ.get("KG_FALKOR_HOST", "localhost"),
            falkor_port=int(os.environ.get("KG_FALKOR_PORT", "6379")),
            falkor_graph=os.environ.get("KG_FALKOR_GRAPH", "agent-net-kg"),
            neo4j_uri=os.environ.get("KG_NEO4J_URI", "bolt://localhost:7687"),
            neo4j_user=os.environ.get("KG_NEO4J_USER", "neo4j"),
            neo4j_password=os.environ.get("KG_NEO4J_PASSWORD", "agent-net-kg"),
            connectors=connectors,
            meraki_api_key=os.environ.get("MERAKI_API_KEY", ""),
            meraki_org_id=os.environ.get("MERAKI_ORG_ID", ""),
            dnac_host=os.environ.get("DNAC_HOST", ""),
            dnac_username=os.environ.get("DNAC_USERNAME", ""),
            dnac_password=os.environ.get("DNAC_PASSWORD", ""),
            aws_region=os.environ.get("AWS_REGION", "us-east-1"),
            azure_subscription_id=os.environ.get("AZURE_SUBSCRIPTION_ID", ""),
            equinix_client_id=os.environ.get("EQUINIX_CLIENT_ID", ""),
            equinix_client_secret=os.environ.get("EQUINIX_CLIENT_SECRET", ""),
            servicenow_instance=os.environ.get("SERVICENOW_INSTANCE", ""),
            servicenow_username=os.environ.get("SERVICENOW_USERNAME", ""),
            servicenow_password=os.environ.get("SERVICENOW_PASSWORD", ""),
            netbox_url=os.environ.get("NETBOX_URL", ""),
            netbox_token=os.environ.get("NETBOX_TOKEN", ""),
            netbox_site=os.environ.get("NETBOX_SITE", ""),
            snmp_community=os.environ.get("SNMP_COMMUNITY", "public"),
            snmp_hosts=[
                h.strip()
                for h in os.environ.get("KG_SNMP_HOSTS", "").split(",")
                if h.strip()
            ],
            bgp_file=os.environ.get("KG_BGP_FILE", ""),
            replicate_api_token=os.environ.get("REPLICATE_API_TOKEN", ""),
            replicate_model=os.environ.get(
                "REPLICATE_MODEL", "meta/meta-llama-3-70b-instruct"
            ),
        )
