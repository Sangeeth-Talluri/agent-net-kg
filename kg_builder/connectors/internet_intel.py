"""Internet-intel connector: the enrichment bundle — PeeringDB +
CAIDA AS Rank + IHR (Internet Health Report, IIJ) — behind one
``internet_intel`` module.

This is the third live-data connector in the repo (after
``ris_live`` and ``atlas``). It answers the questions BGP and Atlas
raise ("whose AS is this?", "where do they peer?", "is that AS
having an outage right now?") by enriching one ASN with public
Internet data. All three sources are plain JSON over HTTPS, no
streaming, no websocket, no API key anywhere.

Endpoints / auth: no key, no login, on all three.
- PeeringDB: ``GET https://www.peeringdb.com/api/ix/<id>`` (the IX
  itself) and ``GET https://www.peeringdb.com/api/netixlan?ix_id=<id>``
  (its members), plus ``GET https://www.peeringdb.com/api/net?asn=<asn>``
  for the enriched ASN's name. Docs: https://www.peeringdb.com/api/ .
- CAIDA AS Rank: GraphQL ``POST https://api.asrank.caida.org/v2/graphql``,
  query ``{ asn(asn:"15169") { asn asnName rank cone { numberAsns } } }``.
- IHR: ``GET https://ihr.iijlab.net/ihr/api/hegemony/?asn=<asn>&
  timebin__gte=...&timebin__lte=...`` (last 24h) and
  ``GET https://ihr.iijlab.net/ihr/api/disco/events/?streamname=<asn>&
  streamtype=asn&starttime__gte=...`` (last 24h). Docs / OpenAPI spec:
  https://ihr.iijlab.net/ihr/api/ .

Mapping: the IX becomes an ``InternetExchange`` node; every network
becomes an ``AutonomousSystem`` node (``asn``, ``name``); a
``netixlan`` membership becomes a ``peersAt`` rel from the AS to the
IX; AS Rank's ``rank`` and cone size (``cone.numberAsns``) become
properties on the ``AutonomousSystem``; IHR hegemony becomes a
``Metric`` on the AS (one per origin AS, top 5 by hegemony at the
latest timebin); a disco disconnection event becomes an ``Alert``
linked to the AS. The ``network_delay`` endpoint is deliberately
not mapped in v1 (3.1M rows/hour unfiltered; it needs probe/
landmark endpoints resolved to ASNs first).

Bound ingestion: at most ``INTERNET_INTEL_MAX_MEMBERS`` IX members
(default 200) — Equinix Ashburn (IX 1) has ~430 netixlan rows
(177 unique member ASNs), so the
bound bites on real IXes; at most 5 hegemony origins; disco events
are already bounded by the ASN filter and the 24h window. Nothing
is fetched unfiltered.

Transport: the constructor accepts an injectable ``session`` (a
``requests``-like session with ``.get`` / ``.post``) so tests can
pass a fake; a live run passes none and uses ``requests``.

Failure independence: each of the three sources fails on its own.
If one errors (HTTP error, unparseable body, or an empty result
where rows are expected), the connector records it in
``self.last_failures`` (``{source: reason}``) and still returns what
the other sources produced. Only when ALL three fail does it raise
a clean ``ConnectorError`` naming each failure. Zero disco events
is not a failure — it means no disconnection was observed for the
ASN in the last 24h — and neither is a PeeringDB member list that
simply ends before the bound.

Caveats, stated so nobody has to discover them:
- The IX object itself carries NO member list: the research
  report's "``net_set`` (member ASNs)" is the *org's* ``net_set``
  (the networks its organisation runs), not the IX's. Membership
  comes from ``/api/netixlan?ix_id=<id>``, whose rows carry
  ``asn``, ``net_id``, ``ipaddr4``/``ipaddr6``, ``speed`` and
  ``operational``. Confirmed live 2026-12-10: IX 1 has 430
  netixlan rows.
- A ``netixlan`` row carries no network name — only ``asn`` and
  ``net_id`` — so member AS nodes get an ``asn`` and no ``name``
  unless another source names them. Only the configured ASN gets
  a name (PeeringDB ``/api/net`` first, AS Rank ``asnName`` as
  fallback). A member's name is skipped, never invented.
- IHR hegemony is per-origin-AS, not a single number for the ASN:
  ``/hegemony/?asn=15169`` returns one row per origin AS (3,042
  rows for a 24h window on AS15169), and at the latest timebin
  many origins sit at ``hege: 1.0`` — the report's sample showed
  1.0 and the live data agrees. There is no single "the AS's
  hegemony" scalar, so v1 keeps the top 5 origins by hegemony at
  the latest timebin as ``Metric`` nodes (ties broken by origin
  ASN, ascending, so the choice is deterministic) and puts the
  value in the ``Metric`` description — the ontology has no
  generic numeric value property for ``Metric`` (same convention
  as the ``atlas`` connector).
- IHR rejects a ``format`` query param on ``/hegemony/`` (HTTP
  200 with ``{"error": "invalid_query_params", ...}``) — JSON is
  the default, so no ``format`` is sent. ``/disco/events/``
  accepts no ``asn`` filter (same error shape); it is filtered by
  ``streamname`` (the bare ASN number, e.g. ``15169``, not
  ``AS15169``) plus ``streamtype=asn``, and it *requires* a time
  parameter. The disco dataset also looks stale in this IHR
  instance: a 40-day unfiltered window returns 0 events, and a
  window from 2025-01-01 returns 448 events whose latest is
  2025-01-17 — so a live run for AS15169 in the last 24h
  legitimately finds zero events. The disco -> ``Alert`` mapping
  is exercised by the fake-transport tests; a live zero is a
  valid empty result, not a failure.
- IHR ``/hegemony/`` answers a bare request with a 301 to the
  trailing-slash URL; ``requests`` follows it. A ``requests``
  session is used as-is, so redirects are followed by default.
- Field shapes come from live public data (fetched 2026-12-10,
  see the research report
  ``workspace/research_notes/live-observability-data-20261210/
  report.md``), not from a live vendor device — there is no
  vendor device here; all three sources are public Internet
  data. Two shapes in the report were wrong against the live
  data and are corrected here: the IX has no ``net_set`` of its
  own (see above), and the disco endpoint has no ``asn`` filter.
- Read-only throughout: the connector only GETs public data and
  POSTs a read-only GraphQL query; it never writes anything and
  never calls an arbitrary-command endpoint.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..config import Config
from ..model import Topology
from .base import ConnectorError

SOURCE_PDB = "PeeringDB"
SOURCE_ASRANK = "CAIDA AS Rank"
SOURCE_IHR = "IHR"
PDB_BASE = "https://www.peeringdb.com/api"
ASRANK_URL = "https://api.asrank.caida.org/v2/graphql"
IHR_BASE = "https://ihr.iijlab.net/ihr/api"
DEFAULT_MAX_MEMBERS = 200
MAX_HEGEMONY_ORIGINS = 5
WINDOW_HOURS = 24


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool))


def _as_int(value):
    """An ASN / id / rank as an int, accepting the string form.
    Returns None for anything else — never coerce a float or a
    non-numeric string into an ASN."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _nonempty_str(value):
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


