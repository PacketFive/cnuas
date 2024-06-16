"""REST API tests using FastAPI's TestClient against an injected fake service."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cnuas.api.app import create_app
from cnuas.service import CnuasService


@pytest.fixture
def client(fake_env, switch_server, cnuaslink_server):
    app = create_app(CnuasService(fake_env))
    return TestClient(app)


def test_root(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.json()["service"] == "cnuas-api"


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_switch_ports(client):
    r = client.get("/api/v1/switch/ports")
    assert r.status_code == 200
    assert len(r.json()["ports"]) == 4


def test_switch_one_port(client):
    r = client.get("/api/v1/switch/ports/1")
    assert r.status_code == 200
    assert r.json()["link_state"] == "UP"


def test_switch_set_mode(client):
    r = client.put("/api/v1/switch/ports/2/mode", json={"mode": "STRICT_IB"})
    assert r.status_code == 200
    assert r.json()["mode"] == "STRICT_IB"


def test_switch_set_mode_invalid_body(client):
    r = client.put("/api/v1/switch/ports/2/mode", json={"mode": "NOPE"})
    assert r.status_code == 422


def test_switch_fdb_delete_with_body(client):
    r = client.request(
        "DELETE", "/api/v1/switch/fdb", json={"mac": "02:00:00:00:00:01", "vlan": 0}
    )
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_gpu_list(client):
    r = client.get("/api/v1/gpu")
    assert r.status_code == 200
    assert r.json()[0]["gpu_id"] == 0


def test_gpu_not_found_maps_to_404(client):
    r = client.get("/api/v1/gpu/9")
    assert r.status_code == 404
    assert r.json()["error"] == "NotFoundError"


def test_nic_list(client):
    r = client.get("/api/v1/nic")
    assert r.status_code == 200
    assert r.json()[0]["device"] == "cnuas0"


def test_vm_list(client):
    r = client.get("/api/v1/vm")
    assert r.status_code == 200
    assert r.json()[0]["name"] == "vm-a"


def test_fabric_version(client):
    r = client.get("/api/v1/fabric/version")
    assert r.status_code == 200
    assert r.json()["version"] == "v1"


def test_switch_unavailable_maps_to_503(fake_env, cnuaslink_server):
    # Only cnuaslink up; switch socket has no server.
    app = create_app(CnuasService(fake_env))
    c = TestClient(app)
    r = c.get("/api/v1/switch/ports")
    assert r.status_code == 503
    assert r.json()["error"] == "ComponentUnavailable"


def test_openapi_schema(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    assert "/api/v1/switch/ports" in paths
    assert "/api/v1/gpu" in paths


# -- sled BMC ---------------------------------------------------------------
@pytest.fixture
def sled_client(sled_env, switch_server, cnuaslink_server):
    return TestClient(create_app(CnuasService(sled_env)))


def test_api_sled_list(sled_client, redfish_server):
    r = sled_client.get("/api/v1/sled")
    assert r.status_code == 200
    assert r.json() == [{"vm": "vm-a", "endpoint": redfish_server.url}]


def test_api_sled_power_and_reset(sled_client, redfish_server):
    assert sled_client.get("/api/v1/sled/vm-a/power").json()["power_state"] == "Off"
    r = sled_client.post("/api/v1/vm/vm-a/up")
    assert r.status_code == 200 and r.json()["via"] == "sled-bmc"
    assert sled_client.get("/api/v1/sled/vm-a/power").json()["power_state"] == "On"
    assert redfish_server.resets == [{"ResetType": "On"}]


def test_api_vm_reset_rejects_an_unknown_type(sled_client, redfish_server):
    r = sled_client.post("/api/v1/vm/vm-a/reset", params={"reset_type": "Reboot"})
    assert r.status_code == 400
    assert redfish_server.resets == []
