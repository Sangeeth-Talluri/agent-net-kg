"""ThousandEyes connector: synthetic agents, tests, measured
paths and active alerts from the ThousandEyes API v7 — the
external-path overlay.

ThousandEyes is rank #22 in the connector map
(``docs/connectors.md``), paired there with Catchpoint; this
builds ThousandEyes, the more widely deployed of the two. The
map's guidance is explicit: neither owns inventory, so this is
an alert/path overlay, never a device topology source. What it
adds is the view from outside: synthetic tests measuring the
path from cloud/enterprise agents to a target, hop by hop, which
is exactly the evidence an agent needs when the fault is in a
transit network nobody in the graph owns. Same family as the
``atlas`` connector (measured paths), with a commercial
account's own tests and alerts on top.

API (Cisco DevNet ThousandEyes API v7 reference, read live
Dec 11, 2026 — correcting the map's "REST API v2" cell: the
current API is v7): base ``https://api.thousandeyes.com/v7``
(``THOUSANDEYES_API_URL`` overrides, e.g. for the Government
instance), OAuth2 bearer token auth
(``THOUSANDEYES_API_TOKEN``, created in the ThousandEyes
platform under Account Settings > Users and Roles > Profile >
User API Tokens; a read-only role is enough). Optional
``THOUSANDEYES_ACCOUNT_GROUP_ID`` is sent as ``aid``.
Read-only GETs only:

- ``GET /agents`` — cloud/enterprise agents as Server nodes
  LOCATED_AT a Site named by their reported location, with
  private/public IPs as IPAddress nodes. Registration is not
  health, so agents carry no status.
- ``GET /tests`` — every test as a Trace node (the configured
  measurement: type, interval, enabled state, target in the
  description; enabled is config, not health, so no status),
  DEPENDS_ON its target: a ServiceEndpoint for a hostname/URL/
  domain target, an IPAddress for an IP target, the target
  agent's Server node for agent-to-agent tests.
- ``GET /test-results/<testId>/network?window=...`` and
  ``GET /test-results/<testId>/path-vis?window=...`` — bounded
  recent results for enabled network-capable tests
  (agent-to-server, agent-to-agent, http-server), at most
  ``THOUSANDEYES_MAX_TESTS`` tests (default 10) over
  ``THOUSANDEYES_WINDOW`` (default ``1h``; ``<n>s|m|h|d|w``),
  at most ``THOUSANDEYES_MAX_RESULTS`` rows per test per result
  type (default 50), keeping the latest round per agent. A
  network result becomes a measured end-to-end Link between the
  agent's source IP and the target IP (the Atlas ping
  precedent: measured path, not a physical hop) with
  ``latencyMs`` from ``avgLatency``, a Metric carrying
  avg/min/max latency, jitter and loss, and a NetworkPath the
  test Trace MEASURES.
- ``GET /test-results/<testId>/path-vis/<agentId>/<roundId>`` —
  hop-by-hop detail for the latest round per (test, agent),
  at most ``THOUSANDEYES_MAX_PATH_DETAILS`` calls in total
  (default 10). Hops become IPAddress nodes (PART_OF their
  reported IPPrefix, merging with the IPAM connectors by
  ``prefix:<cidr>`` id; the originating AutonomousSystem is
  created by ``as:<asn>`` id so it merges with BGP/intel data),
  consecutive hops become Link nodes with the far hop's RTT as
  ``latencyMs`` plus a Metric, all CONSISTS_OF the same
  NetworkPath (the Atlas traceroute precedent).
- ``GET /alerts`` (+ one ``GET /alerts/rules`` to name rules) —
  active alerts as Alert nodes MONITORS their test Trace,
  severity/state/start/violation count in the description.
  Cleared alerts are skipped; the alerts calls are
  failure-tolerant (a broken alerts read must not lose the
  agents/tests/paths), as are per-test result calls (a test
  type without network metrics 404s and is skipped).

Pagination is HAL cursor pagination (``_links.next``); list
calls follow it for at most 10 pages and only to URLs under the
configured API base, so ingestion is bounded even on a huge
account. One discovery is 3-4 list calls + 2 calls per selected
test + the bounded detail calls.

Status honesty: a synthetic result is a measurement from one
vantage point at one time, not device health. Agents and tests
carry no up/down status. The measured end-to-end Link's status
is derived from that round alone (loss >= 100% or no latency
reads down, any loss reads degraded, otherwise up) and its
description says so; hop Links read up because a reply came
back (Atlas precedent). Test pass/fail lives on the
measurement and the alert, never on a device.

Known gaps: no live ThousandEyes account was available —
commercial SaaS, quote/usage-based — so this is
fake-transport tested against the vendor-documented v7 shapes
(agents/tests/test-results/path-vis/alerts schemas read live
from Cisco DevNet). The API is rate-limited (429 is reported
with that explanation; lower the caps if you hit it). Not
carried: dashboards/widgets, BGP route-visualization detail
(bgp tests appear as Trace nodes only), DNS/voice/page-load/
web-transaction result detail (their tests appear as Trace
nodes; only network + path-vis results are pulled), endpoint
agent data, alert suppression windows, and historical rounds
beyond the latest per agent in the window.
"""

