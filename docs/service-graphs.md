# Service graphs: Backstage, ServiceNow CMDB, and your own KG

The agent bridge layer starts at the service graph: which services
exist, and which depends on which. agent-net-kg does not ask you to
adopt a new service graph. It adapts to the one you already have.

There are three adapters. All three produce the same thing — service
nodes and `dependsOn` relationships in the ontology's terms — and the
bridge builder (`kg_builder/bridge.py`) then joins them to the network
graph. A dependency gets a `ServiceDependency` + `NetworkPath` only
when both services have a resolvable hosting device and a path exists
between those devices. Anything else keeps its plain `dependsOn`:
the dependency is known, the path is not, and the graph says so.

## Backstage (`backstage`)

Reads the software catalog API (`GET /api/catalog/entities`).

```bash
export BACKSTAGE_URL=https://backstage.example.com
export BACKSTAGE_TOKEN=<token>   # optional; some catalogs allow anonymous reads
KG_CONNECTORS=backstage python -m kg_builder.cli load
```

| Catalog entity | Becomes |
|---|---|
| System | `BusinessService` (`svc:<name>`) |
| Component, type `service` | `APIService` (`app:<name>`) |
| Component, type `website` | `WebApplication` |
| Component, type `database` | `Database` |
| Component, anything else | `BusinessApplication` |
| API | `ServiceEndpoint` (`endpoint:<name>`) |
| Resource, type `database` | `Database` |
| Resource, anything else | `BusinessApplication` |

Relationships:

- A Component's `system` — the System depends on the Component.
- A Component's `dependsOn` (entity refs like
  `component:default/payment-api`) — a `dependsOn` to that Component
  or Resource.
- A Component's `consumesApis` — a `dependsOn` to the Component that
  `providesApis` that API. This is how a service-to-service dependency
  through an API becomes a graph edge.
- A Component's `providesApis` — the service `exposesEndpoint` the
  API's endpoint.

Backstage does not know which device hosts a service, so a Backstage
dependency gets a network path only when the hosting is known from
another source (a `runsOn` from the CMDB, an endpoint host from a
custom KG). Until then the bridge query returns the dependency with
no path — the honest answer for a service-only graph.

## ServiceNow CMDB (`servicenow`)

Reads `cmdb_ci`, `cmdb_rel_ci` and `cmdb_rel_type` via the Table API.
Read-only.

```bash
export SERVICENOW_INSTANCE=https://acme.service-now.com
export SERVICENOW_USERNAME=<user>
export SERVICENOW_PASSWORD=<pass>
KG_CONNECTORS=servicenow python -m kg_builder.cli load
```

| CI class | Becomes |
|---|---|
| `cmdb_ci_service` | `BusinessService` (`svc:snow-<sys_id>`) |
| `cmdb_ci_appl` | `BusinessApplication` (`app:snow-<sys_id>`) |
| `cmdb_ci_db_instance`, `cmdb_ci_database` | `Database` (`db:snow-<sys_id>`) |
| `cmdb_ci_router`, `cmdb_ci_ip_switch`, `cmdb_ci_firewall`, `cmdb_ci_server`, `cmdb_ci_lb`, `cmdb_ci_access_point` | the matching device class |

Relationships come from `cmdb_rel_ci`, with the type resolved through
`cmdb_rel_type` (the type is a `sys_id` in the relationship row, so
the name has to be looked up):

| Relationship type name | Becomes |
|---|---|
| `Depends on::Used by` | the child `dependsOn` the parent |
| `Used by::Depends on` | the parent `dependsOn` the child |
| `Runs on::Runs` | the child `runsOn` the parent device |

A CI's management IP becomes a proper `Interface` + `IPAddress`
(`ipAddressValue` belongs to `IPAddress` nodes in the ontology, not to
devices). Deployments with custom relationship types should check
that the type names match the table above; unknown types are skipped.

## Your own knowledge graph (`custom-kg`)

The adapter for a service graph you built yourself. It reads two
files:

- `KG_SERVICE_GRAPH`: your graph as JSON — `{"nodes": [{"id",
  "labels": [...], "props": {...}}], "rels": [{"type", "start",
  "end"}]}` (the same shape as the `file` connector).
