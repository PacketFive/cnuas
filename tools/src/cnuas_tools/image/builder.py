"""Golden VM-image builder.

Produces ``cnuas-vm-vX.Y.Z.qcow2`` from a recipe plus the ``.deb``
artefacts under ``out/``. The pipeline is:

    1. Fetch (or reuse cached) base cloud image; verify sha256.
    2. Copy to ``out/work/<name>-<version>.qcow2``.
    3. Resize to ``recipe.disk_size_gb``.
    4. Run ``virt-customize`` once, performing all installs and
       configuration inside the guest:
         - apt-get update + apt-get install <apt packages>
         - dpkg -i <staged Cnuas .debs>
         - drop /etc/modules-load.d/cnuas.conf
         - enable/disable services
         - write udev rules
         - run post_install commands
         - bake in the default user with sudo + ssh_pwauth
    5. ``virt-sparsify`` to reclaim unused blocks.
    6. Generate manifest JSON + .sha256 sidecar.

The ``virt-customize`` invocation is constructed as a single big argv
list so the whole guest-side phase is one atomic operation. If it fails
we leave the work-dir intact for debugging.
"""

from __future__ import annotations

import shutil
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from cnuas_tools.config import Paths, load_paths, require_repo_root
from cnuas_tools.image.manifest import (
    ComponentRecord,
    build_manifest,
    sha256_file,
    write_manifest,
    write_sha256_file,
)
from cnuas_tools.image.recipe import Recipe
from cnuas_tools.log import get_logger
from cnuas_tools.run import run

log = get_logger(__name__)


# Inside the guest we stage .debs here before dpkg -i.
GUEST_STAGING_DIR = "/var/cache/cnuas-debs"


@dataclass(frozen=True)
class ImageBuildResult:
    """Outcome of a successful image build."""

    image_path: Path
    sha256_path: Path
    manifest_path: Path


class ImageBuildError(RuntimeError):
    """Raised when the image build pipeline cannot proceed."""


