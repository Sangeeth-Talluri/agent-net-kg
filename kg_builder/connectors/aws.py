"""AWS connector (boto3).

Needs standard AWS credentials (env, shared config, or IAM role) and
``AWS_REGION``. Pulls VPCs, subnets, Transit Gateways, Direct Connect
connections, and the virtual interfaces that attach Direct Connect to
VPCs — the on-prem-to-cloud half of the graph.

Install with ``pip install -e ".[aws]"``.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import Connector


def _dx_status(state: str) -> str:
    return {
        "available": "up",
        "down": "down",
        "deleted": "down",
    }.get((state or "").lower(), "degraded")


class AWSConnector(Connector):
    name = "aws"

    def discover(self, config: Config) -> Topology:
        try:
            import boto3
        except ImportError as exc:  # pragma: no cover - optional dep
            raise RuntimeError(
                "AWS connector needs boto3: pip install -e '.[aws]'"
            ) from exc

        t = Topology()
        ec2 = boto3.client("ec2", region_name=config.aws_region)
        dx = boto3.client("directconnect", region_name=config.aws_region)

        vpcs = ec2.describe_vpcs().get("Vpcs", [])
        for vpc in vpcs:
            vpc_id = f"cloud:vpc-{vpc['VpcId']}"
            t.add_node("VPC", vpc_id, cidr=vpc.get("CidrBlock", ""),
                       discoverySource="AWS API", confidence=0.95)
            t.add_rel("PART_OF", vpc_id, f"cloud:aws-{config.aws_region}")
        t.add_node("CloudRegion", f"cloud:aws-{config.aws_region}",
                   name=config.aws_region)
        t.add_rel("PART_OF", f"cloud:aws-{config.aws_region}", "cloud:aws")
        t.add_node("CloudProvider", "cloud:aws", name="AWS")

        for subnet in ec2.describe_subnets().get("Subnets", []):
            subnet_id = f"cloud:subnet-{subnet['SubnetId']}"
            t.add_node("Subnet", subnet_id, cidr=subnet.get("CidrBlock", ""),
                       discoverySource="AWS API", confidence=0.95)
            t.add_rel("MEMBER_OF", subnet_id,
                      f"cloud:vpc-{subnet['VpcId']}")

        for tgw in ec2.describe_transit_gateways().get("TransitGateways", []):
            t.add_node("TransitGateway",
                       f"cloud:tgw-{tgw['TransitGatewayId']}",
                       discoverySource="AWS API", confidence=0.95)

        # Direct Connect connections -> CloudInterconnect link nodes
        dx_by_id = {}
        for conn in dx.describe_connections().get("connections", []):
            link_id = f"link:dx-{conn['connectionId']}"
            dx_by_id[conn["connectionId"]] = link_id
            t.add_node(
                "DirectConnect", link_id,
                labels=["CloudInterconnect", "Link"],
                circuitId=conn["connectionId"],
                bandwidthMbps=_bandwidth_mbps(conn.get("bandwidth", "")),
                status=_dx_status(conn.get("connectionState", "")),
                discoverySource="AWS API", confidence=0.95,
            )

        # Virtual interfaces attach a DX connection to a VPC via a VGW.
        vgw_to_vpc = {}
        for vgw in ec2.describe_vpn_gateways().get("VpnGateways", []):
            for att in vgw.get("VpcAttachments", []):
                if att.get("State") == "attached":
                    vgw_to_vpc[vgw["VpnGatewayId"]] = att["VpcId"]
        for vif in dx.describe_virtual_interfaces().get("virtualInterfaces", []):
            link_id = dx_by_id.get(vif.get("connectionId", ""))
            vpc_id = vgw_to_vpc.get(vif.get("virtualGatewayId", ""))
            if link_id and vpc_id:
                t.add_rel("DEPENDS_ON", f"cloud:vpc-{vpc_id}", link_id)
        return t


def _bandwidth_mbps(bandwidth: str) -> int:
    text = (bandwidth or "").strip().lower()
    if text.endswith("gbps"):
        try:
            return int(float(text[:-4]) * 1000)
        except ValueError:
            return 0
    if text.endswith("mbps"):
        try:
            return int(float(text[:-4]))
        except ValueError:
            return 0
    return 0
