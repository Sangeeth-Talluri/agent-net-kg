"""Connector registry. Each connector knows how to pull topology from
one real system and return it as a normalized Topology.

- demo: built-in fictional enterprise (no credentials, always works)
- meraki: Cisco Meraki Dashboard API
- dna_center: Cisco DNA Center Intent API
- aws: AWS APIs (VPC, Direct Connect, Transit Gateway)
- azure: Azure Resource Manager (VNets, ExpressRoute)
- equinix: Equinix Fabric API
- snmp_lldp: LLDP neighbors via SNMP
- servicenow: ServiceNow CMDB
- bgp: BGP sessions from a JSON file
- netbox: NetBox source of truth (sites, devices, circuits, prefixes)
- campus: built-in second dataset, a small campus with a known SPOF
- suzieq: Suzieq evidence feed (devices, interfaces, BGP state)
- librenms: LibreNMS observed state (devices, interfaces, BGP, alerts)
- zabbix: Zabbix monitoring (hosts, interfaces, interface metrics,
  active problems) via the JSON-RPC API
- infoblox: Infoblox NIOS WAPI (networks, used IPv4 addresses, host
  records) — the authoritative IPAM/DNS source
- phpipam: phpIPAM REST API (sections, subnets, addresses, VLANs,
  VRFs, devices) — the free IPAM in shops without Infoblox/NetBox
- f5: F5 BIG-IP LTM via iControl REST (virtual servers/VIPs, pools,
  pool members/nodes) — the service-to-backend edge
- aci: Cisco ACI via APIC REST (fabric nodes, tenants, application
  profiles, EPGs, contracts, endpoints) — the DC policy graph
- nsx: VMware NSX via the Policy API (Tier-0/Tier-1 gateways,
  segments, groups, distributed firewall policies/rules, load
  balancer virtual servers/pools) — the VM-estate overlay
- vmanage: Cisco SD-WAN via the vManage REST API (WAN edges,
  controllers, sites, BFD overlay tunnels, control connections,
  active alarms) — the WAN overlay graph
- oxidized: Oxidized config backup via oxidized-web (backed-up
  devices, groups, management IPs, config version history as
  ChangeEvents; config text never pulled) — the config-state
  layer
- unifi: Ubiquiti UniFi Network via the official Integration API
  (sites, gateways/switches/APs, VLANs, firewall zones/policies,
  connected clients) — the SMB/branch access layer
- aruba_central: HPE Aruba Central (Classic) via the REST API
  Gateway monitoring APIs (sites, APs/switches/gateways, wired +
  wireless clients, open alerts) — the HPE access layer
- panos: Palo Alto PAN-OS firewall (firewall, interfaces, zones,
  security + NAT rules, IPSec tunnels)
- fortigate: Fortinet FortiGate firewall (firewall, interfaces, zones,
  firewall policies with hit counts, IPSec tunnels)
- opnsense: OPNsense firewall (firewall, interfaces, filter rules,
  outbound NAT rules, WireGuard peers)
- fmc: Cisco Firepower Management Center (managed FTD firewalls,
  interfaces, zones, access policies and rules, NAT rules)
- checkpoint: Check Point Management API (gateways, interfaces,
  access + NAT rulebases, VPN communities)
- pfsense: pfSense firewall via the community REST API v2 (firewall,
  interfaces, gateways, firewall rules, NAT rules, static routes,
  IPsec SAs, WireGuard tunnels)
- juniper_srx: Juniper SRX via the Junos REST API (firewall,
  interfaces, security zones, security policies, NAT rules,
  IPsec VPNs, static routes, BGP neighbours)
- sophos: Sophos Firewall SFOS 23 via the local REST API
  (firewall, interfaces, zones, firewall rules, NAT rules,
  IPsec connections; pre-23 XML API not covered)
- kentik: Kentik flow observability via the V5 Admin + Query
  APIs (sites, registered devices + interfaces, one bounded
  top-flow query as FlowRecord + Metric between IP/AS endpoints;
  observed traffic, no invented health)
- sonicwall: SonicWall firewall via the SonicOS REST API
  (firewall, interfaces with live link status, zones, access /
  security rules, NAT policies, site-to-site VPN policies;
  config mode never taken, session always logged out)
- thousandeyes: ThousandEyes synthetic monitoring via API v7
  (agents, tests, bounded network + path-vis results as measured
  paths, active alerts; alert/path overlay, not inventory, no
  invented device health)
- ise: Cisco ISE via ERS + MnT (NADs at their location groups,
  endpoint identity groups + TrustSec SGTs as security zones,
  authorization profiles, bounded active sessions attached to
  their NAD/group; identity/policy context, secrets never read,
  no invented status)
- prtg: Paessler PRTG via the HTTP API (groups as Sites, devices
  with host IPs, bounded sensor pull as Metrics, alarm-state
  sensors as Alerts; paused is not down, unknown is not up)
- ris_live: RIPE RIS Live real-time BGP stream (announcements and
  withdrawals from one route collector, bounded by duration and a
  max UPDATE count; keyless, needs the optional ``ris-live`` extra)
- atlas: RIPE Atlas public measurements (traceroute results over
  REST plus a live ping stream; keyless, read-only; streaming needs
  the optional ``ris-live`` extra, shared with ``ris_live``)
- internet_intel: PeeringDB + CAIDA AS Rank + IHR enrichment for one
  ASN (IX memberships, AS rank + customer cone, hegemony metrics and
  disconnection alerts; keyless, read-only, plain JSON over HTTPS)
- infrahub: Infrahub graph-native source of truth (GraphQL)
- backstage: Backstage software catalog (Component/API/System/Resource)
- custom-kg: a custom service graph from a JSON file + a mapping file
- file: load a topology from a JSON file (fixtures, canaries)
- datacenter: built-in third dataset, two DCs with spine-leaf + MPLS
"""

