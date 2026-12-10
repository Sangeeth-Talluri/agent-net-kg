"""Backstage connector: the service graph from the software catalog.

Needs ``BACKSTAGE_URL`` (e.g. ``https://backstage.example.com``) and
optionally ``BACKSTAGE_TOKEN`` (a Bearer token; some catalogs allow
unauthenticated reads). Reads the catalog API
(``GET /api/catalog/entities?filter=kind=<Kind>``) for the Component,
API, System and Resource kinds and maps them onto the agent bridge
layer:

- System -> BusinessService (``svc:<name>``); each Component in the
  System becomes a service the BusinessService depends on.
- Component -> a service node by type: ``service`` -> APIService,
  ``website`` -> WebApplication, ``database`` -> Database, anything
  else -> BusinessApplication. Id ``app:<name>``.
- API -> ServiceEndpoint (``endpoint:<name>``); the Component that
  provides it exposes it (``exposesEndpoint``).
- Component ``dependsOn`` (entity refs) and ``consumesApis`` (resolved
  through the API's providing Component) -> plain ``dependsOn``
  relationships between the service nodes. The System a Component
  belongs to depends on it the same way.

The connector provides the *service* side of the bridge only: service
nodes and ``dependsOn`` relationships, in the ontology's terms. It does
not create ServiceDependency or NetworkPath nodes — those are built by
``kg_builder/bridge.py``, which runs after discovery and materializes
a ServiceDependency + NetworkPath for a dependency only when both
services have a resolvable hosting device and a network path exists
between them. A service-only graph is the honest answer until the
network connectors have loaded the devices and links.

Entity refs look like ``component:default/payment-api``,
``api:default/checkout-api`` or a bare ``payment-api`` (kind and
namespace defaulted). Only refs that resolve to a fetched entity
become dependencies; unresolvable refs are skipped and counted.
"""

from __future__ import annotations

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

_COMPONENT_CLASS = {
    "service": "APIService",
    "website": "WebApplication",
    "database": "Database",
}


def _ref_parts(ref: str) -> tuple[str, str]:
    """Split a Backstage entity ref into (kind, name).

    Accepts ``kind:namespace/name`` (the standard form),
    ``kind:name`` and bare ``name``. The namespace is ignored: names
    are unique per kind in the connector's id space.
    """
    if ":" in ref:
        kind, rest = ref.split(":", 1)
    else:
        kind, rest = "", ref
    name = rest.split("/")[-1] if rest else ""
    return kind.lower(), name


class BackstageConnector(Connector):
    name = "backstage"

    def __init__(self, session=None):
        self._session = session or requests

    def _get(self, base: str, token: str, kind: str) -> list[dict]:
        resp = self._session.get(
            f"{base}/api/catalog/entities",
            params={"filter": f"kind={kind}"},
            headers=({"Authorization": f"Bearer {token}"} if token
                     else {}),
            timeout=30,
        )
        if resp.status_code == 401:
            raise ConnectorError("Backstage token rejected (401)")
        resp.raise_for_status()
        return resp.json().get("items", resp.json())

    def discover(self, config: Config) -> Topology:
        base = require_env(
            config.backstage_url, "BACKSTAGE_URL", "backstage"
        ).rstrip("/")
        token = config.backstage_token
        entities = []
        for kind in ("System", "Component", "API", "Resource"):
            entities.extend(self._get(base, token, kind))
        return _build(entities)


def _build(entities: list[dict]) -> Topology:
    t = Topology()
    # First pass: nodes, and an index of (kind, name) -> node id.
    index: dict[tuple[str, str], str] = {}
    providers: dict[str, str] = {}  # api name -> component node id
    for e in entities:
        kind = (e.get("kind") or "").lower()
        name = (e.get("metadata") or {}).get("name", "")
        if not name:
            continue
        spec = e.get("spec") or {}
        if kind == "system":
            node_id = f"svc:{name}"
            t.add_node("BusinessService", node_id,
                       name=(e.get("metadata") or {}).get("title", name),
                       discoverySource="Backstage API", confidence=0.9)
            index[("system", name)] = node_id
        elif kind == "component":
            label = _COMPONENT_CLASS.get(
                (spec.get("type") or "").lower(), "BusinessApplication")
            node_id = f"app:{name}"
            t.add_node(label, node_id,
                       name=(e.get("metadata") or {}).get("title", name),
                       discoverySource="Backstage API", confidence=0.9)
            index[("component", name)] = node_id
            for api_ref in spec.get("providesApis") or []:
                _, api_name = _ref_parts(api_ref)
                providers[api_name] = node_id
        elif kind == "api":
            node_id = f"endpoint:{name}"
            t.add_node("ServiceEndpoint", node_id,
                       name=(e.get("metadata") or {}).get("title", name),
                       discoverySource="Backstage API", confidence=0.9)
            index[("api", name)] = node_id
        elif kind == "resource":
            label = ("Database" if "database" in
                     (spec.get("type") or "").lower()
                     else "BusinessApplication")
            node_id = f"app:{name}"
            t.add_node(label, node_id,
                       name=(e.get("metadata") or {}).get("title", name),
                       discoverySource="Backstage API", confidence=0.9)
            index[("resource", name)] = node_id

    # Second pass: relationships.
    for e in entities:
        kind = (e.get("kind") or "").lower()
        name = (e.get("metadata") or {}).get("name", "")
        if not name:
            continue
        spec = e.get("spec") or {}
        if kind == "component":
            node_id = index.get(("component", name))
            if node_id is None:
                continue
            # The System this Component belongs to depends on it.
            system = spec.get("system")
            if system:
                _, sys_name = _ref_parts(system)
                sys_id = index.get(("system", sys_name))
                if sys_id:
                    t.add_rel("DEPENDS_ON", sys_id, node_id)
            # providesApis: the service exposes its API as an endpoint.
            for api_ref in spec.get("providesApis") or []:
                _, api_name = _ref_parts(api_ref)
                endpoint_id = index.get(("api", api_name))
                if endpoint_id:
                    t.add_rel("EXPOSES_ENDPOINT", node_id, endpoint_id)
            # dependsOn: direct dependencies on components/resources.
            for ref in spec.get("dependsOn") or []:
                ref_kind, ref_name = _ref_parts(ref)
                target = index.get((ref_kind, ref_name)) or index.get(
                    ("component", ref_name)) or index.get(
                    ("resource", ref_name))
                if target:
                    t.add_rel("DEPENDS_ON", node_id, target)
            # consumesApis: depend on the Component that provides it.
            for api_ref in spec.get("consumesApis") or []:
                _, api_name = _ref_parts(api_ref)
                provider = providers.get(api_name)
                if provider and provider != node_id:
                    t.add_rel("DEPENDS_ON", node_id, provider)
        elif kind == "api":
            # An API belongs to a System: the System depends on the
            # Component that provides the API (already covered above);
            # the endpoint itself needs no dependency.
            continue
    return t
