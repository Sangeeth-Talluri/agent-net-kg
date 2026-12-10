"""RIPE Atlas connector: real traceroute hops + RTTs and a live ping
stream from the public RIPE Atlas platform — the ground truth for
"is this path actually healthy right now?"

This is the second live-data connector in the repo (after
``ris_live``). Where RIS Live tells the agent what BGP announced,
Atlas tells it what the Internet actually measured: traceroute hops
and per-hop RTTs from thousands of probes, so a ``NetworkPath`` in
the KG can be verified against measured reality instead of trusting
config.

Endpoints / auth: no key, no login, for reading public
measurements and results. Creating *new* measurements needs a free
RIPE Atlas account + API key (credits system) — v1 is read-only on
public measurements, so there is no create-measurement path here.
- REST: ``GET https://atlas.ripe.net/api/v2/measurements/<id>/
  results/?format=json&start=<iso>&stop=<iso>``. Results require a
  window of 7 days or less; the connector defaults to the last 24h
  (``ATLAS_START`` / ``ATLAS_STOP`` override with ISO dates or
  datetimes). Default measurement ``ATLAS_MEASUREMENT`` is ``5001``,
  the canonical always-on traceroute to k.root-servers.net.
- Streaming: ``wss://atlas-stream.ripe.net/stream/?client=agent-net-kg``,
  send ``["atlas_subscribe", {"streamType": "result", "msm": 1001}]``.
  Default ping measurement ``ATLAS_PING_MEASUREMENT`` is ``1001``,
  the canonical always-on ping. Streamed for
  ``ATLAS_STREAM_SECONDS`` seconds (default 30; 0 disables it).

Bound ingestion: at most ``ATLAS_MAX_RESULTS`` results (default
100) from REST and at most the same number of parsed results from
the stream — never unbounded. The bound is enforced at the
network, not just in memory: the REST response is parsed
incrementally as it streams in and the download is stopped once
enough results are ingested. That matters because the default
measurement is popular — one hour of measurement 5001 results is
~24 MB, so a full 24h window is hundreds of MB; downloading it
whole just to keep 100 results would be absurd.

Mapping: each hop's ``from`` IP becomes an ``IPAddress`` node
(``discoverySource`` "RIPE Atlas", confidence 0.9 — measured, not
configured); consecutive hops become ``Link`` nodes between them,
with the far hop's RTT as ``latencyMs``; each such RTT also becomes
a ``Metric`` node linked from its link by ``generates``; a whole
traceroute run becomes a ``Trace`` node attached by ``measures`` to
the ``NetworkPath`` it measured, which ``consistsOf`` the run's
links. A streaming ping result becomes a ``Link`` between the probe
and the target carrying the mean RTT as ``latencyMs``, plus a
``Metric`` with the min/mean/max, on a ``NetworkPath`` between the
same endpoints. ``*`` hops (no reply) are skipped, never invented:
a run with no identifiable hop is skipped entirely, and a run with
fewer than 2 identifiable hops yields its ``IPAddress`` nodes but
no ``Link``, ``NetworkPath`` or ``Trace``.

Transport: ``websocket-client`` is an optional extra, not a hard
dependency — shared with ``ris_live`` (``pip install -e
".[ris-live]"``). Without it the streaming half fails cleanly with
a ``ConnectorError`` naming the extra; the REST half needs only
``requests``. The constructor accepts an injectable ``session``
(a ``requests``-like session for the REST fetch) and an injectable
``stream_transport`` (an iterable of raw messages — JSON strings,
dicts, or ``["atlas_result", {...}]`` lists) so tests can pass
fakes; a live run passes neither.

Caveats, stated so nobody has to discover them:
- The RTT to the *first* hop has no link to hang a ``Metric`` on
  (links exist only between consecutive hops, per the mapping
  above), so it is recorded in the ``Trace`` description, which
  lists every hop with its RTT; the structured ``Metric`` nodes
  cover hops 2..n. A ping ``Link`` is the measured end-to-end
  path, not a single physical hop — its ``latencyMs`` is the mean
  ping RTT.
- The ``Trace`` -> ``NetworkPath`` edge is emitted as
  ``net:measures``; that predicate is not yet declared in
  ``ontology.ttl`` (a one-line declaration can ride along on the
  next ontology regen — no regen is done for this build). A
  ``Metric`` node carries no numeric value property: the ontology
  has no generic value property for ``Metric`` (``latencyMs`` is
  domain ``Link``), so the RTT value lives on the link as
  ``latencyMs`` and in the ``Metric`` description.
- A traceroute run's probe address (``src_addr``) is often RFC1918
  (the probe sits behind NAT); it is still emitted as the run's
  source ``IPAddress`` because it is what Atlas reported.
- An unparseable result is skipped, never invented: a missing or
  non-IP ``src_addr``/``dst_addr``, a hop reply with no ``from``
  IP, a non-numeric RTT, or a result that is neither traceroute-
  nor ping-shaped produces no nodes at all.
- Field shapes come from live public data (sample payloads
  received 2026-12-10, see the research report
  ``workspace/research_notes/live-observability-data-20261210/
  report.md``), not from a live vendor device — there is no vendor
  device here; Atlas is a public measurement platform. Two live
  corrections to the report's sample, confirmed 2026-12-10: each
  hop's ``result`` list carries three replies (Paris traceroute),
  not one — the connector takes the first reply with a ``from``
  IP; and real results carry extra fields the sample omitted
  (``lts``, ``endtime``, ``size``, ``paris_id``), all ignored.
  Also confirmed live: a full 24h of measurement 5001 results is
  hundreds of MB, which is why the REST fetch streams and stops
  early (see above).
- Read-only throughout: the connector only GETs public results
  and subscribes to a public stream; it never creates a
  measurement and never calls an arbitrary-command endpoint.
"""

