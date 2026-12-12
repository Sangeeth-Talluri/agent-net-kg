# Connector map: network and firewall tools

The graph only earns its keep if it can read the systems you already
run. This is the map for that: every network and firewall tool in the
market that could feed the graph, what read-only API it exposes, what
telemetry that API gives us, and the order to build connectors in.

Scope is **read-only connectors only** — discovery and observed state,
never writes. Every connector here must run on a least-privilege
read-only credential.

Surveyed 2026-12-10. Provenance key, kept next to each claim:

- **[V]** vendor's own documentation (primary source)
- **[V-live]** verified live in a browser on 2026-12-10
- **[S]** secondary (community, integrator, comparison site, SDK docs)
- **[U]** could not verify — treat as unconfirmed

Prices are secondary unless marked [V], and may be stale.

Telemetry codes used in the tables: **D** devices · **I** interfaces ·
**P** firewall policies/rules · **Z** security zones · **V** VPN
tunnels · **N** NAT rules · **F** flows · **B** BGP sessions ·
**A** alerts · **C** config state · **IP** IP addresses/prefixes.
"—" means that tool's API does not provide it.

## Already shipped

18 connectors are built and in [`kg_builder/connectors/`](kg_builder/connectors/):
`demo`, `meraki`, `dna_center`, `aws`, `azure`, `equinix`,
`snmp_lldp`, `servicenow`, `bgp`, `netbox`, `campus`, `datacenter`,
`suzieq`, `librenms`, `infrahub`, `backstage`, `custom-kg`, `file`.
See the README's connector table for what each needs. Everything
below is *not* built yet — it is the map of what to build next.

## Live observability data

Separately from the firewall map, the repo now reads live public
network-observability streams — the first live-data connectors,
surveyed 2026-12-10 in
`../../research_notes/live-observability-data-20261210/report.md`
(not in this repo). **Built:** the `ris_live` connector subscribes
to RIPE RIS Live (`wss://ris-live.ripe.net/v1/ws/?client=agent-net-kg`,
keyless) for real-time BGP announcements/withdrawals from one route
collector, bounded by duration and a max UPDATE count. It adds the
`BGPUpdate` event class to the ontology and maps each UPDATE to its
`BGPPeer` and `Route`s. Live-tested 2026-12-10: 200 UPDATEs from
rrc00 in ~3s, parsed and SHACL-clean. Two shapes in the survey's
sample payload were wrong against the live stream and are corrected
in the connector: UPDATEs arrive wrapped in a `ris_message`
envelope, and `peer_asn` arrives as a string. **Built:** the
`atlas` connector reads RIPE Atlas public measurements — traceroute
results over REST (`https://atlas.ripe.net/api/v2/measurements/5001/results/`,
keyless) plus a live ping stream (`wss://atlas-stream.ripe.net/stream/`,
measurement 1001). Each hop's `from` IP becomes an `IPAddress`,
consecutive hops become `Link`s carrying the far hop's RTT as
`latencyMs` and as a `Metric`, and each run becomes a `Trace` on
the `NetworkPath` it measured. Live-tested 2026-12-10: 100
traceroute runs from measurement 5001 parsed into 614 IPs, 543
links, 441 metrics and 98 paths, SHACL-clean, and the 1001 ping
stream delivered 100 results in ~3s. Two shapes in the survey's
sample payload were wrong against the live data and are corrected
in the connector: each hop carries three replies (Paris
traceroute), not one, and real results carry extra fields
(`lts`, `endtime`, `size`, `paris_id`). A full 24h of measurement
5001 is hundreds of MB, so the REST fetch parses the response as
it streams and stops downloading once enough results are ingested.
No new ontology classes were needed. **Built:** the
`internet_intel` connector enriches one ASN from three keyless
public sources — PeeringDB (`https://www.peeringdb.com/api/ix/1`
and `/api/netixlan?ix_id=1`), CAIDA AS Rank (GraphQL
`https://api.asrank.caida.org/v2/graphql`), and IHR
(`https://ihr.iijlab.net/ihr/api/hegemony/` plus
`/disco/events/`, last 24h). The IX becomes an
`InternetExchange`, each member network an `AutonomousSystem`
linked by `peersAt`, AS Rank's rank and customer-cone size become
properties on the AS, IHR hegemony becomes a `Metric` (top 5
origins at the latest timebin), and a disco disconnection event
becomes an `Alert`. Live-tested 2026-12-10 for AS15169 / IX 1:
PeeringDB returned IX 1 (Equinix Ashburn) with 430 netixlan rows
(177 unique member ASNs), AS
Rank returned rank 1629 with cone 20, IHR returned current
hegemony — all parsed and SHACL-clean. Two shapes in the survey
were wrong against the live data and are corrected in the
connector: the IX object has no `net_set` of its own (membership
comes from `/api/netixlan`, whose rows carry no network name),
and the disco endpoint has no `asn` filter (it filters by
`streamname`, the bare ASN number, plus `streamtype=asn`). The
live disco dataset looks stale (latest event 2025-01-17), so the
live run found zero disco events for AS15169 — a valid empty
result, with the disco → `Alert` mapping covered by
fake-transport tests. Each source fails independently; only all
three failing raises. Next in the survey order: the zero-code
validations (Infrahub AI-DC sandbox, NetBox demo) and the
Containerlab live lab.

## Ranked build order

| Rank | Connector | Why |
|---|---|---|
| 1 | **Palo Alto PAN-OS / Panorama** | Largest enterprise NGFW share + the most complete documented REST+XML read surface (rules, NAT, zones, VPN, interfaces, logs) [V-live]. |
| 2 | **Fortinet FortiGate / FortiManager** | Largest unit-volume NGFW + clean `cmdb`/`monitor` split gives rules *and* hit counts in two GETs [S]. |
| 3 | **OPNsense** | Native, API-first, free — the only open firewall where rules/NAT/VPN/interfaces are all first-class REST resources; testable without a licence. |
| 4 | **Cisco FMC / FTD** | Cisco enterprise firewall estate is huge and FMC's REST is fully documented, but token churn (30 min) and domain-UUID plumbing make it harder than 1–3 [V]. |
| 5 | **Check Point Management API** | Top-4 enterprise firewall with a single JSON-RPC surface for the whole rulebase, but session-based auth and no first-class interface list make mapping harder. |
| 6 | **pfSense (community REST API v2)** | Huge SMB/lab install base, but the API is unofficial (pfrest), not in the package manager, and must be reinstalled after upgrades — build with a health warning. |
| 7 | **Zabbix** | The open monitoring source most likely to already hold the graph's devices + alerts; JSON-RPC is trivially read-only. |
| 8 | **Infoblox (WAPI)** | The authoritative IP/prefix/DNS/DHCP source in enterprises that run it — the one IPAM whose data NetBox cannot already supply. |
| 9 | **F5 BIG-IP (iControl REST)** | VIP→pool→node is the missing service-to-backend edge in the graph, and iControl REST exposes it directly. |
| 10 | **Cisco ACI (APIC)** | Contracts/EPGs/endpoints are a firewall-like policy graph for DC fabrics; APIC REST exposes the whole object model. |
| 11 | **UniFi Network** | Official API finally exists (v11.1.61) and UniFi estates are common in SMB/branch — devices + clients + networks in three GETs [V]. |
| 12 | **Aruba Central** | Same wireless/access value as UniFi for HPE estates, but OAuth + 7 req/s rate limit make it slower to build well. |
| 13 | **phpIPAM** | Free, simple, and the IPAM most likely in shops without Infoblox/NetBox — cheap to build after Infoblox. |
| 14 | **VMware NSX (Policy API)** | Distributed-firewall + segments for VM estates, but now VCF-bundle-only licensing shrinks the addressable base [S]. |
| 15 | **Cisco SD-WAN (vManage)** | Tunnels/overlay are real graph edges, but only for Catalyst SD-WAN estates; do not confuse with the existing DNA Center connector. |
| 16 | **Oxidized** | Config text + versions for *every* device type is uniquely valuable for troubleshooting, but it is config-only (no live state). |
| 17 | **Nautobot** | Excellent API, but it duplicates NetBox/Infrahub — build only on demonstrated user demand. |
| 18 | **Juniper SRX** | NETCONF/REST gives everything, but SRX share is smaller and the API is RPC/XML, not REST — higher effort per user. |
| 19 | **Sophos Firewall (SFOS 23 REST)** | Re-rank upward once SFOS 23 adoption is proven; today the REST API is weeks old (GA 4 Nov 2026) and pre-23 estates need the XML API. |
| 20 | **Kentik** | Best flow+BGP correlation, but SaaS/quote-only and its value is mostly flows the graph can already get from Suzieq/BGP-file + flow tools. |
| 21 | **SonicWall** | Mid-market share is real, but one-concurrent-session + no REST for logs/alerts makes it a poor read-only citizen. |
| 22 | **ThousandEyes / Catchpoint** | Synthetic/BGP context is useful for *external* path troubleshooting, but neither owns inventory — build only as an alert/path overlay, not a topology source. |
| 23 | **Cisco ISE / Aruba ClearPass** | Endpoints/MACs/posture are useful for NAC troubleshooting, but neither contributes devices/interfaces/policies to the topology graph. |
| 24 | **PRTG / SolarWinds NPM / Icinga** | Alerts/devices duplicate Zabbix/LibreNMS; build only if a customer already runs one as their NOC. |
| 25 | **Versa / VeloCloud SD-WAN, Ruckus, F5-adjacent ADCs, Device42, Juniper Apstra** | Niche or duplicative — see "Not worth building". |

