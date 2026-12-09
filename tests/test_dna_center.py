"""DNA Center connector tests: TLS verification is on by default,
and the connector warns when it is turned off.

The connector builds its own requests.Session, so the tests patch
requests.Session with a fake transport.
"""

import warnings
from unittest import mock

import pytest

from kg_builder.config import Config
from kg_builder.connectors.dna_center import DNACenterConnector


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self):
        self.verify = None
        self.headers = {}

    def post(self, url, auth=None, timeout=30):
        assert url.endswith("/dna/system/api/v1/auth/token")
        return FakeResponse({"Token": "fake-token"})

    def get(self, url, timeout=30):
        if url.endswith("/dna/intent/api/v1/network-device"):
            return FakeResponse({"response": [
                {"id": "1", "hostname": "sw-01",
                 "family": "Switches and Hubs", "platformId": "C9300",
                 "serialNumber": "SN1", "softwareVersion": "17.9",
                 "managementIpAddress": "10.0.0.1"},
            ]})
        if url.endswith("/dna/intent/api/v1/topology/physical-topology"):
            return FakeResponse({"response": {"nodes": [], "links": []}})
        raise AssertionError(f"unexpected URL: {url}")


def _config(**overrides):
    return Config(dnac_host="dnac.example.com", dnac_username="admin",
                  dnac_password="fake", **overrides)


def test_dnac_tls_verification_on_by_default():
    fake = FakeSession()
    with mock.patch(
            "kg_builder.connectors.dna_center.requests.Session",
            return_value=fake):
        topo = DNACenterConnector().discover(_config())
    assert fake.verify is True
    by_id = {n.id: n for n in topo.nodes}
    assert by_id["device:dnac-1"].props["hostname"] == "sw-01"


def test_dnac_tls_off_warns():
    fake = FakeSession()
    with (mock.patch(
            "kg_builder.connectors.dna_center.requests.Session",
            return_value=fake),
            pytest.warns(UserWarning, match="DNAC_VERIFY_TLS=false")):
        DNACenterConnector().discover(_config(dnac_verify_tls=False))
    assert fake.verify is False
    with (warnings.catch_warnings(),
          mock.patch(
              "kg_builder.connectors.dna_center.requests.Session",
              return_value=FakeSession())):
        warnings.simplefilter("error")
        DNACenterConnector().discover(_config())