from __future__ import annotations

import ipaddress
import itertools
import json
import time
from datetime import datetime, timedelta, timezone

from ..config import Config
from ..model import Topology
from .base import ConnectorError

SOURCE = "RIPE Atlas"
REST_BASE = "https://atlas.ripe.net/api/v2"
WS_URL = "wss://atlas-stream.ripe.net/stream/?client=agent-net-kg"
MAX_WINDOW_DAYS = 7


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool))


def _valid_ip(value) -> bool:
    """A string that parses as an IP address (v4 or v6). Anything
    else is skipped, never invented."""
    if not isinstance(value, str) or not value or " " in value:
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _parse_dt(value: str):
    """An ISO date or datetime (trailing Z allowed) as an aware
    UTC datetime, or None for a blank value. Raises ConnectorError
    on anything unparseable — a bad window is a config error, not
    something to silently reinterpret."""
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConnectorError(
            f"atlas needs ATLAS_START / ATLAS_STOP as ISO dates or "
            f"datetimes, got {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _window(config: Config) -> tuple[str, str]:
    """The REST window as ISO datetimes, defaulting to the last
    24h. Atlas requires a window of 7 days or less."""
    now = datetime.now(timezone.utc)
    stop = _parse_dt(config.atlas_stop) or now
    start = _parse_dt(config.atlas_start) or (stop - timedelta(days=1))
    if start >= stop:
        raise ConnectorError(
            "atlas needs ATLAS_START before ATLAS_STOP")
    if (stop - start).days > MAX_WINDOW_DAYS:
        raise ConnectorError(
            "atlas needs ATLAS_START / ATLAS_STOP within "
            f"{MAX_WINDOW_DAYS} days — the results API refuses a "
            "longer window")
    fmt = "%Y-%m-%dT%H:%M:%S"
    return start.strftime(fmt), stop.strftime(fmt)


def _parse_hops(result: list):
    """Traceroute hops from a result list, or None if the list is
    not traceroute-shaped (its entries are not hop dicts with a
    ``result`` list). Each hop contributes its first reply that
    carries a ``from`` IP; ``*`` replies (``{"x": "*"}``) and
    replies without an IP are skipped. Returns a possibly-empty
    list of (hop_no, ip, rtt-or-None)."""
    if not result or not isinstance(result[0], dict):
        return None
    if "result" not in result[0]:
        return None
    hops: list[tuple[int, str, float | None]] = []
    for idx, entry in enumerate(result):
        if not isinstance(entry, dict):
            continue
        hop_no = entry.get("hop")
        if not _is_int(hop_no):
            hop_no = idx + 1
        replies = entry.get("result")
        if not isinstance(replies, list):
            continue
        for reply in replies:
            if not isinstance(reply, dict):
                continue
            ip = reply.get("from")
            if not _valid_ip(ip):
                continue
            rtt = reply.get("rtt")
            hops.append((hop_no, ip,
                         float(rtt) if _is_number(rtt) else None))
            break
    return hops


def _iter_json_array(resp):
    """Yield the elements of a top-level JSON array from a streamed
    response, without loading the whole body. Parses one element
    at a time with ``JSONDecoder.raw_decode``; a chunk that ends
    mid-element just means more data is needed. Raises
    ``ConnectorError`` when the body is not a JSON array, or when
    a single element exceeds 1 MB without parsing (a guard against
    looping forever on malformed input)."""
    decoder = json.JSONDecoder()
    buf = ""
    started = False
    for chunk in resp.iter_content(chunk_size=65536):
        if not chunk:
            continue
        buf += chunk.decode("utf-8", errors="replace")
        while True:
            buf = buf.lstrip()
            if not started:
                if not buf:
                    break
                if buf[0] != "[":
                    raise ConnectorError(
                        "RIPE Atlas results came back in an "
                        "unexpected shape (not a JSON array)")
                buf = buf[1:]
                started = True
                continue
            if not buf:
                break
            if buf[0] == "]":
                return
            if buf[0] == ",":
                buf = buf[1:]
                continue
            if len(buf) > 1_000_000:
                raise ConnectorError(
                    "RIPE Atlas results element too large to parse")
            try:
                obj, end = decoder.raw_decode(buf)
            except json.JSONDecodeError:
                break  # chunk ended mid-element; read more
            yield obj
            buf = buf[end:]
    if not started:
        raise ConnectorError(
            "RIPE Atlas results came back empty")


class AtlasConnector:
    """RIPE Atlas REST results + live ping stream. Constructor
    accepts an injectable ``session`` (requests-like, for the REST
    fetch) and ``stream_transport`` (an iterable of raw messages,
    for the websocket) so tests can pass fakes."""

    def __init__(self, session=None, stream_transport=None):
        self._session = session
        self._stream_transport = stream_transport

    # -- live transports -------------------------------------------

    def _iter_results(self, measurement: str, start: str,
                      stop: str):
        """Yield result dicts from the REST endpoint, parsing the
        top-level JSON array incrementally as it streams in. The
        caller stops iterating when it has enough; closing the
        generator closes the response, so the download stops too —
        a 24h window of a popular measurement is hundreds of MB
        and must never be downloaded whole. A session without
        ``iter_content`` (a minimal fake) falls back to ``.json()``.
        """
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        url = (f"{REST_BASE}/measurements/{measurement}/results/")
        try:
            resp = session.get(url, params={"format": "json",
                                            "start": start, "stop": stop},
                               timeout=120, stream=True)
            resp.raise_for_status()
        except Exception as exc:
            raise ConnectorError(
                "RIPE Atlas results fetch failed for measurement "
                f"{measurement}: {exc}") from exc
        try:
            if not hasattr(resp, "iter_content"):
                payload = resp.json()
                if isinstance(payload, dict):
                    payload = payload.get("results", [])
                if not isinstance(payload, list):
                    raise ConnectorError(
                        "RIPE Atlas results for measurement "
                        f"{measurement} came back in an unexpected "
                        "shape")
                yield from payload
                return
            yield from _iter_json_array(resp)
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001, S110 - best-effort close
                pass

    def _live_messages(self, subscribe: list, duration: int):
        """Yield raw websocket messages until the duration elapses."""
        try:
            import websocket
        except ImportError as exc:
            raise ConnectorError(
                "atlas needs the websocket-client package "
                "(optional extra, shared with ris_live): "
                "pip install -e \".[ris-live]\"") from exc
        try:
            ws = websocket.create_connection(WS_URL, timeout=10)
        except Exception as exc:  # connect errors vary
            raise ConnectorError(
                f"RIPE Atlas websocket connect failed: {exc}") from exc
        try:
            ws.send(json.dumps(subscribe))
            deadline = time.monotonic() + duration
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                ws.settimeout(remaining)
                try:
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    break
                except websocket.WebSocketConnectionClosedException as exc:
                    raise ConnectorError(
                        "RIPE Atlas websocket closed "
                        f"unexpectedly: {exc}") from exc
                if raw is None:
                    break
                yield raw
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001, S110 - best-effort close
                pass

    # -- ingestion -------------------------------------------------

    def _reset(self) -> None:
        self._t = Topology()
        self._now = _now_iso()
        self._seen_ips: set[str] = set()
        self._seen_links: set[str] = set()
        self._seen_metrics: set[str] = set()
        self._seen_paths: set[str] = set()
        self._seen_rels: set = set()
        self._trace_seq = 0

    def _add_rel(self, rel_type: str, start_id: str, end_id: str) -> None:
        key = (rel_type, start_id, end_id)
        if key not in self._seen_rels:
            self._seen_rels.add(key)
            self._t.add_rel(rel_type, start_id, end_id)

    def _add_ip(self, addr: str) -> str:
        ip_id = f"ip:{addr}"
        if ip_id not in self._seen_ips:
            self._seen_ips.add(ip_id)
            self._t.add_node("IPAddress", ip_id, ipAddressValue=addr,
                             discoverySource=SOURCE, confidence=0.9,
                             lastSeen=self._now)
        return ip_id

    def _add_path(self, measurement: str, src: str, dst: str) -> str:
        path_id = f"path:atlas:{measurement}:{src}:{dst}"
        if path_id not in self._seen_paths:
            self._seen_paths.add(path_id)
            self._t.add_node(
                "NetworkPath", path_id,
                name=(f"Atlas-measured path {src} -> {dst} "
                      f"(measurement {measurement})"),
                description=(f"Path measured by RIPE Atlas measurement "
                             f"{measurement} from {src} to {dst}"),
                discoverySource=SOURCE, confidence=0.9,
                lastSeen=self._now)
        return path_id

    def _add_metric(self, metric_id: str, name: str,
                    description: str) -> None:
        if metric_id not in self._seen_metrics:
            self._seen_metrics.add(metric_id)
            self._t.add_node("Metric", metric_id, name=name,
                             description=description,
                             discoverySource=SOURCE, confidence=0.9,
                             lastSeen=self._now)

    def _ingest_traceroute(self, src: str, dst: str,
                           hops: list, measurement: str) -> bool:
        """A parsed traceroute run. Returns False (emitting nothing
        but the IPs) when fewer than 2 hops are identifiable."""
        self._add_ip(src)
        self._add_ip(dst)
        for _, ip, _ in hops:
            self._add_ip(ip)
        if len(hops) < 2:
            return False
        path_id = self._add_path(measurement, src, dst)
        for (prev_no, prev_ip, _), (hop_no, ip, rtt) in itertools.pairwise(
                hops):
            link_id = f"link:atlas:{measurement}:{prev_ip}:{ip}"
            if link_id not in self._seen_links:
                self._seen_links.add(link_id)
                props: dict = {
                    "status": "up",
                    "description": (
                        f"RIPE Atlas traceroute hop {prev_no}->"
                        f"{hop_no} (measurement {measurement})"),
                    "discoverySource": SOURCE, "confidence": 0.9,
                    "lastSeen": self._now,
                }
                if _is_number(rtt):
                    props["latencyMs"] = float(rtt)
                self._t.add_node("Link", link_id, **props)
            self._add_rel("CONSISTS_OF", path_id, link_id)
            if _is_number(rtt):
                metric_id = f"metric:atlas:{measurement}:{ip}"
                self._add_metric(
                    metric_id, f"RTT to {ip} (hop {hop_no})",
                    f"RIPE Atlas traceroute hop {hop_no} to {ip}: "
                    f"RTT {rtt} ms (measurement {measurement})")
                self._add_rel("GENERATES", link_id, metric_id)
        self._trace_seq += 1
        trace_id = f"trace:atlas:{measurement}:{self._trace_seq}"
        hop_text = "; ".join(
            (f"hop {n}: {ip} {r} ms" if _is_number(r)
             else f"hop {n}: {ip}")
            for n, ip, r in hops)
        self._t.add_node(
            "Trace", trace_id,
            name=(f"RIPE Atlas traceroute {measurement}: "
                  f"{src} -> {dst}"),
            description=(f"Traceroute measurement {measurement} "
                         f"from {src} to {dst}: {hop_text}"),
            discoverySource=SOURCE, confidence=0.9,
            lastSeen=self._now)
        self._t.add_rel("MEASURES", trace_id, path_id)
        return True

    def _ingest_ping(self, src: str, dst: str, rtts: list,
                     measurement: str) -> bool:
        """A parsed ping result: the measured end-to-end path
        between probe and target, with the mean RTT on the link
        and a metric carrying min/mean/max."""
        self._add_ip(src)
        self._add_ip(dst)
        mean_rtt = sum(rtts) / len(rtts)
        link_id = f"link:atlas:{measurement}:{src}:{dst}"
        if link_id not in self._seen_links:
            self._seen_links.add(link_id)
            self._t.add_node(
                "Link", link_id, status="up",
                latencyMs=float(mean_rtt),
                description=(
                    f"RIPE Atlas ping path {src} -> {dst} "
                    f"(measurement {measurement}): measured "
                    f"end-to-end path, not a single physical hop"),
                discoverySource=SOURCE, confidence=0.9,
                lastSeen=self._now)
        path_id = self._add_path(measurement, src, dst)
        self._add_rel("CONSISTS_OF", path_id, link_id)
        metric_id = f"metric:atlas:{measurement}:{src}:{dst}"
        self._add_metric(
            metric_id, f"Ping RTT {src} -> {dst}",
            f"RIPE Atlas ping {src} -> {dst}: {len(rtts)} replies, "
            f"min {min(rtts)} ms, mean {mean_rtt:.3f} ms, "
            f"max {max(rtts)} ms (measurement {measurement})")
        self._add_rel("GENERATES", link_id, metric_id)
        return True

    def _ingest_result(self, payload, measurement: str) -> bool:
        """Parse one Atlas result (REST or streamed) into the
        topology. Returns True when it produced nodes beyond the
        bare endpoint IPs (i.e. it counted against the bound),
        False when it was skipped or yielded IPs only."""
        if not isinstance(payload, dict):
            return False
        result = payload.get("result")
        if not isinstance(result, list) or not result:
            return False
        src = payload.get("src_addr")
        dst = payload.get("dst_addr")
        if not _valid_ip(src) or not _valid_ip(dst):
            return False
        hops = _parse_hops(result)
        if hops is not None:
            if not hops:
                # Traceroute-shaped but nothing replied — a run
                # with no identifiable hop is skipped entirely.
                return False
            return self._ingest_traceroute(src, dst, hops, measurement)
        rtts = [float(e["rtt"]) for e in result
                if isinstance(e, dict) and _is_number(e.get("rtt"))]
        if rtts:
            return self._ingest_ping(src, dst, rtts, measurement)
        return False

    # -- entry point -----------------------------------------------

    def discover(self, config: Config) -> Topology:
        measurement = (config.atlas_measurement or "").strip()
        if not measurement:
            raise ConnectorError(
                "atlas needs ATLAS_MEASUREMENT set (default 5001)")
        ping_measurement = (config.atlas_ping_measurement or "").strip()
        if not ping_measurement:
            raise ConnectorError(
                "atlas needs ATLAS_PING_MEASUREMENT set (default 1001)")
        if not ping_measurement.isdigit():
            raise ConnectorError(
                "atlas needs ATLAS_PING_MEASUREMENT to be a numeric "
                f"measurement id, got {ping_measurement!r}")
        max_results = config.atlas_max_results
        if not _is_int(max_results) or max_results <= 0:
            raise ConnectorError(
                "atlas needs ATLAS_MAX_RESULTS to be a positive "
                "number of results")
        stream_seconds = config.atlas_stream_seconds
        if not _is_int(stream_seconds) or stream_seconds < 0:
            raise ConnectorError(
                "atlas needs ATLAS_STREAM_SECONDS to be a "
                "non-negative number of seconds")
        start, stop = _window(config)
        self._reset()

        # REST: latest traceroute results for the measurement. The
        # generator is closed explicitly so the download stops as
        # soon as enough results are ingested.
        results = self._iter_results(measurement, start, stop)
        count = 0
        try:
            for raw in results:
                if count >= max_results:
                    break
                if self._ingest_result(raw, measurement):
                    count += 1
        finally:
            results.close()

        # Streaming: live ping results for the ping measurement.
        if stream_seconds > 0:
            subscribe = ["atlas_subscribe",
                         {"streamType": "result",
                          "msm": int(ping_measurement)}]
            if self._stream_transport is not None:
                messages = self._stream_transport
            else:
                messages = self._live_messages(subscribe, stream_seconds)
            stream_count = 0
            for raw in messages:
                if stream_count >= max_results:
                    break
                if isinstance(raw, str):
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                else:
                    msg = raw
                if (isinstance(msg, list) and len(msg) == 2
                        and msg[0] == "atlas_result"):
                    payload = msg[1]
                elif isinstance(msg, dict):
                    payload = msg
                else:
                    continue
                if self._ingest_result(payload, ping_measurement):
                    stream_count += 1
        return self._t


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
