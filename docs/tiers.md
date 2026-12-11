# Which companies, which tools, which telemetry

The graph is only as good as the telemetry feeding it, and the tools
that produce that telemetry depend on the size of the company. A
10-person shop does not run NetBox; a 10,000-person enterprise does
not run its WAN on a single UniFi controller. This page maps the
landscape: what each tier runs, what telemetry each tool produces,
which connector in this project reads it, and what is still missing.

## The tiers

| | Large (enterprise) | Medium (mid-market) | Small (SMB / branch) |
|---|---|---|---|
| **Typical stack** | NetBox / Nautobot / Infrahub as source of truth; Batfish for change verification; Suzieq / Kentik for observed state; ServiceNow CMDB; Equinix Fabric; AWS / Azure / GCP; SD-WAN (Cisco, Palo Alto) | Meraki or DNA Center for campus + WAN; Aruba Central; Fortinet; LibreNMS for monitoring; a CMDB, often ServiceNow or a spreadsheet that became one | UniFi / Omada / MikroTik; OPNsense or pfSense firewalls; LibreNMS or the vendor's own dashboard; cloud (one VPC, one interconnect); a single ISP, maybe two |
| **How topology is known** | Intended state in NetBox/Infrahub; actual state from Suzieq, LLDP, BGP | Mostly the vendor controller (Meraki/DNAC); LLDP for the rest | The controller, or SNMP walks; often one person's head |
| **Connectors here** | `netbox`, `infrahub`, `suzieq`, `batfish` (verify), `servicenow`, `aws`, `azure`, `equinix`, `bgp` | `meraki`, `dna_center`, `librenms`, `snmp_lldp`, `servicenow` | `librenms`, `snmp_lldp`, `file` |
| **What the graph adds** | Joins intended and actual state (drift), crosses from services to the network, verifies fixes | Gives the controller's data a service context the controller never had | Gives a small network the same troubleshooting and change-impact reasoning an enterprise buys |

The tiers are a guide, not a fence. A medium company can run NetBox;
a large one can run Meraki at the edge. The connectors are per-system,
so a company mixes them however its network is actually built.

## Telemetry: every kind, and who produces it

| Telemetry | What it is | Produced by | Connector | Status |
|---|---|---|---|---|
| Intended topology | Sites, devices, circuits, prefixes as planned | NetBox, Nautobot, Infrahub | `netbox`, `infrahub` | Done |
| Observed topology | What is actually connected, right now | LLDP/CDP, Suzieq, LibreNMS | `snmp_lldp`, `suzieq`, `librenms` | Done |
| Device state | Up / down / degraded, model, firmware | SNMP polling, Suzieq, LibreNMS, Meraki, DNAC | `suzieq`, `librenms`, `meraki`, `dna_center` | Done |
| Interface state | Oper state, speed, MTU, description | SNMP polling, Suzieq, LibreNMS | `suzieq`, `librenms` | Done |
| Interface errors | Error counters and rates per interface | SNMP polling, LibreNMS | — | **Gap.** The API returns them; the ontology has no error-rate property yet. Next ontology addition. |
| Flows | Who talked to whom, how much, when | NetFlow / sFlow / IPFIX, VPC Flow Logs, Kentik | `kentik` | Done (bounded top-flow query as FlowRecord + Metric; sampled, windowed, no invented health). File-based flow import for collector-less shops is still open. |
| BGP state | Session state, prefixes advertised, flaps | BGP feeds, Suzieq, LibreNMS, BMP | `bgp` (file), `suzieq`, `librenms` | Done |
| Routing | RIBs, OSPF/IS-IS adjacency | Batfish (config), routing daemons | `batfish` (verify only) | Partial. No live routing-state connector yet. |
| Config state | What the config says, and what changed | Batfish, Oxidized, Nautobot | `oxidized`, `batfish` (verify only) | Partial. Oxidized contributes backed-up devices + config version history (metadata only — config text deliberately never pulled); Batfish verifies modelled config. |
| Cloud state | VPCs, subnets, interconnects, gateways | AWS / Azure / GCP APIs, Equinix Fabric | `aws`, `azure`, `equinix` | Done |
| Alerts | What is firing, on which device | LibreNMS, Suzieq, monitoring | `librenms` | Done |
| Logs | Syslog, device logs, flow logs | Syslog servers, cloud logging | — | **Gap.** `Log` exists in the ontology (from the service side); no network-log connector yet. |
| Traces | Request paths across services | OpenTelemetry, Jaeger | — | **Gap.** `Trace` exists in the ontology; no collector connector yet. |
| Service graph | Services, dependencies, runtime, telemetry | Backstage, ServiceNow CMDB, custom KG | `backstage`, `servicenow`, `custom-kg` | Done |
| Changes | What changed, when, by whom | Change systems, CMDB, maintenance windows | `oxidized` (config versions), `servicenow` (relationships only) | Partial. Config changes are covered as ChangeEvents; no general change-feed (tickets/windows) connector yet. |

"Done" means a connector exists, is tested against a fake transport,
and its export passes SHACL. None of the live connectors has been
verified against a production account — that is stated on each
connector, and it stays true until someone runs one against the real
thing.

## Value beyond troubleshooting

Troubleshooting is the first use, not the only one. The same graph
answers:

- **Change impact.** "If we take this link down for maintenance, what
  breaks, and is there a failover?" — `change_impact` (CLI
  `query --type change-impact`, MCP tool `change_impact`). It reads
  the blast radius of the changed nodes, finds the service
  dependencies whose network path runs through them, and checks each
  against the healthy interconnects that do not depend on the change.
  Verdicts: `no service impact`, `mitigated`, `blocking`, or
  `service impact, no modeled path` (services are affected but the
  bridge has no path to check — the impact is real, the route is not
  modeled, and the answer says so instead of guessing).
- **Fault isolation.** An incident's blast radius narrows the fault
  to a segment — a site, a device, a link, a carrier — before anyone
  opens a ticket. The agent does this today by walking the dependency
  path and checking each hop's status against the evidence; the next
  step is segment-level isolation, partitioning the graph into fault
  domains so the agent can say "the fault is inside this segment"
  rather than naming one hop.
- **Drift: intended vs actual.** NetBox says what the network should
  look like; Suzieq and LibreNMS say what it does look like. Load
  both, and the graph shows where they disagree — a device that exists
  in one and not the other, a link up in one and down in the other.
  The queries for this are the existing ones (`blast_radius`,
  `stale_nodes`, `spof`); a dedicated drift query is the next step.
- **Capacity and risk.** Link utilization from interface telemetry,
  single points of failure (`spof`), and carrier concentration
  (`carrier_blast_radius`) are the same graph read for planning
  instead of incidents.
- **Compliance and audit.** Firewall rules in force on a subnet
  (`firewall_rules`), the YANG mapping for config alignment, and
  SHACL validation of the whole graph are the audit surface.

## What is deliberately not here

The graph does not replace the tools it reads from. It is not a source
of truth (NetBox/Infrahub are), not a config verifier (Batfish is), not
an observability platform (Suzieq/Kentik/LibreNMS are), and not a
time-series store. It is the layer that joins those answers next to
the service graph so an agent — or a team planning a change — can
reason across them. See [`comparison.md`](comparison.md) for the full
positioning.