from __future__ import annotations

from .aci import ACIConnector
from .aruba_central import ArubaCentralConnector
from .atlas import AtlasConnector
from .aws import AWSConnector
from .azure import AzureConnector
from .backstage import BackstageConnector
from .bgp import BGPConnector
from .campus import CampusConnector
from .checkpoint import CheckPointConnector
from .custom_kg import CustomKGConnector
from .datacenter import DataCenterConnector
from .demo import DemoConnector
from .dna_center import DNACenterConnector
from .equinix import EquinixConnector
from .f5 import F5Connector
from .file import FileConnector
from .fmc import FMCConnector
from .fortigate import FortiGateConnector
from .infoblox import InfobloxConnector
from .infrahub import InfrahubConnector
from .internet_intel import InternetIntelConnector
from .ise import ISEConnector
from .juniper_srx import JuniperSRXConnector
from .kentik import KentikConnector
from .librenms import LibreNMSConnector
from .meraki import MerakiConnector
from .netbox import NetBoxConnector
from .nsx import NSXConnector
from .opnsense import OPNsenseConnector
from .oxidized import OxidizedConnector
from .panos import PANOSConnector
from .pfsense import PfSenseConnector
from .phpipam import PhpIPAMConnector
from .prtg import PRTGConnector
from .ris_live import RISLiveConnector
from .servicenow import ServiceNowConnector
from .snmp_lldp import SNMP_LLDPConnector
from .sonicwall import SonicWallConnector
from .sophos import SophosConnector
from .suzieq import SuzieqConnector
from .thousandeyes import ThousandEyesConnector
from .unifi import UniFiConnector
from .vmanage import VManageConnector
from .zabbix import ZabbixConnector

REGISTRY = {
    "demo": DemoConnector,
    "meraki": MerakiConnector,
    "dna_center": DNACenterConnector,
    "aws": AWSConnector,
    "azure": AzureConnector,
    "equinix": EquinixConnector,
    "snmp_lldp": SNMP_LLDPConnector,
    "servicenow": ServiceNowConnector,
    "bgp": BGPConnector,
    "netbox": NetBoxConnector,
    "campus": CampusConnector,
    "datacenter": DataCenterConnector,
    "suzieq": SuzieqConnector,
    "librenms": LibreNMSConnector,
    "panos": PANOSConnector,
    "fortigate": FortiGateConnector,
    "opnsense": OPNsenseConnector,
    "fmc": FMCConnector,
    "checkpoint": CheckPointConnector,
    "pfsense": PfSenseConnector,
    "juniper_srx": JuniperSRXConnector,
    "sophos": SophosConnector,
    "kentik": KentikConnector,
    "sonicwall": SonicWallConnector,
    "thousandeyes": ThousandEyesConnector,
    "ise": ISEConnector,
    "prtg": PRTGConnector,
    "ris_live": RISLiveConnector,
    "atlas": AtlasConnector,
    "internet_intel": InternetIntelConnector,
    "zabbix": ZabbixConnector,
    "infoblox": InfobloxConnector,
    "phpipam": PhpIPAMConnector,
    "f5": F5Connector,
    "aci": ACIConnector,
    "nsx": NSXConnector,
    "vmanage": VManageConnector,
    "oxidized": OxidizedConnector,
    "unifi": UniFiConnector,
    "aruba_central": ArubaCentralConnector,
    "infrahub": InfrahubConnector,
    "file": FileConnector,
    "backstage": BackstageConnector,
    "custom-kg": CustomKGConnector,
}
