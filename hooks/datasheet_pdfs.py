"""MkDocs hook: publish the built datasheet PDFs alongside the site.

``scripts/datasheet/build.py`` renders every ``docs/datasheets/*.md`` sheet to a
branded PDF in ``out/datasheets/``. That directory is outside ``docs/``, so
MkDocs does not see it. This hook registers each PDF as a generated file at
``pdf/<Name>_Datasheet.pdf``, which makes the ``../pdf/<Name>_Datasheet.pdf``
links in ``docs/datasheets/index.md`` resolve on the published site and under
``mkdocs serve``.

Registering the files rather than copying them after the build matters: MkDocs
validates internal links against the file set, so a post build copy still fails
``--strict`` with a broken link warning for every sheet.

The PDFs are a build artefact rather than tracked content, so a missing
``out/datasheets/`` is not an error. The hook logs how to produce them and lets
the build continue, and the site still carries the Markdown edition of every
sheet.

Registered via ``hooks:`` in mkdocs.yml.
"""

from __future__ import annotations

import logging
from pathlib import Path

from mkdocs.structure.files import File

log = logging.getLogger("mkdocs.hooks.datasheet_pdfs")

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SOURCE = _REPO_ROOT / "out" / "datasheets"
_SITE_SUBDIR = "pdf"
_BUILD_HINT = "run python scripts/datasheet/build.py"


def on_files(files, config, **kwargs):
    """MkDocs event: add the rendered PDFs to the file set as ``pdf/*.pdf``."""
    pdfs = sorted(_SOURCE.glob("*.pdf")) if _SOURCE.is_dir() else []
    if not pdfs:
        log.warning(
            "no datasheet PDFs in %s, download links will not resolve (%s)",
            _SOURCE.relative_to(_REPO_ROOT),
            _BUILD_HINT,
        )
        return files

    for pdf in pdfs:
        files.append(
            File.generated(
                config,
                f"{_SITE_SUBDIR}/{pdf.name}",
                abs_src_path=str(pdf),
            )
        )

    sheets = len(list((_REPO_ROOT / "docs" / "datasheets").glob("*.md"))) - 1
    if sheets > 0 and len(pdfs) < sheets:
        log.warning(
            "published %d datasheet PDF(s) but %d sheets exist (%s)",
            len(pdfs),
            sheets,
            _BUILD_HINT,
        )
    else:
        log.info("published %d datasheet PDF(s) under %s/", len(pdfs), _SITE_SUBDIR)
    return files
