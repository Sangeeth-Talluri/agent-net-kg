"""RIPE RIS Live connector: real-time BGP announcements and
withdrawals from one RIPE route collector, over a websocket.

This is the first live-data connector in the repo — every earlier
connector was tested only with fake transports. It is also the
direct live counterpart of the existing BGP reasoning (AS paths,
flaps, hijack/leak detection): the ``bgp_flaps`` query and the
``BGPPeer`` model stop being fixtures and start being fed by the
real Internet.

Endpoint / auth: ``wss://ris-live.ripe.net/v1/ws/?client=agent-net-kg``
— no key, no login. Docs: https://ris-live.ripe.net/ . Subscribe
message::

    {"type": "ris_subscribe", "data": {"host": "rrc00",
     "type": "UPDATE", "require": "announcements"}}

``RIS_LIVE_PREFIX`` / ``RIS_LIVE_PEER`` filters go in the subscribe
``data`` when set (``prefix`` / ``peer``). Bound ingestion: one RRC
only, for ``RIS_LIVE_DURATION`` seconds (default 60), stopping after
``RIS_LIVE_MAX_UPDATES`` UPDATEs (default 200) — never the unbounded
firehose (one RRC is tens of UPDATEs per second at quiet times).

Mapping: an UPDATE's ``path`` (AS path) and ``peer_asn`` map to the
existing ``BGPPeer`` (``asn`` prop); announced prefixes map to
``Route`` (``destination`` = prefix, ``nextHop`` = next_hop); the
UPDATE itself becomes a ``BGPUpdate`` event node (``timestamp``,
``type`` announce/withdraw, ``asPath``, ``prefixes``, ``nextHop``)
linked to its peer and, for announcements, its routes.

Transport: ``websocket-client`` is an optional extra, not a hard
dependency — ``pip install -e ".[ris-live]"``. Without it the
connector fails cleanly with a ``ConnectorError`` naming the extra.
The constructor accepts an injectable ``transport`` (an iterable of
raw messages — JSON strings or dicts) so tests can pass a fake
websocket; a live run passes none.

Caveats, stated so nobody has to discover them:
- The live stream wraps every UPDATE in an envelope,
  ``{"type": "ris_message", "data": {<UPDATE>}}``, and sends
  ``peer_asn`` as a string (``"7018"``), not the integer the
  research report's sample payload showed — the connector unwraps
  the envelope and coerces digit-strings to ints. Both shapes were
  confirmed against the live stream on 2026-12-10.
- The subscribe asks for ``require: "announcements"``, so
  withdrawal-only UPDATEs are not delivered live; a withdrawal is
  recorded when an UPDATE carries withdrawals (or none, if the
  stream only ever announces). The withdrawal mapping is exercised
  by the fake-transport tests. No flap logic in v1 — ``BGPUpdate``
  is the foundation; time-based reasoning over it comes later.
- An UPDATE the connector cannot positively parse is skipped, never
  invented: unknown fields are ignored, but a missing/non-integer
  ``peer_asn``, a non-numeric timestamp, a malformed AS path, or
  an UPDATE with no usable announcement or withdrawal prefix
  produces no nodes at all.
- Field shapes come from live public data (sample payload received
  2026-12-10, see the research report
  ``workspace/research_notes/live-observability-data-20261210/
  report.md``), not from a live vendor device — there is no vendor
  device here; RIS Live is a public stream.
- Read-only throughout: the connector only subscribes; it never
  sends anything but the subscribe message.
"""

from __future__ import annotations

import json
import time

from ..config import Config
from ..model import Topology
from .base import ConnectorError

SOURCE = "RIPE RIS Live"
WS_URL = "wss://ris-live.ripe.net/v1/ws/?client=agent-net-kg"
DEFAULT_MAX_UPDATES = 200


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool))


def _valid_prefix(value) -> bool:
    """A CIDR-looking prefix: non-empty string with a '/' and a
    non-empty network part. This is a shape check, not a validator —
    anything failing it is skipped, never invented."""
    return (isinstance(value, str) and "/" in value
            and value.split("/", 1)[0] != "")


