"""Service-facade tests exercising health and inventory aggregation."""

from __future__ import annotations


def test_health_ok_when_all_reachable(service):
    data = service.health()
    assert data["status"] == "ok"
    names = {c["component"] for c in data["components"]}
    assert names == {"cnuasswitch", "cnuaslink", "cnuasgpu", "cnuasnic", "vm"}
    assert all(c["available"] for c in data["components"])


def test_inventory_aggregates(service):
    inv = service.inventory()
    assert inv["switch"]["status"] == "ok"
    assert inv["cnuaslink"]["status"] == "ok"
    assert inv["gpus"][0]["gpu_id"] == 0
    assert inv["nics"][0]["device"] == "cnuas0"
    assert inv["vms"][0]["name"] == "vm-a"
    assert "versions" in inv


def test_health_degraded_when_switch_down(fake_env, cnuaslink_server):
    # No switch server -> cnuasswitch unavailable -> degraded.
    from cnuas.service import CnuasService

    svc = CnuasService(fake_env)
    data = svc.health()
    assert data["status"] == "degraded"
    switch = next(c for c in data["components"] if c["component"] == "cnuasswitch")
    assert switch["available"] is False


def test_settings_parse_sleds_from_env(monkeypatch):
    from cnuas.config import Settings

    monkeypatch.setenv(
        "CNUAS_SLEDS",
        " vm-a=https://127.0.0.1:2444 , broken , vm-b=https://127.0.0.1:2445 ",
    )
    monkeypatch.setenv("CNUAS_SLED_VERIFY_TLS", "yes")
    settings = Settings.from_env()
    assert settings.sled_bmcs == {
        "vm-a": "https://127.0.0.1:2444",
        "vm-b": "https://127.0.0.1:2445",
    }
    assert settings.sled_verify_tls is True


def test_settings_have_no_sleds_by_default(monkeypatch):
    from cnuas.config import Settings

    monkeypatch.delenv("CNUAS_SLEDS", raising=False)
    monkeypatch.delenv("CNUAS_SLED_VERIFY_TLS", raising=False)
    settings = Settings.from_env()
    assert settings.sled_bmcs == {}
    assert settings.sled_verify_tls is False