## Full inventory

### 1. Firewalls (highest priority)

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Palo Alto Networks PAN-OS / Panorama | NGFW, Panorama-managed fleets, GlobalProtect, SD-WAN | Commercial, no free tier; VM-Series trial via cloud marketplaces [S] | REST `/restapi/v<ver>/…` JSON, API key in `X-PAN-KEY` header [V-live]; XML API `/api/?type=op\|config` for ops state, logs, `show` [V]; full resource list on-box at `https://<fw>/restapi-doc` [V-live] | D I P Z V N F* B* A* C IP — *flows/BGP/alerts only via XML API `type=log` / `show routing` / log queries, not REST |
| Fortinet FortiGate / FortiManager | NGFW, VDOMs, SD-WAN, SSL/IPsec VPN | Commercial, no free tier; FortiGate-VM trial [S] | FortiOS REST `api/v2/cmdb/*` (config) + `api/v2/monitor/*` (state/stats), Bearer API key [S]; FortiManager JSON-RPC `POST /jsonrpc` [S] | D I P Z V N F C IP A* — *alerts only via memory log `/log/memory/event` or FortiAnalyzer; no native alert stream |
| Cisco Firepower / FMC / ASA / FTD | FTD firewalls managed by FMC; standalone FTD; legacy ASA | Commercial, no free tier | FMC REST `/api/fmc_config/v1/domain/{domainUUID}/…`, token `X-auth-access-token` (30 min, refresh ×3) [V]; FTD on-box FDM API `/api/fdm/v6/…` [V]; ASA REST `/api/…` token auth, v1.x [V] | D I P Z V N F* B* A C IP — *flows/BGP via FMC Analysis/Network Map, not a simple list endpoint [U] |
| Check Point (Smart-1 / Quantum) | Gateways, clusters, VSX, policy packages | Commercial, no free tier | Management API: REST-ish JSON-RPC over HTTPS `POST https://<mgmt>/web_api/<command>`, session `sid` in `X-chkp-sid` [S]; `mgmt_cli` wrapper; SMB locally-managed devices use a different base64-clish REST API [S] | D I P Z V N C IP A* — *alerts/logs via `show-logs` / SmartEvent, not a topology API; interfaces are gateway properties, not a first-class list |
| pfSense (Netgate) CE / Plus | Firewall/router, VPN, DHCP/DNS | Open source Apache-2.0 (CE free); Plus from $129/yr [S] | **No native REST API.** Community package pfSense-pkg-RESTAPI v2 `/api/v2/…`, `X-API-Key`, read-only switch [S — pfrest, not Netgate] | D I P Z* V N F* C IP — *zones = interfaces; flows = pf state table/diagnostics, not flow records |
| OPNsense (Deciso) | Firewall/router, VPN, IDS, DNS/DHCP | Open source BSD-2-Clause, free | Native REST `/api/<module>/<controller>/<command>`, HTTP Basic `key:secret`, per-user privileges [S — verified vs 25.x; no single vendor API doc page found, [U] for exact vendor URL] | D I P Z* V N F* C IP — *zones = interfaces; flows = pf state table `/api/diagnostics/firewall/pf_states` |
| Juniper SRX (Junos OS) | SRX branch/data-centre firewalls, IPsec VPN | Commercial, no free tier | Junos REST API HTTPS :3443 + NETCONF SSH :830 (`<get-config>`/`<get>`, format json/xml/set) + gNMI [V for NETCONF; S for REST port] | D I P Z V N F C B IP — *BGP via `show route` / routing-instance RPCs, not a BGP-session list |

**Built:** the `juniper_srx` connector reads this API into the graph — the SRX as a Firewall node, interfaces with IPs and oper status, security zones with member interfaces IN_ZONE, security policies and source/destination/static NAT rules as FirewallPolicy/FirewallRule/NATRule, IPsec VPNs as VPNTunnel nodes (status from the active-SA list when that RPC answers), static routes, and configured BGP neighbours. RPC-over-HTTPS (`POST /rpc/<name>`, Basic auth, read-only user; the REST service must be enabled on the device, HTTPS :3443 by default), normalizing Junos's two JSON encodings (operational `[{data: …}]` leaves vs configuration plain leaves / `[null]` presence statements). Rank #17 Nautobot skipped per this map's guidance. Unreleased.
| SonicWall (SonicOS 6.5/7/8) | NSA/TZ firewalls, NSM-managed fleets | Commercial, no free tier | SonicOS REST API, Swagger at `https://sonicos-api.sonicwall.com`, session token via Basic/Digest login, **one concurrent API session** [V for existence; S for auth/session limit] | D I P Z V N C IP A* — *alerts/logs not exposed as REST endpoints [S] |

**Built:** the `sonicwall` connector reads this API into the graph — Firewall node (firmware/model from `/version`), interfaces with live link status/IPs IN_ZONE, zones, Gen7 security policies (Gen6 access-rules fallback) and NAT policies as FirewallPolicy/FirewallRule/NATRule, site-to-site VPN policies as VPNTunnel nodes (degraded/unknown — no live tunnel-state call). Session discipline for the traps above: login without `override` (never preempts the one concurrent session), `/config-mode` never called, `/non-config-mode` posted after login, `DELETE /auth` logout always. API module disabled by default (403 until enabled with HTTP Basic auth); Gen7 + Gen6 6.5.4+. Unreleased.
| Sophos Firewall (SFOS) / Sophos Central | XGS/XG firewalls, Central-managed fleets | Commercial; Home Edition free (limited) [S]; Central API needs paid subscription (not Base) [S] | **Local REST API only from SFOS 23.0** (GA 4 Nov 2026): `/api/firewall-config/v1`, Bearer API key, OpenAPI.yaml on-box [V]; pre-23: XML API `POST /webconsole/APIController` `<Get>` [S]; Central REST (OAuth client-id/secret) is config export/import + inventory/alerts only [S] | D I P Z V N C IP A — *rule groups, DDNS, IP tunnels, some VPN routes unsupported in v23 REST [V] |

**Built:** the `sophos` connector reads the SFOS 23 local REST API into the graph — Firewall node (identity from the configured URL; no verified device-info endpoint), interfaces with IPs/MTU and status only when reported, zones with member interfaces IN_ZONE, firewall rules (enabled accept mints zone-to-zone DEPENDS_ON) and NAT rules as FirewallPolicy/FirewallRule/NATRule, IPsec connections as VPNTunnel nodes (up only when reported active, otherwise down/degraded). Bearer API key (`SOPHOS_URL`/`SOPHOS_API_KEY`); SFOS 23.0+ only, pre-23 XML API not covered. Base URL, auth, key lifecycle and unsupported-feature list verified live against Sophos' SFOS 23.0 help + API Reference (Dec 11, 2026); the full endpoint catalogue is not publicly indexed, so collection paths follow the documented naming convention, are 404-tolerant individually, and discovery raises if all 404 — confirm against the on-box OpenAPI.yaml. Unreleased.

| WatchGuard Firebox / Fireware | Firebox appliances, WatchGuard Cloud | Commercial, no free tier | Firebox Management API via WatchGuard Cloud only (Fireware ≥12.5.3, Access ID + API key, read-only password) — blocked-sites/exceptions only [S]; **no full rulebase REST API**; full policy only as Policy Manager XML config file [S] | D I A* C* — P/Z/V/N/IP only via config-file parse, not API |
| Barracuda CloudGen Firewall (+ Control Center) | NGFW, SD-WAN, Control Center fleets | Commercial, no free tier | REST API (JSON-RPC get/set), Basic or `X-API-Token`, observer role for read-only [V — but doc page is **8.3, EoL, doc maintenance discontinued**]; HTTP interface loopback-only (127.0.0.1) [V] | D I P Z V N C IP [U for exact rule endpoints — documented by examples only, per secondary] |

