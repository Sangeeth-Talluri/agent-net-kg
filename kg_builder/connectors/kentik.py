"""Kentik connector: devices, sites, interfaces and observed top
flows from the Kentik V5 APIs — the flow-telemetry layer.

Kentik is rank #20 in the connector map (``docs/connectors.md``)
and closes the "flows" gap named in ``docs/tiers.md``: who talked
to whom, how much, in a bounded recent window. That is evidence
the configured topology cannot give an agent — a dependency that
exists on paper but carries no traffic, or traffic between hosts
no diagram admits to.

API (Kentik knowledge base, read live Dec 11, 2026): V5 Admin +
Query APIs over HTTPS, base ``https://api.kentik.com/api/v5``
(US cluster; EU cluster is ``https://api.kentik.eu/api/v5`` —
set ``KENTIK_API_URL``), auth headers ``X-CH-Auth-Email`` +
``X-CH-Auth-API-Token`` on every call. Read-only calls only:

- ``GET /sites`` — sites (Site nodes).
- ``GET /devices`` — registered flow devices (NetworkDevice,
  Router where the subtype says so) LOCATED_AT their site, with
  sending/SNMP IPs as IPAddress nodes. Registration in Kentik is
  not health, so devices carry no status.
- ``GET /device/<id>/interfaces`` — interfaces per device, with
  IPs/speed where reported. Bounded by ``KENTIK_MAX_DEVICES``
  (default 200) because this is one call per device; a device
  whose interface call fails is skipped, not fatal.
- ``POST /query/topXdata`` — one bounded top-flow query
  (``KENTIK_FLOW_WINDOW_SECONDS``, default 3600;
  ``KENTIK_TOP_FLOWS``, default 25, clamped to the API's
  documented topx range 1-40) grouped by source/destination IP
  and AS. Each row becomes a FlowRecord node (the ontology class
  that already existed for exactly this) between IPAddress
  endpoints (CONNECTS_TO), with a Metric carrying the reported
  bit rates / byte and packet totals, and AutonomousSystem nodes
  where the row reports ASNs. Current vendor docs list the data
  method under ``/api/next/v5/query/topXdata`` while the chart
  method stays under ``/api/v5``; the connector tries the
  documented next-variant first and falls back to the plain v5
  path on 404.

Status honesty: an observed flow proves traffic passed during
the window, nothing more. FlowRecords, devices and interfaces
carry no up/down status — a Link node would force one (SHACL
requires it), which is why observed traffic is modelled as
FlowRecord + Metric instead. Sampling matters: Kentik flow data
is sampled (per-device sample rate, carried in the device
description), so volumes are estimates, and absence of a flow
row is not proof of absence of traffic.

Known gaps: no live Kentik account was available — Kentik is
commercial SaaS, quote/trial-only, so this is fake-transport
tested against vendor-documented shapes. The V5 APIs are
vendor-deprecated (Jan 2025) in favour of the V6 gRPC APIs;
this connector speaks V5 REST because it needs no gRPC
dependency, and will need a V6 rewrite if Kentik retires V5
query access. Query/Admin API calls are rate-limited separately
(vendor-stated); one discovery is 2 + N_devices + 1 calls.
Aggregates beyond Kentik's generated avg/p95/max bits-per-sec
set (byte/packet totals) are requested but unverified — rows
carry whatever the response actually reports. Flows are not
attributed to the exporting device/interface (the query groups
by IP/AS only), BGP route tables, synthetics, alerting policies
and SNMP OID data are not carried, and interface field shapes
are parsed tolerantly (name/IP/speed aliases) pending a live
capture.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "Kentik V5 API"
_DEFAULT_BASE = "https://api.kentik.com/api/v5"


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
        return [payload] if payload else []
    return []


def _text(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("value") or ""
        if isinstance(value, list):
            value = value[0] if value else ""
            if isinstance(value, dict):
                value = value.get("name") or value.get("value") or ""
        if value not in (None, ""):
            return str(value)
    return ""


def _texts(row: dict, *keys: str) -> list[str]:
    out: list[str] = []
    for key in keys:
        value = row.get(key)
        if value in (None, ""):
            continue
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = item.get("name") or item.get("value") or ""
            if item not in (None, ""):
                out.append(str(item))
        if out:
            break
    return out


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


def _fmt(value: float) -> str:
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


class KentikConnector:
    """Kentik flow observability via the V5 Admin + Query APIs.
    Constructor accepts an injectable ``session`` for tests."""

    def __init__(self, session=None):
        self._session = session

    def _session_or_new(self):
        if self._session is None:
            import requests

            self._session = requests.Session()
        return self._session

    def _call(self, method: str, url: str, headers: dict,
              body: dict | None = None):
        session = self._session_or_new()
        fn = session.post if method == "POST" else session.get
        kwargs = {"headers": headers, "timeout": 120}
        if body is not None:
            kwargs["json"] = body
        resp = fn(url, **kwargs)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "Kentik credentials rejected "
                f"({resp.status_code}) — check KENTIK_AUTH_EMAIL "
                "and KENTIK_API_TOKEN, and that the user can read "
                "devices/sites and run queries")
        if resp.status_code == 429:
            raise ConnectorError(
                "Kentik rate limit hit (429) — Admin and Query "
                "API calls are limited separately; retry later "
                "or lower KENTIK_MAX_DEVICES")
        return resp

    def _get(self, base: str, headers: dict, path: str):
        resp = self._call("GET", f"{base}{path}", headers)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError as exc:
            raise ConnectorError(
                f"Kentik {path} returned non-JSON output") from exc

    def discover(self, config: Config) -> Topology:
        email = require_env(config.kentik_auth_email,
                            "KENTIK_AUTH_EMAIL", "kentik")
        token = require_env(config.kentik_api_token,
                            "KENTIK_API_TOKEN", "kentik")
        base = (config.kentik_api_url or _DEFAULT_BASE).rstrip("/")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-CH-Auth-Email": email,
            "X-CH-Auth-API-Token": token,
        }
        window = max(60, int(config.kentik_flow_window_seconds))
        # topx is documented valid 1-40; depth (result pool) 25-250.
        top = max(1, min(40, int(config.kentik_top_flows)))
        max_devices = max(0, int(config.kentik_max_devices))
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
            add_node("IPAddress", ip_id, ipAddressValue=addr, **common)
            return ip_id

        # --- sites -------------------------------------------------
        site_ids: dict[str, str] = {}
        for row in _items(self._get(base, headers, "/sites"),
                          "sites"):
            raw_id = _text(row, "id", "site_id")
            name = _text(row, "site_name", "name", "title") or raw_id
            if not name:
                continue
            site_id = f"site:kentik:{raw_id or name}"
            desc_bits = [b for b in (
                _text(row, "site_type", "type"),
                _text(row, "site_description", "description"),
            ) if b]
            add_node("Site", site_id, name=name,
                     description=("Kentik site"
                                  + (f" ({'; '.join(desc_bits)})"
                                     if desc_bits else "")),
                     **common)
            if raw_id:
                site_ids[raw_id] = site_id

        # --- devices -----------------------------------------------
        devices = _items(self._get(base, headers, "/devices"),
                         "devices")
        device_nodes: list[tuple[str, str, str]] = []
        for row in devices:
            raw_id = _text(row, "id", "device_id")
            name = _text(row, "device_name", "name", "hostname")
            if not name:
                continue
            subtype = _text(row, "device_subtype", "subtype",
                            "device_type", "type").lower()
            label = "Router" if "router" in subtype else \
                "NetworkDevice"
            device_id = f"device:{name}"
            desc_bits = [b for b in (
                _text(row, "device_description", "description"),
                (f"Kentik subtype {subtype}" if subtype else ""),
                (f"flow type {_text(row, 'device_flow_type')}"
                 if _text(row, "device_flow_type") else ""),
                (f"sample rate "
                 f"{_text(row, 'device_sample_rate')}"
                 if _text(row, "device_sample_rate") else ""),
            ) if b]
            labels = ["NetworkDevice"] if label != "NetworkDevice" \
                else []
            add_node(label, device_id, labels=labels,
                     hostname=name,
                     description=("Kentik-registered flow device"
                                  + (f" ({'; '.join(desc_bits)})"
                                     if desc_bits else "")
                                  + "; registration is not health, "
                                    "no status carried"),
                     **common)
            site_ref = _text(row, "site_id")
            if site_ref in site_ids:
                add_rel("LOCATED_AT", device_id, site_ids[site_ref])
            for addr in _texts(row, "sending_ips", "sending_ip"):
                add_rel("HAS_IP_ADDRESS", device_id, add_ip(addr))
            snmp_ip = _text(row, "device_snmp_ip", "snmp_ip", "ip")
            if snmp_ip:
                add_rel("HAS_IP_ADDRESS", device_id, add_ip(snmp_ip))
            device_nodes.append((raw_id, name, device_id))

        # --- interfaces (one call per device, bounded) -------------
        for raw_id, name, device_id in device_nodes[:max_devices]:
            if not raw_id:
                continue
            try:
                payload = self._get(
                    base, headers, f"/device/{raw_id}/interfaces")
            except ConnectorError:
                raise
            except Exception:  # noqa: BLE001, S112 - per-device tolerant
                continue
            for row in _items(payload, "interfaces"):
                if_name = _text(row, "interface_name", "name",
                                "if_name", "snmp_name") or \
                    _text(row, "id", "interface_id", "snmp_id")
                if not if_name:
                    continue
                iface_id = f"interface:{name}:{if_name}"
                props: dict = {
                    "name": if_name,
                    "description": (
                        _text(row, "interface_description",
                              "description")
                        or "Kentik interface (no oper state "
                           "carried; flow registration is not "
                           "health)"),
                    **common,
                }
                speed = _number(row, "interface_speed", "speed",
                                "speed_mbps", "if_speed")
                if speed:
                    props["speedMbps"] = int(speed)
                add_node("Interface", iface_id, **props)
                add_rel("HAS_INTERFACE", device_id, iface_id)
                for addr in _texts(row, "interface_ip", "ip_address",
                                   "ip", "address", "ips"):
                    # Strip a CIDR suffix: the address is the node.
                    addr = addr.split("/")[0].strip()
                    if addr:
                        add_rel("HAS_IP_ADDRESS", iface_id,
                                add_ip(addr))

        # --- bounded top-flow query --------------------------------
        query = {
            "queries": [{
                "query": {
                    "viz_type": "table",
                    "metric": "bytes",
                    "dimension": ["IP_src", "IP_dst",
                                  "AS_src", "AS_dst"],
                    "cidr": 32,
                    "cidr6": 128,
                    "topx": top,
                    "depth": max(25, min(250, top * 4)),
                    "fastData": "Auto",
                    "outsort": "avg_bits_per_sec",
                    "lookback_seconds": window,
                    "hostname_lookup": False,
                    "all_selected": True,
                    "filters_obj": {},
                    "saved_filters": [],
                    "descriptor": "Total",
                    "aggregates": [
                        {"name": "avg_bits_per_sec",
                         "column": "f_sum_both_bytes",
                         "fn": "average", "sample_rate": 1},
                        {"name": "max_bits_per_sec",
                         "column": "f_sum_both_bytes",
                         "fn": "max", "raw": True, "sample_rate": 1},
                        {"name": "sum_bytes",
                         "column": "f_sum_both_bytes",
                         "fn": "sum", "sample_rate": 1},
                        {"name": "sum_packets",
                         "column": "f_sum_both_pkts",
                         "fn": "sum", "sample_rate": 1},
                    ],
                    "query_title": "agent-net-kg top flows",
                },
                "bucket": "Left +Y Axis",
                "bucketIndex": 0,
                "isOverlay": False,
            }],
        }
        # Vendor docs list the data method under /api/next/v5 while
        # the rest of V5 stays under /api/v5; try documented first.
        urls = [f"{base}/query/topXdata"]
        if base.endswith("/api/v5"):
            urls.insert(0, base[: -len("/api/v5")]
                        + "/api/next/v5/query/topXdata")
        payload = None
        for url in urls:
            resp = self._call("POST", url, headers, body=query)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            try:
                payload = resp.json()
            except ValueError as exc:
                raise ConnectorError(
                    "Kentik topXdata returned non-JSON output"
                ) from exc
            break
        if payload is None:
            raise ConnectorError(
                "Kentik topXdata returned 404 on both the "
                "/api/next/v5 and /api/v5 paths — check "
                "KENTIK_API_URL (US https://api.kentik.com/api/v5, "
                "EU https://api.kentik.eu/api/v5)")

        rows: list[dict] = []
        for result in _items(payload, "results"):
            rows.extend(_items(result, "data"))
        for row in rows[:top]:
            src = _text(row, "IP_src", "ip_src", "inet_src_addr",
                        "src_ip")
            dst = _text(row, "IP_dst", "ip_dst", "inet_dst_addr",
                        "dst_ip")
            if not src or not dst:
                continue
            src_id, dst_id = add_ip(src), add_ip(dst)
            avg = _number(row, "avg_bits_per_sec")
            peak = _number(row, "max_bits_per_sec")
            total_bytes = _number(row, "sum_bytes",
                                  "f_sum_both_bytes", "bytes")
            total_pkts = _number(row, "sum_packets", "sum_pkts",
                                 "f_sum_both_pkts", "packets")
            bits = [(f"observed in the last {window}s (sampled "
                     "flow; proves traffic passed, not health)")]
            if avg is not None:
                bits.append(f"avg {_fmt(avg)} bits/s")
            if peak is not None:
                bits.append(f"max {_fmt(peak)} bits/s")
            if total_bytes is not None:
                bits.append(f"{_fmt(total_bytes)} bytes total")
            if total_pkts is not None:
                bits.append(f"{_fmt(total_pkts)} packets total")
            flow_id = f"flow:kentik:{src}->{dst}"
            add_node("FlowRecord", flow_id,
                     name=f"{src} -> {dst}",
                     description=("Kentik top flow "
                                  + "; ".join(bits)),
                     **common)
            add_rel("CONNECTS_TO", src_id, dst_id)
            metric_id = f"metric:kentik:{src}->{dst}"
            add_node("Metric", metric_id,
                     name=f"Flow volume {src} -> {dst}",
                     description=("; ".join(bits[1:])
                                  or "volume not reported"),
                     **common)
            add_rel("GENERATES", flow_id, metric_id)
            for key, _side in (("AS_src", "src"), ("AS_dst", "dst")):
                asn = _number(row, key, key.lower())
                if asn:
                    as_id = f"as:{int(asn)}"
                    add_node("AutonomousSystem", as_id,
                             asn=int(asn), name=f"AS{int(asn)}",
                             description=("AS observed in Kentik "
                                          "flow data"),
                             **common)
            src_as = _number(row, "AS_src", "as_src")
            dst_as = _number(row, "AS_dst", "as_dst")
            if src_as and dst_as and src_as != dst_as:
                # Observed AS-to-AS traffic, not a peering claim.
                add_rel("CONNECTS_TO", f"as:{int(src_as)}",
                        f"as:{int(dst_as)}")
        return t
