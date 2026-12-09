# YANG / NMOP alignment

YANG describes device configuration and state. This ontology describes
the topology and the agent reasoning layer on top of it. The two are
not competitors: the ontology consumes YANG models, it does not replace
them. The machine-readable mapping is `yang-mapping.yaml`; this page
explains the reasoning behind it, and `tests/test_yang_mapping.py`
checks that every mapped term exists in `ontology.ttl`.

## Where the facts come from

| Ontology concept | YANG source | What it means |
|---|---|---|
| NetworkDevice, Interface | `ietf-interfaces` | A device owns interfaces; the interface is the unit YANG describes best |
| status | `ietf-interfaces` `oper-status` | The ontology's up/down/degraded/flapping is a coarser, troubleshooting-oriented view of the same state |
| mtu | `ietf-ip` `ipv4/mtu` | MTU lives in the IP model, not the interfaces model |
| speedMbps | `openconfig-interfaces` `port-speed` | `ietf-interfaces` has no speed leaf; OpenConfig does |
| IPPrefix | `ietf-routing` `ribs/rib/routes/route` | A prefix in the RIB, lifted out of one device into the topology |
| BGPPeer, asn | `openconfig-bgp` | The IETF BGP model is still maturing; OpenConfig BGP is the deployed standard |
| VLAN | `openconfig-vlan` | VLAN membership is a switch configuration fact |
| VRF | `openconfig-network-instance` | A VRF is a network instance |
| Link | `ietf-network-topology` `networks/network/link` | Links are first-class in the IETF topology model (RFC 8345) — the same idea as this ontology's first-class Link nodes |
| IPAddress | `ietf-ip` `ipv4/address/ip` | An address assigned to an interface |
| FirewallRule | `ietf-access-control-list` `acls/acl/aces/ace` | A rule is an access-control entry; a policy is an ACL |

## What YANG cannot see

These concepts have no YANG model, and that is the point of the
ontology — they live above the device layer:

- **Site, Carrier** — inventory and commercial facts. They come from
  NetBox, CMDB, or Infrahub, not from a device.
- **ServiceDependency, NetworkPath** — the agent bridge layer. A
  dependency lives in the service graph; a path is computed across the
  topology. YANG describes the hops; the path is the ontology's own
  construction.
- **Hypothesis, TroubleshootingSession** — the agent's reasoning and
  working memory, not network facts.

## NMOP

The IETF NMOP (Network Management Operations) working group is the
standards home for operator-driven, YANG-based network management.
This ontology is compatible with that approach: it consumes the same
models NMOP standardises, and adds the layer NMOP does not cover —
the service-to-network bridge that lets an agent cross from a failing
dependency to the path carrying it. If a future NMOP model covers one
of the concepts above, the mapping gets a YANG row and the ontology
term stays the same.
