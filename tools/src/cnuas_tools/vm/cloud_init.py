"""Cloud-init seed generation (NoCloud).

For each VM we mint a tiny ISO containing ``user-data``, ``meta-data``,
and ``network-config`` that cloud-init in the guest auto-picks-up via
the NoCloud data source. This is how we configure hostname, ssh keys,
default user, and IP at first boot.

We pin a single user (``cnuas``) with sudo and ssh_pwauth on, because
the golden image already has that user but cloud-init may rewrite
``/etc/passwd``. The seed re-asserts it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.run import run, which

log = get_logger(__name__)


@dataclass(frozen=True)
class SeedSpec:
    """Inputs for one cloud-init seed."""

    vm_name: str
    instance_id: str
    ssh_authorized_keys: tuple[str, ...] = ()  # pre-stripped pubkey lines
    user_password: str = "cnuas"  # for emergency console
    # IPv4 to put on the mgmt NIC (statically) - None = DHCP.
    static_ip: str | None = None
    netmask: str = "255.255.255.0"
    gateway: str = "10.42.0.1"


_USER_DATA = """\
#cloud-config
hostname: {vm_name}
manage_etc_hosts: true

users:
  - name: cnuas
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    lock_passwd: false
    plain_text_passwd: {user_password}
    ssh_authorized_keys:
{ssh_keys_block}

ssh_pwauth: true
chpasswd:
  expire: false

write_files:
  - path: /etc/profile.d/cnuas.sh
    permissions: '0644'
    content: |
      # Loaded for every login shell.
      umask 0022
      export CNUAS_VM_NAME={vm_name}

runcmd:
  - systemctl restart ssh || true
"""

_META_DATA = """\
instance-id: {instance_id}
local-hostname: {vm_name}
"""

_NETWORK_DHCP = """\
version: 2
ethernets:
  mgmt:
    match:
      driver: virtio_net
    dhcp4: true
    dhcp6: false
"""

_NETWORK_STATIC = """\
version: 2
ethernets:
  mgmt:
    match:
      driver: virtio_net
    addresses:
      - {static_ip}/{prefix}
    routes:
      - to: default
        via: {gateway}
    nameservers:
      addresses: [1.1.1.1, 8.8.8.8]
"""


def _format_keys_block(keys: tuple[str, ...]) -> str:
    if not keys:
        return "      []"
    return "\n".join(f"      - {k}" for k in keys)


def _prefix_from_mask(mask: str) -> int:
    """Convert dotted-quad netmask to CIDR prefix length."""
    octets = [int(o) for o in mask.split(".")]
    bits = "".join(f"{o:08b}" for o in octets)
    return bits.count("1")


def render(spec: SeedSpec) -> tuple[str, str, str]:
    """Return (user_data, meta_data, network_config) as strings."""
    user_data = _USER_DATA.format(
        vm_name=spec.vm_name,
        user_password=spec.user_password,
        ssh_keys_block=_format_keys_block(spec.ssh_authorized_keys),
    )
    meta_data = _META_DATA.format(
        instance_id=spec.instance_id,
        vm_name=spec.vm_name,
    )
    if spec.static_ip:
        network = _NETWORK_STATIC.format(
            static_ip=spec.static_ip,
            prefix=_prefix_from_mask(spec.netmask),
            gateway=spec.gateway,
        )
    else:
        network = _NETWORK_DHCP
    return user_data, meta_data, network


def build_seed_iso(spec: SeedSpec, vm_dir: Path) -> Path:
    """Generate ``seed.iso`` under ``vm_dir`` and return its path."""
    vm_dir.mkdir(parents=True, exist_ok=True)
    stage = vm_dir / "seed"
    stage.mkdir(exist_ok=True)
    user_data, meta_data, network = render(spec)
    (stage / "user-data").write_text(user_data)
    (stage / "meta-data").write_text(meta_data)
    (stage / "network-config").write_text(network)

    iso = vm_dir / "seed.iso"
    if which("genisoimage") is not None:
        tool = ["genisoimage", "-o", str(iso), "-V", "cidata", "-r", "-J", str(stage)]
    elif which("mkisofs") is not None:
        tool = ["mkisofs", "-o", str(iso), "-V", "cidata", "-r", "-J", str(stage)]
    elif which("xorriso") is not None:
        tool = [
            "xorriso",
            "-as",
            "mkisofs",
            "-o",
            str(iso),
            "-V",
            "cidata",
            "-r",
            "-J",
            str(stage),
        ]
    else:
        raise FileNotFoundError(
            "no ISO authoring tool found; install one of:\n"
            "    sudo apt-get install -y genisoimage\n"
            "  or\n"
            "    sudo apt-get install -y xorriso"
        )

    log.info("seed: %s -> %s", spec.vm_name, iso)
    run(tool)
    return iso


def collect_default_ssh_keys() -> tuple[str, ...]:
    """Return the user's public SSH keys from ``~/.ssh/*.pub``."""
    home = Path.home()
    sshdir = home / ".ssh"
    if not sshdir.is_dir():
        return ()
    keys: list[str] = []
    for candidate in ("id_ed25519.pub", "id_rsa.pub", "id_ecdsa.pub"):
        f = sshdir / candidate
        if f.is_file():
            keys.append(f.read_text().strip())
    return tuple(keys)
