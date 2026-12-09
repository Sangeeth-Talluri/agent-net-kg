"""Connector contract. A connector pulls topology from one system and
returns a normalized Topology. It must never crash discovery: raise
ConnectorError with a clear message and the orchestrator reports it.
"""

from __future__ import annotations

from typing import Protocol

from ..config import Config
from ..model import Topology


class ConnectorError(Exception):
    pass


class Connector(Protocol):
    name: str

    def discover(self, config: Config) -> Topology:
        ...


def require_env(config_value: str, env_name: str, connector: str) -> str:
    if not config_value:
        raise ConnectorError(
            f"{connector} needs {env_name} set in the environment"
        )
    return config_value
