"""MkDocs hook: drop the video player when the video file is absent.

``docs/Cnuas_Datacentre_Simulation.md`` embeds a campus walkthrough from
``docs/assets/media/cnuas-datacentre-simulation.mp4``. That file is a large
binary and is not always present in a checkout, so publishing the page
unchanged would ship a player that shows a poster and then fails on play,
which reads as a broken site rather than as an absent file.

This hook removes the block marked by the ``cnuas-video`` comment fences when
the video is missing, and puts a short note in its place. When the file is
present the page is published untouched.

Registered via ``hooks:`` in mkdocs.yml.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger("mkdocs.hooks.simulation_video")

_REPO_ROOT = Path(__file__).resolve().parents[1]
_VIDEO = _REPO_ROOT / "docs" / "assets" / "media" / "cnuas-datacentre-simulation.mp4"
_PAGE = "Cnuas_Datacentre_Simulation.md"

_BLOCK = re.compile(
    r"<!-- cnuas-video:start -->.*?<!-- cnuas-video:end -->",
    re.DOTALL,
)

_PLACEHOLDER = (
    '!!! info "The recording is not in this checkout"\n\n'
    "    The campus walkthrough is a large binary and is not tracked in the\n"
    "    repository. Add it at `docs/assets/media/cnuas-datacentre-simulation.mp4`\n"
    "    and rebuild to publish the player. The plans below are generated from\n"
    "    the model and are always current.\n"
)


def on_page_markdown(markdown, page, **kwargs):
    """MkDocs event: strip the player when the file behind it is missing."""
    if page.file.src_uri != _PAGE:
        return markdown
    if _VIDEO.is_file():
        return markdown

    replaced, count = _BLOCK.subn(_PLACEHOLDER, markdown)
    if count:
        log.info(
            "simulation video not found at %s, publishing the page without the "
            "player", _VIDEO.relative_to(_REPO_ROOT)
        )
    return replaced
