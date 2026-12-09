"""Data-center connector: a third built-in dataset.

Two data centers with a spine-leaf fabric, an MPLS backbone between
them, and a branch on a single MPLS circuit. Mirrors
sample-instances-datacenter.ttl. No credentials.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import Connector


class DataCenterConnector(Connector):
    name = "datacenter"

    def discover(self, config: Config) -> Topology:
        t = Topology()
        t.add_node("DataCenter", "site:DCEast", labels=["Site"])
        t.add_node("DataCenter", "site:DCWest", labels=["Site"])
        t.add_node("BranchOffice", "site:Branch201", labels=["Site"])
        t.add_node("Carrier", "carrier:mpls-carrier", name="MPLS Carrier")
        for site in ("site:DCEast", "site:DCWest", "site:Branch201"):
            t.add_rel("PROVIDES_CONNECTIVITY_TO",
                      "carrier:mpls-carrier", site)

        t.add_node("MPLSLink", "link:mpls-dc", labels=["Link"],
                   circuitId="MPLS-DC-10G-01", bandwidthMbps=10000,
                   status="degraded", slaTier="platinum",
                   discoverySource="NetBox API", confidence=0.9,
                   lastSeen="2026-12-09T09:00:00Z")
        t.add_node("MPLSLink", "link:mpls-b201", labels=["Link"],
                   circuitId="MPLS-B201-1G-01", bandwidthMbps=1000,
                   status="up", slaTier="gold")
        t.add_node("PhysicalLink", "link:dci-ew", labels=["Link"],
                   circuitId="DCI-EW-100G-01", bandwidthMbps=100000,
                   status="up")
        t.add_rel("USES_CIRCUIT", "site:DCEast", "link:mpls-dc")
        t.add_rel("USES_CIRCUIT", "site:DCWest", "link:mpls-dc")
        t.add_rel("USES_CIRCUIT", "site:DCEast", "link:dci-ew")
        t.add_rel("USES_CIRCUIT", "site:DCWest", "link:dci-ew")
        t.add_rel("USES_CIRCUIT", "site:Branch201", "link:mpls-b201")

        for device, label, labels, deps in [
            ("rtr-dc", "EdgeRouter", ["Router", "NetworkDevice"],
             ["link:mpls-dc", "link:dci-ew"]),
            ("spine-01", "CoreSwitch", ["Switch", "NetworkDevice"],
             ["device:rtr-dc"]),
            ("spine-02", "CoreSwitch", ["Switch", "NetworkDevice"],
             ["device:rtr-dc"]),
            ("leaf-01", "AccessSwitch", ["Switch", "NetworkDevice"],
             ["device:spine-01", "device:spine-02"]),
            ("leaf-02", "AccessSwitch", ["Switch", "NetworkDevice"],
             ["device:spine-01", "device:spine-02"]),
            ("fw-dc", "Firewall", ["NetworkDevice"], ["device:rtr-dc"]),
        ]:
            t.add_node(label, f"device:{device}", labels=labels,
                       hostname=device, status="up")
            t.add_rel("LOCATED_AT", f"device:{device}", "site:DCEast")
            for dep in deps:
                t.add_rel("DEPENDS_ON", f"device:{device}", dep)

        t.add_node("Server", "server:db-01", hostname="server-db-01",
                   status="up")
        t.add_rel("LOCATED_AT", "server:db-01", "site:DCEast")
        t.add_rel("DEPENDS_ON", "server:db-01", "device:leaf-01")
        t.add_node("Server", "server:api-01", hostname="server-api-01",
                   status="up")
        t.add_rel("LOCATED_AT", "server:api-01", "site:DCEast")
        t.add_rel("DEPENDS_ON", "server:api-01", "device:leaf-02")

        t.add_node("EdgeRouter", "device:rtr-west",
                   labels=["Router", "NetworkDevice"],
                   hostname="rtr-west", status="up")
        t.add_rel("LOCATED_AT", "device:rtr-west", "site:DCWest")
        t.add_rel("DEPENDS_ON", "device:rtr-west", "link:mpls-dc")
        t.add_rel("DEPENDS_ON", "device:rtr-west", "link:dci-ew")
        t.add_node("AccessSwitch", "device:sw-west",
                   labels=["Switch", "NetworkDevice"],
                   hostname="sw-west", status="up")
        t.add_rel("LOCATED_AT", "device:sw-west", "site:DCWest")
        t.add_rel("DEPENDS_ON", "device:sw-west", "device:rtr-west")

        t.add_node("SDWANEdge", "device:sdwan-201", labels=["NetworkDevice"],
                   hostname="sdwan-201", status="up")
        t.add_rel("LOCATED_AT", "device:sdwan-201", "site:Branch201")
        t.add_rel("DEPENDS_ON", "device:sdwan-201", "link:mpls-b201")
        t.add_node("AccessSwitch", "device:sw-201",
                   labels=["Switch", "NetworkDevice"],
                   hostname="sw-201", status="up")
        t.add_rel("LOCATED_AT", "device:sw-201", "site:Branch201")
        t.add_rel("DEPENDS_ON", "device:sw-201", "device:sdwan-201")

        t.add_node("BGPPeer", "bgp:bgp-mpls-b201", status="flapping")
        t.add_rel("HAS_BGP_SESSION", "device:sdwan-201", "bgp:bgp-mpls-b201")
        t.add_node("IPPrefix", "prefix:10.201.0.0/16",
                   cidr="10.201.0.0/16")
        t.add_rel("ADVERTISES", "device:sdwan-201", "prefix:10.201.0.0/16")

        t.add_node("APIService", "app:order-api",
                   labels=["BusinessApplication"])
        t.add_rel("RUNS_ON", "app:order-api", "server:api-01")
        t.add_rel("DEPENDS_ON", "app:order-api", "server:api-01")
        t.add_node("Database", "app:inventory-db",
                   labels=["BusinessApplication"])
        t.add_rel("RUNS_ON", "app:inventory-db", "server:db-01")
        t.add_rel("DEPENDS_ON", "app:inventory-db", "server:db-01")
        t.add_rel("DEPENDS_ON", "app:order-api", "app:inventory-db")
        t.add_node("BusinessService", "svc:OrderService",
                   name="Order Processing")
        t.add_rel("DEPENDS_ON", "svc:OrderService", "app:order-api")

        t.add_node("ServiceDependency", "dep:dep-order-inventory")
        t.add_rel("FROM_SERVICE", "dep:dep-order-inventory", "app:order-api")
        t.add_rel("TO_SERVICE", "dep:dep-order-inventory",
                  "app:inventory-db")
        t.add_rel("HAS_NETWORK_PATH", "dep:dep-order-inventory",
                  "path:path-order-inventory")
        t.add_node("NetworkPath", "path:path-order-inventory")
        t.add_rel("CARRIES_TRAFFIC_FOR", "path:path-order-inventory",
                  "dep:dep-order-inventory")
        for element in ("device:leaf-02", "device:spine-01",
                        "device:rtr-dc", "link:mpls-dc"):
            t.add_rel("CONSISTS_OF", "path:path-order-inventory", element)

        t.add_node("Incident", "incident:incident-dc",
                   description="Order processing latency after MPLS maintenance")
        t.add_node("ChangeEvent", "change:mpls-maint",
                   description="MPLS firmware upgrade on the inter-DC link",
                   lastSeen="2026-12-08T14:00:00Z")
        t.add_rel("CAUSED_BY", "incident:incident-dc", "change:mpls-maint")
        t.add_node("TroubleshootingSession", "session:session-dc")
        t.add_rel("INVESTIGATES", "session:session-dc",
                  "incident:incident-dc")
        t.add_rel("HAS_HYPOTHESIS", "session:session-dc", "hyp:hyp-mpls")
        t.add_node("Hypothesis", "hyp:hyp-mpls",
                   verificationQuery="MATCH (l:Link) WHERE l.status = 'degraded' RETURN l")
        t.add_rel("SUPPORTED_BY", "hyp:hyp-mpls", "ev:ev-mpls")
        t.add_rel("IDENTIFIES_ROOT_CAUSE", "hyp:hyp-mpls", "root:root-mpls")
        t.add_node("Evidence", "ev:ev-mpls",
                   description="MPLS link mpls-dc degraded, latency 240ms")
        t.add_node("RootCause", "root:root-mpls",
                   description="Degraded MPLS link mpls-dc after maintenance")
        t.add_node("RemediationAction", "rem:fix-dc",
                   description="Fail over inter-DC traffic to the DCI link")
        t.add_rel("RESOLVED_BY", "incident:incident-dc", "rem:fix-dc")
        return t
