"""FastAPI application exposing the Cnuas control plane over REST.

The same :class:`cnuas.service.CnuasService` that backs the ``cnuas`` CLI is
mounted here, so every REST endpoint mirrors a CLI capability. OpenAPI docs are
served at ``/docs`` and the schema at ``/openapi.json``.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .. import __version__
from ..config import Settings
from ..errors import CnuasError
from ..models import (
    EcnRequest,
    EtsRequest,
    FdbDeleteRequest,
    FdbEntryRequest,
    CnuasLinkLinkRequest,
    LftDeleteRequest,
    LftEntryRequest,
    LinkStateRequest,
    PfcRequest,
    PortModeRequest,
)
from ..service import CnuasService

API_PREFIX = "/api/v1"


def get_service(request: Request) -> CnuasService:
    return request.app.state.service


def create_app(service: Optional[CnuasService] = None) -> FastAPI:
    app = FastAPI(
        title="Cnuas REST API",
        version=__version__,
        description=(
            "Unified REST control plane for the Cnuas Virtual AI HPC "
            "Infrastructure. Mirrors the cnuas CLI."
        ),
        contact={"name": "Cnuas", "url": "https://cnuas.io"},
        license_info={
            "name": "Apache-2.0",
            "url": "https://www.apache.org/licenses/LICENSE-2.0",
        },
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.service = service or CnuasService(Settings.from_env())

    @app.exception_handler(CnuasError)
    async def _cnuas_error_handler(_: Request, exc: CnuasError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content={"error": exc.__class__.__name__, "detail": str(exc)},
        )

    # -- meta ---------------------------------------------------------------
    @app.get("/health", tags=["system"])
    def health(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.health()

    @app.get("/", tags=["system"])
    def root() -> dict[str, Any]:
        return {"service": "cnuas-api", "version": __version__, "docs": "/docs"}

    @app.get(f"{API_PREFIX}/system/inventory", tags=["system"])
    def inventory(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.inventory()

    @app.get(f"{API_PREFIX}/system/versions", tags=["system"])
    def versions(svc: CnuasService = Depends(get_service)) -> dict[str, str]:
        return svc.versions()

    # -- switch -------------------------------------------------------------
    @app.get(f"{API_PREFIX}/switch/ports", tags=["switch"])
    def switch_ports(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.switch.port_status()

    @app.get(f"{API_PREFIX}/switch/ports/{{port}}", tags=["switch"])
    def switch_port(port: int, svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.switch.port_status(port)

    @app.put(f"{API_PREFIX}/switch/ports/{{port}}/mode", tags=["switch"])
    def switch_set_mode(
        port: int, body: PortModeRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.set_port_mode(port, body.mode)

    @app.put(f"{API_PREFIX}/switch/ports/{{port}}/link", tags=["switch"])
    def switch_set_link(
        port: int, body: LinkStateRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.set_link_state(port, body.enabled)

    @app.put(f"{API_PREFIX}/switch/ports/{{port}}/pfc", tags=["switch"])
    def switch_set_pfc(
        port: int, body: PfcRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.set_pfc(port, body.enabled, body.priorities)

    @app.put(f"{API_PREFIX}/switch/ports/{{port}}/ecn", tags=["switch"])
    def switch_set_ecn(
        port: int, body: EcnRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.set_ecn(
            port, body.enabled, body.marking_threshold, body.marking_probability
        )

    @app.put(f"{API_PREFIX}/switch/ports/{{port}}/ets", tags=["switch"])
    def switch_set_ets(
        port: int, body: EtsRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.set_ets(port, body.bandwidth)

    @app.get(f"{API_PREFIX}/switch/fdb", tags=["switch"])
    def switch_fdb(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.switch.fdb_dump()

    @app.post(f"{API_PREFIX}/switch/fdb", tags=["switch"])
    def switch_fdb_add(
        body: FdbEntryRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.fdb_add(body.mac, body.vlan, body.port)

    @app.delete(f"{API_PREFIX}/switch/fdb", tags=["switch"])
    def switch_fdb_del(
        body: FdbDeleteRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.fdb_del(body.mac, body.vlan)

    @app.get(f"{API_PREFIX}/switch/lft", tags=["switch"])
    def switch_lft(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.switch.lft_dump()

    @app.post(f"{API_PREFIX}/switch/lft", tags=["switch"])
    def switch_lft_add(
        body: LftEntryRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.lft_add(body.dlid, body.port)

    @app.delete(f"{API_PREFIX}/switch/lft", tags=["switch"])
    def switch_lft_del(
        body: LftDeleteRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.switch.lft_del(body.dlid)

    @app.get(f"{API_PREFIX}/switch/sm", tags=["switch"])
    def switch_sm_status(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.switch.sm_status()

    @app.post(f"{API_PREFIX}/switch/sm/{{action}}", tags=["switch"])
    def switch_sm_action(
        action: str, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        mapping = {
            "enable": svc.switch.sm_enable,
            "disable": svc.switch.sm_disable,
            "trigger": svc.switch.sm_trigger,
        }
        fn = mapping.get(action)
        if fn is None:
            from ..errors import InvalidRequest

            raise InvalidRequest(f"unknown sm action {action}")
        return fn()

    @app.get(f"{API_PREFIX}/switch/telemetry", tags=["switch"])
    def switch_telemetry(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.switch.telemetry_dump()

    @app.post(f"{API_PREFIX}/switch/telemetry/clear", tags=["switch"])
    def switch_telemetry_clear(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.switch.telemetry_clear()

    # -- fabric (CnuasLink) ----------------------------------------------------
    @app.get(f"{API_PREFIX}/fabric/ports", tags=["fabric"])
    def fabric_ports(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.cnuaslink.port_status()

    @app.get(f"{API_PREFIX}/fabric/gpu-fdb", tags=["fabric"])
    def fabric_gpu_fdb(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.cnuaslink.gpu_fdb_dump()

    @app.put(f"{API_PREFIX}/fabric/link", tags=["fabric"])
    def fabric_set_link(
        body: CnuasLinkLinkRequest, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.cnuaslink.set_link_state(body.port, body.enabled)

    @app.get(f"{API_PREFIX}/fabric/telemetry", tags=["fabric"])
    def fabric_telemetry(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.cnuaslink.telemetry_dump()

    @app.post(f"{API_PREFIX}/fabric/telemetry/clear", tags=["fabric"])
    def fabric_telemetry_clear(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.cnuaslink.telemetry_clear()

    @app.get(f"{API_PREFIX}/fabric/version", tags=["fabric"])
    def fabric_version(svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.cnuaslink.version()

    # -- gpu ----------------------------------------------------------------
    @app.get(f"{API_PREFIX}/gpu", tags=["gpu"])
    def gpu_list(svc: CnuasService = Depends(get_service)) -> list[dict[str, Any]]:
        return svc.gpu.list()

    @app.get(f"{API_PREFIX}/gpu/{{gpu_id}}", tags=["gpu"])
    def gpu_info(gpu_id: int, svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.gpu.info(gpu_id)

    @app.get(f"{API_PREFIX}/gpu/{{gpu_id}}/link", tags=["gpu"])
    def gpu_link(gpu_id: int, svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.gpu.link_status(gpu_id)

    # -- nic ----------------------------------------------------------------
    @app.get(f"{API_PREFIX}/nic", tags=["nic"])
    def nic_list(svc: CnuasService = Depends(get_service)) -> list[dict[str, Any]]:
        return svc.nic.list()

    @app.get(f"{API_PREFIX}/nic/{{device}}", tags=["nic"])
    def nic_info(device: str, svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.nic.info(device)

    # -- vm -----------------------------------------------------------------
    @app.get(f"{API_PREFIX}/vm", tags=["vm"])
    def vm_list(svc: CnuasService = Depends(get_service)) -> list[dict[str, Any]]:
        return svc.vm.list()

    @app.get(f"{API_PREFIX}/vm/{{name}}", tags=["vm"])
    def vm_status(name: str, svc: CnuasService = Depends(get_service)) -> dict[str, Any]:
        return svc.vm.status(name)

    @app.post(f"{API_PREFIX}/vm/{{name}}/up", tags=["vm"])
    def vm_up(
        name: str, gpus: int = 1, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.vm.up(name, gpus)

    @app.post(f"{API_PREFIX}/vm/{{name}}/down", tags=["vm"])
    def vm_down(
        name: str, force: bool = False, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return svc.vm.down(name, force)

    @app.post(f"{API_PREFIX}/vm/{{name}}/reset", tags=["vm"])
    def vm_reset(
        name: str,
        reset_type: str = "ForceRestart",
        svc: CnuasService = Depends(get_service),
    ) -> dict[str, Any]:
        return svc.vm.reset(name, reset_type)

    # -- sled ---------------------------------------------------------------
    @app.get(f"{API_PREFIX}/sled", tags=["sled"])
    def sled_list(svc: CnuasService = Depends(get_service)) -> list[dict[str, str]]:
        return svc.sled.list()

    @app.get(f"{API_PREFIX}/sled/{{name}}/power", tags=["sled"])
    def sled_power(
        name: str, svc: CnuasService = Depends(get_service)
    ) -> dict[str, Any]:
        return {"vm": name, "power_state": svc.sled.power_state(name)}

    return app


app = create_app()
