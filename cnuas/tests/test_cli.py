"""CLI tests using Typer's CliRunner with an injected fake service."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

import cnuas.cli as cli_module
from cnuas.service import CnuasService


@pytest.fixture
def runner(fake_env, switch_server, cnuaslink_server):
    cli_module._state.service = CnuasService(fake_env)
    cli_module._state.json = False
    yield CliRunner()
    cli_module._state.service = None
    cli_module._state.json = False


def test_version(runner):
    result = runner.invoke(cli_module.app, ["version"])
    assert result.exit_code == 0
    assert "cnuas" in result.stdout


def test_switch_ports_table(runner):
    result = runner.invoke(cli_module.app, ["switch", "ports"])
    assert result.exit_code == 0
    assert "Port" in result.stdout


def test_switch_ports_json(runner):
    result = runner.invoke(cli_module.app, ["--json", "switch", "ports"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert len(data["ports"]) == 4


def test_gpu_list(runner):
    result = runner.invoke(cli_module.app, ["--json", "gpu", "list"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data[0]["gpu_id"] == 0


def test_vm_list(runner):
    result = runner.invoke(cli_module.app, ["--json", "vm", "list"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data[0]["name"] == "vm-a"


def test_system_health(runner):
    result = runner.invoke(cli_module.app, ["--json", "system", "health"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["status"] == "ok"


def test_error_exit_code(fake_env, cnuaslink_server):
    # No switch server -> command should exit non-zero.
    cli_module._state.service = CnuasService(fake_env)
    try:
        result = CliRunner().invoke(cli_module.app, ["switch", "ports"])
        assert result.exit_code == 1
    finally:
        cli_module._state.service = None
