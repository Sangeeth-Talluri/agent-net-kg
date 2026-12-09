"""SNMP LLDP connector.

Walks ``lldpRemSysName`` (1.0.8802.1.1.2.1.4.1.1.9) on each host in
``KG_SNMP_HOSTS`` (comma-separated) with community ``SNMP_COMMUNITY``.
Needs the ``snmpwalk`` binary (net-snmp) on PATH.

This is the lowest-level discovery source: what is physically plugged
into what, straight from the devices, with no controller in between.
Use it for switches and routers that no controller manages.
"""

from __future__ import annotations

import re
import shutil
import subprocess

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

LLDP_REM_SYS_NAME = "1.0.8802.1.1.2.1.4.1.1.9"
_SYS_NAME_RE = re.compile(r'STRING:\s*"?([^"\n]+)"?\s*$')


class SNMP_LLDPConnector(Connector):
    name = "snmp_lldp"

    def discover(self, config: Config) -> Topology:
        if not shutil.which("snmpwalk"):
            raise ConnectorError(
                "snmp_lldp needs the snmpwalk binary (install net-snmp)"
            )
        community = require_env(
            config.snmp_community, "SNMP_COMMUNITY", "snmp_lldp"
        )
        if not config.snmp_hosts:
            raise ConnectorError(
                "snmp_lldp needs KG_SNMP_HOSTS set (comma-separated hosts)"
            )
        t = Topology()
        for host in config.snmp_hosts:
            local_id = f"device:snmp-{host}"
            t.add_node("NetworkDevice", local_id, hostname=host,
                       discoverySource="SNMP LLDP", confidence=0.95)
            try:
                out = subprocess.run(
                    ["snmpwalk", "-v2c", "-c", community, host,
                     LLDP_REM_SYS_NAME],
                    capture_output=True, text=True, timeout=30, check=False,
                ).stdout
            except subprocess.TimeoutExpired as exc:
                raise ConnectorError(f"SNMP timeout on {host}") from exc
            for line in out.splitlines():
                match = _SYS_NAME_RE.search(line)
                if not match:
                    continue
                peer = match.group(1).strip()
                peer_id = f"device:snmp-{peer}"
                if peer_id not in t.node_ids():
                    t.add_node("NetworkDevice", peer_id, hostname=peer,
                               discoverySource="SNMP LLDP", confidence=0.8)
                t.add_rel("CONNECTS_TO", local_id, peer_id)
                t.add_rel("CONNECTS_TO", peer_id, local_id)
        return t
