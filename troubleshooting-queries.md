# Troubleshooting queries for the network knowledge graph
# SPARQL (RDF stores: GraphDB, Amazon Neptune, Stardog) + Cypher (Neo4j)
# Prefix: net: <https://example.org/ontology/network#>
# Instances: ex: <https://example.org/instances/>
#
# The agent angle: every query below is one an agent can run itself.
# The bridge queries (2 and 2b) are the point of this project — they take
# the agent from a failing service dependency to the network path that
# carries it, with no network SME in the loop.

## 1. BLAST RADIUS — "What breaks if this device/link dies?"
## What depends (transitively) on the degraded Direct Connect?
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?service ?thing WHERE {
  ?thing net:dependsOn+ ex:dx-ash-10g .
  ?service a net:BusinessService ; net:dependsOn+ ?thing .
}
```
## Cypher
```cypher
MATCH (n)-[:DEPENDS_ON*]->(d {id: 'dx-ash-10g'})
MATCH (s:BusinessService)-[:DEPENDS_ON*]->(n)
RETURN s, n
```

## 2. PATH TRACE — "How does checkout reach payment?"
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?hop WHERE {
  ex:checkout-api net:dependsOn+ ?hop .
  ex:payment-api net:dependsOn* ?hop .
}
```
## Cypher
```cypher
MATCH p = (c:APIService {id: 'checkout-api'})-[:DEPENDS_ON*]->(pay:PaymentGateway)
RETURN nodes(p) AS path
```

## 2b. THE BRIDGE — "Which network path carries the checkout→payment
## dependency, and what is on it?" (the query a troubleshooting agent runs
## instead of escalating to a network SME)
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?path ?element ?status WHERE {
  ex:dep-checkout-payment net:hasNetworkPath ?path .
  ?path net:consistsOf ?element .
  OPTIONAL { ?element net:status ?status }
}
```

## 3. SINGLE POINTS OF FAILURE — "Which branches have only one WAN circuit?"
```sparql
PREFIX net: <https://example.org/ontology/network#>
SELECT ?site (COUNT(?circuit) AS ?circuits) WHERE {
  ?site a net:BranchOffice ; net:usesCircuit ?circuit .
} GROUP BY ?site HAVING (COUNT(?circuit) = 1)
```
## Also: devices with exactly one upstream dependency
```sparql
PREFIX net: <https://example.org/ontology/network#>
SELECT ?device WHERE {
  ?device a net:NetworkDevice ; net:dependsOn ?up .
  FILTER NOT EXISTS { ?device net:dependsOn ?up2 . FILTER (?up2 != ?up) }
}
```

## 4. WHAT CHANGED? — "Any change on the incident's path?"
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT ?change ?when WHERE {
  ex:incident-2026-1209-01 net:causedBy ?change .
  ?change net:lastSeen ?when .
  FILTER (?when > "2026-12-08T09:00:00Z"^^xsd:dateTime)
}
```
## Rule of thumb: if an incident started within 2h of a change on its
## dependency path, the change is suspect #1.

## 5. FIREWALL BLOCK CHECK — "Is a rule blocking checkout -> payment?"
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?rule ?action WHERE {
  ex:subnet-branch net:protectedBy ?fw .
  ?rule net:enforcedBy ?policy .
  ?policy net:enforcedBy ?fw .
  OPTIONAL { ?rule net:status ?action }
}
```
## In practice: join the flow record (FlowRecord) to the rule that matches
## its 5-tuple; a deny rule on the path + zero successful flows = blocked.

## 6. BGP FLAP — "Which peers are flapping, and what prefixes do they carry?"
```sparql
PREFIX net: <https://example.org/ontology/network#>
SELECT ?peer ?router ?prefix WHERE {
  ?peer a net:BGPPeer ; net:status "flapping" .
  ?router net:hasBGPSession ?peer ; net:advertises ?prefix .
}
```

## 7. CARRIER BLAST RADIUS — "Every branch on ISP-A's circuit"
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?site WHERE {
  ex:ispA net:providesConnectivityTo ?site .
  ?site net:usesCircuit ?c .
  ?c net:status "down" .
}
```

## 8. MTU MISMATCH — "MTU differs along the path (silent drops)"
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?iface ?mtu WHERE {
  ex:checkout-api net:dependsOn+ ?dev .
  ?dev net:hasInterface ?iface .
  ?iface net:mtu ?mtu .
} GROUP BY ?iface ?mtu
```
## Flag any path where MTU values differ, or where a cloud interconnect
## (typically 9001 jumbo / 1500) meets a 1400-byte VPN tunnel.

## 9. STALE TOPOLOGY — "What haven't we seen lately?"
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT ?thing ?lastSeen WHERE {
  ?thing net:lastSeen ?lastSeen .
  FILTER (?lastSeen < "2026-12-02T09:00:00Z"^^xsd:dateTime)
}
```
## Anything not re-confirmed in 7 days is suspect: decommissioned device,
## dead discovery feed, or a link that no longer exists.

## 10. AGENT SESSION — "What did the agent conclude, and on what evidence?"
```sparql
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?hypothesis ?evidence ?rootCause ?fix WHERE {
  ex:session-01 net:hasHypothesis ?hypothesis .
  ?hypothesis net:supportedBy ?evidence ;
              net:identifiesRootCause ?rootCause .
  ex:incident-2026-1209-01 net:resolvedBy ?fix .
}
```
## Sessions accumulate: the next agent facing the same symptom starts from
## the last session's hypotheses instead of from zero.
