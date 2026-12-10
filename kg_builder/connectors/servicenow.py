"""ServiceNow CMDB connector.

Needs ``SERVICENOW_INSTANCE`` (e.g. ``https://acme.service-now.com``),
``SERVICENOW_USERNAME``, ``SERVICENOW_PASSWORD``. Reads three tables
via the Table API:

- ``cmdb_ci``: every configuration item. Device classes map to the
  ontology's device classes; ``cmdb_ci_service`` becomes a
  BusinessService, ``cmdb_ci_appl`` a BusinessApplication,
  ``cmdb_ci_db_instance`` / ``cmdb_ci_database`` a Database.
- ``cmdb_rel_ci``: relationships between CIs, with the type resolved
  through ``cmdb_rel_type``. A relationship named ``Depends on`` means
  the child depends on the parent; ``Used by`` is the reverse; ``Runs
  on`` means the child runs on the parent device. Only relationships
  between two services/applications become ``dependsOn``; a ``Runs on``
  from an application to a server becomes ``runsOn`` (the hosting the
  bridge builder uses to join a dependency to a network path).

The CMDB is the source of record for *what exists and who owns it*;
it complements the live discovery connectors, which know *how it is
connected right now*. The connector is read-only.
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
    "cmdb_ci_service": "BusinessService",
    "cmdb_ci_appl": "BusinessApplication",
    "cmdb_ci_db_instance": "Database",
    "cmdb_ci_database": "Database",
}

# Which node id a CI gets, by its ontology class.
_ID_PREFIX = {
    "BusinessService": "svc",
    "BusinessApplication": "app",
    "Database": "db",
}


def _status(operational_status: str) -> str:
    return {"1": "up", "2": "down"}.get(str(operational_status), "degraded")


class ServiceNowConnector(Connector):
    name = "servicenow"

    def __init__(self, session=None):
        self._session = session or requests

    def _table(self, instance: str, auth, table: str, fields: str):
        resp = self._session.get(
            f"{instance}/api/now/table/{table}",
            params={"sysparm_fields": fields, "sysparm_limit": 1000},
            auth=auth,
            timeout=30,
        )
        if resp.status_code == 401:
            raise ConnectorError("ServiceNow credentials rejected (401)")
        resp.raise_for_status()
        return resp.json().get("result", [])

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
        auth = HTTPBasicAuth(username, password)
        cis = self._table(instance, auth, "cmdb_ci",
                          "sys_id,name,sys_class_name,"
                          "operational_status,ip_address")
        rel_types = {
            row.get("sys_id"): row.get("name", "")
            for row in self._table(instance, auth, "cmdb_rel_type",
                                   "sys_id,name")
        }
        rels = self._table(instance, auth, "cmdb_rel_ci",
                           "parent,child,type")
        t = Topology()
        node_ids: dict[str, str] = {}
        for ci in cis:
            label = _CLASS_TO_LABEL.get(
                ci.get("sys_class_name", ""), "NetworkDevice"
            )
            prefix = _ID_PREFIX.get(label, "device")
            ci_id = f"{prefix}:snow-{ci.get('sys_id')}"
            node_ids[ci.get("sys_id", "")] = ci_id
            extra = ["NetworkDevice"] if label not in (
                "NetworkDevice", "Server", "BusinessService",
                "BusinessApplication", "Database") else []
            props = {
                "hostname": ci.get("name", ""),
                "status": _status(ci.get("operational_status", "")),
                "discoverySource": "ServiceNow CMDB",
                "confidence": 0.8,
            }
            t.add_node(label, ci_id, labels=extra, **props)
            # The CI's management IP becomes a proper Interface +
            # IPAddress (the ontology's shape), not a bare property on
            # the device: ipAddressValue belongs to IPAddress nodes.
            if label not in ("BusinessService", "BusinessApplication",
                             "Database") and ci.get("ip_address"):
                iface_id = f"interface:snow-{ci.get('sys_id')}:mgmt"
                ip_id = f"ip:{ci.get('ip_address')}"
                t.add_node("Interface", iface_id,
                           discoverySource="ServiceNow CMDB",
                           confidence=0.8)
                t.add_node("IPAddress", ip_id,
                           ipAddressValue=ci.get("ip_address"),
                           discoverySource="ServiceNow CMDB",
                           confidence=0.8)
                t.add_rel("HAS_INTERFACE", ci_id, iface_id)
                t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)
        for rel in rels:
            type_name = rel_types.get(rel.get("type", ""), "")
            parent = node_ids.get(rel.get("parent", ""))
            child = node_ids.get(rel.get("child", ""))
            if not parent or not child or parent == child:
                continue
            if type_name.startswith("Depends on"):
                t.add_rel("DEPENDS_ON", child, parent)
            elif type_name.startswith("Used by"):
                t.add_rel("DEPENDS_ON", parent, child)
            elif type_name.startswith("Runs on"):
                t.add_rel("RUNS_ON", child, parent)
        return t
