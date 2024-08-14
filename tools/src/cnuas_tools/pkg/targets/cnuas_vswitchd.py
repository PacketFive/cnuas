"""``cnuas-vswitchd`` - the Cnuas virtual switch daemon (binary package).

Ships ``cnuas-vswitchd`` to ``/usr/bin/`` and the systemd unit to
``/lib/systemd/system/``. ``postinst`` reloads systemd; ``prerm`` stops
and disables the service if running.

The daemon binary is built via the existing Makefile under
``src/cnuasswitch/switch/``. System libraries it links against
(``libjansson``, ``libcurl``) are declared as Depends so apt can resolve
them at install time.
"""

from __future__ import annotations

from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.pkg.binary import BinaryDebSpec, assemble_binary_deb
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register
from cnuas_tools.run import run

log = get_logger(__name__)


_POSTINST = """\
if [ "$1" = "configure" ]; then
    mkdir -p /run/cnuas
    systemctl daemon-reload || true
fi
"""

_PRERM = """\
if [ "$1" = "remove" ] || [ "$1" = "deconfigure" ]; then
    systemctl stop cnuas-vswitchd 2>/dev/null || true
    systemctl disable cnuas-vswitchd 2>/dev/null || true
fi
"""

_UNIT_FILE = """\
[Unit]
Description=Cnuas Virtual Switch Daemon
After=network.target
Documentation=https://github.com/PacketFive/CnuasSwitch

[Service]
Type=simple
ExecStart=/usr/bin/cnuas-vswitchd --run-dir /run/cnuas --foreground
RuntimeDirectory=cnuas
RuntimeDirectoryMode=0755
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
"""


class CnuasVswitchdTarget(Target):
    name = "cnuas-vswitchd"
    description = "Cnuas virtual switch daemon"

    @property
    def version(self) -> str:
        return "0.1.0"

    @property
    def architecture(self) -> str:
        return "amd64"

    def build(self, ctx: BuildContext) -> BuildResult:
        switch_dir = ctx.repo_root / "src" / "cnuasswitch" / "switch"
        log.info("building cnuas-vswitchd via make -C %s", switch_dir)
        run(["make", "-C", str(switch_dir)])

        binary = switch_dir / "build" / "cnuas-vswitchd"
        if not binary.is_file():
            raise FileNotFoundError(f"cnuas-vswitchd not produced at {binary}")

        # Stage the systemd unit into a tmp location in the staging root
        # because BinaryDebSpec wants real files on disk to copy in.
        unit_staging = ctx.staging_root / "cnuas-vswitchd-unit"
        unit_staging.mkdir(parents=True, exist_ok=True)
        unit_file: Path = unit_staging / "cnuas-vswitchd.service"
        unit_file.write_text(_UNIT_FILE)

        spec = BinaryDebSpec(
            name=self.name,
            version=self.version,
            architecture=self.architecture,
            section="net",
            depends="libc6 (>= 2.34), libjansson4, libcurl4 | libcurl4t64",
            description="Cnuas virtual switch daemon",
            long_description=(
                "PacketFive Cnuas virtual switch daemon (cnuas-vswitchd).\n"
                "\n"
                "Provides the Ethernet/RoCE/InfiniBand-emulating fabric switch "
                "that interconnects Cnuas VM endpoints via per-port UNIX "
                "sockets. Manages an Ethernet pipeline, an IB pipeline, a flow "
                "classifier, ECN/PFC/ETS shapers, and an OTEL telemetry hook.\n"
                "\n"
                "Run as a systemd service via the bundled "
                "cnuas-vswitchd.service unit:\n"
                "    systemctl enable --now cnuas-vswitchd"
            ),
            files=(
                (binary, "/usr/bin/cnuas-vswitchd"),
                (unit_file, "/lib/systemd/system/cnuas-vswitchd.service"),
            ),
            postinst_body=_POSTINST,
            prerm_body=_PRERM,
        )
        deb = assemble_binary_deb(spec, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(CnuasVswitchdTarget())