- `KG_SERVICE_MAPPING`: a YAML file that says what your labels and
  relationship types mean.

```yaml
services:
  Service: BusinessService      # your label -> ontology class
  Microservice: APIService
  Database: Database
dependencies:
  - DEPENDS_ON
  - CALLS
endpoints:
  Endpoint: host               # your label -> property naming the host device
host_rels:
  - RUNS_ON                    # your rel types that mean "runs on a device"
```

```bash
export KG_SERVICE_GRAPH=./my-service-graph.json
export KG_SERVICE_MAPPING=./my-service-mapping.yaml
KG_CONNECTORS=custom-kg,file python -m kg_builder.cli load
```

Source ids that already contain a `:` are used as-is
(`svc:checkout`); others get the class's conventional prefix
(`svc:`, `app:`, `db:`, `endpoint:`). The connector emits service
nodes, `dependsOn` relationships, and `ServiceEndpoint` nodes with
`endpointHostedOn` where the host is known. The `file` connector in
the example above loads the network side (devices and links) from a
JSON topology; the bridge then joins the two halves. A worked example
is in `tests/fixtures/` (`custom-service-graph.json`,
`custom-service-mapping.yaml`, `custom-network.json`) and the
benchmark's `bridge_path_custom_kg` task scores it.

For a live custom KG (one sitting in FalkorDB or Neo4j), export it to
the JSON shape first — the adapter is deliberately file-based so the
mapping is explicit and testable. A live-query adapter is the
follow-up, not the first step.

### A service-oriented KG: runtime, telemetry, dependencies

The shape this adapter was built for: each service is a node, and it
carries its runtime info — where it runs, its telemetry, and its
dependencies.

- **Where it runs.** A service `runsOn` a `RuntimePlatform` — a GKE
  cluster, a PCF foundation, a cloud region, an on-prem data center —
  with `platformType` set to a short token (`gke`, `pcf`, `cloud`,
  `onprem`). In the mapping file, `platforms` says which source label
  is a platform and which property holds the type:
  `platforms: {RuntimePlatform: platform}`.
- **Telemetry.** A service `hasTelemetry` to its `Metric`, `Log` and
  `Trace` nodes — the metrics, logs and traces an agent cites as
  evidence for or against a hypothesis. In the mapping file,
  `telemetry` maps source labels to ontology classes and
  `telemetry_rels` names the source relationship types that link a
  service to its telemetry.
- **Dependencies.** Upstream (who calls it), downstream (what it
  calls), and database dependencies are all `dependsOn` relationships
  in the ontology's terms. A service that runs on a platform still
  needs a device host for the bridge to join it to a network path —
  that comes from its endpoint's `endpointHostedOn`, or from a
  `runsOn` to a device. A dependency whose services have no device
  host keeps its plain `dependsOn`: known, but with no invented path.

A worked fixture mirrors this shape in `tests/fixtures/`
(`runtime-service-graph.json`, `runtime-service-mapping.yaml`,
`runtime-network.json`), with a test (`tests/test_runtime_kg.py`) and
benchmark task 15 scoring the bridge on it.

## The bridge builder

`kg_builder/bridge.py` runs at the end of discovery, on the merged
topology from every connector. For each `dependsOn` between two
services it:

1. Finds each service's hosting device — a ServiceEndpoint with
   `endpointHostedOn` a device, or a `runsOn` to a device.
2. Finds the shortest path between those devices through
   network-layer nodes (devices and links only, never through another
   service).
3. Creates a `ServiceDependency` (`dep:<from>-<to>`) and a
   `NetworkPath` (`path:<from>-<to>`) with `hasNetworkPath`,
   `carriesTrafficFor`, and `consistsOf` to each device and link on
   the path.

It skips a dependency that already has a `ServiceDependency` (the
demo and data-center datasets build their own) and any dependency
whose hosts or path are unknown. The bridge is what the agent's
`bridge_path` query reads — and what `kg-troubleshoot` uses to cross
from a service dependency into the network layer instead of escalating
to a network SME.