class InternetIntelConnector:
    """PeeringDB + CAIDA AS Rank + IHR enrichment for one ASN.
    Constructor accepts an injectable ``session`` (requests-like,
    with ``.get`` / ``.post``) so tests can pass a fake."""

    def __init__(self, session=None):
        self._session = session
        # {source: reason} for the sources that failed on the last
        # discover() call; empty when all three succeeded.
        self.last_failures: dict[str, str] = {}

    # -- HTTP helpers ------------------------------------------------

    def _get_json(self, url, params=None):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        try:
            resp = session.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # HTTP / network / bad JSON vary
            raise ConnectorError(f"GET {url} failed: {exc}") from exc

    def _post_json(self, url, payload):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        try:
            resp = session.post(url, json=payload, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # HTTP / network / bad JSON vary
            raise ConnectorError(f"POST {url} failed: {exc}") from exc

    # -- ingestion state ---------------------------------------------

    def _reset(self, asn: int) -> None:
        self._t = Topology()
        self._now = _now_iso()
        self._asn = asn
        self._as_id = f"as:{asn}"
        self._seen_rels: set = set()
        self._seen_metrics: set[str] = set()

    def _add_rel(self, rel_type: str, start_id: str, end_id: str) -> None:
        key = (rel_type, start_id, end_id)
        if key not in self._seen_rels:
            self._seen_rels.add(key)
            self._t.add_rel(rel_type, start_id, end_id)

    def _add_as(self, asn: int, name: str | None = None,
                rank: int | None = None,
                cone: int | None = None) -> str:
        """The AutonomousSystem node for ``asn``; the first caller
        creates it, later callers enrich the props it already has.
        Only the configured ASN ever gets a name/rank/cone — a
        member AS is known to PeeringDB only by its ASN."""
        as_id = f"as:{asn}"
        for node in self._t.nodes:
            if node.id == as_id:
                if name and "name" not in node.props:
                    node.props["name"] = name
                if rank is not None:
                    node.props["rank"] = rank
                if cone is not None:
                    node.props["cone"] = cone
                # The AS Rank source is at least as authoritative
                # as PeeringDB for this node; record the richer
                # provenance when it enriches the node.
                if rank is not None or cone is not None:
                    node.props["discoverySource"] = (
                        f"{SOURCE_PDB} + {SOURCE_ASRANK}")
                return as_id
        # Not seen yet: the configured ASN gets whatever the caller
        # knows (name/rank/cone); a member AS is known to
        # PeeringDB only by its ASN.
        props: dict = {"asn": asn, "discoverySource": SOURCE_PDB,
                       "confidence": 0.9, "lastSeen": self._now}
        if name:
            props["name"] = name
        if rank is not None:
            props["rank"] = rank
        if cone is not None:
            props["cone"] = cone
        self._t.add_node("AutonomousSystem", as_id, **props)
        return as_id

    # -- source 1: PeeringDB -----------------------------------------

    def _fetch_peeringdb(self, ix_id: int) -> None:
        payload = self._get_json(f"{PDB_BASE}/ix/{ix_id}")
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or not data:
            raise ConnectorError(
                f"PeeringDB returned no IX for id {ix_id}")
        ix = data[0]
        if not isinstance(ix, dict) or not _nonempty_str(ix.get("name")):
            raise ConnectorError(
                f"PeeringDB IX {ix_id} came back in an unexpected shape")
        ix_node = f"ix:peeringdb-{ix_id}"
        description = ix["name"]
        city = _nonempty_str(ix.get("city"))
        country = _nonempty_str(ix.get("country"))
        if city or country:
            description += f" ({', '.join(p for p in (city, country) if p)})"
        name_long = _nonempty_str(ix.get("name_long"))
        if name_long and name_long != ix["name"]:
            description += f" — {name_long}"
        self._t.add_node("InternetExchange", ix_node, name=ix["name"],
                         description=description,
                         discoverySource=SOURCE_PDB, confidence=0.9,
                         lastSeen=self._now)

        # Members come from netixlan, not from the IX object (the
        # IX has no net_set of its own — see the module docstring).
        members = self._get_json(
            f"{PDB_BASE}/netixlan",
            params={"ix_id": ix_id, "limit": 1000})
        rows = members.get("data") if isinstance(members, dict) else None
        if not isinstance(rows, list):
            raise ConnectorError(
                f"PeeringDB netixlan for IX {ix_id} came back in an "
                "unexpected shape")
        count = 0
        for row in rows:
            if count >= self._max_members:
                break
            if not isinstance(row, dict):
                continue
            asn = _as_int(row.get("asn"))
            if asn is None:
                continue
            count += 1
            as_id = self._add_as(asn)
            self._add_rel("PEERS_AT", as_id, ix_node)

        # The configured ASN's name, best effort: a failure here
        # must not fail the whole PeeringDB source — AS Rank can
        # still name it, and the AS node exists either way.
        try:
            net = self._get_json(f"{PDB_BASE}/net",
                                 params={"asn": self._asn})
            net_data = net.get("data") if isinstance(net, dict) else None
            if (isinstance(net_data, list) and net_data
                    and isinstance(net_data[0], dict)):
                name = _nonempty_str(net_data[0].get("name"))
                if name:
                    self._add_as(self._asn, name=name)
        except ConnectorError:
            pass

    # -- source 2: CAIDA AS Rank --------------------------------------

    def _fetch_asrank(self) -> None:
        query = (f'{{ asn(asn:"{self._asn}") {{ asn asnName rank '
                 "cone { numberAsns } } }")
        payload = self._post_json(ASRANK_URL, {"query": query})
        if not isinstance(payload, dict):
            raise ConnectorError(
                "CAIDA AS Rank came back in an unexpected shape")
        if payload.get("errors"):
            raise ConnectorError(
                f"CAIDA AS Rank returned errors: {payload['errors']}")
        data = payload.get("data") or {}
        record = data.get("asn") if isinstance(data, dict) else None
        if not isinstance(record, dict):
            raise ConnectorError(
                f"CAIDA AS Rank returned no ASN {self._asn}")
        rank = _as_int(record.get("rank"))
        cone = None
        cone_block = record.get("cone")
        if isinstance(cone_block, dict):
            cone = _as_int(cone_block.get("numberAsns"))
        name = _nonempty_str(record.get("asnName"))
        if rank is None and cone is None and name is None:
            raise ConnectorError(
                f"CAIDA AS Rank returned no rank, cone or name for "
                f"ASN {self._asn}")
        self._add_as(self._asn, name=name, rank=rank, cone=cone)

    # -- source 3: IHR -------------------------------------------------

    def _fetch_ihr(self, start: str, stop: str) -> None:
        payload = self._get_json(
            f"{IHR_BASE}/hegemony/",
            params={"asn": self._asn, "timebin__gte": start,
                    "timebin__lte": stop})
        results = (payload.get("results")
                   if isinstance(payload, dict) else None)
        if isinstance(payload, dict) and payload.get("error"):
            raise ConnectorError(
                f"IHR hegemony rejected the query: {payload}")
        if not isinstance(results, list) or not results:
            raise ConnectorError(
                f"IHR hegemony returned no rows for ASN {self._asn}")
        # Latest timebin only; top origins by hegemony, ties broken
        # by origin ASN ascending so the choice is deterministic.
        latest = max(str(r.get("timebin", "")) for r in results
                     if isinstance(r, dict))
        rows = [r for r in results
                if isinstance(r, dict)
                and str(r.get("timebin", "")) == latest
                and _is_number(r.get("hege"))
                and _as_int(r.get("originasn")) is not None]
        if not rows:
            raise ConnectorError(
                f"IHR hegemony returned no usable rows for ASN "
                f"{self._asn}")
        rows.sort(key=lambda r: (-float(r["hege"]),
                                 _as_int(r["originasn"])))
        self._add_as(self._asn)
        for row in rows[:MAX_HEGEMONY_ORIGINS]:
            origin = _as_int(row["originasn"])
            hege = float(row["hege"])
            origin_name = _nonempty_str(row.get("originasn_name"))
            label = (f"AS{origin} ({origin_name})" if origin_name
                     else f"AS{origin}")
            metric_id = f"metric:ihr-hegemony-{self._asn}-{origin}"
            if metric_id in self._seen_metrics:
                continue
            self._seen_metrics.add(metric_id)
            self._t.add_node(
                "Metric", metric_id,
                name=f"IHR hegemony: {label}",
                description=(
                    f"IHR hegemony at {latest}: origin {label} has "
                    f"hegemony {hege} as seen from AS{self._asn} "
                    f"(address family {row.get('af')})"),
                discoverySource=SOURCE_IHR, confidence=0.9,
                lastSeen=self._now)
            self._add_rel("GENERATES", self._as_id, metric_id)

        # Disconnection events: zero events is a valid empty
        # result (no disconnection observed), never a failure.
        events = self._get_json(
            f"{IHR_BASE}/disco/events/",
            params={"streamname": str(self._asn), "streamtype": "asn",
                    "starttime__gte": start})
        event_rows = (events.get("results")
                      if isinstance(events, dict) else None)
        if isinstance(events, dict) and events.get("error"):
            raise ConnectorError(
                f"IHR disco rejected the query: {events}")
        if not isinstance(event_rows, list):
            raise ConnectorError(
                "IHR disco events came back in an unexpected shape")
        for event in event_rows:
            if not isinstance(event, dict):
                continue
            event_id = _as_int(event.get("id"))
            starttime = _nonempty_str(event.get("starttime"))
            if event_id is None or not starttime:
                continue
            alert_id = f"alert:ihr-disco-{event_id}"
            nbdisc = event.get("nbdiscoprobes")
            total = event.get("totalprobes")
            avglevel = event.get("avglevel")
            self._add_as(self._asn)
            self._t.add_node(
                "Alert", alert_id,
                name=(f"IHR disconnection event {event_id} in "
                      f"AS{self._asn}"),
                description=(
                    f"IHR disco event {event_id}: "
                    f"{nbdisc} of {total} Atlas probes disconnected "
                    f"in stream {event.get('streamname')} "
                    f"({event.get('streamtype')}) starting "
                    f"{starttime}, avglevel {avglevel}"
                    + (" (ongoing)" if event.get("ongoing") else "")),
                discoverySource=SOURCE_IHR, confidence=0.9,
                lastSeen=self._now)
            self._add_rel("MONITORS", alert_id, self._as_id)

    # -- entry point ---------------------------------------------------

    def discover(self, config: Config) -> Topology:
        asn = _as_int((config.internet_intel_asn or "").strip())
        if asn is None:
            raise ConnectorError(
                "internet_intel needs INTERNET_INTEL_ASN to be a "
                "numeric ASN, "
                f"got {config.internet_intel_asn!r}")
        ix_id = _as_int((config.internet_intel_ix or "").strip())
        if ix_id is None:
            raise ConnectorError(
                "internet_intel needs INTERNET_INTEL_IX to be a "
                "numeric PeeringDB IX id, "
                f"got {config.internet_intel_ix!r}")
        max_members = config.internet_intel_max_members
        if not _is_int(max_members) or max_members <= 0:
            raise ConnectorError(
                "internet_intel needs INTERNET_INTEL_MAX_MEMBERS to "
                "be a positive number of members")
        self._max_members = max_members
        self._reset(asn)
        self.last_failures = {}

        now = datetime.now(timezone.utc)
        stop = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        start = (now - timedelta(hours=WINDOW_HOURS)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")

        # Each source fails independently; only a total failure
        # raises. A source that produced nothing usable counts as
        # failed (see the per-source checks above).
        sources = (
            ("peeringdb", lambda: self._fetch_peeringdb(ix_id)),
            ("asrank", self._fetch_asrank),
            ("ihr", lambda: self._fetch_ihr(start, stop)),
        )
        for name, fetch in sources:
            try:
                fetch()
            except ConnectorError as exc:
                self.last_failures[name] = str(exc)
            except Exception as exc:  # noqa: BLE001 - any transport
                # error is a source failure, never a crash
                self.last_failures[name] = str(exc)
        if len(self.last_failures) == len(sources):
            detail = "; ".join(
                f"{name}: {reason}"
                for name, reason in self.last_failures.items())
            raise ConnectorError(
                "internet_intel: all three sources failed — "
                f"{detail}")
        return self._t


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