def _as_int(value):
    """An ASN or path element as an int, accepting the string form
    the live stream sends (``peer_asn`` arrives as ``"7018"``).
    Returns None for anything else — never coerce a float or a
    non-numeric string into an ASN."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _parse_update(msg) -> dict | None:
    """Normalize one RIS Live UPDATE into a record, or None if it
    cannot be positively parsed. Malformed announcement entries are
    skipped individually; the whole UPDATE is skipped only when
    nothing usable remains, or when its core fields are malformed."""
    if not isinstance(msg, dict):
        return None
    if msg.get("type") == "ris_message":
        # The live stream wraps every UPDATE in an envelope:
        # {"type": "ris_message", "data": {<UPDATE>}}.
        msg = msg.get("data")
        if not isinstance(msg, dict):
            return None
    if msg.get("type") != "UPDATE":
        return None
    peer = msg.get("peer")
    peer_asn = _as_int(msg.get("peer_asn"))
    if not isinstance(peer, str) or not peer:
        return None
    if peer_asn is None:
        return None
    timestamp = msg.get("timestamp")
    if not _is_number(timestamp):
        return None
    raw_path = msg.get("path", [])
    if not isinstance(raw_path, list):
        return None
    path = [_as_int(a) for a in raw_path]
    if any(a is None for a in path):
        return None
    announcements = msg.get("announcements", [])
    withdrawals = msg.get("withdrawals", [])
    if not isinstance(announcements, list):
        return None
    if not isinstance(withdrawals, list):
        return None

    announced: list[tuple[str, str]] = []
    for entry in announcements:
        if not isinstance(entry, dict):
            continue
        next_hop = entry.get("next_hop")
        prefixes = entry.get("prefixes")
        if not isinstance(next_hop, str) or not next_hop:
            continue
        if not isinstance(prefixes, list):
            continue
        for prefix in prefixes:
            if _valid_prefix(prefix):
                announced.append((prefix, next_hop))
    withdrawn = [p for p in withdrawals if _valid_prefix(p)]
    if not announced and not withdrawn:
        return None
    return {
        "id": msg.get("id") if isinstance(msg.get("id"), str) else "",
        "timestamp": timestamp,
        "peer": peer,
        "peer_asn": peer_asn,
        "path": path,
        "announced": announced,
        "withdrawn": withdrawn,
    }


class RISLiveConnector:
    """RIPE RIS Live websocket stream. Constructor accepts an
    injectable ``transport`` — an iterable of raw messages (JSON
    strings or dicts) — so tests can pass a fake websocket."""

    def __init__(self, transport=None):
        self._transport = transport

    def _subscribe(self, config: Config) -> dict:
        data: dict = {"host": config.ris_live_rrc or "rrc00",
                      "type": "UPDATE", "require": "announcements"}
        if config.ris_live_prefix:
            data["prefix"] = config.ris_live_prefix
        if config.ris_live_peer:
            data["peer"] = config.ris_live_peer
        return {"type": "ris_subscribe", "data": data}

    def _live_messages(self, subscribe: dict, duration: int):
        """Yield raw websocket messages until the duration elapses
        or the caller stops iterating (max UPDATEs reached)."""
        try:
            import websocket
        except ImportError as exc:
            raise ConnectorError(
                "ris_live needs the websocket-client package "
                "(optional extra): pip install -e \".[ris-live]\"") from exc
        try:
            ws = websocket.create_connection(WS_URL, timeout=10)
        except Exception as exc:  # connect errors vary
            raise ConnectorError(
                f"RIPE RIS Live websocket connect failed: {exc}") from exc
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
                        "RIPE RIS Live websocket closed "
                        f"unexpectedly: {exc}") from exc
                if raw is None:
                    break
                yield raw
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001, S110 - best-effort close
                pass

    def discover(self, config: Config) -> Topology:
        rrc = config.ris_live_rrc or "rrc00"
        duration = config.ris_live_duration
        if not _is_int(duration) or duration <= 0:
            raise ConnectorError(
                "ris_live needs RIS_LIVE_DURATION to be a positive "
                "number of seconds")
        max_updates = config.ris_live_max_updates
        if not _is_int(max_updates) or max_updates <= 0:
            raise ConnectorError(
                "ris_live needs RIS_LIVE_MAX_UPDATES to be a positive "
                "number of UPDATEs")
        subscribe = self._subscribe(config)
        if self._transport is not None:
            messages = self._transport
        else:
            messages = self._live_messages(subscribe, duration)

        t = Topology()
        now = _now_iso()
        seen_peers: set[str] = set()
        seen_routes: set[str] = set()
        count = 0
        seq = 0
        for raw in messages:
            if count >= max_updates:
                break
            if isinstance(raw, str):
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
            else:
                msg = raw
            if isinstance(msg, dict) and msg.get("type") == "ris_error":
                raise ConnectorError(
                    f"RIPE RIS Live reported an error: "
                    f"{msg.get('data') or msg}")
            record = _parse_update(msg)
            if record is None:
                continue
            count += 1
            seq += 1

            peer_id = f"bgppeer:{record['peer']}"
            if peer_id not in seen_peers:
                seen_peers.add(peer_id)
                t.add_node(
                    "BGPPeer", peer_id,
                    status="up", asn=record["peer_asn"],
                    description=(f"RIS Live peer {record['peer']} "
                                 f"via {rrc}"),
                    discoverySource=SOURCE, confidence=0.95,
                    lastSeen=now)

            update_type = ("announce" if record["announced"]
                           else "withdraw")
            update_id = record["id"] or (
                f"{rrc}-{record['peer']}-{record['timestamp']}-{seq}")
            props: dict = {
                "timestamp": float(record["timestamp"]),
                "type": update_type,
                "prefixes": ", ".join(
                    [p for p, _ in record["announced"]]
                    + record["withdrawn"]),
                "discoverySource": SOURCE, "confidence": 0.95,
                "lastSeen": now,
            }
            if record["path"]:
                props["asPath"] = " ".join(
                    str(a) for a in record["path"])
            if record["announced"]:
                props["nextHop"] = record["announced"][0][1]
            update_node = f"bgpupdate:{update_id}"
            t.add_node("BGPUpdate", update_node, **props)
            t.add_rel("HAS_BGP_PEER", update_node, peer_id)
            for prefix, next_hop in record["announced"]:
                route_id = f"route:ris:{prefix}"
                if route_id not in seen_routes:
                    seen_routes.add(route_id)
                    t.add_node(
                        "Route", route_id,
                        destination=prefix, nextHop=next_hop,
                        discoverySource=SOURCE, confidence=0.95,
                        lastSeen=now)
                t.add_rel("HAS_ROUTE", update_node, route_id)
        return t


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
