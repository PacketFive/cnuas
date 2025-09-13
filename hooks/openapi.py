"""MkDocs hook: generate the Cnuas REST API OpenAPI schema at build time.

Before each build this imports the FastAPI application that backs ``cnuas-api``
and writes its OpenAPI schema to ``docs/api/openapi.json``. The interactive
Swagger UI and ReDoc pages (``docs/api/index.md`` and ``docs/api/redoc.md``)
load that file, so the hosted API reference always matches the shipped service.

If the ``cnuas`` package or its dependencies are not importable in the build
environment, the hook logs a warning and leaves any existing ``openapi.json`` in
place so the docs still build.

Registered via ``hooks:`` in mkdocs.yml.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

log = logging.getLogger("mkdocs.hooks.openapi")

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CNUAS_SRC = _REPO_ROOT / "cnuas" / "src"
_OUTPUT = _REPO_ROOT / "docs" / "api" / "openapi.json"


def _generate() -> bool:
    if str(_CNUAS_SRC) not in sys.path:
        sys.path.insert(0, str(_CNUAS_SRC))
    try:
        from cnuas.api.app import app  # noqa: WPS433 (import inside function)
    except Exception as exc:  # noqa: BLE001 - build must survive missing deps
        log.warning("cnuas OpenAPI schema not regenerated (%s)", exc)
        return False

    schema = app.openapi()
    _OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    _OUTPUT.write_text(json.dumps(schema, indent=2) + "\n")
    log.info(
        "cnuas OpenAPI schema written to %s (%d paths)",
        _OUTPUT.relative_to(_REPO_ROOT),
        len(schema.get("paths", {})),
    )
    return True


def on_pre_build(config, **kwargs) -> None:
    """MkDocs event: regenerate the OpenAPI schema before the build starts."""
    _generate()
