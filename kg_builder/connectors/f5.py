"""F5 BIG-IP connector — the VIP -> pool -> member edge via iControl REST.

Rank 9 in the connector map (``docs/connectors.md``): the
service-to-backend edge is the missing piece in the graph, and LTM
exposes it directly — a virtual server (VIP) fronts a pool, a pool
has members, a member is a node (server) at an address and port.

Needs ``F5_URL`` (e.g. https://bigip.example.com), ``F5_USERNAME``
and ``F5_PASSWORD``. Auth is token-based, as F5 requires for
external authentication: POST ``/mgmt/shared/authn/login`` with
``loginProviderName: "tmos"``, then ``X-F5-Auth-Token`` on every
GET (the token lives ~1200s by default, far longer than one
discovery run). Optional: ``F5_VERIFY_TLS=false`` for a BIG-IP with
a self-signed certificate (verification is on by default, like DNA
Center and Infoblox).

What it pulls (read-only GETs after the login POST — it never
writes config):
- ``sys/global-settings`` + ``sys/version`` -> the LoadBalancer
  device node (hostname, firmware version)
- ``ltm/node`` -> Server nodes with their addresses, so a pool
  member resolves to the same server the node list produced
- ``ltm/pool`` + ``ltm/pool/<pool>/members`` -> ServerPool nodes;
  each member's server is MEMBER_OF its pool
- ``ltm/virtual`` -> ServiceEndpoint nodes (the VIP: destination
  address:port in the description and ``ipAddressValue``),
  DEPENDS_ON their pool and on the BIG-IP itself

Status is mapped honestly from the member/node ``state`` +
``session`` pair F5 reports: ``up`` only when the monitor says up
and the session is enabled; ``user-disabled``/``user-down`` is
``down`` (not serving, whatever the monitor last saw);
``checking``/``unchecked`` is ``degraded`` — unknown is not up.
Pool status is derived from its members (all up -> up, some up ->
degraded, none up but some checking -> degraded, all down or no
members -> down), and an enabled virtual server mirrors its
pool's status; a disabled one is ``down``. An enabled virtual
server with no pool carries no status rather than an invented
"up". Statistics endpoints (``.../stats``) are not pulled, so
there are no connection counts or throughput — availability here
is monitor state, not traffic.

Reconcile-first, like the firewall connectors:
``discoverySource`` "F5 iControl REST", ``confidence`` 0.95 (the
device reporting its own config and monitor state), ``lastSeen``
on every node.

Honest limits: no live BIG-IP was available, so this is
fake-transport tested against the iControl REST documentation
shapes (member ``session``/``state``, virtual ``pool`` fullPath,
token login). The token login needs a user whose role can read
LTM configuration over iControl REST — an administrator, or a
read-only role granted that access; the exact minimum role was
not verified against a device. iRules, SSL profiles/certs,
policies, SNAT pools, GTM/DNS objects and HA peer state are not
carried; a virtual server's profiles appear in its description.
Route-domain suffixes in addresses (``10.0.0.1%2``) are kept
verbatim in descriptions but not modelled.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "F5 iControl REST"


def _status(state: str, session: str) -> str | None:
    """Map F5 state+session to up/degraded/down, or None if unknown.

    ``checking``/``unchecked`` means the monitor has not (yet)
    proven the member — that is degraded, never up. A disabled
    session means the member is not serving even if the monitor
    last saw it up.
    """
    state = (state or "").lower()
    session = (session or "").lower()
    if session in ("user-disabled", "forced-disabled") or \
            state in ("user-down", "forced-down", "down"):
        return "down"
    if state == "up":
        return "up"
    if state in ("checking", "unchecked"):
        return "degraded"
    return None


def _aggregate(statuses: list[str]) -> str | None:
    """Pool/server status from member statuses (see module docstring)."""
    known = [s for s in statuses if s]
    if not known:
        return None
    if all(s == "up" for s in known):
        return "up"
    if all(s == "down" for s in known):
        return "down"
    return "degraded"


def _full_path(obj: dict) -> str:
    path = obj.get("fullPath") or ""
    if path:
        return path.lstrip("/")
    partition = obj.get("partition") or "Common"
    return f"{partition}/{obj.get('name', '')}"


def _member_node_name(member_name: str) -> str:
    """'web01:80' -> 'web01'; '[2001:db8::1]:80' -> '2001:db8::1'."""
    name = member_name or ""
    if name.startswith("[") and "]:" in name:
        return name[1:name.index("]:")]
    head, sep, tail = name.rpartition(":")
    if sep and tail.isdigit():
        return head
    return name


def _destination(destination: str) -> tuple[str, str]:
    """'/Common/10.0.0.1:443' -> ('10.0.0.1', '443').

    Returns ('', '') when the shape is not recognised (route
    domains, IPv6 dot-port form) — the raw destination still
    lands in the description, nothing is invented.
    """
    dest = (destination or "").lstrip("/")
    if "/" in dest:  # strip the partition
        dest = dest.split("/", 1)[1]
    host, sep, port = dest.rpartition(":")
    if sep and port.isdigit():
        host = host.strip("[]").split("%", 1)[0]
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return "", ""
        return host, port
    return "", ""


class F5Connector(Connector):
    name = "f5"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.f5_url, "F5_URL", "f5").rstrip("/")
        user = require_env(config.f5_username, "F5_USERNAME", "f5")
        password = require_env(config.f5_password, "F5_PASSWORD", "f5")
        verify = config.f5_verify_tls
        session = self._session or requests.Session()
        token = self._login(session, base, user, password, verify)
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()

        def node(label, node_id, labels=None, **props):
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.95,
                       lastSeen=seen, **props)

        # --- Device identity -----------------------------------------
        settings = self._get(session, base, token,
                             "/mgmt/tm/sys/global-settings", verify,
                             tolerant_404=True) or {}
        hostname = str(settings.get("hostname") or
                       urlparse(base).hostname or "bigip")
        device_id = f"device:{hostname}"
        device_props = {"hostname": hostname, "status": "up",
                        "vendorName": "F5", "model": "BIG-IP"}
        version = self._version(session, base, token, verify)
        if version:
            device_props["firmwareVersion"] = version
        node("LoadBalancer", device_id, labels=["NetworkDevice"],
             **device_props)

        # Servers are collected first and emitted once: a node and
        # its pool memberships must merge on one Server node.
        servers: dict[str, dict] = {}

        def server_record(server_id: str) -> dict:
            return servers.setdefault(
                server_id, {"statuses": [], "addresses": set(),
                            "props": {}})

        # --- Nodes -> Server -----------------------------------------
        for obj in self._items(session, base, token,
                               "/mgmt/tm/ltm/node", verify):
            if not obj.get("name"):
                continue
            record = server_record(f"server:{_full_path(obj)}")
            record["props"]["hostname"] = obj["name"]
            record["props"]["name"] = obj["name"]
            status = _status(obj.get("state", ""), obj.get("session", ""))
            if status:
                record["statuses"].append(status)
            address = str(obj.get("address") or "")
            if address:
                record["addresses"].add(address)
            if obj.get("monitor"):
                record["props"]["description"] = \
                    f"monitor: {obj['monitor']}"

        # --- Pools + members -> ServerPool, MEMBER_OF ----------------
        pool_status: dict[str, str | None] = {}
        for pool in self._items(session, base, token,
                                "/mgmt/tm/ltm/pool", verify):
            if not pool.get("name"):
                continue
            path = _full_path(pool)
            pool_id = f"pool:{path}"
            members = self._items(
                session, base, token,
                f"/mgmt/tm/ltm/pool/~{path.replace('/', '~')}/members",
                verify)
            member_statuses = []
            for member in members:
                node_name = _member_node_name(member.get("name", ""))
                if not node_name:
                    continue
                partition = member.get("partition") or \
                    pool.get("partition") or "Common"
                server_id = f"server:{partition}/{node_name}"
                if server_id not in servers:
                    # The member may name its node by address while
                    # the node list uses a hostname — merge on the
                    # address when that is unambiguous.
                    address = str(member.get("address") or "")
                    matches = [sid for sid, rec in servers.items()
                               if address and address in rec["addresses"]]
                    if len(matches) == 1:
                        server_id = matches[0]
                record = server_record(server_id)
                record["props"].setdefault("name", node_name)
                try:
                    ipaddress.ip_address(node_name)
                except ValueError:
                    record["props"].setdefault("hostname", node_name)
                address = str(member.get("address") or "")
                if address:
                    record["addresses"].add(address)
                status = _status(member.get("state", ""),
                                 member.get("session", ""))
                if status:
                    record["statuses"].append(status)
                    member_statuses.append(status)
                t.add_rel("MEMBER_OF", server_id, pool_id)
            if members:
                status = _aggregate(member_statuses)
            else:
                status = "down"  # an empty pool cannot serve
            pool_status[path] = status
            bits = []
            if pool.get("loadBalancingMode"):
                bits.append(f"load balancing: {pool['loadBalancingMode']}")
            if pool.get("monitor"):
                bits.append(f"monitor: {pool['monitor']}")
            bits.append(f"{len(members)} member(s)")
            if pool.get("description"):
                bits.insert(0, str(pool["description"]))
            props = {"name": pool["name"],
                     "description": "; ".join(bits)}
            if status:
                props["status"] = status
            node("ServerPool", pool_id, **props)
            t.add_rel("PART_OF", pool_id, device_id)

        # --- Emit merged servers --------------------------------------
        seen_ips = set()
        for server_id, record in servers.items():
            props = dict(record["props"])
            status = _aggregate(record["statuses"])
            if status:
                props["status"] = status
            node("Server", server_id, **props)
            iface_id = f"interface:{server_id.split(':', 1)[1]}:ltm"
            node("Interface", iface_id)
            t.add_rel("HAS_INTERFACE", server_id, iface_id)
            for address in sorted(record["addresses"]):
                bare = address.split("%", 1)[0]
                try:
                    ipaddress.ip_address(bare)
                except ValueError:
                    continue  # FQDN node: name carries it, no IP node
                if bare not in seen_ips:
                    seen_ips.add(bare)
                    node("IPAddress", f"ip:{bare}", ipAddressValue=bare)
                t.add_rel("HAS_IP_ADDRESS", iface_id, f"ip:{bare}")

        # --- Virtual servers -> ServiceEndpoint -----------------------
        for vs in self._items(session, base, token,
                              "/mgmt/tm/ltm/virtual", verify):
            if not vs.get("name"):
                continue
            endpoint_id = f"endpoint:{_full_path(vs)}"
            destination = str(vs.get("destination") or "")
            vip, _port = _destination(destination)
            pool_path = str(vs.get("pool") or "").lstrip("/")
            bits = []
            if vs.get("description"):
                bits.append(str(vs["description"]))
            if destination:
                bits.append(f"VIP {destination}")
            if vs.get("ipProtocol"):
                bits.append(str(vs["ipProtocol"]))
            profiles = [
                p.get("name") for p in
                (vs.get("profilesReference") or {}).get("items") or []
                if p.get("name")
            ]
            if profiles:
                bits.append("profiles: " + ", ".join(profiles))
            if pool_path:
                bits.append(f"pool /{pool_path}")
            props = {"name": vs["name"],
                     "description": "; ".join(bits)}
            if vip:
                props["ipAddressValue"] = vip
            if vs.get("disabled"):
                props["status"] = "down"
            elif pool_status.get(pool_path):
                # Enabled (the default): availability is the pool's.
                props["status"] = pool_status[pool_path]
            node("ServiceEndpoint", endpoint_id, **props)
            t.add_rel("DEPENDS_ON", endpoint_id, device_id)
            if pool_path:
                if pool_path not in pool_status:
                    # Referenced but not returned by the pool list
                    # (partition visibility): stub, no invented
                    # status or members.
                    node("ServerPool", f"pool:{pool_path}",
                         name=pool_path.rsplit("/", 1)[-1],
                         description="referenced by a virtual server; "
                                     "not returned by the pool list")
                    t.add_rel("PART_OF", f"pool:{pool_path}", device_id)
                    pool_status[pool_path] = None
                t.add_rel("DEPENDS_ON", endpoint_id, f"pool:{pool_path}")

        return t

    def _login(self, session, base, user, password, verify) -> str:
        resp = session.post(
            f"{base}/mgmt/shared/authn/login",
            json={"username": user, "password": password,
                  "loginProviderName": "tmos"},
            timeout=30, verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "F5 credentials rejected "
                f"({resp.status_code}) — check F5_USERNAME / "
                "F5_PASSWORD")
        resp.raise_for_status()
        token = ((resp.json() or {}).get("token") or {}).get("token")
        if not token:
            raise ConnectorError(
                "F5 login returned no token — check F5_USERNAME / "
                "F5_PASSWORD and the user's iControl REST role")
        return token

    def _get(self, session, base, token, path, verify,
             tolerant_404=False):
        resp = session.get(f"{base}{path}",
                           headers={"X-F5-Auth-Token": token},
                           timeout=30, verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"F5 token rejected ({resp.status_code}) on {path} "
                "— the user's role may not read LTM configuration")
        if resp.status_code == 404 and tolerant_404:
            return None
        resp.raise_for_status()
        return resp.json()

    def _items(self, session, base, token, path, verify) -> list:
        data = self._get(session, base, token, path, verify) or {}
        items = data.get("items") if isinstance(data, dict) else None
        return [i for i in items or [] if isinstance(i, dict)]

    def _version(self, session, base, token, verify) -> str:
        data = self._get(session, base, token, "/mgmt/tm/sys/version",
                         verify, tolerant_404=True) or {}
        for entry in (data.get("entries") or {}).values():
            stats = (entry.get("nestedStats") or {}).get("entries") or {}
            version = (stats.get("Version") or {}).get("description")
            if version:
                return str(version)
        return ""