### 2. Monitoring / observability

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Zabbix | Servers, network devices (SNMP/agent), services | Open source GPL, free; paid support [S] | JSON-RPC 2.0 `POST /api_jsonrpc.php`, methods `host.get`, `trigger.get`, `problem.get`, `event.get`, `item.get`/`history.get`; Bearer API token (6.4+/7.x) or `auth` field [V] | D I* A C IP* — *interfaces/IPs only as host interfaces/items, not a topology model; no P/Z/V/N/F/B |

**Built:** the `zabbix` connector reads this API into the graph — monitored hosts, host interfaces with IPs, `net.if.*` items as Metric nodes, active problems as Alert nodes. Unreleased — in the next release after the demo deployment work.
| Paessler PRTG | Devices, sensors, flows, uptime | Commercial; free 100 sensors [S] | HTTP web API `/api/table.json?content=sensors\|devices\|alarms…`, API token / passhash [S] | D I A F* C — *flows via NetFlow/sFlow sensors |

**Built:** the `prtg` connector reads this API into the graph — groups as Site nodes (PART_OF parent groups), devices LOCATED_AT their group with host IPs as Interface + IPAddress, a bounded two-pass sensor pull (`PRTG_MAX_SENSORS`, default 5000; alarm-state sensors pulled first so truncation cannot drop them) as Metric nodes, and alarm-state sensors (Down/Down-Partial/Down-Acknowledged/Warning/Unusual) as Alert nodes MONITORS their device. Status codes verified against the Paessler manual; paused and unknown states carry no status (paused is not down, unknown is not up) and mint neither Metric nor Alert. API token or username+passhash auth (query-string credentials — HTTPS + read-only user). Historic data, channel detail, maps, notifications and dependencies beyond the parent group not carried. Unreleased.
| SolarWinds NPM (Orion) | Multi-vendor network devices, NetPath, NTA flows | Commercial ~$2,995/yr (SL100) [S]; 30-day trial only | SWIS REST + SWQL `POST /SolarWinds/InformationService/v3/Json/Query`, port 17778 (17774 in newer), Basic auth [S] | D I A F B* C IP — *BGP via NPM routing data, SWQL only |
| Icinga 2 / Nagios Core | Hosts/services, checks | Icinga open source free; Nagios Core GPL free, XI paid [S] | Icinga 2 REST API `/v1/objects/hosts\|services`, Basic/token/cert [S]; Nagios Core CGI/JSON CGIs only, limited [S] | D A C — no interfaces/flows/policies natively |
| Prometheus (+ Alertmanager, SNMP exporter) | Metrics, targets, alerts | Open source Apache-2.0, free | HTTP PromQL `/api/v1/query`, `/api/v1/targets`, `/api/v1/alerts`; no auth by default [S] | D* A — *devices only as scrape targets/labels; no I/P/Z/V/N/F/B/C topology |
| Kentik (Network Observability) | Flow, BGP, SNMP, synthetics, cloud flow logs | Commercial SaaS, quote-only [S] | REST Query API (GraphQL-like JSON), API token; ingests NetFlow/IPFIX/sFlow, BGP, SNMP, gNMI [S] | D I F B A C IP — no P/Z/V/N (not a firewall) |

**Built:** the `kentik` connector reads the V5 Admin + Query APIs into the graph — sites as Site nodes, registered devices as NetworkDevice/Router nodes LOCATED_AT their site (registration is not health, no status carried), per-device interfaces (bounded, failure-tolerant), and one bounded top-flow query grouped by source/destination IP and AS as FlowRecord + Metric between IPAddress/AutonomousSystem endpoints — observed sampled traffic, deliberately not Link nodes (SHACL would force an invented status). `X-CH-Auth-Email` + `X-CH-Auth-API-Token` auth, EU cluster via `KENTIK_API_URL`. Correcting the map's framing: the V5 APIs are now vendor-deprecated in favour of V6 gRPC, and the Query Data method is documented under `/api/next/v5/query/topXdata` (tried first, plain v5 fallback). Unreleased.
| Cisco ThousandEyes | Synthetic path, SaaS/internet, BGP, endpoint agents | Commercial SaaS, quote-only, usage units [S] | REST API v7, OAuth2 bearer token [V] | D* I* F* B A — *devices/interfaces only as agents/tests/paths, not owned inventory; no P/Z/V/N/C/IP |

