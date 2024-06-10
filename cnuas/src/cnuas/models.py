"""Pydantic models shared by the CLI and REST API.

Response payloads from the daemons are passed through as plain dictionaries so
the control plane never lies about backend data. Request bodies, however, are
validated with these models so the REST API rejects malformed input before it
reaches a daemon.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

PortMode = Literal["STRICT_ETH", "STRICT_IB", "AUTO"]


class PortModeRequest(BaseModel):
    mode: PortMode


class LinkStateRequest(BaseModel):
    enabled: bool


class PfcRequest(BaseModel):
    enabled: bool
    priorities: Optional[list[int]] = Field(
        default=None, description="Priority classes (0-7) with PFC enabled."
    )


class EcnRequest(BaseModel):
    enabled: bool
    marking_threshold: Optional[int] = None
    marking_probability: Optional[int] = None


class EtsRequest(BaseModel):
    bandwidth: list[int] = Field(
        description="Per-traffic-class bandwidth share, summing to 100."
    )


class FdbEntryRequest(BaseModel):
    mac: str
    vlan: int = 0
    port: int


class FdbDeleteRequest(BaseModel):
    mac: str
    vlan: int = 0


class LftEntryRequest(BaseModel):
    dlid: int
    port: int


class LftDeleteRequest(BaseModel):
    dlid: int


class CnuasLinkLinkRequest(BaseModel):
    port: int
    enabled: bool


class VmActionResult(BaseModel):
    name: str
    action: str
    ok: bool
    detail: str = ""


class ComponentHealth(BaseModel):
    component: str
    available: bool
    detail: str = ""


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    components: list[ComponentHealth]
