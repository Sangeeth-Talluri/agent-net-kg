"""ServiceNow CMDB connector.

Needs ``SERVICENOW_INSTANCE`` (e.g. ``https://acme.service-now.com``),
``SERVICENOW_USERNAME``, ``SERVICENOW_PASSWORD``. Reads the ``cmdb_ci``
table via the Table API and maps CI classes to ontology classes.

The CMDB is the source of record for *what exists and who owns it*;
it complements the live discovery connectors, which know *how it is
connected right now*.
"""

from __future__ import annotations

import requests
from requests.auth import HTTPBasicAuth

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

_CLASS_TO_LABEL = {
    "cmdb_ci_router": "Router",
    "cmdb_ci_ip_switch": "Switch",
    "cmdb_ci_firewall": "Firewall",
    "cmdb_ci_server": "Server",
    "cmdb_ci_lb": "LoadBalancer",
    "cmdb_ci_access_point": "AccessPoint",
}


def _status(operational_status: str) -> str:
    return {"1": "up", "2": "down"}.get(str(operational_status), "degraded")


class ServiceNowConnector(Connector):
    name = "servicenow"

    def discover(self, config: Config) -> Topology:
        instance = require_env(
            config.servicenow_instance, "SERVICENOW_INSTANCE", "servicenow"
        ).rstrip("/")
        username = require_env(
            config.servicenow_username, "SERVICENOW_USERNAME", "servicenow"
        )
        password = require_env(
            config.servicenow_password, "SERVICENOW_PASSWORD", "servicenow"
        )
        resp = requests.get(
            f"{instance}/api/now/table/cmdb_ci",
            params={
                "sysparm_fields": "sys_id,name,sys_class_name,"
                "operational_status,ip_address",
                "sysparm_limit": 1000,
            },
            auth=HTTPBasicAuth(username, password),
            timeout=30,
        )
        if resp.status_code == 401:
            raise ConnectorError("ServiceNow credentials rejected (401)")
        resp.raise_for_status()
        t = Topology()
        for ci in resp.json().get("result", []):
            label = _CLASS_TO_LABEL.get(
                ci.get("sys_class_name", ""), "NetworkDevice"
            )
            ci_id = f"device:snow-{ci.get('sys_id')}"
            extra = ["NetworkDevice"] if label != "NetworkDevice" else []
            if label == "Server":
                extra = []
            t.add_node(
                label, ci_id, labels=extra,
                hostname=ci.get("name", ""),
                ipAddressValue=ci.get("ip_address", ""),
                status=_status(ci.get("operational_status", "")),
                discoverySource="ServiceNow CMDB",
                confidence=0.8,
            )
        return t
