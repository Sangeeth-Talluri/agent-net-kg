# Changelog

All notable changes to agent-net-kg are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.3.4] - 2026-12-11

### Added

- PRTG connector (`prtg`): rank #24 in the connector map
  (grouped there with SolarWinds NPM and Icinga; PRTG built
  first as the largest SMB/mid-market installed base of the
  three). HTTP API (`GET /api/table.json`, `PRTG_URL` plus
  `PRTG_API_TOKEN` or `PRTG_USERNAME` + `PRTG_PASSHASH` —
  credentials ride in the query string by PRTG's design and the
  passhash is password-equivalent, so HTTPS and a read-only
  user). Groups become Site nodes (monitoring grouping, not
  necessarily a physical site; summarized state in the
  description, no status — Site is outside the status domain)
  with PART_OF parent groups; devices become NetworkDevice
  nodes LOCATED_AT their group, identity from the monitored
  hostname where PRTG monitors by name (merging with
  LibreNMS/Zabbix), host IP as Interface + IPAddress. The
  sensor pull is bounded by `PRTG_MAX_SENSORS` (default 5000)
  in two merged passes — alarm-state sensors first
  (`filter_status` 4/5/10/13/14), then all sensors to the cap —
  so truncation cannot silently drop alarms; observing sensors
  become Metric nodes (last value + status in the description),
  alarm-state sensors (Down, Down Partial, Down Acknowledged,
  Warning, Unusual — PRTG's own alarms list) become Alert
  nodes MONITORS their device. Status codes verified against
  the Paessler manual: Up up, Warning/Unusual degraded,
  Down/Down-Acknowledged/Down-Partial down; paused (by user /
  dependency / schedule / license / until) and unknown states
  carry no status — paused is not down, unknown is not up —
  and mint neither Metric nor Alert. Caveats: no live PRTG
  server was available — fake-transport tested against
  vendor-documented table shapes and status codes; historic
  data, channel-level detail (channels collapse to the
  sensor's last value), maps, notification triggers, tickets
  and dependencies beyond the parent group/device are not
  carried; sensors past the cap are not carried.
- Cisco ISE connector (`ise`): rank #23 in the connector map
  (paired there with Aruba ClearPass; ISE built as the more
  widely deployed of the two) — the identity/policy bridge, not
  topology inventory. ERS API (`/ers/config/...` on the PAN,
  HTTP Basic, `ISE_URL` / `ISE_USERNAME` / `ISE_PASSWORD`;
  ERS must be enabled and the user needs the ERS Operator or
  ERS Admin role) plus MnT active sessions
  (`/admin/API/mnt/Session/ActiveList` XML, optional
  `ISE_MNT_URL` for a separate Monitoring node, bounded by
  `ISE_MAX_SESSIONS`, default 500, `0` disables; MnT absence on
  a dedicated PAN is tolerated). NADs become NetworkDevice
  nodes (Switch/WirelessController/Firewall/Router only where
  the Device Type group says so plainly) LOCATED_AT Site nodes
  minted from Location groups, management host IPs as
  Interface + IPAddress (subnet registrations described, not
  minted as a host); endpoint identity groups and TrustSec
  SGTs become SecurityZone nodes; authorization profiles
  become FirewallPolicy nodes (access type, VLAN, dACL
  described; a named SGT APPLIES_TO its zone); active sessions
  become MAC-keyed endpoint Server nodes with framed IP,
  DEPENDS_ON their NAD (matched by NAS IP, referenced stub if
  unlisted) and MEMBER_OF their identity group/SGT where the
  session reports one. Security: NAD detail payloads carry
  RADIUS/TACACS shared secrets and SNMP communities — the
  connector whitelists the fields it reads and never copies
  secret-bearing fields into the graph (pinned by test);
  endpoint MACs/IPs and session user names are carried as
  identity data. Policy presence is not enforcement state, so
  no node carries an invented up/down status. Caveats: no
  live ISE was available — fake-transport tested against
  vendor-documented ERS `SearchResult` paging/detail-envelope
  and MnT ActiveList XML shapes; full policy sets and
  authorization rules (OpenAPI), endpoint profiling/posture,
  guest/BYOD, pxGrid, TrustSec egress matrix/SGACLs and
  Aruba ClearPass are not carried; session identity-group/SGT
  field names vary by version and are read tolerantly.
- ThousandEyes connector (`thousandeyes`): rank #22 in the
  connector map (paired there with Catchpoint; ThousandEyes
  built as the more widely deployed of the two), built as the
  map directs — an alert/path overlay, never a topology
  source. API v7 (`https://api.thousandeyes.com/v7`, OAuth2
  bearer token `THOUSANDEYES_API_TOKEN`, optional
  `THOUSANDEYES_API_URL` / `THOUSANDEYES_ACCOUNT_GROUP_ID`) —
  correcting the map's "REST API v2" cell: the current API is
  v7, and the agents/tests/test-results/path-vis/alerts
  schemas were read live from the Cisco DevNet reference on
  Dec 11, 2026. Agents become Server nodes LOCATED_AT a Site
  named by their reported location, with private/public IPs
  (registration is not health, no status); tests become Trace
  nodes DEPENDS_ON their target (ServiceEndpoint, IPAddress,
  or the target agent for agent-to-agent; enabled is config,
  not health). Bounded results for enabled network-capable
  tests (agent-to-server, agent-to-agent, http-server; at
  most `THOUSANDEYES_MAX_TESTS` tests over
  `THOUSANDEYES_WINDOW`, default 10 / `1h`, at most
  `THOUSANDEYES_MAX_RESULTS` rows per test, latest round per
  agent kept): network results as a measured end-to-end Link
  (status derived from that round's loss/latency only —
  100% loss or no latency reads down, any loss degraded —
  with `latencyMs` and a Metric carrying avg/min/max latency,
  jitter and loss) on a NetworkPath the test MEASURES;
  path-vis hop detail for the latest round per (test, agent),
  at most `THOUSANDEYES_MAX_PATH_DETAILS` calls, as hop
  IPAddress nodes PART_OF their reported IPPrefix (merging
  with the IPAM connectors) with the originating
  AutonomousSystem by `as:<asn>` id, hop Links with per-hop
  RTT (Atlas traceroute precedent). Active alerts become
  Alert nodes MONITORS their test (rule names from one
  `/alerts/rules` call; cleared alerts skipped; alerts and
  per-test result calls failure-tolerant). HAL cursor
  pagination followed for at most 10 pages, only under the
  configured API base. Caveats: no live ThousandEyes account
  was available (commercial SaaS, quote/usage-based) —
  fake-transport tested against vendor-documented v7 shapes;
  the API is rate-limited (429 reported with the caps to
  lower); dashboards, BGP route-visualization detail,
  DNS/voice/page-load/web-transaction result detail, endpoint
  agent data and alert suppression windows are not carried.
- SonicWall connector (`sonicwall`): rank #21 in the
  connector map. SonicOS REST API (`/api/sonicos`, HTTP Basic
  login; `SONICWALL_URL` / `SONICWALL_USERNAME` /
  `SONICWALL_PASSWORD`, optional `SONICWALL_VERIFY_TLS`) —
  auth, enablement and endpoint shapes checked against
  SonicWall KB articles and the community `sonicapi` client
  on Dec 11, 2026: the API module is disabled by default
  (403 until enabled, with RFC-2617 Basic auth), supported on
  Gen7 and Gen6 6.5.4+, one concurrent API session, no REST
  logs/alerts. Session discipline is the point: login never
  uses `override` (never preempts another admin — a busy box
  fails with that explanation), `/config-mode` is never
  called and pending config never committed,
  `/non-config-mode` is posted right after login to release
  any config lock, and `DELETE /auth` logout always runs in
  a finally (all pinned by tests). The firewall becomes a
  Firewall node (firmware/model/hostname from `/version`
  where reported); interfaces carry live link status from
  `/reporting/interfaces/ipv4/status` (no-link/disabled read
  down, unrecognised reads degraded, never an invented up)
  with IPs and zone membership; zones hold interfaces
  IN_ZONE; Gen7 security policies (Gen6 access-rules
  fallback) and NAT policies become
  FirewallPolicy/FirewallRule/NATRule (enabled allow mints
  zone-to-zone DEPENDS_ON); site-to-site VPN policies become
  VPNTunnel nodes (degraded/unknown — SonicOS publishes no
  live tunnel state for policy-based VPNs; disabled is
  down). Caveats: no live SonicWall was available —
  fake-transport tested against vendor-documented shapes,
  exact field casing per build unconfirmed and parsing
  accepts plausible aliases; each collection is
  failure-tolerant and discovery raises only if every
  collection fails. IPv6, address/service objects, route
  policies, SSL VPN/GroupVPN, HA, users, logs/alerts and
  NSM-managed fleets are not carried; this reads one
  firewall, and the credential should be treated as
  sensitive (no true read-only API role on most builds).

- Kentik connector (`kentik`): rank #20 in the connector map,
  closing the flows gap in `docs/tiers.md`. V5 Admin + Query
  APIs (`X-CH-Auth-Email` + `X-CH-Auth-API-Token` headers;
  `KENTIK_AUTH_EMAIL` / `KENTIK_API_TOKEN`, optional
  `KENTIK_API_URL` for the EU cluster) — endpoints, auth and
  query shape verified against Kentik's knowledge base on
  Dec 11, 2026. Sites become Site nodes; registered devices
  become NetworkDevice/Router nodes LOCATED_AT their site with
  sending/SNMP IPs (registration is not health, so no status);
  interfaces are fetched per device, bounded by
  `KENTIK_MAX_DEVICES` (default 200), failure-tolerant. One
  bounded top-flow query (`KENTIK_FLOW_WINDOW_SECONDS` default
  3600, `KENTIK_TOP_FLOWS` default 25 clamped to the API's
  documented topx maximum of 40) grouped by source/destination
  IP and AS becomes FlowRecord nodes between IPAddress
  endpoints with a Metric carrying reported bit rates and
  byte/packet totals, plus AutonomousSystem nodes — observed
  sampled traffic proving packets passed in the window, never
  an invented up/down (a Link would force a status, so it is
  deliberately not used). The documented `/api/next/v5`
  topXdata path is tried first with a plain `/api/v5` fallback.
  Caveats: no live Kentik account was available (commercial
  SaaS, quote/trial-only) — fake-transport tested against
  vendor-documented shapes; the V5 APIs are vendor-deprecated
  in favour of V6 gRPC, so this will need a rewrite if V5
  query access is retired; Admin/Query rate limits are counted
  separately; byte/packet-total aggregates beyond Kentik's
  generated avg/p95/max set are requested but unverified (rows
  carry what the response reports); flows are not attributed
  to the exporting device/interface, and BGP route tables,
  synthetics, alerting and SNMP OID data are not carried.

- Sophos Firewall connector (`sophos`): rank #19 in the
  connector map. SFOS 23 local REST API only
  (`/api/firewall-config/v1`, Bearer API key;
  `SOPHOS_URL` / `SOPHOS_API_KEY`, optional
  `SOPHOS_VERIFY_TLS`) — verified against Sophos' SFOS 23.0
  help and API Reference on Dec 11, 2026: the REST API exists
  only from SFOS 23.0 (GA 2026-11-04), API access is off by
  default and restricted to allowed IP hosts, keys inherit the
  creator administrator's profile and live one year. The
  firewall becomes a Firewall node (identity from the
  configured URL — no verified device-info endpoint, so no
  model/firmware is invented); interfaces carry IPs/MTU and
  status only when reported (status information is
  vendor-listed as unsupported in v23 REST, so nothing is
  invented); zones hold interfaces IN_ZONE; firewall rules
  (enabled accept mints zone-to-zone DEPENDS_ON; rule groups
  are unsupported in v23 REST) and NAT rules become
  FirewallPolicy/FirewallRule/NATRule; IPsec connections become
  VPNTunnel nodes (up only when reported active, down when
  disabled/disconnected, otherwise degraded/unknown).
  Caveats: no live Sophos firewall was available and the full
  endpoint catalogue is not publicly indexed — collection
  paths follow Sophos' documented naming convention and are
  404-tolerant individually, field parsing accepts plausible
  camelCase aliases, and discovery raises if every collection
  404s (pre-23 firmware / API access off) instead of returning
  an empty graph; confirm paths against the firewall's
  downloaded OpenAPI.yaml. Pre-23 XML API and Sophos Central
  (Fusion) are not covered; host/service objects, users,
  web/app/IPS policies, SD-WAN profiles, SSL VPN, RED,
  wireless, HA and logs are not carried.

- Juniper SRX connector (`juniper_srx`): rank #18 in the
  connector map (rank #17 Nautobot skipped per the map's own
  guidance — it duplicates NetBox/Infrahub). The SRX becomes a
  Firewall node; logical interfaces carry IPs and status from
  the reported oper-status (admin-down reads down, unknown
  reads degraded, never an invented up); security zones hold
  their member interfaces IN_ZONE; security policies
  (from-zone/to-zone/global, inactive statements described as
  such) and source/destination/static NAT rules become
  FirewallPolicy/FirewallRule/NATRule; IPsec VPNs become
  VPNTunnel nodes whose status comes from the active-SA list
  when that RPC answers (absent = down, RPC unavailable =
  degraded/unknown); static routes and configured BGP
  neighbours (session state not pulled, described as config
  presence) are carried too. Junos REST API: RPC-over-HTTPS
  `POST /rpc/<name>` with Basic auth
  (`JUNIPER_SRX_URL` / `JUNIPER_SRX_USERNAME` /
  `JUNIPER_SRX_PASSWORD`, read-only user; optional
  `JUNIPER_SRX_VERIFY_TLS`) — the REST service is off until
  configured under `[edit system services rest]` (HTTPS :3443
  by default). Both Junos JSON encodings are normalized
  (operational `[{data: …}]` leaves vs configuration plain
  leaves / `[null]` presence statements). Tested with a fake
  transport — no live SRX was available, RPC names/field
  shapes come from Juniper's REST API Guide and NETCONF/CLI
  references (the IPsec SA RPC is the least certain shape,
  hence the tolerant parse); address books, applications,
  screens, UTM profiles, logical systems/tenants, chassis
  cluster state, flows and logs are not carried.

- Oxidized connector (`oxidized`): rank #16 in the connector
  map — config backup inventory + version history, closing the
  config-state gap in `docs/tiers.md`. Backed-up nodes become
  device nodes (Firewall/Router/Switch/LoadBalancer only where
  the Oxidized model name maps cleanly to a role — `ios`/`junos`
  span roles and stay plain NetworkDevice), LOCATED_AT a Site
  node minted from their Oxidized group, management IP literal
  as Interface + IPAddress (`ip:<addr>`, merging as everywhere;
  a DNS management address is described, not minted), and the
  recent config versions from `/node/version/<full_name>.json`
  become ChangeEvent nodes APPLIES_TO their device with commit
  oid/date/author/message metadata only
  (`OXIDIZED_VERSION_LIMIT`, default 20, 0 disables).
  Read-only GETs only: `/node/fetch` is never called, so config
  text (which can contain secrets) never enters the graph, and
  node `vars` are never read (they often hold per-device
  credentials, returned unredacted by oxidized-web). Backup
  outcome rides in descriptions, never as device status — a
  successful backup is not "up" and `no_connection` is not
  "down". oxidized-web has no auth of its own (network
  placement / reverse proxy); optional `OXIDIZED_USERNAME` /
  `OXIDIZED_PASSWORD` send Basic auth for the proxy, optional
  `OXIDIZED_VERIFY_TLS`. Duplicate device names across groups
  get source-scoped ids so they cannot collide. Tested with a
  fake transport — no live Oxidized instance was available,
  field shapes come from the project README and observed client
  shapes; version history needs the git/gitcrypt output (the
  per-node version call is failure-tolerant, so file-output
  installs still contribute devices/groups/IPs), and config
  text/diffs, interface detail beyond the management address,
  and the backup queue are not carried.

- Cisco SD-WAN vManage connector (`vmanage`): rank #15 in the
  connector map — the WAN overlay graph (a different controller
  from DNA Center). WAN edges become SDWANEdge nodes (labels
  Router + NetworkDevice), vSmart/vBond/vManage controllers
  become NetworkDevice nodes with their role described, each
  LOCATED_AT a Site node minted from `site-id`; per-edge BFD
  sessions become VPNTunnel nodes TERMINATES_AT both edges (one
  tunnel per edge pair / colour pair / encapsulation,
  deduplicated across the two directions BFD reports, worst
  reported state wins, `latencyMs` plus loss/jitter carried when
  the session record reports them); control connections become
  Link nodes TERMINATES_AT the edge and its controller peer; and
  active alarms (7-day query window) become Alert nodes
  MONITORS their device when identified. No new ontology class
  was needed. Session auth: form POST `/j_security_check` for
  the `JSESSIONID` cookie, `GET /dataservice/client/token` for
  the `X-XSRF-TOKEN`, best-effort `POST /logout`
  (`VMANAGE_URL` / `VMANAGE_USERNAME` / `VMANAGE_PASSWORD`,
  read-only user; optional `VMANAGE_VERIFY_TLS`); a failed login
  returns 200 with the HTML login page and is detected by the
  non-empty body. Status maps from reported reachability +
  device status (reachable+warning/error is degraded,
  unreachable is down) and BFD/control session state (init is
  degraded; unmapped states mint no link). Per-edge real-time
  queries are failure-tolerant, so an unreachable edge's tunnels
  still appear from the peer side. Tested with a fake transport
  — no live vManage was available, field shapes come from the
  vendor API docs; templates/policy detail, app-route
  statistics aggregates (per-tunnel latency/loss/jitter history),
  DPI, OMP peers/routes, interface detail, events/audit log and
  multi-tenancy views are not carried, and the alarms query
  window can miss a still-active alarm raised over 7 days ago.

- VMware NSX connector (`nsx`): rank #14 in the connector map —
  the VM-estate overlay + distributed firewall. Tier-0/Tier-1
  gateways become Router nodes (labels Firewall + NetworkDevice,
  Tier-1 DEPENDS_ON its Tier-0, locale-service interfaces with
  IPs CONNECTS_TO their segment), segments become
  LogicalNetwork/VLAN nodes DEPENDS_ON their gateway with subnet
  IPPrefix nodes using the same `prefix:<cidr>` ids
  NetBox/Infoblox/phpIPAM mint, groups become SecurityZone nodes
  (criteria summarised, not exploded), distributed firewall
  security policies/rules become FirewallPolicy/FirewallRule
  (policy APPLIES_TO its scope groups; an enabled ALLOW rule is a
  source-zone DEPENDS_ON destination-zone edge, DROP/REJECT and
  disabled rules mint no edge), and load balancer virtual
  servers/pools/members become ServiceEndpoint/ServerPool/Server
  (the VIP -> pool -> member edge, VIP DEPENDS_ON its LB
  service's Tier-1). No new ontology class was needed. Policy API
  under `/policy/api/v1/infra` (tier-0s, tier-1s + locale-service
  interfaces, segments, domains/groups/security-policies/rules,
  lb-services/lb-pools/lb-virtual-servers), cursor-paged, HTTP
  Basic auth (`NSX_URL` / `NSX_USERNAME` / `NSX_PASSWORD`,
  read-only/Auditor user; optional `NSX_DOMAIN`,
  `NSX_VERIFY_TLS`); LB/locale-service/domain surfaces are
  404-tolerant. The Policy API is desired state, not realized
  state — no node carries an up/down status, and disabled
  rules/virtual servers/pool members are flagged "(desired
  state)" in descriptions instead. Tested with a fake transport
  — no live NSX Manager was available, field shapes come from
  the vendor Policy API docs; transport zones, edge
  clusters/nodes, transport nodes, BGP/static routes, NAT,
  gateway firewall, VPN, DHCP/DNS, segment ports, VM inventory,
  realized state/alarms, federation (`/global-infra`) and
  projects are not carried, and NSX is now VCF-bundle-only
  licensing.

- phpIPAM connector (`phpipam`): rank #13 in the connector map —
  the free IPAM most likely in shops without Infoblox/NetBox.
  Sections become LogicalNetwork nodes (organisational containers,
  not physical sites; nested sections PART_OF their master),
  subnets become IPPrefix nodes with the same `prefix:<cidr>` ids
  NetBox/Infoblox mint (so IPAMs merge and drift shows; folder
  subnets skipped, nested subnets PART_OF their master), addresses
  become IPAddress nodes PART_OF their prefix and ASSIGNED_TO their
  device's interface when phpIPAM links one, VLANs/VRFs become
  VLAN/VRF nodes with subnets MEMBER_OF them, and devices become
  NetworkDevice nodes with a management Interface + IPAddress. No
  new ontology class was needed. REST API under `/api/<app>/`
  (`sections/`, `subnets/`, `addresses/all/` with per-subnet
  fallback for phpIPAM < 1.5, `addresses/tags/`, singular
  `vlan/`/`vrf/` with plural fallback, `devices/`), app-id + token
  auth (`PHPIPAM_URL` / `PHPIPAM_APP_ID`, plus `PHPIPAM_TOKEN`
  static app token or `PHPIPAM_USERNAME` + `PHPIPAM_PASSWORD` to
  mint a session token via `/user/`; optional
  `PHPIPAM_VERIFY_TLS`). Address tags (Used/Reserved/Offline/DHCP)
  are IPAM bookkeeping, not live health — carried in the
  description, never mapped to up/down status; SNMP community /
  v3 passphrase fields on device records are never read into the
  graph. Tested with a fake transport — no live phpIPAM instance
  was available, field shapes come from the vendor API docs;
  custom fields, NAT, racks/locations, circuits, L2 domains beyond
  the VLAN domain id, and DNS/DHCP enforcement (phpIPAM enforces
  neither) are not carried, and overlapping address space across
  VRFs/sections merges onto one prefix/ip node by design.

- Aruba Central connector (`aruba_central`): rank #12 in the
  connector map — the HPE access layer, same wireless/access value
  as UniFi for Aruba estates. Sites become Site nodes; APs become
  AccessPoint nodes (radios as Interface nodes with their reported
  status), switches AccessSwitch, gateways Firewall (labels
  Router/SDWANEdge), all LOCATED_AT their site with status mapped
  honestly from the reported device `status` (Up/Online up,
  Down/Offline down, Degraded/Warning degraded — never invented
  up); wired + wireless clients become Server + Interface +
  IPAddress nodes DEPENDS_ON the AP/switch/gateway Central reports
  them associated with — the edge that makes an AP outage explain
  its clients; open notifications become Alert nodes MONITORS the
  device when the alert identifies one (closed ones skipped). No
  new ontology class was needed. Classic Central REST API Gateway
  monitoring APIs (`/central/v2/sites`, `/monitoring/v2/aps`,
  `/monitoring/v1/switches|gateways|clients/wireless|clients/wired`,
  `/central/v1/notifications`), paged `limit`/`offset`, sequential
  list calls only (Central allows ~7 calls/sec/customer; a 429 is a
  clear error, not a retry loop). Auth is OAuth2 against the
  regional API gateway (`ARUBA_CENTRAL_BASE_URL`): a pre-generated
  `ARUBA_CENTRAL_ACCESS_TOKEN`, or client id/secret + refresh
  token to mint one (`POST /oauth2/token`,
  `grant_type=refresh_token`; Classic Central has no plain
  client-credentials grant and the rotated refresh token is not
  persisted). Tested with a fake transport — no live Aruba Central
  tenant was available, field shapes come from the vendor docs and
  published example responses; switch/gateway ports, WLANs/SSIDs,
  gateway tunnels/SD-WAN overlay, client signal/channel, rogue
  APs, topology neighbours and statistics are not carried, clients
  carry no status (association is not health), and the New Central
  (GreenLake) API surface is not covered yet. Clients and
  notifications are 404-tolerant for tenants without them.

- UniFi connector (`unifi`): rank #11 in the connector map — the
  SMB/branch access layer. Sites become Site nodes; devices become
  Firewall (gateway feature) / AccessSwitch (switching) /
  AccessPoint (accessPoint) nodes LOCATED_AT their site, with
  status mapped honestly from the device `state` enum (ONLINE up,
  OFFLINE/DELETING down, UPDATING/ADOPTING/PENDING_ADOPTION/
  CONNECTION_INTERRUPTED/ISOLATED degraded — never invented up);
  networks become VLAN nodes, firewall zones SecurityZone nodes
  (member networks IN_ZONE), firewall policies a per-site
  FirewallPolicy APPLIES_TO the gateway with a FirewallRule per
  policy (ALLOW -> allow, BLOCK/REJECT -> deny, raw action and
  disabled state in the description), and connected clients Server
  + Interface + IPAddress nodes DEPENDS_ON the uplink AP/switch
  the API reports — the edge that makes an AP outage explain its
  clients. No new ontology class was needed. Official Network
  Integration API (OpenAPI v11.1.61; requires Network >= 9.0.108 /
  UniFi OS >= 4.1.9), `X-API-KEY` auth (`UNIFI_URL` /
  `UNIFI_API_KEY`, optional `UNIFI_VERIFY_TLS` for self-signed
  console certificates), paged list envelopes, console URL or
  Site Manager cloud-connector base. Tested with a fake transport
  — no live UniFi console was available, field shapes come from
  the official OpenAPI; port/radio interfaces, device uplink
  topology, SSIDs, client signal/channel, VPN/WAN objects and
  pending-adoption devices are not carried, firewall traffic
  filters are summarised in rule descriptions rather than
  modelled, and clients carry no status (connectedAt is not a
  health state). Firewall zones/policies are 404-tolerant for
  older Network versions.

- Cisco ACI connector (`aci`): rank #10 in the connector map —
  the data-centre policy graph. Fabric nodes become Switch /
  NetworkDevice nodes (spines CoreSwitch, leaves AccessSwitch,
  controllers NetworkDevice) with status mapped honestly from
  `fabricSt`/`adSt` plus the health score (100 up, 1-99 degraded,
  0 or out-of-service down); tenants, application profiles and
  EPGs become LogicalNetwork / BusinessApplication / SecurityZone
  nodes, VRFs and bridge domains carry the L2/L3 context
  (EPG -> BD -> VRF), contracts become FirewallPolicy nodes with
  the edge that matters — consumer EPG DEPENDS_ON provider EPG —
  and endpoints (`fvCEp`) become Server + Interface + IPAddress
  nodes MEMBER_OF their EPG, CONNECTS_TO the leaf port APIC
  learned them on. No new ontology class was needed. APIC REST
  class queries with token auth (`POST /api/aaaLogin.json`,
  `APIC-cookie`; `APIC_URL` / `APIC_USERNAME` / `APIC_PASSWORD`,
  optional `APIC_VERIFY_TLS`), paged, best-effort logout. Tested
  with a fake transport — no live APIC was available, field
  shapes come from the APIC REST documentation; faults/events,
  contract subjects/filters (ports), L3Outs and multi-site are
  not carried, and endpoints carry no status (learned is not up).

- F5 BIG-IP connector (`f5`): rank #9 in the connector map — the
  VIP -> pool -> member edge, the missing service-to-backend link
  in the graph. Virtual servers become ServiceEndpoint nodes
  DEPENDS_ON their pool and on the BIG-IP (LoadBalancer node),
  pools become ServerPool nodes (new ontology class, with a SHACL
  shape; `status` domain extended to Server/ServerPool/
  ServiceEndpoint), and pool members/nodes become Server nodes
  MEMBER_OF their pool, with interfaces and IPs. Status is mapped
  honestly from F5's `state` + `session` pair: `checking`/
  `unchecked` is degraded, never up; a disabled session is down;
  pool status is derived from its members and an enabled VIP
  mirrors its pool. iControl REST with token auth
  (`POST /mgmt/shared/authn/login`, `X-F5-Auth-Token`;
  `F5_URL` / `F5_USERNAME` / `F5_PASSWORD`, optional
  `F5_VERIFY_TLS`). Tested with a fake transport — no live BIG-IP
  was available, field shapes come from the iControl REST docs;
  statistics endpoints are not pulled, and iRules, SSL
  profiles/certs, SNAT pools, GTM objects and HA state are not
  carried.

- Infoblox connector (`infoblox`): rank #8 in the connector map —
  the authoritative IP/prefix/DNS source in enterprises that run
  NIOS. Networks become IPPrefix nodes with the same
  `prefix:<cidr>` ids NetBox mints (the two IPAMs merge; drift is
  visible), USED IPv4 addresses become IPAddress nodes PART_OF
  their prefix (DNS name, MAC, lease state, conflict flag carried;
  UNUSED space skipped so a big grid cannot flood the graph), and
  host records become Server nodes whose interface links their
  IPv4/IPv6 addresses. WAPI REST with Basic auth and `_paging`
  (`INFOBLOX_URL` / `INFOBLOX_USERNAME` / `INFOBLOX_PASSWORD`,
  optional `INFOBLOX_WAPI_VERSION`, `INFOBLOX_NETWORK_VIEW`,
  `INFOBLOX_VERIFY_TLS`). No ontology changes needed. Tested with a
  fake transport — no live Grid Master was available, field shapes
  come from the WAPI documentation; IPv6 networks/addresses and
  DHCP ranges/leases as separate nodes are not pulled yet.

- Zabbix connector (`zabbix`): the seventh connector, ranked #7 in
  the connector map — the monitoring source most likely to already
  hold the graph's devices and alerts. Monitored hosts become
  NetworkDevice nodes (status from host availability), host
  interfaces become Interface nodes with IPs, `net.if.*` items
  become Metric nodes hanging off the device (last value + units in
  the description), and active problems become Alert nodes linked to
  their host via the problem's trigger. JSON-RPC 2.0
  (`POST /api_jsonrpc.php`, Bearer API token, `ZABBIX_URL` /
  `ZABBIX_TOKEN`). No ontology changes needed. Tested with a fake
  transport, like the other connectors — no live Zabbix server was
  available, and the field shapes come from the vendor docs.
  Zabbix host interfaces carry no oper state, so Interface nodes
  carry no status rather than an invented one; items are matched to
  their host, not to a specific interface (the `net.if.*` key's
  SNMP ifIndex has no counterpart in the host interface list);
  problems are point-in-time only, not history; unmonitored hosts
  are skipped.

- Free demo deployment (Render stack, all six pieces — code is built,
  tested, and pushed; the Render service went live Dec 10 at
  https://agent-net-kg-demo.onrender.com, and the demo page is live
  on the docs site):
  1. **Streamable HTTP transport** (`kg_builder/demo_app.py`):
     the MCP server over Streamable HTTP (`stateless_http=True`) at
     `/mcp`, served by uvicorn on `$PORT` (default 8000) via
     `kg-demo` or `kg-mcp --http` (needs the `http` extra); the
     stdio server is unchanged — `kg-mcp` with no flags still runs
     stdio, and the MCP Registry entry stays stdio.
  2. **Thin demo API** (same app, same process): `GET /api/health`,
     `POST /api/troubleshoot` (`{"symptom": "..."}`),
     `GET /api/blast-radius?id=<node id>`,
     `GET /api/graph` (capped at 2000 nodes / 5000 relationships).
     Rule-based agent only — no LLM key needed or read. Memory
     backend with all three sample datasets
     (`KG_BACKEND=memory KG_CONNECTORS=demo,campus,datacenter`);
     CORS allows only the GitHub Pages origin and localhost.
  3. **Dockerfile + `render.yaml`**: HTTP entrypoint by default
     (`docker-entrypoint.sh`; `KG_TRANSPORT=stdio` runs the plain
     MCP server instead — that is what the llm-on-a-stick service
     sets, so it is unaffected); Render Free Blueprint for web
     service `agent-net-kg-demo` (`plan: free`, health check
     `/api/health`). Free limits: 512 MB RAM, 0.1 CPU, 750 hrs/mo,
     no card, GitHub OAuth; sleeps after 15 min idle, ~1 min to wake.
  4. **Deploy workflow** (`.github/workflows/deploy.yml`): builds
     the image and pushes `ghcr.io/sangeeth-talluri/agent-net-kg:demo`
     and `:latest` to GHCR on every push to main. It deploys
     nothing — Render deploys straight from the repo's Dockerfile.
  5. **Front-end** (`docs/site/demo.html`, linked from the docs
     site): troubleshoot form, graph explorer, blast-radius lookup.
     It points at the deployed API through one line at the top of
     its script (`const DEMO_API_BASE =
     "https://agent-net-kg-demo.onrender.com"` — wired in once the
     Render service went live Dec 10, and the docs site updated the
     same evening); it defaults to the local API when served
     locally.
  6. **Docs** (`docs/guide.md`, README, this entry): the Render
     Free path end to end, env vars (`KG_BACKEND`, `KG_CONNECTORS`,
     `PORT`, `KG_TRANSPORT`), the GHCR visibility flip, the
     front-end wiring, and how to run the demo locally.
  Caveats: there is no Docker on this machine, so the image was
  verified by the CI build (deploy workflow run succeeded), not
  locally. The Render service went live Dec 10 (the repo owner
  created it from `render.yaml` and flipped the GHCR image from
  private to public); the root URL 404'd at first because the app
  had no root route — fixed the same evening with a landing page.

- Internet-intel enrichment bundle (`internet_intel`): the third
  live-data connector — PeeringDB + CAIDA AS Rank + IHR (Internet
  Health Report, IIJ) enriching one ASN (`INTERNET_INTEL_ASN`,
  default `15169`), all three keyless and read-only over plain
  JSON/HTTPS, no API key anywhere. PeeringDB
  (`GET https://www.peeringdb.com/api/ix/<id>` and
  `/api/netixlan?ix_id=<id>`, IX id from `INTERNET_INTEL_IX`,
  default `1`, Equinix Ashburn) maps the IX to a new
  `InternetExchange` class and each member network to a new
  `AutonomousSystem` class (`asn`), linked by a new `peersAt` rel;
  the configured ASN's name comes from `/api/net`. CAIDA AS Rank
  (GraphQL `POST https://api.asrank.caida.org/v2/graphql`,
  `{ asn(asn:"15169") { asn asnName rank cone { numberAsns } } }`)
  adds `rank` and `cone` (customer-cone size in ASNs, new datatype
  properties) to the `AutonomousSystem`, with `asnName` as the name
  fallback. IHR
  (`GET https://ihr.iijlab.net/ihr/api/hegemony/?asn=<asn>&
  timebin__gte=...&timebin__lte=...`, last 24h) maps hegemony to a
  `Metric` on the AS — one per origin AS, top 5 by hegemony at the
  latest timebin — and
  (`GET https://ihr.iijlab.net/ihr/api/disco/events/
  ?streamname=<asn>&streamtype=asn&starttime__gte=...`, last 24h)
  maps each disconnection event to an `Alert`. The `network_delay`
  endpoint is deliberately not mapped in v1 (3.1M rows/hour
  unfiltered; it needs probe/landmark endpoints resolved to ASNs
  first). Bounded by `INTERNET_INTEL_MAX_MEMBERS` (default 200 —
  IX 1 has ~430 netixlan rows (177 unique member ASNs), so the bound bites on real IXes) and 5
  hegemony origins; nothing is fetched unfiltered. Each source
  fails independently: one source erroring still returns what the
  others produced (recorded in the connector's `last_failures`),
  and only all three failing raises a clean `ConnectorError`.
  Zero disco events is a valid empty result, not a failure.
  Tested with fake transports (PeeringDB IX + members, AS Rank
  rank/cone, hegemony top-5, disco -> `Alert`, single-source
  failure, all-failing, member bound, SHACL conformance) plus a
  live test for AS15169 / IX 1 (see below). Ontology now 685
  triples, 90 classes, 49 object properties, 35 datatype
  properties. No live vendor device: all three sources are public
  Internet data.

  Live-tested 2026-12-10 (env-gated test, run once): PeeringDB
  returned IX 1 (Equinix Ashburn) with 430 netixlan rows (177
  unique member ASNs — one ASN can hold several netixlan entries),
  AS Rank returned AS15169 rank 1629 with cone 20, IHR returned
  current hegemony rows for AS15169 — all three parsed into the KG
  and the export passed SHACL. Two shapes in the research report
  were wrong against the live data and are corrected here: the IX
  object has no `net_set` of its own (the report's `net_set` is
  the *org's* member list — IX membership comes from
  `/api/netixlan`, whose rows carry `asn`/`net_id`/IPs but no
  network name, so member AS nodes carry an ASN and no name), and
  the disco endpoint has no `asn` filter (it filters by
  `streamname`, the bare ASN number, plus `streamtype=asn`, and
  requires a time parameter). IHR hegemony is per-origin-AS, not
  a single scalar — at the latest timebin many origins sit at
  `hege: 1.0` — hence the top-5 `Metric` nodes. IHR also rejects
  a `format` param on `/hegemony/` (JSON is the default) and
  answers with a 301 to the trailing-slash URL, which `requests`
  follows. The live disco dataset looks stale in this IHR
  instance (a 40-day window returns 0 events; from 2025-01-01
  the latest event is 2025-01-17), so the live run for AS15169
  found zero disco events — a valid empty result, and the
  disco -> `Alert` mapping is covered by the fake-transport
  tests.

- RIPE Atlas connector (`atlas`): the second live-data
  connector — real traceroute hops + RTTs and a live ping stream
  from the public RIPE Atlas platform, keyless and read-only on
  public measurements (creating new measurements needs a free
  RIPE Atlas account + key, and v1 has no create path). REST:
  `GET https://atlas.ripe.net/api/v2/measurements/<id>/results/
  ?format=json&start=<iso>&stop=<iso>` (default measurement
  `ATLAS_MEASUREMENT` `5001`, the always-on traceroute to
  k.root-servers.net; `ATLAS_START` / `ATLAS_STOP` optional ISO
  dates/datetimes, default the last 24h, max 7-day window).
  Streaming: `wss://atlas-stream.ripe.net/stream/
  ?client=agent-net-kg`, subscribing to `ATLAS_PING_MEASUREMENT`
  `1001` for `ATLAS_STREAM_SECONDS` seconds (default 30, 0
  disables it). Each hop's `from` IP becomes an `IPAddress`
  (confidence 0.9 — measured, not configured); consecutive hops
  become `Link`s with the far hop's RTT as `latencyMs` plus a
  `Metric` per RTT; a whole run becomes a `Trace` attached to the
  `NetworkPath` it measured. A ping result becomes a `Link`
  (the measured end-to-end path, not a single physical hop) with
  the mean RTT and a `Metric` with min/mean/max. `*` hops are
  skipped, never invented: a run with no identifiable hop is
  skipped entirely, and a run with fewer than 2 identifiable hops
  yields its `IPAddress` nodes but no `Link`. Bounded by
  `ATLAS_MAX_RESULTS` (default 100) per half — and enforced at
  the network: the REST response is parsed incrementally as it
  streams and the download stops once enough results are
  ingested, because a full 24h of measurement 5001 is hundreds
  of MB (one hour alone is ~24 MB). Streaming shares the
  `websocket-client` optional extra with `ris_live`
  (`pip install -e ".[ris-live]"`); without it the streaming half
  fails cleanly naming the extra. Live-tested 2026-12-10: 100
  traceroute runs from measurement 5001 parsed into 614 IPs,
  543 links, 441 metrics, 98 paths and 100 traces, SHACL-clean;
  the 1001 ping stream delivered 100 results in ~3s (the bound
  was hit, so the 30s stream ended early), parsed into `Metric`s,
  SHACL-clean. Two shapes in the research report's sample payload
  were wrong against the live data and are corrected here: each
  hop carries three replies (Paris traceroute), not one, and real
  results carry extra fields (`lts`, `endtime`, `size`,
  `paris_id`), all ignored. One live run hit a 30s read timeout
  while the server was still generating the 24h response, so the
  REST timeout is 120s. No new ontology classes: the first hop's
  RTT has no link to hang a `Metric` on, so it is kept in the
  `Trace` description, and the `Trace` -> `NetworkPath` edge is
  emitted as `net:measures`, not yet declared in `ontology.ttl`.
  No live vendor device: Atlas is a public measurement platform.

- RIPE RIS Live connector (`ris_live`): the first live-data
  connector — real-time BGP announcements and withdrawals from one
  RIPE route collector over a keyless websocket
  (`wss://ris-live.ripe.net/v1/ws/?client=agent-net-kg`, no API key,
  no login). One RRC only (`RIS_LIVE_RRC`, default `rrc00`), bounded
  by `RIS_LIVE_DURATION` seconds (default 60) and
  `RIS_LIVE_MAX_UPDATES` UPDATEs (default 200) — never the unbounded
  firehose; `RIS_LIVE_PREFIX` / `RIS_LIVE_PEER` filter the subscribe
  when set. An UPDATE becomes a `BGPUpdate` event node (new ontology
  class, with `timestamp`, `type` announce/withdraw, `asPath`,
  `prefixes`, `nextHop`, linked to its `BGPPeer` and, for
  announcements, its `Route`s) plus the `BGPPeer` (`asn`) and
  `Route` (`destination`, `nextHop`) it describes; withdrawals
  produce a `BGPUpdate` with no `Route`. `websocket-client` is an
  optional extra (`pip install -e ".[ris-live]"`); without it the
  connector fails cleanly naming the extra. Live-tested 2026-12-10:
  200 UPDATEs from rrc00 in ~3s parsed into `BGPPeer` + `Route` +
  `BGPUpdate` and the export passed SHACL. Two shapes in the
  research report's sample payload were wrong against the live
  stream and are corrected here: every UPDATE arrives wrapped in a
  `{"type": "ris_message", "data": {...}}` envelope, and `peer_asn`
  arrives as a string (`"7018"`), not an integer. The subscribe
  asks for `require: "announcements"`, so withdrawal-only UPDATEs
  are not delivered live (the withdrawal mapping is covered by
  fake-transport tests); no flap logic in v1 — `BGPUpdate` is the
  foundation for later time-based reasoning. Unparseable UPDATEs
  are skipped, never invented. No live vendor device: RIS Live is
  a public stream.

- pfSense connector (`pfsense`): the sixth firewall connector,
  ranked #6 in the connector map — firewall, interfaces (with IPs),
  gateways (WAN health: latency, loss, status), firewall rules,
  NAT rules (port forwards, outbound mappings, one-to-one), static
  routes, IPsec SAs (live state) and WireGuard tunnels, through the
  community REST API v2 (`PFSENSE_URL` / `PFSENSE_API_KEY`, `X-API-Key`
  header). pfSense has no native API — this needs the community
  **pfSense-pkg-RESTAPI** package (pfrest, not Netgate), installed
  from the shell and reinstalled after every pfSense upgrade; the
  package's `read_only` switch forces the API GET-only. The NAT
  sub-paths in the map were wrong and are corrected here from the
  Axonius adapter docs and the Varga collector docs, which agree:
  `/firewall/nat/port_forwards`, `/firewall/nat/outbound/mappings`,
  `/firewall/nat/one_to_one/mappings` (not `/port_forward`,
  `/outbound`, `/one_to_one`). The arbitrary-command endpoint
  (`POST /api/v2/diagnostics/command_prompt`) is never called.
  Tested with a fake transport, like the other connectors — no live
  device was available, and the field casing comes from secondary
  sources. Aliases, DHCP leases, the ARP table, CARP/HA status and
  OpenVPN servers are not carried. No ontology changes needed: it
  reuses the `Route` class the FMC work added.

- Check Point Management API connector (`checkpoint`): the fifth
  firewall connector, ranked #5 in the connector map — gateways,
  interfaces (with IPs), access rules and NAT rules from a policy
  package, and VPN communities from a Check Point management server
  (`CHECKPOINT_URL` / `CHECKPOINT_USER` / `CHECKPOINT_PASSWORD`;
  session auth — the connector logs in for a `sid` and logs out when
  discovery finishes, so use a dedicated API user with a read-only
  profile; `CHECKPOINT_PACKAGE` optional, `CHECKPOINT_LAYER`
  default `Network`). Tested with a fake transport, like the other
  connectors — no live device was available. Two shapes were verified
  live against Check Point's own API reference and community posts
  rather than taken from the map: the access rulebase's section-nested
  rules and the gateway interface field, which is `interface-name`,
  not `name`. The rulebase is the management copy, so interfaces
  carry no invented live status and a rule means "configured", not
  "installed"; auto-generated NAT rules are skipped; the VPN
  community participant keys are unverified, so a community whose
  participants cannot be identified is skipped, never invented.
  Networks, hosts and groups are not carried as nodes (named policy
  objects, like FortiGate's address objects) — their names appear in
  the rule descriptions. No ontology changes needed: it reuses the
  `Firewall` / `FirewallPolicy` / `FirewallRule` / `NATRule` /
  `VPNTunnel` classes the PAN-OS connector added.

## [0.3.3] - 2026-12-10

### Added

- OPNsense connector (`opnsense`): the third firewall connector,
  ranked #3 in the connector map — firewall, interfaces (with IPs),
  filter rules from the automation rule set, outbound NAT rules, and
  WireGuard peers from an OPNsense firewall (`OPNSENSE_URL` /
  `OPNSENSE_API_KEY` / `OPNSENSE_API_SECRET`; HTTP Basic auth with the
  API key + secret). Tested with a fake transport, like the other
  connectors — no live device was available. The interfaces overview
  sub-path, the source_nat endpoint and the WireGuard field shapes
  are unverified (secondary sources only), so those two calls are
  404-tolerant and skip cleanly when the module is absent; the
  per-interface rule set, aliases, IPsec/OpenVPN tunnels, routes and
  DHCP leases are not carried. No ontology changes needed: it reuses
  the `Firewall` / `FirewallPolicy` / `FirewallRule` / `NATRule` /
  `VPNTunnel` classes the PAN-OS connector added.

- Cisco Firepower Management Center connector (`fmc`): the fourth
  firewall connector, ranked #4 in the connector map — managed FTD
  firewalls, interfaces (with IPs), security zones, access policies
  and rules (with hit counts), NAT rules, static routes, BGP peers,
  and site-to-site VPN topologies from an FMC
  (`FMC_URL` / `FMC_USERNAME` / `FMC_PASSWORD`; token auth — the
  connector exchanges the credentials for a 30-minute token and
  revokes it when discovery finishes, so use a dedicated API user).
  The first version's caveats are fixed: the token is now revoked
  (`POST /api/fmc_platform/v1/auth/revokeaccess`, best-effort), the
  access policy assigned to each device is carried (`APPLIES_TO`,
  from the device record's `accessPolicy` reference), static routes
  come from the device-level `.../routing/staticroutes` endpoint
  (new `Route` class with `destination` / `nextHop` / `metric`,
  `HAS_ROUTE` from the device and `ROUTES_VIA` to the egress
  interface), BGP peers come from `.../routing/bgp` with the local
  AS from `.../routing/bgpgeneralsettings`, and VPN topologies come
  from `/policy/ftds2svpns` with their endpoints. Tested with a fake
  transport, like the other connectors — no live device was
  available. FMC reports configuration, not live state, so a BGP
  peer or VPN tunnel carried here is configured, with status "up"
  when enabled and "down" when explicitly disabled; the BGP
  neighbour field shape was verified only from Cisco's docs, so a
  neighbour the connector cannot positively identify is skipped,
  never invented. Health alerts and deployment status are not
  carried; standalone FTD (FDM) and legacy ASA are separate APIs
  and are not covered.

## [0.3.2] - 2026-12-10

### Added

- Palo Alto PAN-OS connector (`panos`): the first firewall connector,
  ranked #1 in the connector map — firewall, interfaces (with IPs),
  security zones, security rules, NAT rules, and IPSec tunnels from a
  PAN-OS firewall or Panorama (`PANOS_URL` / `PANOS_API_KEY` /
  `PANOS_VSYS`, default `vsys1`; `PANOS_API_VERSION`, default `11.0`).
  REST API for config plus the XML API for device identity
  (`show system info`); tested with a fake transport, like the other
  connectors — no live device was available.
- Ontology additions for the PAN-OS connector: `NATRule` (a
  `FirewallRule` subclass — PAN-OS keeps NAT rules in the same Policies
  tree as security rules) with `sourceTranslation` and
  `destinationTranslation` datatype properties, and `action` declared
  as a datatype property (the RDF export already emitted it; it was
  previously undeclared). Ontology now 610 triples, 86 classes,
  26 datatype properties.
- Fortinet FortiGate connector (`fortigate`): the second firewall
  connector, ranked #2 in the connector map — firewall, interfaces
  (with IPs and speeds), security zones, firewall policies joined
  with live hit counts / bytes from the monitor API, and IPSec
  tunnels from a FortiGate (`FORTIGATE_URL` / `FORTIGATE_API_KEY` /
  `FORTIGATE_VDOM`, default `root`). Bearer-key auth against the
  FortiOS REST API (`/api/v2/cmdb` for config, `/api/v2/monitor` for
  state); tested with a fake transport, like the other connectors —
  no live device was available, and the monitor stats field names
  come from secondary sources. No ontology changes needed: it reuses
  the `Firewall` / `FirewallPolicy` / `FirewallRule` /
  `SecurityZone` / `VPNTunnel` classes the PAN-OS connector added.
- Gemini LLM backend for the troubleshooting agent (`agent/llm.py`):
  `LLM_PROVIDER=gemini` (or `--llm-provider gemini`) summarizes the
  same graph evidence with a Gemini model over the REST API
  (`GEMINI_API_KEY` or `GOOGLE_API_KEY`, `GEMINI_MODEL` default
  `gemini-3.5-flash-lite` (2.0-flash and 2.5-flash are not available
  to new keys — 2.5-flash returns 404 for them; the live test used
  3.5-flash-lite); no extra dependency beyond `requests`). Tested
  against a fake HTTP transport and live-tested with a real key via
  the custom Gemini connector: the summary correctly cites the
  degraded link, the maintenance change and the failover, without
  inventing facts. Replicate remains the default.

## [0.3.1] - 2026-12-10

### Added

- Service-graph adapters, so the bridge layer maps onto the service
  graph you already have instead of asking you to adopt a new one:
  - Backstage connector (`backstage`): the software catalog API
    (Systems, Components, APIs, Resources) mapped onto the bridge
    layer — `dependsOn` from catalog `dependsOn` and `consumesApis`
    (resolved through the providing Component), `exposesEndpoint`
    from `providesApis`.
  - ServiceNow CMDB service-graph mapping: `cmdb_ci_service` and
    `cmdb_ci_appl` become `BusinessService` / `BusinessApplication`,
    and `cmdb_rel_ci` relationships become `dependsOn` or `runsOn`
    (direction from the `cmdb_rel_type` name). A CI's management IP
    is now a proper `Interface` + `IPAddress` instead of a bare
    property on the device.
  - Custom-KG adapter (`custom-kg`): bring your own service graph as
    a JSON export plus a YAML mapping file (source labels ->
    ontology classes, source rel types -> dependencies, endpoint
    host property).
  - Bridge builder (`kg_builder/bridge.py`): runs after discovery on
    the merged topology and materializes a `ServiceDependency` +
    `NetworkPath` for each dependency whose services have a
    resolvable hosting device and a network path between them.
    Dependencies without a host or a path keep their plain
    `dependsOn`.
- Benchmark task 14 (`bridge_path_custom_kg`): the bridge on a
  custom-KG service graph + a file-loaded network, scored 14/14.
- Ontology additions for a service-oriented KG's runtime shape:
  `RuntimePlatform` (where a service runs: a GKE cluster, a PCF
  foundation, a cloud region, an on-prem data center) with the
  `platformType` datatype property (gke, pcf, cloud, onprem, ...);
  `Log` and `Trace` beside `Metric`; `hasTelemetry` from a service
  to its metrics, logs, traces and alerts; `runsOn` now ranges over
  a server *or* a runtime platform. The custom-KG adapter's mapping
  gains `platforms`, `telemetry` and `telemetry_rels` keys, and the
  bridge only counts a device as a host (a platform is context, not
  a path element). A worked fixture mirrors that shape
  (`tests/fixtures/runtime-service-graph.json`,
  `runtime-service-mapping.yaml`, `runtime-network.json`), with
  benchmark task 15 scoring it (15/15).
- `docs/service-graphs.md`: the adapter mappings and the bridge.
- Change impact (`kg_builder/impact.py`): what breaks if a node
  changes — the blast radius of the changed nodes, the service
  dependencies whose network path runs through them, and a failover
  candidate for each (a healthy cloud interconnect that does not
  depend on the change). Verdicts: `no service impact`, `mitigated`,
  `blocking`, or `service impact, no modeled path`. Exposed as the
  `change-impact` query type and the 8th MCP tool
  (`change_impact`), with benchmark task 16 scoring it (16/16).
- LibreNMS connector (`librenms`): observed device, interface, BGP
  and active-alert state from the LibreNMS REST API v0
  (`LIBRENMS_URL` / `LIBRENMS_TOKEN`) — the telemetry source for the
  small and medium networks that run it. Port speed comes from
  `ifHighSpeed` with an `ifSpeed` fallback; LibreNMS reports no
  device role, so devices land as plain `NetworkDevice`.
- `docs/tiers.md`: which tools large, medium, and small companies
  use, which telemetry each kind produces and which connector reads
  it, the gaps that remain (flows, interface error rates, logs,
  traces, routing state, config backup), and the value beyond
  troubleshooting (change impact, fault isolation, drift, capacity,
  compliance).
- `docs/connectors.md`: the full connector map for the next builds —
  50 network and firewall tools across 10 categories with licence,
  read-only API and telemetry per tool, a ranked build order
  (firewalls first: Palo Alto, Fortinet, OPNsense, Cisco FMC,
  Check Point, pfSense), deep API detail (exact endpoints + auth
  flows) for the top 6 firewalls, the tools not worth a connector,
  and what could not be verified. Only the Palo Alto vendor docs
  were verified live; the rest is vendor docs and secondary
  sources, and no API was tested against a live device.

### Fixed

- The LinkML generator's union-range handling: `any_of` was emitted
  as bare class names, which `linkml generate` rejects. It now emits
  a list of slot expressions (`- range: <Class>`). This was latent
  until `runsOn` and `hasTelemetry` gained union ranges.
- The memory backend's query dispatch: the `dependencies_using`
  query (`d.id AS dependency`) was caught by the `_dependency_chain`
  branch (`d.id AS dep` is a substring of it). The dispatch now
  checks for `AS dependency` first, with a comment saying why.

## [0.3.0] - 2026-12-09

### Added

- Verification of proposed fixes (`kg_builder/verify.py`): the agent
  can check a failover recommendation against the graph before trusting
  it (`verify_failover`: target exists, healthy, a link, independent of
  the failing node), exposed as `kg-troubleshoot --verify`, as the
  `verify` query type, and as the 7th MCP tool. A Batfish path
  (`BatfishVerifier`, optional `batfish` extra) proves a proposed config
  change will not break reachability in the model — Batfish models
  configs, not live state. Tested with fake sessions; no live Batfish
  server was available here.
- Suzieq connector (`suzieq`): observed state from the Suzieq REST API
  v2 — devices, interfaces, BGP sessions, timestamped — with
  `SUZIEQ_URL` / `SUZIEQ_API_KEY`. NetBox says what the network should
  look like; Suzieq says what it does look like now.
- Infrahub connector (`infrahub`): devices, interfaces and IP addresses
  from Infrahub's GraphQL API, with `INFRAHUB_URL` /
  `INFRAHUB_API_TOKEN` / `INFRAHUB_BRANCH`. Uses raw GraphQL (no SDK)
  for fake-transport testability.
- Third dataset: a data center (`sample-instances-datacenter.ttl`,
  connector `datacenter`) — two data centers with a spine-leaf fabric,
  an MPLS backbone between them, and a branch on a single MPLS circuit
  (the only SPOF). The benchmark grows to 13 tasks, 13/13 exact.
- File connector (`file`): load a topology from a JSON file
  (`KG_TOPOLOGY_FILE`) — fixtures, one-off imports, and the canary
  topologies the llm-on-a-stick entry plants.
- IETF NMOP / YANG alignment (`docs/yang-mapping.yaml`,
  `docs/yang-mapping.md`): every ontology term mapped to its YANG
  module and path, or marked explicitly as having no YANG equivalent
  (sites, carriers, and the whole agent bridge layer).
- LinkML single source of truth (`linkml/`): `schema.yaml` generated
  from `ontology.ttl` (82 classes, 67 slots), plus generated JSON
  Schema and JSON-LD context, with a CI job that fails if the generated
  files drift. The ontology stays the source of truth; LinkML is the
  derived view that gives JSON Schema and JSON-LD for free.
- `SECURITY.md`: vulnerability reporting, credential handling, and the
  known trade-offs (DNA Center TLS, demo database passwords, Batfish
  modelling configs not live state).
- MCP Registry entry prepared (`server.json`, validated against the
  official schema; `docs/mcp-registry.md`): `kg-mcp` as
  `io.github.Sangeeth-Talluri/agent-net-kg`, pending the PyPI publish.
  The publish workflow (`.github/workflows/publish-registry.yml`) is
  manual only, OIDC, no stored secrets.
- llm-on-a-stick entry (`llm-on-a-stick/`): a new section with 4 tasks
  (basic/intermediate/advanced/expert, one floor) that grade a model on
  using `kg-mcp`, with canary values planted per run. The task files
  validate against the framework's schema; `stick task validate` still
  needs a lab with Docker.
- `Dockerfile` for the `kg-mcp` server image (used by the
  llm-on-a-stick service and by anyone who wants the server in a
  container).
- Ontology additions: `net:description` (incidents, changes, evidence,
  root causes, remediation actions) and `net:speedMbps` (interfaces);
  `net:status` now also applies to interfaces, with a new
  `InterfaceShape` in SHACL.

### Changed

- **Breaking:** DNA Center TLS verification is now on by default.
  Deployments with a self-signed certificate must set
  `DNAC_VERIFY_TLS=false` (the connector warns while it is off).
- Docker Compose services now bind `127.0.0.1` only; the Neo4j and
  Fuseki passwords are demo defaults overridable with `NEO4J_PASSWORD`
  and `FUSEKI_ADMIN_PASSWORD`.
- CI runs `pip-audit` (after upgrading pip, so the audit covers the
  project rather than the runner toolchain).
- The MCP server gains a 7th tool, `verify_failover`.
- The ontology is now 547 triples (82 classes, 45 object properties,
  22 datatype properties); `owl:versionIRI` is now version-based
  (`…/network/0.3.0`) instead of date-based.

### Fixed

- The memory backend's `troubleshoot` CLI printed "Service: not found":
  the store is per-process and the CLI never loaded discovery. The
  loader now loads in-process for `query`, `kg-troubleshoot` and
  `kg-mcp` (and `load` says so when the backend is memory). The README's
  memory-backend example is corrected to a single command.
- The `differentialReachability` Python call shape and the Infrahub
  `InfraIPAddress` kind name are documented as unverified (research
  caveats), and the connectors avoid relying on either.

## [0.2.0] - 2026-12-09

### Added

- NetBox connector (`netbox`): read-only import of sites, devices,
  circuits, circuit terminations, and prefixes from the NetBox API, with
  `NETBOX_URL` / `NETBOX_TOKEN` / `NETBOX_SITE`. Every node carries
  `discoverySource "NetBox API"`, `confidence 0.9`, and `lastSeen`, so
  the graph can show drift between intended state (NetBox) and actual
  state (live connectors). Covered by tests with a fake transport,
  including a SHACL-conformance check on the exported topology.
- MCP server (`kg-mcp`): the graph as tools for AI assistants —
  `blast_radius`, `bridge_path`, `bgp_flaps`, `spof`, `what_changed`,
  `troubleshoot` over stdio (MCP Python SDK 2.x). Tested through the
  MCP protocol against the real demo graph in memory.
- SPARQL playground: Fuseki service under the `sparql` Docker Compose
  profile, `scripts/load_sparql.py` to load the graph, the 12 queries
  extracted from `troubleshooting-queries.md` into `sparql/queries/`
  (kept in sync by CI), and a YASGUI page at `docs/site/sparql.html`.
  The playground queries are tested: they parse, and the blast-radius
  and bridge queries return the right answers against the sample graph.
- Second dataset: a small campus (`sample-instances-campus.ttl`,
  connector `campus`) with a ground-truth single point of failure — one
  WAN circuit, one ISP. The SPOF query returns NorthCampus; Acme
  returns none. Closes good first issue #1.
- Scored benchmark (`scripts/run_benchmark.py`, `BENCHMARKS.md`): the
  10 troubleshooting queries against ground truth on both datasets —
  11/11 exact in this release, enforced by CI.
- Demo video (`docs/assets/demo.mp4`, 91 seconds): the terminal demo
  with narration, script in `docs/assets/demo-narration.txt`.
- `net:name` datatype property in the ontology: the demo connector and
  RDF export already used it; the ontology now defines it.

### Fixed

- The SPOF SPARQL query targeted `net:BranchOffice` only; it now
  targets `net:Site`, matching the Cypher query and the campus dataset.
- The NetBox connector initially had the circuit (a `Link`) providing
  connectivity to the site; the ontology says the `Carrier` does. The
  carrier node now carries `providesConnectivityTo`.

## [0.1.0] - 2026-12-09

First public release.

### Added

- Network topology ontology (OWL/RDF, Turtle): 8 layers from business
  services down to physical devices and links, plus an agent bridge layer
  (ServiceDependency, NetworkPath, Hypothesis, Evidence, RootCause,
  TroubleshootingSession) so troubleshooting agents can cross from the
  service graph into the network layer.
- Sample dataset: a fictional generic enterprise ("Acme Corp") with branch
  offices, a distribution center, HQ data center, Equinix Ashburn, AWS and
  Azure, dual ISPs, SD-WAN, firewalls, Direct Connect and ExpressRoute,
  plus a live incident (checkout latency from a degraded Direct Connect
  and a flapping BGP peer).
- Working Python pipeline: normalized topology model, idempotent Cypher
  MERGE loader, and graph backends for FalkorDB (default) and Neo4j.
- Connectors for Cisco Meraki, Cisco DNA Center, AWS, Azure, Equinix
  Fabric, SNMP LLDP, ServiceNow CMDB, and BGP files, plus a built-in demo
  connector that needs no credentials.
- Rule-based troubleshooting agent CLI (`kg-troubleshoot`) with an
  optional Replicate-hosted LLM summary.
- 10 troubleshooting queries as Cypher and SPARQL: blast radius, path
  trace, service-to-network bridge, single points of failure, "what
  changed?", firewall block check, BGP flap, carrier blast radius, MTU
  mismatch, and stale topology.
- SHACL shapes (`shapes/agent-net-kg.shacl.ttl`) validating the sample
  data and every connector export in CI, with a deliberately-broken
  fixture that must fail.
- RDF export (`kg_builder/export.py`): any connector topology exports
  to Turtle in the ontology's terms, so live data can be validated with
  SHACL and queried with SPARQL.
- JSON-LD context (`agent-net-kg.context.jsonld`) generated from the
  ontology, so the same facts are consumable as JSON.
- Generated ontology documentation (`docs/site/`) and a comparison page
  (`docs/comparison.md`) explaining how this project relates to NetBox,
  Nautobot, Infrahub, Batfish, and Suzieq.
- GitHub Actions CI: Turtle parsing, SHACL validation, blast-radius and
  bridge smoke tests, pytest, and ruff.
- Launch kit: logo, banner, and a 60-second terminal demo GIF.
