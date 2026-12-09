"""Demo connector: the fictional "Acme Corp" enterprise from
``sample-instances.ttl``, built in code. Needs no credentials and no
network — this is what the quickstart loads, and what the tests run
against. Every other connector produces the same shape of Topology.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import Connector


class DemoConnector(Connector):
    name = "demo"

    def discover(self, config: Config) -> Topology:
        t = Topology()

        # --- Organization -------------------------------------------------
        t.add_node("Organization", "org:acme", name="Acme Corp")
        t.add_node("BusinessUnit", "bu:engineering", name="Engineering")
        t.add_node("BusinessUnit", "bu:operations", name="Operations")

        # --- Sites --------------------------------------------------------
        t.add_node("BranchOffice", "site:branch-101", labels=["Site"],
                   storeNumber="101", name="Branch 101")
        t.add_node("BranchOffice", "site:branch-102", labels=["Site"],
                   storeNumber="102", name="Branch 102")
        t.add_node("DistributionCenter", "site:dc-central", labels=["Site"],
                   name="DC Central")
        t.add_node("DataCenter", "site:hq-dc", labels=["Site"], name="HQ DC")
        t.add_node("EquinixIBX", "site:eqx-ash", labels=["ColocationFacility", "Site"],
                   name="Equinix Ashburn")
        t.add_node("Region", "region:us-south", name="US South")
        t.add_rel("PART_OF", "site:branch-101", "region:us-south")

        # --- Branch 101 edge ----------------------------------------------
        t.add_node("SDWANEdge", "device:sdwan-101", labels=["NetworkDevice"],
                   hostname="sdwan-101", vendorName="VeloCloud",
                   model="Edge 840", status="up")
        t.add_node("AccessSwitch", "device:sw-101-acc", labels=["NetworkDevice"],
                   hostname="sw-101-acc", vendorName="Cisco",
                   model="C9300-48P", status="up")
        t.add_node("Firewall", "device:fw-101", labels=["NetworkDevice"],
                   hostname="fw-101", vendorName="Palo Alto",
                   model="PA-440", status="up")
        t.add_node("AccessPoint", "device:ap-101-01", labels=["NetworkDevice"],
                   hostname="ap-101-01", status="up",
                   lastSeen="2026-11-01T09:00:00Z",
                   discoverySource="Meraki API", confidence=0.95)
        for dev in ("device:sdwan-101", "device:sw-101-acc",
                    "device:fw-101", "device:ap-101-01"):
            t.add_rel("LOCATED_AT", dev, "site:branch-101")
        t.add_rel("DEPENDS_ON", "device:sw-101-acc", "device:sdwan-101")
        t.add_rel("DEPENDS_ON", "device:ap-101-01", "device:sw-101-acc")

        # Branch WAN: dual ISP
        t.add_node("InternetCircuit", "link:circuit-101-ispA", labels=["Link"],
                   circuitId="ATT-DIA-101-A", bandwidthMbps=1000, status="up")
        t.add_node("InternetCircuit", "link:circuit-101-ispB", labels=["Link"],
                   circuitId="COMCAST-BB-101-B", bandwidthMbps=500, status="up")
        t.add_node("Carrier", "carrier:isp-a", name="ISP-A")
        t.add_node("Carrier", "carrier:isp-b", name="ISP-B")
        t.add_rel("PROVIDES_CONNECTIVITY_TO", "carrier:isp-a", "site:branch-101")
        t.add_rel("PROVIDES_CONNECTIVITY_TO", "carrier:isp-b", "site:branch-101")
        t.add_rel("USES_CIRCUIT", "site:branch-101", "link:circuit-101-ispA")
        t.add_rel("USES_CIRCUIT", "site:branch-101", "link:circuit-101-ispB")
        t.add_node("VPNTunnel", "link:tunnel-101-dc", labels=["Link"],
                   status="up", latencyMs=28.0)
        t.add_rel("TERMINATES_AT", "link:tunnel-101-dc", "device:sdwan-101")

        # --- Distribution center -------------------------------------------
        t.add_node("CoreSwitch", "device:core-sw-dc", labels=["NetworkDevice"],
                   hostname="core-sw-dc-central", status="up")
        t.add_rel("LOCATED_AT", "device:core-sw-dc", "site:dc-central")
        t.add_node("Server", "server:inv-01", hostname="inv-server-01")
        t.add_rel("LOCATED_AT", "server:inv-01", "site:dc-central")
        t.add_rel("DEPENDS_ON", "server:inv-01", "device:core-sw-dc")

        # --- HQ data center -------------------------------------------------
        t.add_node("CoreRouter", "device:core-rtr-dal-01",
                   labels=["Router", "NetworkDevice"],
                   hostname="core-rtr-dal-01", asn=64512, status="up")
        t.add_node("CoreRouter", "device:core-rtr-dal-02",
                   labels=["Router", "NetworkDevice"],
                   hostname="core-rtr-dal-02", asn=64512, status="up")
        t.add_node("Firewall", "device:fw-dal", labels=["NetworkDevice"],
                   hostname="fw-dal-01", vendorName="Palo Alto",
                   model="PA-5450", status="up")
        for dev in ("device:core-rtr-dal-01", "device:core-rtr-dal-02",
                    "device:fw-dal"):
            t.add_rel("LOCATED_AT", dev, "site:hq-dc")

        # --- Equinix Ashburn -------------------------------------------------
        t.add_node("EdgeRouter", "device:eqx-router-01",
                   labels=["Router", "NetworkDevice"],
                   hostname="eqx-rtr-ash-01", status="up")
        t.add_rel("LOCATED_AT", "device:eqx-router-01", "site:eqx-ash")
        t.add_node("DirectConnect", "link:dx-ash-10g",
                   labels=["CloudInterconnect", "Link"],
                   circuitId="AWS-DX-ASH-10G-01", bandwidthMbps=10000,
                   status="degraded", slaTier="gold",
                   discoverySource="AWS API", confidence=0.95,
                   lastSeen="2026-12-09T09:00:00Z")
        t.add_node("ExpressRoute", "link:er-ash-10g",
                   labels=["CloudInterconnect", "Link"],
                   circuitId="AZ-ER-ASH-10G-01", bandwidthMbps=10000,
                   status="up")
        t.add_node("CrossConnect", "link:xc-eq-dx",
                   labels=["PhysicalLink", "Link"], status="up")
        t.add_rel("TERMINATES_AT", "link:xc-eq-dx", "device:eqx-router-01")
        t.add_rel("INTERCONNECTS", "site:eqx-ash", "site:hq-dc")
        t.add_rel("INTERCONNECTS", "site:hq-dc", "site:eqx-ash")

        # --- Cloud ------------------------------------------------------------
        t.add_node("CloudProvider", "cloud:aws", name="AWS")
        t.add_node("CloudProvider", "cloud:azure", name="Azure")
        t.add_node("CloudRegion", "cloud:aws-use1", name="us-east-1")
        t.add_node("CloudRegion", "cloud:az-eastus", name="East US")
        t.add_rel("PART_OF", "cloud:aws-use1", "cloud:aws")
        t.add_rel("PART_OF", "cloud:az-eastus", "cloud:azure")
        t.add_node("VPC", "cloud:vpc-prod", name="vpc-prod")
        t.add_node("VPC", "cloud:vnet-prod", name="vnet-prod")
        t.add_rel("PART_OF", "cloud:vpc-prod", "cloud:aws-use1")
        t.add_rel("PART_OF", "cloud:vnet-prod", "cloud:az-eastus")
        t.add_node("TransitGateway", "cloud:tgw-use1")
        t.add_rel("PART_OF", "cloud:tgw-use1", "cloud:aws-use1")
        t.add_node("CloudRouter", "device:cloud-rtr-aws",
                   labels=["Router", "NetworkDevice"],
                   hostname="cloud-rtr-aws", status="up")
        t.add_rel("PART_OF", "device:cloud-rtr-aws", "cloud:aws-use1")
        t.add_rel("PEERS_WITH", "device:cloud-rtr-aws", "device:eqx-router-01")
        t.add_rel("PEERS_WITH", "device:eqx-router-01", "device:cloud-rtr-aws")

        # --- Applications & services -------------------------------------------
        t.add_node("Server", "server:api-01", hostname="api-server-01")
        t.add_node("Server", "server:pay-01", hostname="pay-server-01")
        t.add_rel("PART_OF", "server:api-01", "cloud:vpc-prod")
        t.add_rel("PART_OF", "server:pay-01", "cloud:vpc-prod")
        t.add_node("APIService", "app:checkout-api",
                   labels=["BusinessApplication"], name="checkout-api")
        t.add_node("PaymentGateway", "app:payment-api",
                   labels=["BusinessApplication"], name="payment-api")
        t.add_node("WebApplication", "app:web-frontend",
                   labels=["BusinessApplication"], name="web-frontend")
        t.add_node("InventorySystem", "app:inventory-api",
                   labels=["BusinessApplication"], name="inventory-api")
        t.add_rel("RUNS_ON", "app:checkout-api", "server:api-01")
        t.add_rel("RUNS_ON", "app:payment-api", "server:pay-01")
        t.add_rel("RUNS_ON", "app:web-frontend", "server:api-01")
        t.add_rel("RUNS_ON", "app:inventory-api", "server:inv-01")
        t.add_node("ServiceEndpoint", "endpoint:payment",
                   name="payment-api:443")
        t.add_rel("EXPOSES_ENDPOINT", "app:payment-api", "endpoint:payment")
        t.add_rel("ENDPOINT_HOSTED_ON", "endpoint:payment", "server:pay-01")
        t.add_node("CDN", "cloud:cdn-01")
        t.add_node("DNSServer", "cloud:dns-01")

        # --- The agent bridge ---------------------------------------------------
        t.add_node("ServiceDependency", "dep:checkout-payment")
        t.add_rel("FROM_SERVICE", "dep:checkout-payment", "app:checkout-api")
        t.add_rel("TO_SERVICE", "dep:checkout-payment", "app:payment-api")
        t.add_node("NetworkPath", "path:checkout-payment")
        t.add_rel("HAS_NETWORK_PATH", "dep:checkout-payment",
                  "path:checkout-payment")
        t.add_rel("CARRIES_TRAFFIC_FOR", "path:checkout-payment",
                  "dep:checkout-payment")
        for hop in ("device:fw-101", "device:sdwan-101",
                    "link:circuit-101-ispA", "device:eqx-router-01",
                    "link:dx-ash-10g", "device:cloud-rtr-aws"):
            t.add_rel("CONSISTS_OF", "path:checkout-payment", hop)

        t.add_rel("DEPENDS_ON", "app:checkout-api", "app:payment-api")
        t.add_rel("DEPENDS_ON", "app:payment-api", "cloud:vpc-prod")
        t.add_rel("DEPENDS_ON", "cloud:vpc-prod", "link:dx-ash-10g")
        t.add_rel("DEPENDS_ON", "link:dx-ash-10g", "device:eqx-router-01")

        t.add_node("BusinessService", "svc:checkout", name="Checkout")
        t.add_rel("SERVES", "svc:checkout", "site:branch-101")
        t.add_rel("DEPENDS_ON", "svc:checkout", "app:checkout-api")
        t.add_rel("DEPENDS_ON", "svc:checkout", "app:payment-api")
        t.add_rel("DEPENDS_ON", "svc:checkout", "cloud:cdn-01")

        # --- Logical networks ----------------------------------------------------
        t.add_node("VLAN", "net:vlan-branch")
        t.add_rel("PART_OF", "net:vlan-branch", "site:branch-101")
        t.add_node("Subnet", "net:subnet-branch", cidr="10.101.10.0/24")
        t.add_rel("MEMBER_OF", "net:subnet-branch", "net:vlan-branch")
        t.add_rel("PROTECTED_BY", "net:subnet-branch", "device:fw-101")
        t.add_node("SecurityZone", "zone:payments")
        t.add_node("SecurityZone", "zone:internal")
        t.add_rel("IN_ZONE", "net:vlan-branch", "zone:payments")
        t.add_node("FirewallRule", "rule:checkout-pay", action="allow")
        t.add_node("FirewallPolicy", "policy:fw-101")
        t.add_rel("ENFORCED_BY", "rule:checkout-pay", "policy:fw-101")
        t.add_rel("APPLIES_TO", "policy:fw-101", "device:fw-101")

        # --- BGP ------------------------------------------------------------------
        t.add_node("BGPPeer", "bgp:eqx-aws", status="flapping")
        t.add_rel("HAS_BGP_SESSION", "device:eqx-router-01", "bgp:eqx-aws")
        t.add_rel("HAS_BGP_SESSION", "device:cloud-rtr-aws", "bgp:eqx-aws")
        t.add_node("IPPrefix", "prefix:aws-prod")
        t.add_rel("ADVERTISES", "device:eqx-router-01", "prefix:aws-prod")

        # --- Incident + agent session ----------------------------------------------
        t.add_node("Alert", "alert:dx-flap")
        t.add_rel("MONITORS", "alert:dx-flap", "link:dx-ash-10g")
        t.add_node("Incident", "incident:2026-1209-01")
        t.add_rel("IMPACTED_BY", "svc:checkout", "incident:2026-1209-01")
        t.add_node("ChangeEvent", "change:dx-maint",
                   lastSeen="2026-12-08T14:00:00Z")
        t.add_rel("CAUSED_BY", "incident:2026-1209-01", "change:dx-maint")
        t.add_node("TroubleshootingSession", "session:01")
        t.add_rel("INVESTIGATES", "session:01", "incident:2026-1209-01")
        t.add_node("Hypothesis", "hyp:bgp-flap",
                   verificationQuery="MATCH (p:BGPPeer) WHERE p.status = 'flapping' RETURN p")
        t.add_rel("HAS_HYPOTHESIS", "session:01", "hyp:bgp-flap")
        t.add_node("Evidence", "ev:bgp-flap")
        t.add_rel("SUPPORTED_BY", "hyp:bgp-flap", "ev:bgp-flap")
        t.add_node("RootCause", "root:dx-bgp")
        t.add_rel("IDENTIFIES_ROOT_CAUSE", "hyp:bgp-flap", "root:dx-bgp")
        t.add_node("RemediationAction", "rem:failover-er")
        t.add_rel("RESOLVED_BY", "incident:2026-1209-01", "rem:failover-er")

        return t