from __future__ import annotations

import ipaddress
import itertools
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "ThousandEyes API v7"
_DEFAULT_BASE = "https://api.thousandeyes.com/v7"
_MAX_PAGES = 10
# Test types that carry network (end-to-end) metrics + path
# visualization results worth pulling.
_NETWORK_TYPES = {"agent-to-server", "agent-to-agent", "http-server"}
_WINDOW_RE = re.compile(r"^\d+[smhdw]$")
_AS_RE = re.compile(r"\(AS\s*(\d+)\)", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _items(payload, *keys: str) -> list[dict]:
    """Unwrap a collection payload: bare list, or a dict wrapping
    the list under one of ``keys`` (or items/data/results)."""
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key in (*keys, "items", "data", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return [p for p in value if isinstance(p, dict)]
    return []


def _text(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def _number(row: dict, *keys: str) -> float | None:
    for key in keys:
        value = row.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                continue
    return None


def _valid_ip(value) -> bool:
    if not isinstance(value, str) or not value or " " in value:
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _valid_prefix(value) -> bool:
    if not isinstance(value, str) or "/" not in value:
        return False
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError:
        return False
    return True


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _agent_id_of(row: dict) -> str:
    agent = row.get("agent")
    if isinstance(agent, dict) and agent.get("agentId"):
        return str(agent["agentId"])
    return _text(row, "agentId")


class ThousandEyesConnector:
    """ThousandEyes synthetic monitoring via API v7. Constructor
    accepts an injectable ``session`` for tests."""

    def __init__(self, session=None):
        self._session = session

    def _session_or_new(self):
        if self._session is None:
            import requests

            self._session = requests.Session()
        return self._session

    def _get(self, url: str, headers: dict, params: dict | None = None):
        session = self._session_or_new()
        resp = session.get(url, headers=headers, params=params,
                           timeout=120)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "ThousandEyes API token rejected "
                f"({resp.status_code}) — check "
                "THOUSANDEYES_API_TOKEN and that the user can "
                "read agents, tests, results and alerts in the "
                "account group")
        if resp.status_code == 429:
            raise ConnectorError(
                "ThousandEyes rate limit hit (429) — the API is "
                "rate-limited per token; retry later or lower "
                "THOUSANDEYES_MAX_TESTS / "
                "THOUSANDEYES_MAX_PATH_DETAILS")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError as exc:
            raise ConnectorError(
                f"ThousandEyes {url} returned non-JSON output"
            ) from exc

    def _list(self, base: str, headers: dict, path: str,
              key: str, params: dict, cap: int | None = None,
              tolerant: bool = False) -> list[dict]:
        """One bounded list call: follow HAL ``_links.next`` for
        at most _MAX_PAGES pages (only under the API base), stop
        at ``cap`` rows when given. ``tolerant`` returns [] on a
        non-auth failure instead of raising."""
        rows: list[dict] = []
        url: str | None = f"{base}{path}"
        page_params: dict | None = params
        for _ in range(_MAX_PAGES):
            if url is None:
                break
            try:
                payload = self._get(url, headers, page_params)
            except ConnectorError:
                raise
            except Exception:
                if tolerant:
                    return rows
                raise
            if payload is None:  # 404
                return rows
            rows.extend(_items(payload, key))
            if cap is not None and len(rows) >= cap:
                return rows[:cap]
            url = None
            page_params = None
            if isinstance(payload, dict):
                nxt = (payload.get("_links") or {}).get("next") or {}
                href = nxt.get("href") if isinstance(nxt, dict) \
                    else None
                # Only follow pagination under our own API base.
                if isinstance(href, str) and \
                        href.startswith(base + "/"):
                    url = href
        return rows[:cap] if cap is not None else rows

    def discover(self, config: Config) -> Topology:
        token = require_env(config.thousandeyes_api_token,
                            "THOUSANDEYES_API_TOKEN", "thousandeyes")
        base = (config.thousandeyes_api_url
                or _DEFAULT_BASE).rstrip("/")
        window = (config.thousandeyes_window or "1h").strip()
        if not _WINDOW_RE.match(window):
            raise ConnectorError(
                "thousandeyes needs THOUSANDEYES_WINDOW like "
                f"'30m', '1h', '24h' or '7d', got {window!r}")
        max_tests = max(0, int(config.thousandeyes_max_tests))
        max_results = max(1, int(config.thousandeyes_max_results))
        max_details = max(
            0, int(config.thousandeyes_max_path_details))
        headers = {
            "Accept": "application/hal+json",
            "Authorization": f"Bearer {token}",
        }
        aid = (config.thousandeyes_account_group_id or "").strip()
        base_params = {"aid": aid} if aid else {}

        t = Topology()
        common = {"discoverySource": SOURCE, "confidence": 0.9,
                  "lastSeen": _now_iso()}
        seen: set[tuple[str, str]] = set()
        seen_rels: set[tuple[str, str, str]] = set()

        def add_node(label, node_id, **props):
            if (label, node_id) not in seen:
                seen.add((label, node_id))
                t.add_node(label, node_id, **props)

        def add_rel(rel_type, start, end):
            key = (rel_type, start, end)
            if key not in seen_rels:
                seen_rels.add(key)
                t.add_rel(rel_type, start, end)

        def add_ip(addr: str) -> str:
            ip_id = f"ip:{addr}"
            add_node("IPAddress", ip_id, ipAddressValue=addr,
                     **common)
            return ip_id

        # --- agents ------------------------------------------------
        agent_nodes: dict[str, str] = {}
        agent_source_ip: dict[str, str] = {}
        for row in self._list(base, headers, "/agents", "agents",
                              dict(base_params)):
            agent_id = _text(row, "agentId", "id")
            name = _text(row, "agentName", "name") or agent_id
            if not agent_id or not name:
                continue
            node_id = f"server:thousandeyes:{agent_id}"
            agent_type = _text(row, "agentType", "type")
            location = _text(row, "location")
            desc_bits = [b for b in (
                (f"{agent_type} agent" if agent_type else "agent"),
                location,
                _text(row, "network"),
            ) if b]
            add_node("Server", node_id, hostname=name, name=name,
                     description=(
                         "ThousandEyes " + ", ".join(desc_bits)
                         + "; synthetic vantage point, "
                           "registration is not health, "
                           "no status carried"),
                     **common)
            agent_nodes[agent_id] = node_id
            if location:
                site_id = f"site:thousandeyes:{_slug(location)}"
                add_node("Site", site_id, name=location,
                         description=(
                             "ThousandEyes agent location "
                             f"{location}"
                             + (f", {_text(row, 'countryId')}"
                                if _text(row, "countryId")
                                else "")),
                         **common)
                add_rel("LOCATED_AT", node_id, site_id)
            for key in ("publicIpAddresses", "ipAddresses"):
                addrs = row.get(key)
                if not isinstance(addrs, list):
                    continue
                for addr in addrs:
                    if _valid_ip(addr):
                        add_rel("HAS_IP_ADDRESS", node_id,
                                add_ip(addr))
                        agent_source_ip.setdefault(agent_id, addr)

        # --- tests -------------------------------------------------
        tests = self._list(base, headers, "/tests", "tests",
                           dict(base_params))
        test_nodes: dict[str, str] = {}
        selected: list[dict] = []
        for row in tests:
            test_id = _text(row, "testId", "id")
            name = _text(row, "testName", "name") or test_id
            if not test_id or not name:
                continue
            test_type = _text(row, "type")
            enabled = row.get("enabled")
            target = _text(row, "server", "url", "domain",
                           "target")
            interval = _number(row, "interval")
            desc_bits = [b for b in (
                (f"{test_type} test" if test_type else "test"),
                (f"every {int(interval)}s" if interval else ""),
                ("enabled" if enabled is True else
                 "disabled" if enabled is False else ""),
                (f"target {target}" if target else ""),
                _text(row, "description"),
            ) if b]
            node_id = f"trace:thousandeyes:test:{test_id}"
            add_node("Trace", node_id, name=name,
                     description=(
                         "ThousandEyes " + "; ".join(desc_bits)
                         + "; configured synthetic measurement, "
                           "enabled is config not health, "
                           "no status carried"),
                     **common)
            test_nodes[test_id] = node_id
            target_agent = _text(row, "targetAgentId")
            if target_agent and target_agent in agent_nodes:
                add_rel("DEPENDS_ON", node_id,
                        agent_nodes[target_agent])
            elif target:
                host = target
                if "://" in host:
                    host = urlparse(host).hostname or host
                host = host.split("/")[0]
                # Strip a :port suffix (TCP tests report
                # host:port) unless it is an IPv6 literal.
                if host.count(":") == 1:
                    host = host.split(":")[0]
                if _valid_ip(host):
                    add_rel("DEPENDS_ON", node_id, add_ip(host))
                elif host:
                    endpoint_id = \
                        f"endpoint:thousandeyes:{host}"
                    add_node("ServiceEndpoint", endpoint_id,
                             name=host,
                             description=(
                                 "ThousandEyes test target "
                                 f"{target}"),
                             **common)
                    add_rel("DEPENDS_ON", node_id, endpoint_id)
            if enabled is not False and \
                    test_type in _NETWORK_TYPES and \
                    len(selected) < max_tests:
                selected.append(row)

        # --- bounded results + path detail -------------------------
        detail_budget = max_details
        for row in selected:
            test_id = _text(row, "testId", "id")
            test_node = test_nodes[test_id]
            params = {**base_params, "window": window}

            def path_node(agent_id: str, test_id: str = test_id,
                          test_node: str = test_node) -> str:
                path_id = (f"path:thousandeyes:{test_id}:"
                           f"{agent_id}")
                add_node(
                    "NetworkPath", path_id,
                    name=(f"ThousandEyes measured path, test "
                          f"{test_id} from agent {agent_id}"),
                    description=(
                        f"Path measured by ThousandEyes test "
                        f"{test_id} from agent {agent_id} "
                        f"(window {window}); synthetic "
                        "measurement from one vantage point, "
                        "not configured topology"),
                    **common)
                add_rel("MEASURES", test_node, path_id)
                return path_id

            # Network results: latest round per agent.
            net_rows = self._list(
                base, headers,
                f"/test-results/{test_id}/network", "results",
                dict(params), cap=max_results, tolerant=True)
            latest: dict[str, dict] = {}
            for res in net_rows:
                agent_id = _agent_id_of(res)
                if not agent_id:
                    continue
                round_id = _number(res, "roundId") or 0
                prev = latest.get(agent_id)
                if prev is None or round_id >= (
                        _number(prev, "roundId") or 0):
                    latest[agent_id] = res
            for agent_id, res in latest.items():
                avg = _number(res, "avgLatency")
                loss = _number(res, "loss")
                jitter = _number(res, "jitter")
                lo = _number(res, "minLatency")
                hi = _number(res, "maxLatency")
                bits = []
                if avg is not None:
                    bits.append(f"avg latency {avg:g} ms")
                if lo is not None and hi is not None:
                    bits.append(f"min {lo:g} ms, max {hi:g} ms")
                if jitter is not None:
                    bits.append(f"jitter {jitter:g} ms")
                if loss is not None:
                    bits.append(f"loss {loss:g}%")
                when = _text(res, "date")
                metric_id = (f"metric:thousandeyes:{test_id}:"
                             f"{agent_id}:network")
                add_node(
                    "Metric", metric_id,
                    name=(f"ThousandEyes network test {test_id} "
                          f"from agent {agent_id}"),
                    description=(
                        "; ".join(bits) or "no metrics reported"
                    ) + (f" (round {when})" if when else "")
                    + "; synthetic measurement from one vantage "
                      "point, not device health",
                    **common)
                src = _text(res, "sourceIp") or \
                    agent_source_ip.get(agent_id, "")
                dst = _text(res, "serverIp")
                if _valid_ip(src) and _valid_ip(dst):
                    if avg is None or \
                            (loss is not None and loss >= 100):
                        status = "down"
                    elif loss:
                        status = "degraded"
                    else:
                        status = "up"
                    link_id = (f"link:thousandeyes:{test_id}:"
                               f"{agent_id}:{dst}")
                    props: dict = {
                        "status": status,
                        "description": (
                            f"ThousandEyes measured end-to-end "
                            f"path {src} -> {dst} (test "
                            f"{test_id}, agent {agent_id}); "
                            "status derived from this round's "
                            "loss/latency only, not device "
                            "health; measured path, not a "
                            "single physical hop"),
                        **common,
                    }
                    if avg is not None:
                        props["latencyMs"] = float(avg)
                    add_node("Link", link_id, **props)
                    add_rel("CONNECTS_TO", add_ip(src),
                            add_ip(dst))
                    add_rel("GENERATES", link_id, metric_id)
                    add_rel("CONSISTS_OF", path_node(agent_id),
                            link_id)
                else:
                    add_rel("GENERATES", test_node, metric_id)

            # Path-vis list: find latest round per agent, then
            # bounded hop detail for those rounds.
            pv_rows = self._list(
                base, headers,
                f"/test-results/{test_id}/path-vis", "results",
                dict(params), cap=max_results, tolerant=True)
            rounds: dict[str, float] = {}
            for res in pv_rows:
                agent_id = _agent_id_of(res)
                round_id = _number(res, "roundId")
                if not agent_id or round_id is None:
                    continue
                if round_id >= rounds.get(agent_id, -1):
                    rounds[agent_id] = round_id
            for agent_id, round_id in rounds.items():
                if detail_budget <= 0:
                    break
                detail_budget -= 1
                detail = self._list(
                    base, headers,
                    f"/test-results/{test_id}/path-vis/"
                    f"{agent_id}/{int(round_id)}",
                    "results", dict(base_params), cap=5,
                    tolerant=True)
                for res in detail:
                    traces = res.get("pathTraces")
                    if not isinstance(traces, list):
                        continue
                    # First trace with hops; the API returns up
                    # to 3 iterations of the same path.
                    hops = []
                    for trace in traces:
                        if isinstance(trace, dict) and \
                                isinstance(trace.get("hops"),
                                           list) and \
                                trace["hops"]:
                            hops = trace["hops"]
                            break
                    parsed: list[tuple[int, str, dict]] = []
                    for idx, hop in enumerate(hops):
                        if not isinstance(hop, dict):
                            continue
                        ip = hop.get("ipAddress")
                        if not _valid_ip(ip):
                            continue
                        hop_no = _number(hop, "hop")
                        parsed.append((
                            int(hop_no) if hop_no else idx + 1,
                            ip, hop))
                    if len(parsed) < 2:
                        for _, ip, _hop in parsed:
                            add_ip(ip)
                        continue
                    path_id = path_node(agent_id)
                    for hop_no, ip, hop in parsed:
                        ip_id = add_ip(ip)
                        prefix = _text(hop, "prefix")
                        if _valid_prefix(prefix):
                            prefix_id = f"prefix:{prefix}"
                            network = _text(hop, "network")
                            add_node(
                                "IPPrefix", prefix_id,
                                name=prefix, cidr=prefix,
                                description=(
                                    "Prefix reported by "
                                    "ThousandEyes path "
                                    "visualization"
                                    + (f"; originating network "
                                       f"{network}"
                                       if network else "")),
                                **common)
                            add_rel("PART_OF", ip_id, prefix_id)
                            match = _AS_RE.search(network)
                            if match:
                                asn = int(match.group(1))
                                add_node(
                                    "AutonomousSystem",
                                    f"as:{asn}", asn=asn,
                                    name=f"AS{asn}",
                                    description=(
                                        "AS originating a "
                                        "ThousandEyes-measured "
                                        f"hop prefix ({network})"),
                                    **common)
                    for (prev_no, prev_ip, _), (hop_no, ip, hop) \
                            in itertools.pairwise(parsed):
                        rtt = _number(hop, "responseTime")
                        link_id = (
                            f"link:thousandeyes:{test_id}:"
                            f"{agent_id}:{prev_ip}:{ip}")
                        desc_bits = [b for b in (
                            _text(hop, "rdns"),
                            _text(hop, "network"),
                            _text(hop, "location"),
                            _text(hop, "mpls"),
                        ) if b]
                        props = {
                            "status": "up",
                            "description": (
                                f"ThousandEyes path-vis hop "
                                f"{prev_no}->{hop_no} (test "
                                f"{test_id}, agent {agent_id})"
                                + (f": {'; '.join(desc_bits)}"
                                   if desc_bits else "")
                                + "; a reply came back, so the "
                                  "hop read up in this round"),
                            **common,
                        }
                        if rtt is not None:
                            props["latencyMs"] = float(rtt)
                        add_node("Link", link_id, **props)
                        add_rel("CONSISTS_OF", path_id, link_id)
                        if rtt is not None:
                            metric_id = (
                                f"metric:thousandeyes:{test_id}:"
                                f"{agent_id}:hop:{ip}")
                            add_node(
                                "Metric", metric_id,
                                name=(f"RTT to {ip} "
                                      f"(hop {hop_no})"),
                                description=(
                                    f"ThousandEyes path-vis hop "
                                    f"{hop_no} to {ip}: RTT "
                                    f"{rtt:g} ms (test "
                                    f"{test_id}, agent "
                                    f"{agent_id})"),
                                **common)
                            add_rel("GENERATES", link_id,
                                    metric_id)

        # --- active alerts (failure-tolerant) ----------------------
        rule_names: dict[str, str] = {}
        for rule in self._list(base, headers, "/alerts/rules",
                               "rules", dict(base_params),
                               tolerant=True):
            rule_id = _text(rule, "ruleId", "id")
            if rule_id:
                rule_names[rule_id] = _text(rule, "ruleName",
                                            "name")
        for row in self._list(base, headers, "/alerts", "alerts",
                              dict(base_params), tolerant=True):
            alert_id = _text(row, "id", "alertId")
            if not alert_id:
                continue
            state = _text(row, "alertState", "state").lower()
            if state in ("clear", "cleared"):
                continue
            rule_id = _text(row, "alertRuleId", "ruleId")
            rule_name = rule_names.get(rule_id, "")
            alert_type = _text(row, "alertType")
            name = rule_name or (
                f"ThousandEyes {alert_type} alert"
                if alert_type else "ThousandEyes alert")
            desc_bits = [b for b in (
                (f"severity {_text(row, 'alertSeverity', 'severity')}"
                 if _text(row, "alertSeverity", "severity")
                 else ""),
                (f"state {state}" if state else ""),
                (f"since {_text(row, 'startDate', 'dateStart')}"
                 if _text(row, "startDate", "dateStart")
                 else ""),
                (f"{int(_number(row, 'violationCount'))} "
                 "violating sources"
                 if _number(row, "violationCount") is not None
                 else ""),
                ("suppressed" if row.get("suppressed") is True
                 else ""),
            ) if b]
            node_id = f"alert:thousandeyes:{alert_id}"
            add_node("Alert", node_id, name=name,
                     description=(
                         "ThousandEyes active alert"
                         + (f" ({'; '.join(desc_bits)})"
                            if desc_bits else "")),
                     **common)
            links = row.get("_links") or {}
            test_link = links.get("test") or {}
            href = test_link.get("href") \
                if isinstance(test_link, dict) else None
            if isinstance(href, str):
                # .../v7/tests/<type>/<testId> or .../tests/<id>
                tail = href.rstrip("/").rsplit("/", 1)[-1]
                if tail in test_nodes:
                    add_rel("MONITORS", node_id,
                            test_nodes[tail])
        return t
