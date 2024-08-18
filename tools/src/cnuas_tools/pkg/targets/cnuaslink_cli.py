"""``cnuas-link-cli`` - Python CLI for CnuasLink switch management.

Source lives at ``src/cnuaslink/cli`` (Poetry-managed). Same packaging
pattern as :mod:`cnuas_cli`.
"""

from __future__ import annotations

from cnuas_tools.pkg.python_cli import PyCliSpec, build_py_cli_deb
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register


class CnuasLinkCliTarget(Target):
    name = "cnuas-link-cli"
    description = "CnuasLink command-line interface (Python)"

    @property
    def version(self) -> str:
        return "0.1.0"

    @property
    def architecture(self) -> str:
        return "all"

    def build(self, ctx: BuildContext) -> BuildResult:
        spec = PyCliSpec(
            deb_name=self.name,
            py_name="cnuaslink_cli",
            cli_name="cnuaslink-cli",
            version=self.version,
            description="CnuasLink switch (NVSwitch-equivalent) management CLI",
            long_description=(
                "Command-line front-end for the CnuasLink switch daemon. "
                "Connects to the CnuasLink management socket and exposes the "
                "switch's port table, link state, and routing.\n"
                "\n"
                "Installed in an isolated venv at "
                "/opt/cnuas/venvs/cnuaslink_cli; do not edit by hand."
            ),
            source_dir=ctx.repo_root / "src" / "cnuaslink" / "cli",
        )
        deb = build_py_cli_deb(spec, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(CnuasLinkCliTarget())
