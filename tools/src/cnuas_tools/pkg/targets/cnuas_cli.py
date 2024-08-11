"""``cnuas-cli`` - Python CLI for the Cnuas virtual switch.

Source lives at ``src/cnuasswitch/cli`` (Poetry-managed). Produces an
``all``-architecture .deb that installs the wheel + transitive deps
into an isolated venv at ``/opt/cnuas/venvs/cnuas_cli`` and exposes
``/usr/bin/cnuas-cli``.
"""

from __future__ import annotations

from cnuas_tools.pkg.python_cli import PyCliSpec, build_py_cli_deb
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register


class CnuasCliTarget(Target):
    name = "cnuas-cli"
    description = "Cnuas command-line interface (Python)"

    @property
    def version(self) -> str:
        return "0.1.0"

    @property
    def architecture(self) -> str:
        return "all"

    def build(self, ctx: BuildContext) -> BuildResult:
        spec = PyCliSpec(
            deb_name=self.name,
            py_name="cnuas_cli",
            cli_name="cnuas-cli",
            version=self.version,
            description="Cnuas virtual switch management CLI",
            long_description=(
                "Command-line front-end for the Cnuas virtual switch "
                "(cnuas-vswitchd). Connects to the management socket at "
                "/run/cnuas/mgmt.sock and exposes the switch's port table, "
                "FDB, classifier rules, telemetry, and configuration.\n"
                "\n"
                "Installed in an isolated venv at "
                "/opt/cnuas/venvs/cnuas_cli; do not edit by hand."
            ),
            source_dir=ctx.repo_root / "src" / "cnuasswitch" / "cli",
        )
        deb = build_py_cli_deb(spec, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(CnuasCliTarget())
