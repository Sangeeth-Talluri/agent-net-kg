"""Campus connector: a second built-in dataset.

A small campus with a ground-truth single point of failure: one WAN
circuit, one ISP. Mirrors sample-instances-campus.ttl. No credentials.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import Connector


class CampusConnector(Connector):
    name = "campus"

    def discover(self, config: Config) -> Topology:
        t = Topology()
        t.add_node("Campus", "site:NorthCampus", labels=["Site"])
        t.add_node("Carrier", "carrier:campus-isp", name="Campus ISP")
        t.add_rel("PROVIDES_CONNECTIVITY_TO",
                  "carrier:campus-isp", "site:NorthCampus")
        t.add_node("InternetCircuit", "link:campus-circuit",
                   labels=["Link"], circuitId="CAMPUS-ISP-1G-01",
                   bandwidthMbps=1000, status="up", slaTier="standard")
        t.add_rel("USES_CIRCUIT", "site:NorthCampus", "link:campus-circuit")

        for device, label, labels, dep in [
            ("campus-rtr", "CoreRouter", ["Router", "NetworkDevice"],
             "link:campus-circuit"),
            ("campus-sw-01", "AccessSwitch", ["Switch", "NetworkDevice"],
             "device:campus-rtr"),
            ("campus-sw-02", "AccessSwitch", ["Switch", "NetworkDevice"],
             "device:campus-rtr"),
            ("campus-fw", "Firewall", ["NetworkDevice"],
             "device:campus-rtr"),
        ]:
            t.add_node(label, f"device:{device}", labels=labels,
                       hostname=device, status="up")
            t.add_rel("LOCATED_AT", f"device:{device}", "site:NorthCampus")
            t.add_rel("DEPENDS_ON", f"device:{device}", dep)

        for ap, switch in [("campus-ap-01", "device:campus-sw-01"),
                           ("campus-ap-02", "device:campus-sw-02")]:
            props = {"hostname": ap, "status": "up"}
            if ap == "campus-ap-01":
                props.update(discoverySource="Meraki API", confidence=0.95,
                             lastSeen="2026-11-15T09:00:00Z")
            t.add_node("AccessPoint", f"device:{ap}",
                       labels=["NetworkDevice"], **props)
            t.add_rel("LOCATED_AT", f"device:{ap}", "site:NorthCampus")
            t.add_rel("DEPENDS_ON", f"device:{ap}", switch)

        t.add_node("Server", "server:campus-server-01",
                   hostname="campus-server-01", status="up")
        t.add_rel("LOCATED_AT", "server:campus-server-01", "site:NorthCampus")
        t.add_rel("DEPENDS_ON", "server:campus-server-01",
                  "device:campus-sw-01")
        t.add_node("WebApplication", "app:campus-web",
                   labels=["BusinessApplication"])
        t.add_rel("RUNS_ON", "app:campus-web", "server:campus-server-01")
        # An app depends on the server it runs on: this is what lets
        # the blast radius of the WAN circuit reach the CampusWifi
        # service through the server and the switches.
        t.add_rel("DEPENDS_ON", "app:campus-web", "server:campus-server-01")
        t.add_node("BusinessService", "svc:CampusWifi", name="Campus WiFi")
        t.add_rel("DEPENDS_ON", "svc:CampusWifi", "app:campus-web")
        return t