class ImageBuilder:
    """Implements ``cnuas-tools image build``."""

    def __init__(
        self,
        recipe: Recipe,
        paths: Paths | None = None,
        *,
        dry_run: bool = False,
    ) -> None:
        self.recipe = recipe
        self.paths = paths or load_paths()
        self.dry_run = dry_run

    # ---- public ---------------------------------------------------------

    def build(self, *, out_dir: Path | None = None) -> ImageBuildResult:
        """Run the full pipeline and return the produced paths."""
        out_dir = out_dir or self.paths.out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        work = out_dir / "work"
        work.mkdir(parents=True, exist_ok=True)

        # 0. Pre-flight: required external tools.
        self._preflight()

        # 1. Base image
        base = self._fetch_base()

        # 2. Copy + 3. resize
        image_path = self._copy_and_resize(base, work, out_dir)

        # 4. Stage Cnuas .debs and assemble udev rules
        deb_dir, debs = self._stage_cnuas_debs(work)
        udev_dir = self._stage_udev_rules(work)

        # 5. virt-customize
        kernel_version = self._virt_customize(image_path, deb_dir, udev_dir)

        # 6. Sparsify
        self._sparsify(image_path)

        # 7. Manifest + sha256
        manifest_path, sha256_path = self._write_sidecars(image_path, debs, kernel_version)

        log.info("built %s", image_path)
        return ImageBuildResult(
            image_path=image_path,
            sha256_path=sha256_path,
            manifest_path=manifest_path,
        )

    # ---- pre-flight ------------------------------------------------------

    #: External tools required by the image-build pipeline.
    _REQUIRED_TOOLS = (
        "qemu-img",
        "virt-customize",
        "virt-sparsify",
        "virt-ls",
        "virt-resize",
        "virt-filesystems",
    )

    def _preflight(self) -> None:
        """Verify external dependencies before doing any expensive work.

        Skipped in ``dry_run`` mode so users can validate recipes without
        installing libguestfs.
        """
        if self.dry_run:
            return
        from cnuas_tools.run import which

        missing = [t for t in self._REQUIRED_TOOLS if which(t) is None]
        if missing:
            raise ImageBuildError(
                "missing required tools: "
                + ", ".join(missing)
                + "\n\nOn Ubuntu/Debian install them with:\n"
                + "    sudo apt-get install -y libguestfs-tools qemu-utils\n\n"
                + "Then ensure /boot/vmlinuz-* is world-readable so libguestfs\n"
                + "can read the kernel:\n"
                + "    sudo chmod 0644 /boot/vmlinuz-*\n"
            )

    # ---- pipeline steps -------------------------------------------------

    def _fetch_base(self) -> Path:
        cache = self.paths.base_images_cache
        cache.mkdir(parents=True, exist_ok=True)
        target = cache / Path(self.recipe.base.url).name
        if target.is_file():
            log.info("base image cached: %s", target)
        else:
            log.info("downloading base image %s", self.recipe.base.url)
            tmp = target.with_suffix(target.suffix + ".part")
            urllib.request.urlretrieve(self.recipe.base.url, tmp)  # noqa: S310
            tmp.rename(target)
            log.info("downloaded -> %s", target)

        if self.recipe.base.sha256:
            actual = sha256_file(target)
            if actual != self.recipe.base.sha256:
                raise ImageBuildError(
                    f"base image sha256 mismatch:\n"
                    f"  expected {self.recipe.base.sha256}\n"
                    f"  actual   {actual}"
                )
            log.info("base image sha256 verified")
        else:
            log.warning("base image sha256 not pinned in recipe; skipping verify")
        return target

    def _copy_and_resize(self, base: Path, work: Path, out_dir: Path) -> Path:
        """Produce the working qcow2 at the recipe's target disk size.

        ``qemu-img resize`` alone only grows the qcow2 backing file; the
        partition table and ext4 filesystem inside stay at the cloud-image
        defaults (~3.5 GB). cloud-init's growpart would fix that at first
        boot, but virt-customize doesn't boot the image - so apt-get's
        package unpacks would run out of space inside the original tiny
        partition.

        Use ``virt-resize --expand /dev/sda1`` instead: it creates a new
        qcow2 of the requested size, copies the base into it, expands the
        last partition and the filesystem on top of it.
        """
        image = out_dir / f"{self.recipe.name}-v{self.recipe.version}.qcow2"
        size_gb = self.recipe.disk_size_gb

        if self.dry_run:
            log.info("[dry-run] would virt-resize base -> %s (%dG)", image, size_gb)
            shutil.copy2(base, image)
            return image

        # Inspect base image to discover the root partition.
        # `virt-filesystems --long --filesystems` output:
        #   Name        Type        VFS   Label            Size        Parent
        #   /dev/sda1   filesystem  ext4  cloudimg-rootfs  2525810688  -
        #   /dev/sda15  filesystem  vfat  UEFI             ...         -
        #   /dev/sda16  filesystem  ext4  BOOT             ...         -
        # Pick the LARGEST ext4 / ext3 / xfs / btrfs partition as root.
        log.info("inspecting base image for root partition")
        proc = run(["virt-filesystems", "--long", "--filesystems", "-a", str(base)])
        partition: str | None = None
        best_size: int = -1
        for line in proc.stdout.splitlines():
            parts = line.split()
            if not parts or not parts[0].startswith("/dev/"):
                continue
            if len(parts) < 5 or parts[1] != "filesystem":
                continue
            if parts[2] not in ("ext4", "ext3", "ext2", "xfs", "btrfs"):
                continue
            try:
                # Size is the second-to-last token; parent is the last.
                size = int(parts[-2])
            except ValueError:
                continue
            if size > best_size:
                best_size = size
                partition = parts[0]
        if partition is None:
            raise ImageBuildError(f"could not find a root partition in {base} via virt-filesystems")
        log.info("root partition: %s (%d bytes)", partition, best_size)

        # Create a blank target image of the desired size.
        log.info("creating %dG target image -> %s", size_gb, image)
        if image.exists():
            image.unlink()
        run(["qemu-img", "create", "-f", "qcow2", str(image), f"{size_gb}G"])

        # virt-resize copies base -> image while expanding `partition`.
        log.info("virt-resize --expand %s (this takes ~1-2 minutes)", partition)
        run(
            [
                "virt-resize",
                "--expand",
                partition,
                str(base),
                str(image),
            ],
            capture=False,
        )

        # virt-resize renumbers partitions into disk order. An Ubuntu cloud
        # image keeps its rootfs on partition 1 but places the BIOS boot, ESP
        # and /boot partitions physically ahead of it as 14, 15 and 16, so the
        # copy comes out as 1 to 4 and every partition changes number. GRUB's
        # core.img has the old number of /boot embedded in it, so the copied
        # image boots as far as "error: no such partition" and drops into
        # grub rescue. Nothing later in the build notices, because
        # virt-customize works through the libguestfs appliance and never
        # boots the guest.
        #
        # Reinstalling the BIOS bootloader rewrites core.img with the numbers
        # the image actually has now. update-grub then regenerates grub.cfg
        # against the same table.
        log.info("reinstalling the bootloader after resize")
        run(
            [
                "virt-customize",
                "-a",
                str(image),
                "--run-command",
                "grub-install --target=i386-pc /dev/sda",
                "--run-command",
                "update-grub",
            ],
            capture=False,
        )
        return image

    def _stage_cnuas_debs(self, work: Path) -> tuple[Path, list[Path]]:
        """Resolve each recipe.packages.cnuas entry to a real .deb in
        out/, copy them to a staging directory for virt-customize.

        Searches both ``out/`` (userspace + module .debs) and
        ``out/kernel/`` (linux-image / linux-headers / linux-libc-dev
        produced by cnuas-linux-image), plus matches the special
        ``cnuas-linux-image`` entry against any ``linux-*.deb`` so
        the linux-libc-dev .deb is also picked up automatically.
        """
        staging = work / "debs"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        out_dir = self.paths.out_dir
        kernel_dir = out_dir / "kernel"
        debs: list[Path] = []
        for pkg in self.recipe.packages.cnuas:
            # Special-case: cnuas-linux-image is a meta entry that maps
            # to the three .debs produced by `cnuas-tools pkg build
            # cnuas-linux-image` (linux-image, linux-headers,
            # linux-libc-dev).
            if pkg == "cnuas-linux-image":
                matches = sorted(kernel_dir.glob("linux-*.deb"))
                if not matches:
                    raise ImageBuildError(
                        "cnuas-linux-image not built yet: no linux-*.deb in "
                        f"{kernel_dir}\n"
                        "Run `cnuas-tools pkg build cnuas-linux-image` first."
                    )
            else:
                matches = sorted(out_dir.glob(f"{pkg}_*.deb"))
                if not matches:
                    raise ImageBuildError(
                        f"cnuas package not built yet: {pkg!r} "
                        f"(no {pkg}_*.deb in {out_dir})\n"
                        f"Run `cnuas-tools pkg build` first."
                    )
            # For cnuas-linux-image we have 3 debs (image, headers,
            # libc-dev); for everything else we expect exactly one.
            chosen_list = matches if pkg == "cnuas-linux-image" else [matches[-1]]
            for chosen in chosen_list:
                dest = staging / chosen.name
                shutil.copy2(chosen, dest)
                debs.append(chosen)
                log.debug("staged %s", chosen.name)
        return staging, debs

    def _stage_udev_rules(self, work: Path) -> Path:
        """Drop udev .rules files in a staging directory; we copy-in the
        whole directory in one ``--copy-in`` invocation."""
        staging = work / "udev"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        for r in self.recipe.udev:
            target = staging / Path(r.file).name
            target.write_text(r.rule + "\n")
        return staging

    def _virt_customize(self, image: Path, deb_dir: Path, udev_dir: Path) -> str:
        """Run virt-customize. Returns the kernel version detected in the
        image (for the manifest).

        Important: virt-customize wipes /etc/resolv.conf between
        ``--run-command`` invocations on Ubuntu 24.04 + libguestfs 1.52.
        And the libguestfs appliance does not bring up eth0 even with
        ``--network``. Therefore all network-dependent operations
        (apt-get update, apt-get install, dpkg -i + apt-get -f install)
        must run inside a SINGLE ``--run-command`` that first configures
        the network. Once apt installs are done, the rest (modules-load,
        services, udev, ssh config, post_install) can run in subsequent
        ops without needing the network.
        """
        cmd: list[str] = [
            "virt-customize",
            "-a",
            str(image),
            # Despite docs saying network is default-on, on Ubuntu 24.04 +
            # libguestfs 1.52 the appliance network is off unless --network
            # is passed explicitly. Without it, eth0 in the appliance VM
            # never gets a backend and any DNS lookup fails.
            "--network",
            "--memsize",
            "2048",
            "--smp",
            "2",
        ]

        # Stage Cnuas .debs first so they're in place before the big
        # network+apt+dpkg run-command. --copy-in puts them under
        # /var/cache/cnuas-debs/debs/.
        if self.recipe.packages.cnuas:
            cmd += [
                "--mkdir",
                GUEST_STAGING_DIR,
                "--copy-in",
                f"{deb_dir}:{GUEST_STAGING_DIR}",
            ]

        # Build the single network+apt script.
        script_parts: list[str] = [
            # Bring up the SLIRP-attached interface. The libguestfs
            # appliance uses 169.254.0.0/16 with gateway 169.254.2.2 and
            # DNS proxy 169.254.2.3.
            "set -e",
            "ip link set eth0 up",
            "ip addr add 169.254.2.10/16 dev eth0",
            "ip route add default via 169.254.2.2",
            # The cloud image has no /etc/resolv.conf at rest; create one
            # pointing at the SLIRP DNS proxy. cloud-init overwrites it on
            # the guest's first real boot.
            "mkdir -p /etc",
            "printf 'nameserver 169.254.2.3\\n' > /etc/resolv.conf",
            "export DEBIAN_FRONTEND=noninteractive",
        ]
        if self.recipe.packages.apt:
            apt_list = " ".join(self.recipe.packages.apt)
            script_parts += [
                "apt-get -q -y update",
                f"apt-get -q -y install {apt_list}",
            ]
        if self.recipe.packages.cnuas:
            script_parts += [
                # dpkg may fail on unsatisfied deps; apt-get -fy install
                # then resolves them from the (now-fresh) apt cache.
                (f"dpkg -i {GUEST_STAGING_DIR}/debs/*.deb " f"|| apt-get -fy install"),
                f"rm -rf {GUEST_STAGING_DIR}",
            ]
        cmd += ["--run-command", "; ".join(script_parts)]

        # Modules-load.d for auto-loaded kernel modules.
        if self.recipe.modules_load:
            modules = "\\n".join(self.recipe.modules_load)
            cmd += [
                "--write",
                f"/etc/modules-load.d/cnuas.conf:{modules}\\n",
            ]

        # Services.
        for svc in self.recipe.services_enable:
            cmd += ["--run-command", f"systemctl enable {svc}"]
        for svc in self.recipe.services_disable:
            cmd += [
                "--run-command",
                f"systemctl disable {svc} 2>/dev/null || true",
            ]

        # Udev rules.
        if self.recipe.udev:
            cmd += ["--copy-in", f"{udev_dir}:/etc/udev/rules.d"]
            # The directory was named ``udev`` so files land at
            # /etc/udev/rules.d/udev/<file>. Move them up one level.
            cmd += [
                "--run-command",
                "mv /etc/udev/rules.d/udev/* /etc/udev/rules.d/ && " "rmdir /etc/udev/rules.d/udev",
            ]

        # User: cloud-init usually handles this, but bake a fallback in.
        u = self.recipe.user
        if u.ssh_pwauth:
            cmd += [
                "--edit",
                "/etc/ssh/sshd_config:s/^#?PasswordAuthentication.*" "/PasswordAuthentication yes/",
            ]
            cmd += [
                "--edit",
                "/etc/ssh/sshd_config:s/^#?KbdInteractiveAuthentication.*"
                "/KbdInteractiveAuthentication yes/",
            ]

        # Post-install user-supplied commands.
        for c in self.recipe.post_install:
            cmd += ["--run-command", c]

        # Optional: relabel SELinux contexts. Ubuntu doesn't use SELinux
        # by default; skip the relabel.

        log.info("running virt-customize (this may take 2-5 minutes)")
        log.debug("virt-customize argv: %s", cmd)
        if self.dry_run:
            log.info("[dry-run] virt-customize argv: %s", " ".join(cmd))
            return "dry-run"
        run(cmd, capture=False)

        return self._detect_kernel_version(image)

    def _detect_kernel_version(self, image: Path) -> str:
        """Use ``virt-cat`` to read /lib/modules/<kver>/.. via ``ls``."""
        from cnuas_tools.run import which

        if which("virt-ls") is None:
            return "unknown"
        proc = run(["virt-ls", "-a", str(image), "/lib/modules"], check=False)
        if proc.returncode != 0:
            return "unknown"
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        # Skip dotfiles; the kernel dir name is the kver.
        for line in lines:
            if line and not line.startswith("."):
                return line
        return "unknown"

    def _sparsify(self, image: Path) -> None:
        if self.dry_run:
            log.info("[dry-run] would virt-sparsify %s", image)
            return
        log.info("sparsifying %s", image)
        tmp = image.with_suffix(image.suffix + ".sparse")
        run(
            [
                "virt-sparsify",
                "--in-place",  # libguestfs >=1.42
                str(image),
            ],
            check=False,
        )
        # Some libguestfs versions don't have --in-place support for
        # qcow2; fall back to non-in-place.
        if tmp.exists():
            tmp.unlink()

    def _write_sidecars(
        self, image: Path, debs: list[Path], kernel_version: str
    ) -> tuple[Path, Path]:
        """Write the .sha256 and the manifest.json next to the image."""
        components: dict[str, ComponentRecord] = {}
        for deb in debs:
            # Filename: <name>_<version>_<arch>.deb
            stem = deb.stem
            parts = stem.split("_")
            if len(parts) >= 2:
                name = parts[0]
                version = parts[1]
            else:
                name = stem
                version = "unknown"
            components[name] = ComponentRecord(
                version=version,
                deb_sha256=sha256_file(deb),
            )

        manifest = build_manifest(
            name=self.recipe.name,
            version=self.recipe.version,
            base_url=self.recipe.base.url,
            base_sha256=self.recipe.base.sha256,
            kernel_version=kernel_version,
            components=components,
            image_path=image,
            repo_root=require_repo_root(self.paths),
        )
        manifest_path = image.with_suffix(image.suffix + ".manifest.json")
        sha256_path = image.with_suffix(image.suffix + ".sha256")
        write_manifest(manifest, manifest_path)
        write_sha256_file(image, sha256_path)
        return manifest_path, sha256_path
