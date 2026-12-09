"""Azure connector (Azure SDK).

Needs ``AZURE_SUBSCRIPTION_ID`` and Azure credentials (``az login``,
managed identity, or service-principal env vars — ``DefaultAzureCredential``
handles all three). Pulls VNets, ExpressRoute circuits, and virtual
network gateways (the cloud routers).

Install with ``pip install -e ".[azure]"``.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env


def _er_status(state: str) -> str:
    return "up" if (state or "").lower() == "enabled" else "degraded"


class AzureConnector(Connector):
    name = "azure"

    def discover(self, config: Config) -> Topology:
        sub_id = require_env(
            config.azure_subscription_id, "AZURE_SUBSCRIPTION_ID", "azure"
        )
        try:
            from azure.identity import DefaultAzureCredential
            from azure.mgmt.network import NetworkManagementClient
        except ImportError as exc:  # pragma: no cover - optional dep
            raise RuntimeError(
                "Azure connector needs the azure extra: "
                "pip install -e '.[azure]'"
            ) from exc

        try:
            client = NetworkManagementClient(
                DefaultAzureCredential(), sub_id
            )
        except Exception as exc:
            raise ConnectorError(f"Azure login failed: {exc}") from exc

        t = Topology()
        t.add_node("CloudProvider", "cloud:azure", name="Azure")

        vnets = {}
        for vnet in client.virtual_networks.list_all():
            vnet_id = f"cloud:vnet-{vnet.name}"
            vnets[vnet.name] = vnet_id
            t.add_node(
                "VPC", vnet_id,
                cidr=(vnet.address_space.address_prefixes or [""])[0],
                discoverySource="Azure API", confidence=0.95,
            )
            t.add_rel("PART_OF", vnet_id,
                      f"cloud:az-{str(vnet.location).lower().replace(' ', '')}")

        for circuit in client.express_route_circuits.list_all():
            link_id = f"link:er-{circuit.name}"
            t.add_node(
                "ExpressRoute", link_id,
                labels=["CloudInterconnect", "Link"],
                circuitId=circuit.name,
                bandwidthMbps=int(
                    (circuit.service_provider_properties or {}).bandwidth_in_mbps or 0
                ) if circuit.service_provider_properties else 0,
                status=_er_status(circuit.circuit_provisioning_state),
                discoverySource="Azure API", confidence=0.95,
            )

        for gw in client.virtual_network_gateways.list_all():
            gw_id = f"device:az-gw-{gw.name}"
            t.add_node("CloudRouter", gw_id,
                       labels=["Router", "NetworkDevice"],
                       hostname=gw.name,
                       discoverySource="Azure API", confidence=0.95)
            for ip_config in gw.ip_configurations or []:
                subnet_id = (ip_config.subnet or {}).id or ""
                # /subscriptions/.../resourceGroups/.../providers/Microsoft.Network/virtualNetworks/<name>/subnets/<subnet>
                parts = subnet_id.split("/virtualNetworks/")
                if len(parts) == 2:
                    vnet_name = parts[1].split("/")[0]
                    if vnet_name in vnets:
                        t.add_rel("PART_OF", gw_id, vnets[vnet_name])
        return t
