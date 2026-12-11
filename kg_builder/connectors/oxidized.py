"""Oxidized connector — config backup inventory + version history.

Rank 16 in the connector map (``docs/connectors.md``): Oxidized
backs up the running config of 100+ device types into Git, and
"what changed, when, by whom" is the first suspect in most
outages. This closes the config-state gap named in
``docs/tiers.md`` — the graph gains every backed-up device plus
its recent config versions as ChangeEvent nodes, without ever
pulling config text (which can contain secrets) into the graph.

Needs ``OXIDIZED_URL`` (e.g. http://oxidized.example.com:8888 —
the oxidized-web REST listener). oxidized-web has **no auth of
its own**: it relies on network placement or a reverse proxy, so
optional ``OXIDIZED_USERNAME`` / ``OXIDIZED_PASSWORD`` are sent
as HTTP Basic auth for the common reverse-proxy setup, and
optional ``OXIDIZED_VERIFY_TLS=false`` covers a proxy with a
self-signed certificate (verification is on by default).
Optional ``OXIDIZED_VERSION_LIMIT`` (default 20, 0 disables)
bounds how many config versions per device become ChangeEvents.

What it pulls (read-only GETs only — never ``/node/next`` or
``/reload``, which mutate Oxidized state, and never
``/node/fetch``, which returns full config text):
- ``GET /nodes.json`` -> every backed-up node: a device node
  (Firewall / Router / Switch / LoadBalancer where the Oxidized
  model name maps cleanly to a role, plain NetworkDevice
  otherwise — ``ios``/``junos``/``eos`` span roles, so they stay
  plain), LOCATED_AT a Site node minted from the Oxidized group
  (a grouping, not necessarily a physical site), management
  address as Interface + IPAddress when ``ip`` is an IP literal
  (a DNS name is described, not minted as an address)
- ``GET /node/version/<full_name>.json`` per node -> the recent
  config versions (git output) as ChangeEvent nodes APPLIES_TO
  their device, carrying version metadata only: commit oid,
  date, author and message in the description, date as
  ``lastSeen``. Failure-tolerant: file-output installs have no
  version history, and a node whose versions cannot be read
  still contributes its device node.

Status honesty: Oxidized knows backup outcomes, not device
health. A successful backup is not "up" and a failed one is not
"down" (auth expiry looks identical to an outage), so no device
carries a status; the last backup status/time/duration ride in
the description instead. Node ``vars`` are never read — they
often hold per-device credentials and oxidized-web returns them
unredacted.

Reconcile-first, like the other connectors: device ids are
``device:<name>`` (merging with LibreNMS/Zabbix/phpIPAM) unless
the same name appears in two groups, in which case those devices
get ``device:oxidized/<full_name>`` so they cannot collide;
``ip:<addr>`` as everywhere. ``discoverySource`` "Oxidized",
``confidence`` 0.9 (a backup inventory: authoritative about what
is backed up, silent about live state), ``lastSeen`` on every
node (version ChangeEvents use their commit date instead).

Honest limits: no live Oxidized instance was available, so this
is fake-transport tested against the documented/observed shapes
(``/nodes.json`` rows with ``name``/``full_name``/``group``/
``ip``/``model``/``last{start,end,status,time}``; version rows
with ``oid``/``date``/``author``/``message``). Config text and
diffs are deliberately not carried — an agent that needs the
config itself should follow the device back to Oxidized, where
access control belongs. Interface detail beyond the management
address, model-specific parsed state, hooks/outputs, and the
backup queue are not carried. Version history needs the git (or
gitcrypt) output; with file output the version endpoint answers
nothing useful and only devices/groups/IPs land in the graph.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime, timezone
from urllib.parse import quote

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "Oxidized"

# Oxidized model names are OS types, not roles. Only map the ones
# whose role is unambiguous; ios/junos/eos/nxos span routers and
# switches, so they stay plain NetworkDevice.
_MODEL_CLASS = {
    "panos": "Firewall",
    "fortios": "Firewall",
    "asa": "Firewall",
    "ftd": "Firewall",
    "gaia": "Firewall",
    "checkpoint": "Firewall",
    "opnsense": "Firewall",
    "pfsense": "Firewall",
    "sophos": "Firewall",
    "watchguard": "Firewall",
    "fireware": "Firewall",
    "sonicwall": "Firewall",
    "vyos": "Router",
    "routeros": "Router",
    "iosxr": "Router",
    "bigip": "LoadBalancer",
    "f5": "LoadBalancer",
    "procurve": "Switch",
    "arubaos-switch": "Switch",
    "cumulus": "Switch",
    "sonic": "Switch",
    "dellos10": "Switch",
}


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _iso(value: object) -> str | None:
    """Oxidized timestamps -> ISO 8601, or None if unparseable.

    ``last`` times arrive as "2026-12-11 14:00:00 UTC" (or with a
    numeric zone); version dates may already be ISO. Anything we
    cannot parse is carried verbatim in descriptions instead of
    being guessed into a dateTime.
    """
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S %z",
                "%Y-%m-%d %H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


class OxidizedConnector(Connector):
    name = "oxidized"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.oxidized_url, "OXIDIZED_URL",
                           "oxidized").rstrip("/")
        verify = config.oxidized_verify_tls
        limit = config.oxidized_version_limit
        auth = None
        if config.oxidized_username:
            auth = (config.oxidized_username,
                    config.oxidized_password)
        session = self._session or requests.Session()
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()
        emitted: set[str] = set()

        def node(label, node_id, labels=None, **props):
            if node_id in emitted:
                return
            emitted.add(node_id)
            props.setdefault("lastSeen", seen)
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.9,
                       **props)

        rows = self._get(session, base, "/nodes.json", auth, verify)
        if not isinstance(rows, list):
            raise ConnectorError(
                "Oxidized /nodes.json did not return a list — "
                "check OXIDIZED_URL points at oxidized-web")
        rows = [row for row in rows if isinstance(row, dict)
                and row.get("name")]
        # Same device name in two groups must not collide on
        # device:<name>; those get source-scoped ids instead.
        name_counts: dict[str, int] = {}
        for row in rows:
            name = str(row["name"])
            name_counts[name] = name_counts.get(name, 0) + 1

        for row in rows:
            name = str(row["name"])
            group = str(row.get("group") or "").strip()
            full_name = str(row.get("full_name") or "").strip() or \
                (f"{group}/{name}" if group else name)
            model = str(row.get("model") or "").strip()
            address = str(row.get("ip") or "").strip()
            last = row.get("last") if isinstance(
                row.get("last"), dict) else {}

            if name_counts[name] > 1:
                device_id = f"device:oxidized/{full_name}"
            else:
                device_id = f"device:{name}"
            bits = [f"Oxidized node {full_name}"]
            if model:
                bits.append(f"model {model}")
            if group:
                bits.append(f"group {group}")
            if address and not _is_ip(address):
                bits.append(f"management address {address} (DNS)")
            backup_status = str(
                last.get("status") or row.get("status") or "").strip()
            if backup_status == "never":
                bits.append("never backed up")
            elif backup_status:
                bits.append(f"last backup {backup_status}")
            backup_end = _iso(last.get("end")) or \
                str(last.get("end") or "").strip()
            if backup_end:
                bits.append(f"last backup ended {backup_end}")
            duration = last.get("time")
            if isinstance(duration, (int, float)):
                bits.append(f"backup took {duration:g}s")
            if not backup_status and not backup_end:
                bits.append("never backed up (no last run reported)")

            label = _MODEL_CLASS.get(model.lower(), "NetworkDevice")
            props: dict = {"hostname": name,
                           "description": "; ".join(bits)}
            if model:
                props["model"] = model
            node(label, device_id,
                 labels=["NetworkDevice"]
                 if label != "NetworkDevice" else [],
                 **props)

            if group:
                site_id = f"site:oxidized/{group}"
                node("Site", site_id, name=group,
                     description=f"Oxidized group {group} "
                                 "(backup grouping, not "
                                 "necessarily a physical site)")
                t.add_rel("LOCATED_AT", device_id, site_id)

            if address and _is_ip(address):
                local = device_id.split(":", 1)[1]
                iface_id = f"interface:{local}:oxidized"
                node("Interface", iface_id, name="management",
                     description=f"Management address of {name} "
                                 "as configured in Oxidized")
                t.add_rel("HAS_INTERFACE", device_id, iface_id)
                node("IPAddress", f"ip:{address}",
                     ipAddressValue=address,
                     description=f"Management address of {name} "
                                 "(Oxidized)")
                t.add_rel("HAS_IP_ADDRESS", iface_id,
                          f"ip:{address}")

            if limit > 0:
                self._versions(session, base, auth, verify, node, t,
                               full_name, name, device_id, limit)

        return t

    def _versions(self, session, base, auth, verify, node, t,
                  full_name, name, device_id, limit) -> None:
        # Version metadata only — never /node/fetch (config text).
        # Tolerant: file-output installs have no version history.
        path = "/node/version/" + "/".join(
            quote(part, safe="") for part in full_name.split("/")
        ) + ".json"
        rows = self._get(session, base, path, auth, verify,
                         tolerant=True)
        if not isinstance(rows, list):
            return
        for row in rows[:limit]:
            if not isinstance(row, dict):
                continue
            oid = str(row.get("oid") or "").strip()
            date_iso = _iso(row.get("date"))
            date_raw = str(row.get("date") or "").strip()
            if not oid and not date_raw:
                continue
            key = oid or date_raw
            change_id = f"change:oxidized/{full_name}/{key}"
            bits = [f"Config version of {name} in Oxidized"]
            if oid:
                bits.append(f"commit {oid}")
            if date_iso or date_raw:
                bits.append(f"committed {date_iso or date_raw}")
            author = row.get("author")
            if isinstance(author, dict):
                author = author.get("name") or author.get("email")
            if author:
                bits.append(f"author {author}")
            message = str(row.get("message") or "").strip()
            if message:
                bits.append(message)
            props: dict = {
                "name": f"{name} config {oid[:8] if oid else date_raw}",
                "description": "; ".join(bits),
            }
            if date_iso:
                props["lastSeen"] = date_iso
            node("ChangeEvent", change_id, **props)
            t.add_rel("APPLIES_TO", change_id, device_id)

    def _get(self, session, base, path, auth, verify,
             tolerant=False):
        resp = session.get(f"{base}{path}", auth=auth,
                           headers={"Accept": "application/json"},
                           timeout=30, verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"Oxidized rejected the request "
                f"({resp.status_code}) on {path} — oxidized-web "
                "has no auth of its own, so this is the reverse "
                "proxy: check OXIDIZED_USERNAME / "
                "OXIDIZED_PASSWORD")
        if tolerant and resp.status_code >= 400:
            return None
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            if tolerant:
                return None
            raise ConnectorError(
                f"Oxidized {path} did not return JSON — check "
                "OXIDIZED_URL points at oxidized-web") from None