**Built:** the `thousandeyes` connector reads API v7 into the graph as the alert/path overlay this map prescribes — agents as Server nodes LOCATED_AT their reported location (registration is not health, no status), tests as Trace nodes DEPENDS_ON their target, bounded network + path-vis results for enabled network-capable tests as measured paths (end-to-end Link with status derived from that round's loss/latency only, hop IPAddresses PART_OF their reported IPPrefix with the originating AutonomousSystem, per-hop RTT — the Atlas measured-path precedent), and active alerts as Alert nodes MONITORS their test. OAuth2 bearer token (`THOUSANDEYES_API_TOKEN`); results bounded by window/max-tests/max-results/max-path-detail calls, HAL pagination capped at 10 pages. Correcting the map's cell: the current API is v7, not v2 (schemas verified live against the Cisco DevNet reference, Dec 11, 2026). Dashboards, BGP route-visualization detail, non-network result detail and endpoint agent data not carried. Unreleased.
| Catchpoint (LogicMonitor, acq. Dec 2025) | Internet performance, DNS/BGP, RUM, synthetics | Commercial SaaS, quote-only; free 150 checks/mo [S] | REST API v2, token [S] | D* B A F* — *no owned devices/interfaces/policies/VPN/NAT/config/IP |

### 3. Wireless / access

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Ubiquiti UniFi Network | APs, switches, gateways, clients | Proprietary, no subscription (hardware only) [S] | Official Network API v11.1.61: `X-API-KEY`, `GET /v1/sites`, `/v1/sites/{siteId}/devices`, `/clients`, `/networks`, `/firewall/zones`, `/firewall/policies`; local prefix `/proxy/network/integration/v1`; requires Network ≥9.0.108 / UniFi OS ≥4.1.9 [V] | D I A* C IP P Z — *clients = MAC/IP/uplink device (no SSID/signal in the Integration API); no V/N/F/B |

**Built:** the `unifi` connector reads this API into the graph — sites as Site nodes, devices as Firewall/AccessSwitch/AccessPoint with status from the device `state` enum (transitional states degraded, never up), networks as VLANs, firewall zones as SecurityZones with member networks IN_ZONE, firewall policies as a per-site FirewallPolicy + FirewallRules, and connected clients as Server nodes DEPENDS_ON their uplink AP/switch. Correcting the map's telemetry cell: the current official API does expose firewall policies and zones. `X-API-KEY` auth; firewall endpoints 404-tolerant for older Network versions. Unreleased — in the next release after the demo deployment work.
| HPE Aruba Central | APs, switches, gateways, SD-WAN (EdgeConnect) | Commercial, per-device Foundation/Advanced subscription [S] | REST API Gateway, OAuth 2.0, JSON; 7 calls/sec/customer; webhooks + streaming API [V] | D I A C IP — *clients, WLANs, sites; no P/Z/V/N/F/B (gateway VPN via gateway APIs [U]) |

**Built:** the `aruba_central` connector reads the Classic Central monitoring APIs into the graph — sites as Site nodes, APs as AccessPoint (radios as Interface nodes), switches as AccessSwitch, gateways as Firewall/SDWANEdge, wired + wireless clients as Server nodes DEPENDS_ON their associated AP/switch/gateway, and open notifications as Alert nodes MONITORS their device, with status mapped honestly from the reported device `status` (Up up, Down down, never invented). OAuth2 against the regional API gateway: pre-generated access token, or client id/secret + refresh token (Classic Central has no plain client-credentials grant). Clients/notifications 404-tolerant. Unreleased — in the next release after the demo deployment work.
| Ruckus SmartZone / vSZ (CommScope/RUCKUS) | APs, ICX switches, WLANs | Commercial, per-AP subscription [S] | Public API (REST, versioned e.g. `/v6_1/aps/{apMac}/operational/client`), token [S]; **ZoneDirector has no public API** [S]; RUCKUS One cloud API separate [U] | D I A C IP — clients, APs, WLANs; no P/Z/V/N/F/B |
| Cisco WLC 9800 (Catalyst) | APs, WLANs, wireless clients | Commercial (controller + AP licences) | NETCONF + RESTCONF + gNMI (IOS-XE YANG); RESTCONF was "BETA, not supported" in the 16.10 deployment guide [V]; no simple REST device list — use DNA Center connector instead where present | D I A C IP — APs/clients/WLANs; no P/Z/V/N/F/B |

### 4. Load balancers / ADC

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| F5 BIG-IP (LTM) / BIG-IQ | Virtual servers, pools, nodes, iRules, SSL | Commercial, no free tier (VE trial) [S] | iControl REST `/mgmt/tm/ltm/virtual`, `/ltm/pool`, `/ltm/node`, `/net/interface`, `/sys/...`, Basic or token auth [S]; BIG-IQ central API [V] | D I V* C IP A* — *VIP/pool/member is the key graph value (service → backend); V here = virtual server, not VPN; no P/Z/N/F/B |

**Built:** the `f5` connector reads this API into the graph — virtual servers as ServiceEndpoint nodes, pools as ServerPool nodes (new ontology class), members/nodes as Server nodes, with status mapped honestly from member `state` + `session` (`checking` is degraded, never up). Token auth via `/mgmt/shared/authn/login`. Unreleased — in the next release after the demo deployment work.
| Citrix ADC / NetScaler | vServers, services, LB/CS, SSL, AAA | Commercial, no free tier | NITRO REST `/nitro/v1/config/lbvserver`, `service`, `csvserver`, `nsip`, Basic/token [S] | D I C IP — VIP/service bindings; no P/Z/V/N/F/B |
| HAProxy (OSS / Enterprise) | Frontends, backends, servers, ACLs | OSS GPL free; Enterprise paid | OSS: Runtime API (UNIX socket, `show stat`) + config file — **no REST**; Enterprise: Data Plane API (REST) [S] | D* I* F* C — *frontends/backends/servers + stats; no P/Z/V/N/B/IP as a model |
| NGINX (OSS / Plus) | Upstreams, servers, locations, TLS | OSS BSD free; Plus paid | OSS: **no API** (config file + stub_status); Plus: management/status API [S] | D* C IP* — *upstreams/servers only in Plus; low graph value in OSS |

### 5. IPAM / DNS / DHCP

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Infoblox NIOS / BloxOne (Universal DDI) | DNS, DHCP, IPAM, discovery, grids | Commercial, quote-only; trial [S] | WAPI REST `/wapi/v2.x/network`, `/ipv4address`, `/record:host`, `/lease`, Basic or token [S] | D* IP C — *discovered devices; the authoritative IP/prefix/DNS/DHCP source |
| BlueCat Address Manager / Micetro | DDI (DNS/DHCP/IPAM), overlays | Commercial, quote-only; trial [S] | REST API, BAM auth token + Configuration name; Micetro REST/OpenAPI [S] | IP C D* — authoritative prefixes, DNS zones, DHCP leases |
| phpIPAM | Subnets, addresses, VLANs, VRFs, devices | Open source GPL, free | REST API `/api/{app}/subnets/`, `/addresses/`, `/vlans/`, token/app-key [S] | IP C D* — subnets, addresses, VLANs/VRFs; no DNS/DHCP enforcement |

**Built:** the `phpipam` connector reads this API into the graph — sections as LogicalNetwork nodes, subnets as IPPrefix nodes (`prefix:<cidr>`, merging with NetBox/Infoblox), addresses as IPAddress nodes PART_OF their prefix with the address tag (Used/Reserved/Offline) in the description and no invented status, VLANs/VRFs as VLAN/VRF nodes with subnets MEMBER_OF them, and devices as NetworkDevice nodes (SNMP secrets never carried). App-id + token auth (`phpipam-token` header; static app token or user-token minted via `/api/<app>/user/`); correcting the map's API cell, the controllers are singular `vlan/`/`vrf/` and all-addresses is `addresses/all/` (1.5+, per-subnet fallback). Unreleased — in the next release after the demo deployment work.
| Device42 (Freshworks) | DCIM, IPAM, discovery, dependency maps | Commercial from $1,449/1k IPs [S]; trial | REST API `/api/1.0/ips/`, `/devices/`, `/subnets/`, token/Basic [V for IP docs; S for endpoints] | D I IP C — overlaps NetBox/CMDB heavily; discovery is its differentiator |

### 6. SD-WAN

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Cisco SD-WAN / Catalyst SD-WAN (Viptela, vManage) | Edge routers, tunnels, policies, templates | Commercial, no free tier | vManage REST `/dataservice/device`, `/device/bfd/sessions`, `/device/control/connections`, `/alarms`, session (`JSESSIONID` via `/j_security_check`) + token (`X-XSRF-TOKEN` via `/dataservice/client/token`) [V] | D I V F* B* A C IP — tunnels/overlay + underlay; policies are templates, not firewall rules |

**Built:** the `vmanage` connector reads this API into the graph — WAN edges as SDWANEdge nodes and vSmart/vBond/vManage controllers as NetworkDevice nodes LOCATED_AT Site nodes from `site-id`, per-edge BFD sessions as VPNTunnel nodes TERMINATES_AT both edges (deduplicated across directions, worst reported state wins, latency/loss/jitter carried when the session record reports them), control connections as Link nodes to the controller peer, and active alarms as Alert nodes MONITORS their device. Session auth (`/j_security_check` + XSRF token, best-effort logout; a failed login is 200 + HTML login page, checked explicitly); per-edge real-time queries failure-tolerant so an unreachable edge's tunnels still appear from the peer side. Templates/policy detail, app-route statistics aggregates, DPI, OMP and interface detail not carried. Unreleased.
| VMware / Broadcom VeloCloud SD-WAN (now Arista VeloCloud) | Edges, gateways, links, apps | Commercial, no free tier | Orchestrator REST API, enterprise API token [S] | D I V F A C IP — edges/links/tunnels; no P/Z/N |
| Versa SD-WAN / VersaONE (Director) | Appliances, tenants, SLA, routing | Commercial, no free tier | Versa Director REST API, token/Basic [S] | D I V F A C IP — appliances, tunnels, SLA |
| Palo Alto Prisma SD-WAN (ION) | ION devices, paths, policies | Commercial, no free tier | Prisma (CloudBlades) REST API, OAuth/API key + ION key/secret [S] | D I V F A C — largely duplicative of PAN-OS connector if Panorama/Strata is used; build only for Prisma-only estates |
| Fortinet SD-WAN | FortiGate SD-WAN overlays | Commercial (FortiGate licence) | **No separate API** — FortiGate `api/v2/monitor/system/sdwan` + FortiManager [S] | — duplicate of FortiGate connector; do not build separately |
| Cisco SD-WAN note | — | — | DNA Center connector already exists; vManage is a *different* controller — do not confuse the two | — |

### 7. Data centre fabrics / overlays

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Cisco ACI (APIC) | Nexus 9000 fabric, tenants, EPGs, contracts, endpoints | Commercial (hardware-bundled, quote) [S] | APIC REST, full object model, `APIC-cookie` token (POST `/api/aaaLogin.json`) [V] | D I P* Z* C IP F* — *contracts = firewall-like policy between EPGs; endpoints + VRFs/BDs are the graph value |

**Built:** the `aci` connector reads this API into the graph — fabric nodes as Switch/NetworkDevice nodes with health-derived status, tenants/application profiles/EPGs as LogicalNetwork/BusinessApplication/SecurityZone, contracts as FirewallPolicy with consumer EPG DEPENDS_ON provider EPG, VRFs/bridge domains, and endpoints as Server nodes attached to their EPG and leaf port. Token auth via `/api/aaaLogin.json`. Unreleased — in the next release after the demo deployment work.
| Arista CloudVision (CVP/CVaaS) | EOS switches, telemetry, change control | Commercial, quote-only [S] | CloudVision Resource API `/api/resources/inventory/v1/Device/all`, service-account token as `access_token` cookie [S] | D I A C F* B* — *streaming telemetry (TerminAttr/gNMI) is the real value; REST alone is thin |
| VMware NSX (VCF / NSX-T) | Overlays, segments, distributed firewall, LB | Commercial, **now VCF bundle only** (no standalone NSX) [S] | Policy API `/policy/api/v1/infra`, `/policy/api/v1/infra/domains/{d}/security-policies`, Basic/X.509 [V] | D I P V N C IP — distributed FW rules + segments/Tier-0/1 gateways; high value for VM estates |

**Built:** the `nsx` connector reads this API into the graph — Tier-0/Tier-1 gateways as Router nodes (Tier-1 DEPENDS_ON Tier-0, locale-service interfaces with IPs), segments as LogicalNetwork/VLAN with IPAM-merging subnet prefixes, groups as SecurityZone, distributed firewall policies/rules as FirewallPolicy/FirewallRule (enabled ALLOW = source-zone DEPENDS_ON destination-zone), and LB virtual servers/pools/members as ServiceEndpoint/ServerPool/Server. Basic auth, cursor paging; desired state only, so no node carries an invented up/down status. Unreleased.
| Juniper Apstra | Multi-vendor DC fabrics (QFX/Nexus/EOS/SONiC), intent, assurance | Commercial, per-device/term [S] | REST API + GraphQL, token auth [S] | D I A C IP B* — blueprint intent vs live state, anomalies; no firewall rules |

### 8. Flow / traffic analysis

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Plixer Scrutinizer | NetFlow/IPFIX/sFlow collection, reporting | Commercial from ~$12,996/yr [S]; trial | REST API, token [S] | D I F A — flows/top-talkers; no P/Z/V/N/B/C/IP as inventory |
| ntopng (+ nProbe) | Flow/packet probe, hosts, protocols, alerts | Open source Community free; Pro/Enterprise paid [S] | REST API `/lua/rest/v2/get/host/...`, token/Basic [S] | D I F A IP — hosts/flows/protocols; needs nProbe as collector |
| ElastiFlow | Flow/telemetry observability (Elasticsearch) | Open source/free tier; commercial [S] | REST (Elasticsearch/Kibana APIs), API key [S] | D I F B* A IP — flows + BGP enrichment; no device inventory of its own |
| Generic sFlow/NetFlow collectors (nfdump, pmacct, Akvorado, FlowViewer) | Flow records only | Mostly open source free | None / file/DB only — **no inventory API** | F only — do not build as a connector; ingest via Kentik/ElastiFlow/ntopng instead |

### 9. Config backup / automation

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Oxidized (+ oxidized-web) | Config backup/versioning (Git) for 100+ device types | Open source MIT, free | REST `GET /nodes.json`, `/node/show/[NODE].json`, `/node/fetch/[NODE]`, `/node/version/[NODE].json`, `/reload` [S — project README + observed client shapes]; **no auth of its own** — network placement / reverse proxy | D C — device list + full config text + diffs/versions; **config is its only telemetry, and it is high value** |

**Built:** the `oxidized` connector reads this API into the graph — backed-up nodes as device nodes (Firewall/Router/Switch/LoadBalancer only where the Oxidized model name maps cleanly to a role, plain NetworkDevice otherwise) LOCATED_AT Site nodes minted from their group, management IP as Interface + IPAddress, and recent config versions as ChangeEvent nodes APPLIES_TO their device (commit oid/date/author/message metadata only). Config text is never pulled (`/node/fetch` is never called — configs can contain secrets) and node `vars` are never read (they often hold device credentials, returned unredacted). Backup outcome rides in descriptions, never as device status: a successful backup is not "up" and `no_connection` is not "down". No auth in oxidized-web itself; optional Basic auth covers the reverse-proxy setup. Version history needs the git/gitcrypt output and is failure-tolerant per node. Unreleased.
| RANCID | Config backup/versioning (legacy) | Open source, free | **No API** — files + email diffs only | C (via files) — superseded by Oxidized |
| Ansible (+ AWX/Tower) | Automation executor, playbooks, inventory | Open source free; AAP paid | **No source-of-truth API** — AWX REST is a job API, not network state; Ansible inventory is a file/plugin | — not a telemetry source; do not build |
| Nautobot (Network to Code) | Source of truth: devices, IPs, circuits, cables | Open source Apache-2.0, free; paid support | REST + GraphQL, `Authorization: Token <token>`, `GET /api/dcim/devices/`, `/api/dcim/interfaces/`, `/api/ipam/prefixes`, `/api/ipam/ip-addresses/` [S] | D I C IP — overlaps NetBox/Infrahub heavily; build only if users run Nautobot *instead of* NetBox/Infrahub |

### 10. NAC

| Vendor / product | Manages | Licence / free tier | Read-only API | Telemetry |
|---|---|---|---|---|
| Cisco ISE | RADIUS/TACACS+ policy, endpoints, TrustSec/SGT, pxGrid | Commercial, Essentials/Advantage/Premier subscription [S] | ERS REST `https://<ISE>:9060/ers/config/networkdevice`, `/endpoint`, `/endpointgroup`, Basic, ERS Admin role (must enable ERS) [S]; MnT API (XML) for auth status; pxGrid 2.0 for sessions [S] | D* IP A C — *NADs + endpoints (MAC/IP/group/posture); no I/P/Z/V/N/F/B as network topology |
| Aruba ClearPass Policy Manager | RADIUS/TACACS+ policy, endpoints, roles, guest/BYOD | Commercial, Access + Onboard/OnGuard add-ons [S] | REST API, OAuth2 client-credentials [S]; exact read endpoints **[U — not verified in this pass]** | D* IP A C — endpoints, roles, auth sessions; same caveat as ISE |

**Built:** the `ise` connector reads ERS (Basic auth, ERS Operator/Admin role, ERS must be enabled) plus MnT active sessions — NADs (role from Device Type group only where plain) LOCATED_AT Site nodes from Location groups with management host IPs, endpoint identity groups and TrustSec SGTs as SecurityZone nodes, authorization profiles as FirewallPolicy nodes (VLAN/dACL described, named SGT APPLIES_TO), and bounded ActiveList sessions as MAC-keyed endpoint Servers DEPENDS_ON their NAD (matched by NAS IP, stub if unlisted) and MEMBER_OF their identity group/SGT where reported. NAD shared secrets/SNMP communities in detail payloads are never copied into the graph (whitelisted fields, pinned by test); policy presence is not enforcement, so no node carries status. MnT absence (dedicated PAN) is tolerated. Policy sets/authz rules (OpenAPI), profiling/posture, pxGrid and ClearPass not carried. Unreleased.

## Deep API detail — top 6 firewalls

Field mappings below are what a connector implementation starts from.
Anything marked [U] must be confirmed against a live device or the
on-box API reference before the field mapping is coded.

### 1. Palo Alto PAN-OS / Panorama — [V-live] + [V]

**Built:** the `panos` connector reads this API into the graph
(firewall, interfaces, zones, security + NAT rules, IPSec tunnels).
Released in v0.3.2.

**Auth.** (1) Enable API access for the admin (Device > Setup >
Management / Panorama > Admin Roles — set REST API resources to Read
Only for a least-privilege role, e.g. `Superuser (read-only)` [S]).
(2) Generate a key: `POST https://<fw>/api/?type=keygen&user=<user>&password=<pass>`
(GET also works) → `<response><result><key>…</key></result></response>`
[V]. (3) Send the key as header `X-PAN-KEY: <key>` on every call;
Basic auth also works [V]. No expiry is documented — key is
invalidated if the user is deleted [V]. Panorama uses the same flow;
add `location=device-group&device-group=<name>` / pre-/post-rule
variants [V-live].

**Base:** `https://<fw-or-panorama>/restapi/v<major.minor>/…` — version must
match PAN-OS, e.g. `v11.0` for PAN-OS 11.1 in the vendor table [V-live]
(v11.2 exists [S]). Full resource list on-box:
`https://<fw>/restapi-doc` [V-live].

**Read-only endpoints [V-live]:**

| GET | Maps to |
|---|---|
| `/restapi/v11.0/Policies/SecurityRules?location=vsys&vsys=vsys1` (+ `&name=<rule>` for one) | P — entry `@name`, `from/member` (zone), `to/member`, `source/member`, `destination/member`, `application/member`, `service/member`, `action` (allow/deny/drop/reset), `disabled` (yes/no), `log-start`, `log-end`, `description`, `rule-type` [S — field names from vendor Web Help + community XML example; REST JSON wraps these as `entry[]` objects, [U] for exact JSON key casing on v11.1] |
| `/restapi/v11.0/Policies/NATRules?location=vsys&vsys=vsys1` | N — source/destination translation, `source-translation` / `destination-translation` |
| `/restapi/v11.0/Network/EthernetInterfaces` (+ `?name=ethernet1/1`) | I — `name`, `link-state`, `ip/entry/@name` (address), `tag` (VLAN), `zone` via import |
| `/restapi/v11.0/Network/Zones?location=vsys&vsys=vsys1` | Z — `name`, `network/layer3/member` (interfaces), `zone-protection-profile` |
| `/restapi/v11.0/Network/IPSecTunnels`, `/Network/VirtualRouters` | V, B* — tunnel `name`, `peer-address`, `ike-gateway`; VR `routing-table/ip/static-route/entry` |
| `/restapi/v11.0/Objects/Addresses`, `/Objects/AddressGroups`, `/Objects/Services` | IP — `ip-netmask`, `ip-range`, `fqdn`; services `protocol/tcp/port` |
| `/restapi/v11.0/Device/VirtualSystems` | D — vsys list |
| XML API (ops, not REST): `GET /api/?type=op&cmd=<show><system><info></info></system></show>&key=<key>` | D — `hostname`, `model`, `serial`, `sw-version`, `ip-address`; `type=log&log-type=traffic` for F, `show routing route` for B |

**Notes.** REST API is included with PAN-OS/Panorama — no extra module
[V]. REST is **config-only**: commit, operational `show`, and log
retrieval require the XML API [V-live]. Panorama pre/post rules differ
from firewall rules — handle both locations [V-live].

### 2. Fortinet FortiGate / FortiManager — [S] (Fortinet Community + Axonius adapter docs; vendor schema not opened live)

**Built:** the `fortigate` connector reads this API into the graph
(firewall, interfaces, zones, policies with hit counts, IPSec
tunnels). Released in v0.3.2.

**Auth.** Create a **REST API Admin** (System > Administrators >
Create New > REST API Admin), assign a read-only admin profile
(`super_admin_readonly` built-in, or a custom profile with Read on
firewall/network/system/log), set Trusted Hosts to the collector IP.
FortiGate generates the key **once** — copy it immediately. Send
`Authorization: Bearer <key>` [S]. CLI equivalent:
`config system api-user` + `execute api-user generate-key <name>` [S].
FortiManager: same pattern against its JSON-RPC API
(`POST /jsonrpc`, `exec sys/login/user` → session) [S].

**Base:** `https://<fortigate>[:<admin-port>]/api/v2/` — no version in the
path; FortiOS 7.6/8.0 validated in secondary sources [S].

**Read-only endpoints [S]:**

| GET | Maps to |
|---|---|
| `/api/v2/monitor/system/status` | D — `hostname`, `model`, `version` (FortiOS), `serial`, `uptime`, `vdom` |
| `/api/v2/monitor/system/interface` | I — `name`, `alias`, `ip`, `mask`, `mac`, `link` (up/down), `speed`, `status` |
| `/api/v2/cmdb/system/interface?vdom=root` | I (config) — `name`, `vdom`, `ip`, `allowaccess`, `role` (lan/wan/dmz), `status` |
| `/api/v2/cmdb/firewall/policy?vdom=root` (supports `?filter`, `?start`, `?count`) | P — `policyid`, `name`, `srcintf[]` (`name`), `dstintf[]`, `srcaddr[]`, `dstaddr[]`, `service[]`, `action` (accept/deny), `status` (enable/disable), `schedule`, `logtraffic`, `comments` |
| `/api/v2/monitor/firewall/policy` | P (stats) — per-`policyid` hit count / bytes — join to cmdb on `policyid` |
| `/api/v2/cmdb/firewall/address`, `/addrgrp`, `/vip`, `/service/custom` | IP/N — `name`, `subnet`/`ip-range`/`fqdn`, `associated-interface`; VIP `extip`/`mappedip` |
| `/api/v2/cmdb/system/zone` | Z — `name`, `interface[]` |
| `/api/v2/cmdb/vpn.ipsec/phase1-interface`, `/phase2-interface`; `/api/v2/monitor/vpn/ipsec`, `/vpn/ssl` | V — phase1 `name`, `remote-gw`, `interface`; monitor gives tunnel up/down + traffic |
| `/api/v2/monitor/router/ipv4`, `/monitor/system/resource/usage`, `/monitor/firewall/session` | B*/F — routing table, CPU/mem/sessions, live sessions (sampled, not a full flow store) |
| `/api/v2/monitor/system/config/backup` (needs super_admin) | C — full config backup |
| `/api/v2/log/memory/event?logtype=event&rows=200` | A — memory log only; persistent logs need FortiAnalyzer [S] |

**Notes.** REST API is included in FortiOS — no extra licence [S].
VDOM scoping matters: pass `?vdom=<name>` or `*` [S]. FortiManager is
the fleet path (one key for all managed FortiGates) [S].

### 3. OPNsense — [S] (verified against 25.x by secondary; vendor docs are per-module/on-box)

**Built:** the `opnsense` connector reads this API into the graph
(firewall, interfaces, filter rules, outbound NAT rules, WireGuard
peers). Unreleased — in the next release after v0.3.2.

**Auth.** System > Access > Users > edit user > API Keys → create
key/secret. Send HTTP Basic `Authorization: Basic base64(<key>:<secret>)`.
Privileges are per-user (e.g. `page-access.firewall.rule` gates
`/api/firewall/filter/*` — a missing privilege returns 403) [S]. No
token expiry/refresh — rotate by regenerating the key [U].

**Base:** `https://<host>/api/<module>/<controller>/<command>` [S].

**Read-only endpoints [S]:**

| Call | Maps to |
|---|---|
| `GET /api/core/system/status` | D — CPU, memory, disk, uptime |
| `GET /api/core/firmware/status` | D/C — `product_version`, `product_latest` |
| `GET /api/interfaces/overview/interfacesInfo` (also cited as `GET /api/interfaces/overview`) | I — per-interface `name`, `status`, `addr`, `mtu`, traffic counters [U for exact sub-path — both forms appear in secondary sources] |
| `POST /api/firewall/filter/searchRule` (GET also cited) | P — returns `rows[]` with rule `uuid`, `enabled`, `action` (pass/block/reject), `interface`, `ipprotocol`, `protocol`, `source_net`, `destination_net`, `destination_port`, `description`, `sequence` |
| `GET /api/firewall/filter/getRule/{uuid}` | P — one rule, same fields |
| `GET /api/firewall/alias/searchItem` | IP — alias `name`, `type` (host/network/port), `content` |
| `GET /api/firewall/source_nat/searchItem` [U] | N — outbound NAT (endpoint pattern follows the alias/filter convention; not directly verified) |
| `GET /api/diagnostics/firewall/pf_states`, `/pf_rules`, `/log` | F/C — live pf state table, loaded ruleset, firewall log |
| `GET /api/wireguard/client/searchClient`, `/api/ipsec/...`, `/api/openvpn/...` | V — WireGuard/IPsec/OpenVPN peers/tunnels [U for exact controller names] |
| `GET /api/routes/gateway/searchItem`, `/api/dhcpv4/leases/search` [U] | B*/IP — gateways, DHCP leases |

**Notes.** Fully open source, no licence, no extra module; every GUI
page is an API endpoint, so coverage is broad but discovery is by GUI
traffic/controller source (`/usr/local/opnsense/mvc/app/controllers/`)
[S]. **Caveat:** the *automation* rule set (`/api/firewall/filter/*`)
is separate from per-interface rules — a connector must read both or
document the gap [S].

### 4. Cisco Firepower Management Center (FMC) / FTD — [V]

**Built:** the `fmc` connector reads this API into the graph
(managed FTD firewalls, interfaces, zones, access policies and
rules, NAT rules, static routes, BGP peers, site-to-site VPN
topologies). Unreleased — in the next release after v0.3.2.

**Auth.** Enable REST API (System > Configuration > REST API
Preferences). `POST https://<fmc>/api/fmc_platform/v1/auth/generatetoken`
with **Basic auth, empty body** → response headers
`X-auth-access-token`, `X-auth-refresh-token`, `DOMAIN_UUID` (body is
blank) [V]. Send `X-auth-access-token: <token>` on every call; use
`DOMAIN_UUID` in every config path [V]. Token valid **30 min,
refreshable up to 3×** via
`POST /api/fmc_platform/v1/auth/refreshtoken` with both tokens [V].
Log out with `POST /api/fmc_platform/v1/auth/revokeaccess` (204) [S —
Net::Cisco::FMC client library, two versions]. The connector revokes
the token when discovery finishes, so the session does not linger.
One session per user — a script logging in as a GUI user logs that
user out [S]. Use a dedicated API user — Cisco's own recommendation.
Rate limit **120 req/min, 10 simultaneous connections
per source IP** (429 beyond) [S]. API Explorer on-box:
`https://<fmc>/api/api-explorer` [S].

**Base:** `https://<fmc>/api/fmc_config/v1/domain/{domainUUID}/…` [V].

**Read-only endpoints [V]:**

| GET | Maps to |
|---|---|
| `/devices/devicerecords` (+ `/{uuid}`) | D — `name`, `hostName`, `model`, `sw_version`, `healthStatus`, `deviceGroup`, `license` |
| `/devices/devicerecords/{uuid}/physicalinterfaces`, `/.../etherchannelinterfaces`, `/.../subinterfaces`, `/.../virtualtunnelinterfaces` | I — `name`, `ifName`, `enabled`, `MTU`, `ipv4/static/address`, `securityZone` |
| `/policy/accesspolicies` (+ `/{uuid}/accessrules?limit=1000&expanded=true`) | P — rule `name`, `action` (ALLOW/BLOCK/TRUST/MONITOR), `sourceNetworks`, `destinationNetworks`, `sourcePorts`, `destinationPorts`, `sourceZones`, `destinationZones`, `enabled`, `rulePosition`, `hitCounts` (via `?includeHitCounts` on FDM; on FMC via expanded rules [U]) |
| `/policy/natpolicies/{uuid}/natmanualrules`, `/policy/natpolicies/{uuid}/autonatrules` | N — manual/auto NAT rules |
| `/object/networks`, `/object/networkgroups`, `/object/securityzones`, `/object/ports`, `/object/applications` | IP/Z — `value` (CIDR), `name`, `type`; zones `name`, `interfaceMode` |
| `/devices/devicerecords/{uuid}/routing/staticroutes?expanded=true` | B — static routes (ipv4+ipv6, Global VR in multi-VR mode): `interfaceName`, `selectedNetworks`, `gateway`, `metric` [V — Cisco 7.6/7.7 Quick Start Guide + DevNet FMC Ansible `getStaticRouteModel`]. Per-VR: `.../routing/virtualrouters/{vr}/ipv4staticroutes`, `.../ipv6staticroutes` [V] |
| `/devices/devicerecords/{uuid}/routing/bgp` (+ `.../routing/bgpgeneralsettings`) | B — BGP ipv4/ipv6 address-family models with `neighbors`; general settings carry the local `asNumber` [V — Cisco 7.6 Quick Start Guide + DevNet FMC Ansible `getBGPIPvAddressFamilyModel` + `fmc_openapi` operation table]. Neighbour field names (`ipAddress` / `remoteAs` / `enabled`) are the documented shape, not confirmed against a live device. |
| `/policy/ftds2svpns` (+ `/{uuid}/endpoints?expanded=true`) | V — site-to-site VPN topologies and their endpoints (each endpoint references a `device` and an interface) [V — DevNet FMC Ansible `getAllVpnEndpoint` + cdFMC API docs]. Remote-access VPN objects are GET-only in 7.1 and were not carried. |
| `/health/alerts`, `/deployment/...` | A/C — health alerts, deployment status |

**Response shape [V]:** paginated
`{"items":[{id, name, type, links:[{rel, href}]}], "paging":{offset, limit, count, pages}}`
— default 25/page, `limit` up to 1000; `expanded=true` inlines
referenced objects [V/S].

**Notes.** FMC REST is included with FMC — no extra module [V].
**ASA (legacy):** separate REST API `/api/access`,
`/api/interfaces/physical/<name>`, token auth — still documented [V]
but ASA is a legacy line; build FMC/FTD first and treat ASA as a
fallback. Standalone FTD (FDM) API
`/api/fdm/v6/policy/accesspolicies/{parentId}/accessrules/{objId}?includeHitCounts=true`
[V] is the on-box alternative when no FMC exists.

### 5. Check Point Management API — [S] (vendor API reference via community/secondary; vendor doc portal requires no login for the reference)

**Built:** the `checkpoint` connector reads this API into the graph — gateways, interfaces, access + NAT rulebases, VPN communities. Two shapes were verified live against the vendor reference and community posts, correcting the map: the rulebase nests rules inside sections, and gateway interfaces use `interface-name`, not `name`.

**Auth.** Create an API administrator in SmartConsole (Manage &
Settings > Users & Administrators, API checkbox) with a read-only
profile. `POST https://<mgmt-server>:443/web_api/login` with JSON
`{"user":"…","password":"…"}` → `{"sid":"…"}`. Send
`X-chkp-sid: <sid>` on every call. `POST /web_api/logout` when done.
All commands are `POST /web_api/<command>` with a JSON body — there
are no GET endpoints [S]. `mgmt_cli` on the management server wraps
the same calls (`mgmt_cli -r true show access-rulebase name "Network" --format json`)
[S].

**Read-only endpoints [S]:**

| POST body | Maps to |
|---|---|
| `show-gateways-and-servers {details-level: full}` | D — gateway `name`, `type`, `ipv4-address`, `version`, `hardware`, `interfaces[]` (`interface-name`, `ipv4-address`, `topology`) — the interface field is `interface-name`, verified from community posts, not `name` |
| `show-access-rulebase {name: "<package> Network", details-level: full, use-object-dictionary: false, limit: 500, offset: 0}` | P — `rulebase[]` → `rule-number`, `name`, `source[]` (object names/IPs), `destination[]`, `service[]`, `action` (`name`: Accept/Drop), `track`, `enabled`, `comments`; `objects-dictionary[]` resolves UIDs when `use-object-dictionary: true` |
| `show-nat-rulebase {package: "<package>"}` | N — NAT rules, `original-source/destination`, `translated-source/destination` |
| `show-networks`, `show-hosts`, `show-groups`, `show-services-tcp/udp` | IP — `name`, `subnet4`/`ipv4-address`, `subnet-mask` |
| `show-vpn-communities-star/meshed`, `show-simple-gateways` | V — VPN communities, participants |
| `show-packages` | C — policy packages (which rulebase is installed where) |
| `show-logs {}` | A/F — logs; filterable, but not a topology feed |

**Notes.** Management API is included with R80+ management (Smart-1 /
Security Management Server) — no extra module [S]. **Caveats:** the
rulebase returned is the *management* copy — a gateway may run an older
installed package until `install-policy` runs [S]; SMB locally-managed
devices (e.g. 1590) do **not** use `/web_api` — they use a
base64-encoded clish REST API (`show access-rules`, `show configuration`)
[S]; interfaces are nested under gateways, so the connector must
flatten them.

### 6. pfSense (community REST API v2) — [S] (pfrest, NOT Netgate)

**Built:** the `pfsense` connector reads this API into the graph
(firewall, interfaces, gateways, firewall rules, NAT rules, static
routes, IPsec SAs, WireGuard tunnels). Unreleased — in the next
release after v0.3.3.

**Auth.** Install the package from the shell (it is **not** in Package
Manager): `pkg-static add https://github.com/pfrest/pfSense-pkg-RESTAPI/releases/latest/download/pfSense-2.8.1-pkg-RESTAPI.pkg`
(match the `.pkg` to your pfSense version). System > REST API >
Settings: enable **Key** auth; System > REST API > Keys: create a key
for a dedicated read-only user. Send `X-API-Key: <key>`. A
**read_only** switch (System > REST API) forces the whole API
GET-only [S]. **Reinstall the package after every pfSense upgrade** —
pfSense removes non-Netgate packages on update [S]. Swagger UI is
on-box at System > REST API > Documentation [S].

**Read-only endpoints [S]:**

| GET | Maps to |
|---|---|
| `/api/v2/status/system` | D — hostname, version, CPU/mem/disk/temp, uptime, serial/platform |
| `/api/v2/status/interfaces` | I — per-interface state + byte/error counters |
| `/api/v2/status/gateways` | I/V* — gateway latency, stddev, loss, status (WAN health/failover) |
| `/api/v2/status/carp` | D — CARP/HA + maintenance mode |
| `/api/v2/firewall/rules` | P — rules per interface; `/api/v2/firewall/aliases` for IP groups |
| `/api/v2/firewall/nat/port_forwards`, `/api/v2/firewall/nat/outbound/mappings`, `/api/v2/firewall/nat/one_to_one/mappings` | N — verified against the Axonius adapter docs and the Varga collector docs (the map's `/port_forward`, `/outbound`, `/one_to_one` were wrong) |
| `/api/v2/routing/static_routes` | B — static routes: `destination`, `gateway`, `interface` [S — Axonius adapter docs] |
| `/api/v2/status/ipsec/sas`, `/api/v2/vpn/wireguard/tunnels` | V — IPsec SAs/phase-2, WireGuard tunnels |
| `/api/v2/status/dhcp_server/leases`, `/api/v2/diagnostics/arp_table` | IP — leases, ARP (IP↔MAC↔interface) |
| `/api/v2/diagnostics/config_history/revisions` | C — last config changes |

**Notes.** Package is free (MIT) but **community-maintained by pfrest,
not Netgate** — no vendor support, no stability guarantee, and the
arbitrary-command endpoint (`POST /api/v2/diagnostics/command_prompt`)
must never be called by a read-only connector [S]. Prefer OPNsense
(rank 3) where the user has a choice.

## Not worth building — and why

| Tool | Why not |
|---|---|
| **RANCID** | No API at all (files + email diffs); superseded by Oxidized, which has a REST API and Git history. Parse its files with the generic file adapter if needed. |
| **Ansible / AWX (as a source)** | An executor, not a source of truth — no network-state API; AWX's REST is a job API. Its inventory is already covered by NetBox/Infrahub/Nautobot connectors. |
| **WatchGuard — full rulebase** | No REST API for the rulebase; only blocked-sites via the cloud Firebox Management API. Full policy requires parsing Policy Manager XML — a file-adapter job, not a live connector. |
| **Barracuda CloudGen Firewall** | REST API is documented by examples only, the 8.3 docs are EoL with maintenance discontinued, and the HTTP interface is loopback-only — too fragile to build on. Revisit if Barracuda publishes a supported REST reference. |
| **Fortinet SD-WAN (separate)** | No separate API — it *is* the FortiGate/FortiManager API. A separate connector would duplicate rank 2. |
| **Prisma SD-WAN (separate, for now)** | Duplicates PAN-OS for Panorama/Strata-managed estates; build only for Prisma-only estates, and only after ranks 1–6. |
| **Generic raw NetFlow/sFlow collectors (nfdump, pmacct, FlowViewer, Akvorado as a collector)** | Flow records only, no device inventory or topology — no graph edges beyond what Kentik/ElastiFlow/ntopng already provide as analysers. |
| **Prometheus (as a topology connector)** | Metrics/targets/labels only — no interfaces, policies, VPNs or IPs as a model; useful as a *metrics* sidecar, not a KG connector. |
| **Nagios Core** | Limited CGI/JSON interface, no REST; Icinga 2 (its fork) has a real REST API — build Icinga instead if a Nagios-family connector is ever needed. |
| **Device42 (as a first build)** | Its IPAM/DCIM data duplicates NetBox (already connected) + ServiceNow CMDB (already connected); its only unique value is agentless discovery, which is a discovery feature, not a KG feed. Defer. |
| **Nautobot (as a first build)** | Same reason: duplicates NetBox/Infrahub. Build only on demonstrated demand from Nautobot shops. |
| **Cisco ASA standalone (as a first build)** | Legacy line superseded by FTD/FMC; its REST API (v1.x) is thinner than FMC's. Cover via FMC first; add ASA only for unmanaged-ASA estates. |
| **HAProxy OSS / NGINX OSS** | No REST API in the open-source editions (Runtime socket / config file only). The Enterprise/Plus APIs are real but the OSS gap makes a single connector misleading — use config-file parsing via the generic adapter instead. |
| **SolarWinds IPAM (separate)** | If SolarWinds NPM is ever built, IPAM rides on the same Orion/SWIS API — do not build a second SolarWinds connector. |
| **ThousandEyes / Catchpoint (as topology sources)** | Neither owns inventory; they are path/alert overlays. Only worth a thin alerts/BGP overlay connector, never a device topology connector. |

## Could not verify

- **Exact JSON field casing** for Palo Alto REST responses (v11.1),
  FortiGate `cmdb` policy fields, and OPNsense
  `interfacesInfo`/`source_nat`/`wireguard` sub-paths — all are stated
  from secondary sources or vendor Web Help; confirm against a live
  device / on-box OpenAPI (`/restapi-doc`, FortiOS API schema,
  OPNsense controller source) before coding field mappings.
- **Aruba ClearPass** exact read endpoints and auth scopes;
  **Ruckus RUCKUS One** cloud API vs SmartZone API split; **Versa
  Director** and **VeloCloud Orchestrator** exact endpoint paths
  (only vendor-level existence confirmed).
- **Catchpoint** exact v2 endpoint paths and token types (only
  API existence + auth family confirmed from secondary
  sources). Kentik V5 and ThousandEyes v7 endpoint paths were
  since verified against vendor docs when those connectors
  were built (Dec 11, 2026); neither was tested against a live
  account.
- **FMC** VPN-policy and BGP sub-paths; **Check Point** `show-logs`
  pagination/filter behaviour for a read-only role.
- **Sophos SFOS 23** full endpoint catalogue — the vendor reference is
  an on-box OpenAPI.yaml, not a public URL; the 700-operation figure
  is from a community MCP project, not Sophos.
- **Pricing** for SolarWinds NPM (~$2,995/yr), Plixer Scrutinizer
  (~$12,996/yr), Device42 ($1,449/1k IPs) and pfSense Plus ($129/yr)
  is secondary and may be stale — confirm on vendor pricing pages.
- No live device was available to test any API; only the Palo Alto
  vendor docs page was opened live in the research browser. All other
  vendor claims are via the web index, not a live login.

## Sources

- [V-live] Palo Alto, Access the PAN-OS REST API — https://docs.paloaltonetworks.com/ngfw/api/get-started-with-the-pan-os-rest-api/access-the-rest-api (updated Aug 28 2025; read live 2026-12-10)
- [V] Palo Alto, API Authentication and Security / Get Your API Key — https://docs.paloaltonetworks.com/pan-os/10-2/pan-os-panorama-api/get-started-with-the-pan-os-xml-api/authenticate-your-api-requests
- [S] Fortinet Community, Testing the FortiGate REST API — https://community.fortinet.com/fortigate-3/testing-the-fortigate-rest-api-to-pull-firewall-policy-hit-count-and-other-cmdb-monitor-data-using-a-windows-batch-script-230279 (FortiOS 7.6.7)
- [S] Axonius, Fortinet FortiGate adapter (endpoint list) — https://docs.axonius.com/docs/fortinet-fortigate
- [V] Cisco, FMC REST API Quick Start v10.0, Connecting With a Client — https://www.cisco.com/c/en/us/td/docs/security/firepower/10-0/API/REST/firepower_management_center_rest_api_quick_start_guide_10_0/Connecting_With_A_Client.html
- [V] Cisco, Objects in the REST API (FMC) — https://www.cisco.com/c/en/us/td/docs/security/firepower/730/api/REST/secure_firewall_management_center_rest_api_quick_start_guide_730/Objects_In_The_REST_API.html
- [V] Cisco DevNet, FTD API v6 addAccessRule/getAccessRule — https://developer.cisco.com/docs/ftd-api-reference-v6-ftd-v6-7/addaccessrule/
- [V] Cisco, About the ASA REST API — http://www.cisco.com/c/en/us/td/docs/security/asa/api/asa_rest_api.html
- [S] Check Point API reference (via community) — https://sc1.checkpoint.com/documents/latest/APIs/#cli/show-access-rulebase~v1.8 ; Titania guide — https://docs.titania.com/device-guides/check-point-devices/r80
- [S] OPNsense API taxonomy (25.x) — https://runbook.academy/courses/opnsense/lessons/248-api-endpoints-overview/ ; https://blog.hashhackers.com/blog/opnsense-guide/
- [S] pfSense REST API v2 (pfrest) — https://gladysassistant.com/docs/integrations/external/pfsense/ ; https://securebytes.net/blog/pfsense-rest-api-v2-community-package/
- [V] Juniper, NETCONF get-config/get — https://www.juniper.net/documentation/us/en/software/junos/netconf/topics/task/netconf-requesting-configuration-information-committed-candidate.html
- [V] SonicWall, SonicOS/X 7 About SonicOS and API — https://www.sonicwall.com/support/technical-documentation/docs/sonicos-7-0-about/Content/about-api-cli.htm
- [V] Sophos, REST API access and API keys (SFOS 23.0) — https://docs.sophos.com/nsg/sophos-firewall/23.0/Help/en-us/webhelp/onlinehelp/AdministratorHelp/Administration/APIRestAPI/APIAccessAndKeys/index.html ; release notes — https://docs.sophos.com/releasenotes/output/en-us/nsg/sf_230_rn.html
- [V] Barracuda, CloudGen Firewall REST API (8.3, EoL) — https://documentation.campus.barracuda.com/wiki/spaces/CGFv83/pages/9025039/REST+API
- [V] Zabbix API, host.get — https://www.zabbix.com/documentation/1.8/en/api/host/get
- [V] Ubiquiti Developer Docs, Network API v11.1.61 — https://developer.ui.com/llms.txt
- [V] HPE Aruba Central API Reference Guide 2.5.8 — https://arubanetworking.hpe.com/techdocs/central/pdfs/2.5.8/api-reference-guide.pdf
- [V] Cisco, Catalyst 9800 Programmability (NETCONF/RESTCONF/gNMI) — https://www.cisco.com/c/en/us/td/docs/wireless/controller/technotes/8-8/b_c9800_programmability_telemetry_dg.html
- [V] Cisco DevNet, ACI REST API Guide — https://developer.cisco.com/docs/aci/
- [V] VMware/Broadcom, NSX-T Data Center REST API — https://developer.broadcom.com/xapis/nsx-t-data-center-rest-api/latest/
- [V] Cisco DevNet, SD-WAN vManage v20.13 API Change Log — https://developer.cisco.com/docs/sdwan/20-13/sd-wan-vmanage-v20-13-api-change-log/
- [S] Oxidized README (REST endpoints) — https://raw.githubusercontent.com/Lupul/oxidized/master/README.md
- [S] Nautobot adapter (REST endpoints) — https://docs.axonius.com/docs/nautobot
- [S] Cisco ISE ERS endpoints — https://blogs.cisco.com/cisco-devnet/368-vanillaise-02
- [S] Monitoring/IPAM/flow comparisons — https://tools.resorsit.com/tools/infrastructure-networking/network-mon/ ; https://tools.resorsit.com/tools/infrastructure-networking/ipam/ ; https://www.inferse.com/best/network-traffic-analysis-software/ ; https://pypi.org/project/monitoring-aiops/0.4.1/
