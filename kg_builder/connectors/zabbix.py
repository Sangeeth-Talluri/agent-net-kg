"""Zabbix connector: monitored hosts, host interfaces, interface
metrics and active problems from a Zabbix server over its JSON-RPC
API.

Zabbix is the seventh connector (ranked #7 of ~50 tools in the Dec 10
market survey, ``docs/connectors.md``) and the monitoring source most
likely to already hold the graph's devices and alerts: it polls
devices over SNMP/agent and keeps the state the graph needs — which
devices are up, what their interfaces and IPs are, what the interface
counters say, and which problems are firing. It does not know intended
state (that is NetBox's job) and it does not know the service graph;
it says what the network looks like right now, timestamped.

API (Zabbix 6.4+/7.x): JSON-RPC 2.0, ``POST /api_jsonrpc.php`` with a
``{"jsonrpc": "2.0", "method": ..., "params": {...}, "id": N}`` body
and ``Authorization: Bearer <token>`` — the token is created in the
Zabbix web UI (Administration > API tokens) for a user with read
permissions. The older ``user.login`` + ``auth`` field flow is not
used. Methods called:
- ``host.get`` — hosts (``hostid``, ``host``, ``name``, ``status``,
  ``available``) with ``selectInterfaces`` (``interfaceid``, ``type``,
  ``main``, ``ip``, ``dns``, ``port``, ``useip``)
- ``item.get`` — interface items only, ``search: {"key_": "net.if."}``
  (``itemid``, ``hostid``, ``name``, ``key_``, ``value_type``,
  ``units``, ``lastvalue``, ``lastclock``, ``status``)
- ``trigger.get`` — triggers in problem state (``filter: {"value":
  "1"}``) with ``selectHosts`` (``hostid``), to attribute problems
  to hosts
- ``problem.get`` — active problems (``eventid``, ``objectid`` =
  trigger id, ``name``, ``severity``, ``clock``)

Known gaps, stated so nobody has to discover them: Zabbix host
interfaces carry no oper state, so Interface nodes carry no status
rather than an invented one — the host's availability is on the
device. Items are matched to their host, not to a specific interface:
the ``net.if.*`` key's SNMP ifIndex has no counterpart in the host
interface list, so a Metric hangs off the device (``generates``),
not the interface. Problems are point-in-time: this connector reads
the currently active problems only, not problem history (that is
``event.get``, not carried). Unmonitored hosts (``status`` 1) are
skipped — they are not observed. No live Zabbix server was available
to test against; like the other connectors it is tested here with a
fake transport, and the field shapes come from the vendor docs.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "Zabbix API"

SEVERITY = {
    "0": "Not classified",
    "1": "Information",
    "2": "Warning",
    "3": "Average",
    "4": "High",
    "5": "Disaster",
}


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _iso_epoch(value, fallback: str) -> str:
    """Zabbix clocks are Unix epoch seconds; the graph wants ISO-8601."""
    epoch = _int(value)
    if epoch is None:
        return fallback
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ZabbixConnector:
    """Zabbix JSON-RPC API. Constructor accepts an injectable
    ``session`` so tests can pass a fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _session_or_default(self):
        if self._session is not None:
            return self._session
        import requests

        return requests.Session()

    def _call(self, base: str, token: str, method: str,
              params: dict, call_id: int):
        session = self._session_or_default()
        resp = session.post(
            f"{base}/api_jsonrpc.php",
            json={"jsonrpc": "2.0", "method": method, "params": params,
                  "id": call_id},
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"},
            timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"Zabbix token rejected ({resp.status_code})")
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, dict) and "error" in payload:
            error = payload["error"]
            message = error.get("message", "") if isinstance(
                error, dict) else str(error)
            raise ConnectorError(f"Zabbix API error: {message}")
        result = payload.get("result") if isinstance(payload, dict) else None
        if result is None:
            raise ConnectorError(
                f"Zabbix {method} returned no result")
        return result

    def discover(self, config: Config) -> Topology:
        url = require_env(config.zabbix_url, "ZABBIX_URL", "zabbix")
        token = require_env(config.zabbix_token, "ZABBIX_TOKEN", "zabbix")
        base = url.rstrip("/")
        t = Topology()
        now = _now_iso()

        # --- Hosts + interfaces -------------------------------------------
        hosts = self._call(base, token, "host.get", {
            "output": ["hostid", "host", "name", "status", "available"],
            "selectInterfaces": ["interfaceid", "type", "main", "ip",
                                 "dns", "port", "useip"],
        }, 1)
        host_by_id: dict[str, str] = {}
        for host in hosts:
            if str(host.get("status", "0")) != "0":
                continue  # Unmonitored hosts are not observed.
            hostname = str(host.get("host") or "")
            if not hostname:
                continue
            host_id = str(host.get("hostid") or "")
            if host_id:
                host_by_id[host_id] = hostname
            available = str(host.get("available", "0"))
            status = {"1": "up", "2": "down"}.get(available, "degraded")
            props = {"hostname": hostname, "status": status,
                     "discoverySource": SOURCE, "confidence": 0.9,
                     "lastSeen": now}
            visible = str(host.get("name") or "")
            if visible and visible != hostname:
                props["name"] = visible
            t.add_node("NetworkDevice", f"device:{hostname}", **props)
            for iface in host.get("interfaces") or []:
                if not isinstance(iface, dict):
                    continue
                use_ip = str(iface.get("useip", "1")) != "0"
                addr = str(iface.get("ip") or "")
                if not addr and not use_ip:
                    addr = str(iface.get("dns") or "")
                if not addr:
                    continue
                iface_id = f"interface:{hostname}:{addr}"
                t.add_node("Interface", iface_id,
                           discoverySource=SOURCE, confidence=0.9,
                           lastSeen=now)
                t.add_rel("HAS_INTERFACE", f"device:{hostname}", iface_id)
                if use_ip:
                    # Only a real IP becomes an IPAddress node; a DNS
                    # name is an identifier for the interface, not
                    # an address the graph should resolve.
                    ip_id = f"ip:{addr}"
                    t.add_node("IPAddress", ip_id, ipAddressValue=addr,
                               discoverySource=SOURCE, confidence=0.9,
                               lastSeen=now)
                    t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Interface metrics ---------------------------------------------
        items = self._call(base, token, "item.get", {
            "output": ["itemid", "hostid", "name", "key_", "value_type",
                       "units", "lastvalue", "lastclock", "status"],
            "search": {"key_": "net.if."},
        }, 2)
        for item in items:
            if str(item.get("status", "0")) != "0":
                continue  # Disabled items carry no observation.
            hostname = host_by_id.get(str(item.get("hostid") or ""))
            item_id = str(item.get("itemid") or "")
            name = str(item.get("name") or "")
            if not hostname or not item_id or not name:
                continue
            lastvalue = item.get("lastvalue")
            if lastvalue is None or str(lastvalue) == "":
                continue
            description = f"last value: {lastvalue}"
            units = str(item.get("units") or "")
            if units:
                description += f" {units}"
            key = str(item.get("key_") or "")
            if key:
                description += f" ({key})"
            metric_id = f"metric:{hostname}:{item_id}"
            t.add_node("Metric", metric_id, name=name,
                       description=description,
                       discoverySource=SOURCE, confidence=0.9,
                       lastSeen=_iso_epoch(item.get("lastclock"), now))
            t.add_rel("GENERATES", f"device:{hostname}", metric_id)

        # --- Active problems -------------------------------------------------
        triggers = self._call(base, token, "trigger.get", {
            "output": ["triggerid", "description", "priority", "value",
                       "lastchange"],
            "selectHosts": ["hostid"],
            "filter": {"value": "1"},
        }, 3)
        trigger_host: dict[str, str] = {}
        for trigger in triggers:
            trigger_id = str(trigger.get("triggerid") or "")
            hosts_of = trigger.get("hosts") or []
            if not trigger_id or not hosts_of:
                continue
            host_id = str(hosts_of[0].get("hostid") or "")
            hostname = host_by_id.get(host_id)
            if hostname:
                trigger_host[trigger_id] = hostname
        problems = self._call(base, token, "problem.get", {
            "output": ["eventid", "objectid", "name", "severity", "clock",
                       "acknowledged"],
        }, 4)
        for problem in problems:
            if problem.get("r_eventid"):
                continue  # Resolved problems are history, not active.
            hostname = trigger_host.get(str(problem.get("objectid") or ""))
            event_id = str(problem.get("eventid") or "")
            name = str(problem.get("name") or "")
            if not hostname or not event_id or not name:
                continue
            severity = str(problem.get("severity", "0"))
            description = (
                f"severity: {SEVERITY.get(severity, severity)}"
                f" ({severity}); since "
                f"{_iso_epoch(problem.get('clock'), now)}")
            alert_id = f"alert:zabbix-{event_id}"
            t.add_node("Alert", alert_id, name=name,
                       description=description,
                       discoverySource=SOURCE, confidence=0.9,
                       lastSeen=_iso_epoch(problem.get("clock"), now))
            t.add_rel("MONITORS", alert_id, f"device:{hostname}")
        return t
