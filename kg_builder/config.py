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
    # DNA Center often uses a self-signed certificate. Verification is
    # on by default; set DNAC_VERIFY_TLS=false only for a DNAC instance
    # you control, and only until it has a proper certificate.
    dnac_verify_tls: bool = True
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
    suzieq_url: str = ""
    suzieq_api_key: str = ""
    librenms_url: str = ""
    librenms_token: str = ""
    zabbix_url: str = ""
    zabbix_token: str = ""
    infoblox_url: str = ""
    infoblox_username: str = ""
    infoblox_password: str = ""
    infoblox_wapi_version: str = "2.12"
    infoblox_network_view: str = ""
    # Grid Masters often use a self-signed certificate. Verification
    # is on by default; set INFOBLOX_VERIFY_TLS=false only for a grid
    # you control, and only until it has a proper certificate.
    infoblox_verify_tls: bool = True
    # phpIPAM: API app id plus either the app's static token or a
    # read-only user's credentials to mint a session token. See
    # connectors/phpipam.py. Self-signed certs are common on
    # self-hosted instances; verification is on by default.
    phpipam_url: str = ""
    phpipam_app_id: str = ""
    phpipam_token: str = ""
    phpipam_username: str = ""
    phpipam_password: str = ""
    phpipam_verify_tls: bool = True
    f5_url: str = ""
    f5_username: str = ""
    f5_password: str = ""
    # BIG-IP management interfaces often use a self-signed
    # certificate. Verification is on by default; set
    # F5_VERIFY_TLS=false only for a BIG-IP you control, and only
    # until it has a proper certificate.
    f5_verify_tls: bool = True
    apic_url: str = ""
    apic_username: str = ""
    apic_password: str = ""
    # APIC controllers often use a self-signed certificate.
    # Verification is on by default; set APIC_VERIFY_TLS=false
    # only for an APIC you control, and only until it has a
    # proper certificate.
    apic_verify_tls: bool = True
    nsx_url: str = ""
    nsx_username: str = ""
    nsx_password: str = ""
    # Optional: read one domain's groups/policies instead of every
    # domain the manager lists. See connectors/nsx.py.
    nsx_domain: str = ""
    # NSX Managers often use a self-signed certificate.
    # Verification is on by default; set NSX_VERIFY_TLS=false
    # only for a manager you control, and only until it has a
    # proper certificate.
    nsx_verify_tls: bool = True
    vmanage_url: str = ""
    vmanage_username: str = ""
    vmanage_password: str = ""
    # vManage often uses a self-signed certificate. Verification
    # is on by default; set VMANAGE_VERIFY_TLS=false only for a
    # vManage you control, and only until it has a proper
    # certificate.
    vmanage_verify_tls: bool = True
    oxidized_url: str = ""
    # oxidized-web has no auth of its own; these are only for a
    # reverse proxy in front of it. See connectors/oxidized.py.
    oxidized_username: str = ""
    oxidized_password: str = ""
    # Config versions per device minted as ChangeEvents (0 = off).
    oxidized_version_limit: int = 20
    # A reverse proxy in front of oxidized-web may use a
    # self-signed certificate. Verification is on by default; set
    # OXIDIZED_VERIFY_TLS=false only for a proxy you control.
    oxidized_verify_tls: bool = True
    unifi_url: str = ""
    unifi_api_key: str = ""
    # Local UniFi consoles often use a self-signed certificate.
    # Verification is on by default; set UNIFI_VERIFY_TLS=false
    # only for a console you control, and only until it has a
    # proper certificate.
    unifi_verify_tls: bool = True
    # Aruba Central (Classic): regional API gateway base URL plus
    # either a pre-generated access token or client id/secret +
    # refresh token to mint one. See connectors/aruba_central.py.
    aruba_central_base_url: str = ""
    aruba_central_client_id: str = ""
    aruba_central_client_secret: str = ""
    aruba_central_access_token: str = ""
    aruba_central_refresh_token: str = ""
    panos_url: str = ""
    panos_api_key: str = ""
    panos_vsys: str = "vsys1"
    panos_api_version: str = "11.0"
    fortigate_url: str = ""
    fortigate_api_key: str = ""
    fortigate_vdom: str = "root"
    opnsense_url: str = ""
    opnsense_api_key: str = ""
    opnsense_api_secret: str = ""
    fmc_url: str = ""
    fmc_username: str = ""
    fmc_password: str = ""
    checkpoint_url: str = ""
    checkpoint_user: str = ""
    checkpoint_password: str = ""
    checkpoint_package: str = ""
    checkpoint_layer: str = "Network"
    pfsense_url: str = ""
    pfsense_api_key: str = ""
    # Juniper SRX via the Junos REST API (HTTPS :3443 by default;
    # the REST service must be enabled on the device). Read-only
    # user; SRXs often use a self-signed certificate, so
    # JUNIPER_SRX_VERIFY_TLS=false exists for a device you control.
    juniper_srx_url: str = ""
    juniper_srx_username: str = ""
    juniper_srx_password: str = ""
    juniper_srx_verify_tls: bool = True
    # Sophos Firewall SFOS 23 local REST API (Bearer API key from
    # Administration > API access; pre-23 has only the XML API).
    # SOPHOS_URL is the admin endpoint, e.g. https://fw:4444.
    sophos_url: str = ""
    sophos_api_key: str = ""
    sophos_verify_tls: bool = True
    # Kentik flow observability via the V5 Admin + Query APIs
    # (X-CH-Auth-Email + X-CH-Auth-API-Token headers). Base URL is
    # region-specific: US api.kentik.com, EU api.kentik.eu. The
    # top-flow query is bounded by window and row count (topx is
    # documented valid 1-40); interface fetching is one call per
    # device, bounded by KENTIK_MAX_DEVICES. See
    # connectors/kentik.py.
    kentik_api_url: str = "https://api.kentik.com/api/v5"
    kentik_auth_email: str = ""
    kentik_api_token: str = ""
    kentik_flow_window_seconds: int = 3600
    kentik_top_flows: int = 25
    kentik_max_devices: int = 200
    # SonicWall SonicOS REST API (Basic auth login; API module
    # disabled by default, one concurrent API session, config
    # mode never taken — see connectors/sonicwall.py).
    # SONICWALL_URL is the management endpoint, e.g.
    # https://fw:443.
    sonicwall_url: str = ""
    sonicwall_username: str = ""
    sonicwall_password: str = ""
    sonicwall_verify_tls: bool = True
    # ThousandEyes synthetic monitoring via API v7 (OAuth2
    # bearer token; alert/path overlay, not inventory). Results
    # pulling is bounded: window, max tests with results, max
    # result rows per test, max path-vis detail calls. See
    # connectors/thousandeyes.py.
    thousandeyes_api_url: str = "https://api.thousandeyes.com/v7"
    thousandeyes_api_token: str = ""
    thousandeyes_account_group_id: str = ""
    thousandeyes_window: str = "1h"
    thousandeyes_max_tests: int = 10
    thousandeyes_max_results: int = 50
    thousandeyes_max_path_details: int = 10
    # Cisco ISE via ERS (PAN) + MnT active sessions. ERS must be
    # enabled and the user needs the ERS Operator/Admin role.
    # ISE_MNT_URL points at a separate Monitoring node when the
    # PAN is dedicated (MnT does not run there); sessions are
    # bounded by ISE_MAX_SESSIONS (0 disables). See
    # connectors/ise.py. Admin certs are often self-signed;
    # verification is on by default.
    ise_url: str = ""
    ise_username: str = ""
    ise_password: str = ""
    ise_mnt_url: str = ""
    ise_max_sessions: int = 500
    ise_verify_tls: bool = True
    # Paessler PRTG via the HTTP API (/api/table.json). Auth is
    # an API token (apitoken) or username + passhash — the
    # passhash is password-equivalent and both ride in the query
    # string, so use HTTPS and a read-only user. The sensor pull
    # is bounded by PRTG_MAX_SENSORS (alarm-state sensors are
    # pulled separately so truncation cannot drop them). See
    # connectors/prtg.py. Core servers often use a self-signed
    # certificate; verification is on by default.
    prtg_url: str = ""
    prtg_api_token: str = ""
    prtg_username: str = ""
    prtg_passhash: str = ""
    prtg_max_sensors: int = 5000
    prtg_verify_tls: bool = True
    # RIPE RIS Live (keyless websocket). One RRC, bounded duration and
    # max UPDATEs — never the unbounded firehose.
    ris_live_rrc: str = "rrc00"
    ris_live_prefix: str = ""
    ris_live_peer: str = ""
    ris_live_duration: int = 60
    ris_live_max_updates: int = 200
    # RIPE Atlas (keyless REST + websocket). Default measurements
    # are the canonical always-on ones: 5001 traceroute to
    # k.root-servers.net, 1001 ping. ATLAS_START / ATLAS_STOP are
    # optional ISO dates/datetimes; default is the last 24h (the
    # results API refuses a window over 7 days). ATLAS_STREAM_SECONDS
    # 0 disables the live ping stream. ATLAS_MAX_RESULTS bounds how
    # many results are ingested from each half — never unbounded.
    atlas_measurement: str = "5001"
    atlas_ping_measurement: str = "1001"
    atlas_start: str = ""
    atlas_stop: str = ""
    atlas_stream_seconds: int = 30
    atlas_max_results: int = 100
    # Internet enrichment bundle (keyless): PeeringDB + CAIDA AS Rank
    # + IHR. INTERNET_INTEL_ASN is the ASN to enrich (default
    # Google's AS15169); INTERNET_INTEL_IX is the PeeringDB IX id
    # whose members are fetched (default 1, Equinix Ashburn).
    # INTERNET_INTEL_MAX_MEMBERS bounds the IX member list so a
    # huge IX cannot flood the graph.
    internet_intel_asn: str = "15169"
    internet_intel_ix: str = "1"
    internet_intel_max_members: int = 200
    infrahub_url: str = ""
    infrahub_api_token: str = ""
    infrahub_branch: str = "main"
    topology_file: str = ""
    backstage_url: str = ""
    backstage_token: str = ""
    service_graph_file: str = ""
    service_mapping_file: str = ""
    batfish_host: str = "localhost"
    batfish_network: str = "agent-net-kg"
    snmp_community: str = "public"
    snmp_hosts: list[str] = field(default_factory=list)
    bgp_file: str = ""

    # Optional LLM reasoning (Replicate or Gemini). The rule-based agent
    # works without this; with it, the agent also writes a
    # natural-language summary of the evidence. LLM_PROVIDER picks the
    # backend ("replicate" or "gemini", default "replicate").
    llm_provider: str = "replicate"
    replicate_api_token: str = ""
    replicate_model: str = "meta/meta-llama-3-70b-instruct"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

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
            dnac_verify_tls=os.environ.get(
                "DNAC_VERIFY_TLS", "true").lower() in ("1", "true", "yes"),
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
            suzieq_url=os.environ.get("SUZIEQ_URL", ""),
            suzieq_api_key=os.environ.get("SUZIEQ_API_KEY", ""),
            librenms_url=os.environ.get("LIBRENMS_URL", ""),
            librenms_token=os.environ.get("LIBRENMS_TOKEN", ""),
            zabbix_url=os.environ.get("ZABBIX_URL", ""),
            zabbix_token=os.environ.get("ZABBIX_TOKEN", ""),
            infoblox_url=os.environ.get("INFOBLOX_URL", ""),
            infoblox_username=os.environ.get(
                "INFOBLOX_USERNAME", ""),
            infoblox_password=os.environ.get(
                "INFOBLOX_PASSWORD", ""),
            infoblox_wapi_version=os.environ.get(
                "INFOBLOX_WAPI_VERSION", "2.12"),
            infoblox_network_view=os.environ.get(
                "INFOBLOX_NETWORK_VIEW", ""),
            infoblox_verify_tls=os.environ.get(
                "INFOBLOX_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            phpipam_url=os.environ.get("PHPIPAM_URL", ""),
            phpipam_app_id=os.environ.get("PHPIPAM_APP_ID", ""),
            phpipam_token=os.environ.get("PHPIPAM_TOKEN", ""),
            phpipam_username=os.environ.get("PHPIPAM_USERNAME", ""),
            phpipam_password=os.environ.get("PHPIPAM_PASSWORD", ""),
            phpipam_verify_tls=os.environ.get(
                "PHPIPAM_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            f5_url=os.environ.get("F5_URL", ""),
            f5_username=os.environ.get("F5_USERNAME", ""),
            f5_password=os.environ.get("F5_PASSWORD", ""),
            f5_verify_tls=os.environ.get(
                "F5_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            apic_url=os.environ.get("APIC_URL", ""),
            apic_username=os.environ.get("APIC_USERNAME", ""),
            apic_password=os.environ.get("APIC_PASSWORD", ""),
            apic_verify_tls=os.environ.get(
                "APIC_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            nsx_url=os.environ.get("NSX_URL", ""),
            nsx_username=os.environ.get("NSX_USERNAME", ""),
            nsx_password=os.environ.get("NSX_PASSWORD", ""),
            nsx_domain=os.environ.get("NSX_DOMAIN", ""),
            nsx_verify_tls=os.environ.get(
                "NSX_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            vmanage_url=os.environ.get("VMANAGE_URL", ""),
            vmanage_username=os.environ.get("VMANAGE_USERNAME", ""),
            vmanage_password=os.environ.get("VMANAGE_PASSWORD", ""),
            vmanage_verify_tls=os.environ.get(
                "VMANAGE_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            oxidized_url=os.environ.get("OXIDIZED_URL", ""),
            oxidized_username=os.environ.get(
                "OXIDIZED_USERNAME", ""),
            oxidized_password=os.environ.get(
                "OXIDIZED_PASSWORD", ""),
            oxidized_version_limit=int(os.environ.get(
                "OXIDIZED_VERSION_LIMIT", "20")),
            oxidized_verify_tls=os.environ.get(
                "OXIDIZED_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            unifi_url=os.environ.get("UNIFI_URL", ""),
            unifi_api_key=os.environ.get("UNIFI_API_KEY", ""),
            unifi_verify_tls=os.environ.get(
                "UNIFI_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            aruba_central_base_url=os.environ.get(
                "ARUBA_CENTRAL_BASE_URL", ""),
            aruba_central_client_id=os.environ.get(
                "ARUBA_CENTRAL_CLIENT_ID", ""),
            aruba_central_client_secret=os.environ.get(
                "ARUBA_CENTRAL_CLIENT_SECRET", ""),
            aruba_central_access_token=os.environ.get(
                "ARUBA_CENTRAL_ACCESS_TOKEN", ""),
            aruba_central_refresh_token=os.environ.get(
                "ARUBA_CENTRAL_REFRESH_TOKEN", ""),
            panos_url=os.environ.get("PANOS_URL", ""),
            panos_api_key=os.environ.get("PANOS_API_KEY", ""),
            panos_vsys=os.environ.get("PANOS_VSYS", "vsys1"),
            panos_api_version=os.environ.get("PANOS_API_VERSION", "11.0"),
            fortigate_url=os.environ.get("FORTIGATE_URL", ""),
            fortigate_api_key=os.environ.get("FORTIGATE_API_KEY", ""),
            fortigate_vdom=os.environ.get("FORTIGATE_VDOM", "root"),
            opnsense_url=os.environ.get("OPNSENSE_URL", ""),
            opnsense_api_key=os.environ.get("OPNSENSE_API_KEY", ""),
            opnsense_api_secret=os.environ.get("OPNSENSE_API_SECRET", ""),
            fmc_url=os.environ.get("FMC_URL", ""),
            fmc_username=os.environ.get("FMC_USERNAME", ""),
            fmc_password=os.environ.get("FMC_PASSWORD", ""),
            checkpoint_url=os.environ.get("CHECKPOINT_URL", ""),
            checkpoint_user=os.environ.get("CHECKPOINT_USER", ""),
            checkpoint_password=os.environ.get("CHECKPOINT_PASSWORD", ""),
            checkpoint_package=os.environ.get("CHECKPOINT_PACKAGE", ""),
            checkpoint_layer=os.environ.get("CHECKPOINT_LAYER", "Network"),
            pfsense_url=os.environ.get("PFSENSE_URL", ""),
            pfsense_api_key=os.environ.get("PFSENSE_API_KEY", ""),
            juniper_srx_url=os.environ.get("JUNIPER_SRX_URL", ""),
            juniper_srx_username=os.environ.get(
                "JUNIPER_SRX_USERNAME", ""),
            juniper_srx_password=os.environ.get(
                "JUNIPER_SRX_PASSWORD", ""),
            juniper_srx_verify_tls=os.environ.get(
                "JUNIPER_SRX_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            sophos_url=os.environ.get("SOPHOS_URL", ""),
            sophos_api_key=os.environ.get("SOPHOS_API_KEY", ""),
            sophos_verify_tls=os.environ.get(
                "SOPHOS_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            kentik_api_url=os.environ.get(
                "KENTIK_API_URL", "https://api.kentik.com/api/v5"),
            kentik_auth_email=os.environ.get(
                "KENTIK_AUTH_EMAIL", ""),
            kentik_api_token=os.environ.get(
                "KENTIK_API_TOKEN", ""),
            kentik_flow_window_seconds=int(os.environ.get(
                "KENTIK_FLOW_WINDOW_SECONDS", "3600")),
            kentik_top_flows=int(os.environ.get(
                "KENTIK_TOP_FLOWS", "25")),
            kentik_max_devices=int(os.environ.get(
                "KENTIK_MAX_DEVICES", "200")),
            sonicwall_url=os.environ.get("SONICWALL_URL", ""),
            sonicwall_username=os.environ.get(
                "SONICWALL_USERNAME", ""),
            sonicwall_password=os.environ.get(
                "SONICWALL_PASSWORD", ""),
            sonicwall_verify_tls=os.environ.get(
                "SONICWALL_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            thousandeyes_api_url=os.environ.get(
                "THOUSANDEYES_API_URL",
                "https://api.thousandeyes.com/v7"),
            thousandeyes_api_token=os.environ.get(
                "THOUSANDEYES_API_TOKEN", ""),
            thousandeyes_account_group_id=os.environ.get(
                "THOUSANDEYES_ACCOUNT_GROUP_ID", ""),
            thousandeyes_window=os.environ.get(
                "THOUSANDEYES_WINDOW", "1h"),
            thousandeyes_max_tests=int(os.environ.get(
                "THOUSANDEYES_MAX_TESTS", "10")),
            thousandeyes_max_results=int(os.environ.get(
                "THOUSANDEYES_MAX_RESULTS", "50")),
            thousandeyes_max_path_details=int(os.environ.get(
                "THOUSANDEYES_MAX_PATH_DETAILS", "10")),
            ise_url=os.environ.get("ISE_URL", ""),
            ise_username=os.environ.get("ISE_USERNAME", ""),
            ise_password=os.environ.get("ISE_PASSWORD", ""),
            ise_mnt_url=os.environ.get("ISE_MNT_URL", ""),
            ise_max_sessions=int(os.environ.get(
                "ISE_MAX_SESSIONS", "500")),
            ise_verify_tls=os.environ.get(
                "ISE_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            prtg_url=os.environ.get("PRTG_URL", ""),
            prtg_api_token=os.environ.get("PRTG_API_TOKEN", ""),
            prtg_username=os.environ.get("PRTG_USERNAME", ""),
            prtg_passhash=os.environ.get("PRTG_PASSHASH", ""),
            prtg_max_sensors=int(os.environ.get(
                "PRTG_MAX_SENSORS", "5000")),
            prtg_verify_tls=os.environ.get(
                "PRTG_VERIFY_TLS", "true").lower()
                in ("1", "true", "yes"),
            ris_live_rrc=os.environ.get("RIS_LIVE_RRC", "rrc00"),
            ris_live_prefix=os.environ.get("RIS_LIVE_PREFIX", ""),
            ris_live_peer=os.environ.get("RIS_LIVE_PEER", ""),
            ris_live_duration=int(os.environ.get("RIS_LIVE_DURATION",
                                                 "60")),
            ris_live_max_updates=int(os.environ.get(
                "RIS_LIVE_MAX_UPDATES", "200")),
            atlas_measurement=os.environ.get("ATLAS_MEASUREMENT",
                                             "5001"),
            atlas_ping_measurement=os.environ.get(
                "ATLAS_PING_MEASUREMENT", "1001"),
            atlas_start=os.environ.get("ATLAS_START", ""),
            atlas_stop=os.environ.get("ATLAS_STOP", ""),
            atlas_stream_seconds=int(os.environ.get(
                "ATLAS_STREAM_SECONDS", "30")),
            atlas_max_results=int(os.environ.get(
                "ATLAS_MAX_RESULTS", "100")),
            internet_intel_asn=os.environ.get(
                "INTERNET_INTEL_ASN", "15169"),
            internet_intel_ix=os.environ.get(
                "INTERNET_INTEL_IX", "1"),
            internet_intel_max_members=int(os.environ.get(
                "INTERNET_INTEL_MAX_MEMBERS", "200")),
            infrahub_url=os.environ.get("INFRAHUB_URL", ""),
            infrahub_api_token=os.environ.get("INFRAHUB_API_TOKEN", ""),
            infrahub_branch=os.environ.get("INFRAHUB_BRANCH", "main"),
            topology_file=os.environ.get("KG_TOPOLOGY_FILE", ""),
            backstage_url=os.environ.get("BACKSTAGE_URL", ""),
            backstage_token=os.environ.get("BACKSTAGE_TOKEN", ""),
            service_graph_file=os.environ.get("KG_SERVICE_GRAPH", ""),
            service_mapping_file=os.environ.get("KG_SERVICE_MAPPING", ""),
            batfish_host=os.environ.get("BATFISH_HOST", "localhost"),
            batfish_network=os.environ.get("BATFISH_NETWORK",
                                           "agent-net-kg"),
            snmp_community=os.environ.get("SNMP_COMMUNITY", "public"),
            snmp_hosts=[
                h.strip()
                for h in os.environ.get("KG_SNMP_HOSTS", "").split(",")
                if h.strip()
            ],
            bgp_file=os.environ.get("KG_BGP_FILE", ""),
            llm_provider=os.environ.get("LLM_PROVIDER", "replicate"),
            replicate_api_token=os.environ.get("REPLICATE_API_TOKEN", ""),
            replicate_model=os.environ.get(
                "REPLICATE_MODEL", "meta/meta-llama-3-70b-instruct"
            ),
            gemini_api_key=os.environ.get(
                "GEMINI_API_KEY", os.environ.get("GOOGLE_API_KEY", "")
            ),
            gemini_model=os.environ.get(
                "GEMINI_MODEL", "gemini-3.5-flash-lite"
            ),
        )
