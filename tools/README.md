# cnuas-tools

Python tooling for the Cnuas project:

- **`pkg`** - builds Debian packages for all components (libcnuasrt,
  cnuas-vswitchd, the DKMS kernel modules, the Python CLIs).
- **`image`** - builds the golden VM image (`cnuas-vm-vX.Y.Z.qcow2`)
  with all packages pre-installed via virt-customize.
- **`vm`** - brings up VMs from the golden image via libvirt.
- **`release`** - publishes artefacts to GitHub Releases.
- **`sledbmc`** - bridges an OpenBMC sled BMC's GPIO to the blade VM it
  manages, so the BMC powers the blade the way it would power real hardware.

See `docs/Cnuas_VM_Lifecycle.md` in the parent Cnuas repo for the full
design.

## Quick start

```bash
# Install Poetry (Ubuntu 24.04):
sudo apt install python3-poetry

# Or via the official installer:
curl -sSL https://install.python-poetry.org | python3 -

# In the tools directory:
cd tools
poetry install                       # creates venv, installs deps
poetry run cnuas-tools --help
```

## CLI surface

```
cnuas-tools --version
cnuas-tools --help

cnuas-tools pkg list
cnuas-tools pkg build [TARGET ...]
cnuas-tools pkg clean

cnuas-tools image build [--recipe RECIPE] [--out DIR]
cnuas-tools image inspect IMAGE.qcow2
cnuas-tools image verify IMAGE.qcow2

cnuas-tools vm up NAME [--gpus N] [--port P] [--sol-socket SOCK]
cnuas-tools vm down NAME
cnuas-tools vm console NAME
cnuas-tools vm ssh NAME [-- CMD ...]
cnuas-tools vm scp SRC DST
cnuas-tools vm list
cnuas-tools vm lab
cnuas-tools vm lab-down
cnuas-tools vm destroy NAME [--purge]

cnuas-tools release publish VERSION
cnuas-tools release verify VERSION

cnuas-tools sledbmc bridge --qmp SOCK --vm NAME [--power-pin gpioI0] ...
cnuas-tools sledbmc status --qmp SOCK --vm NAME [--json]
```

## Golden image

`image build` starts from an Ubuntu cloud image and grows it with
`virt-resize`, which renumbers partitions into disk order. That matters more
than it sounds: a cloud image keeps its rootfs on partition 1 but places the
BIOS boot, ESP and `/boot` partitions physically ahead of it as 14, 15 and 16,
so the copy comes out as 1 to 4 and every number changes. GRUB's `core.img`
has the old number of `/boot` baked into it, so the resulting image stops at
`error: no such partition` and drops into `grub rescue`.

Nothing downstream noticed for a long time, because `virt-customize` works
through the libguestfs appliance and never boots the guest, and because a QEMU
process that is stuck in GRUB still looks like a running blade. The builder now
reinstalls the BIOS bootloader after the resize. If an older image is still in
`out/`, repair it in place rather than rebuilding:

```bash
virt-customize -a out/cnuas-vm-vX.Y.Z.qcow2 \
    --run-command 'grub-install --target=i386-pc /dev/sda' \
    --run-command 'update-grub'
```

Delete any per-VM overlay afterwards: an overlay's copy-on-write blocks are
only meaningful against the backing file they were made from.

## Sled BMC bridge

A sled BMC controls its host through pins: it pulses a power button and a
reset line, and it reads back power-good and POST-complete. Cnuas keeps that
shape rather than short-circuiting it, because the point of running real
OpenBMC is that the management path is the real one. Only the other side of
the pins changes: a QEMU blade instead of a motherboard.

QEMU's AST2600 GPIO model exposes every pin as a QOM property, so
`cnuas-tools sledbmc bridge` can read what the BMC drives and drive what the
BMC reads, both over the BMC's QMP monitor. It applies ATX semantics, which is
what the firmware expects: a short press toggles the blade, a four-second hold
cuts power and the eventual release is ignored, and a reset pulse restarts it.

```bash
cnuas-tools sledbmc bridge --qmp build/run/sled0-qmp.sock --vm vm-a
```

The pin names default to the `gpio-line-names` in
`bmc/meta-cnuas/recipes-kernel/linux/linux-aspeed/aspeed-bmc-cnuas-sled.dts`;
change them on both sides or not at all. They sit on group I (line offsets
64-71) because group E is taken by the ethernet pinctrl on stock aspeed
boards, so the demo works on an unmodified OpenBMC image too.

The bridge also supplies pull-ups on the two button lines. A cold AST2600
presents every pin low, and under active-low signalling that reads as a button
held down forever; a QOM write only affects pins the firmware currently leaves
as inputs, which is exactly a pull-up resistor. As a second guard, each line is
ignored until it has been seen idle at least once.

`bmc/scripts/run-sled.sh` brings up the BMC and the bridge together, without a
blade: the BMC powers one on itself. On a `cnuas-sled` image the firmware does
that: `x86-power-control` owns the lines, so the blade is powered from Redfish
and the bridge is only the wire.

```bash
curl -sk -u root:0penBmc -X POST -H 'Content-Type: application/json' \
    -d '{"ResetType":"On"}' \
    https://127.0.0.1:2444/redfish/v1/Systems/system/Actions/ComputerSystem.Reset
```

IPMI over RMCP+ reaches the same place, and `run-sled.sh` forwards the port:

```bash
ipmitool -I lanplus -H 127.0.0.1 -p 6231 -U root -P 0penBmc -C 17 chassis power on
```

The blade's console reaches the BMC the same way a real one would. `--sol-socket`
points the guest's serial port at the UNIX socket the BMC serves on its host
UART instead of only at `serial.log`; `run-sled.sh` passes it, so
`obmc-console` on the BMC publishes the blade as Serial over LAN:

```bash
ssh -p 2200 root@127.0.0.1        # blade console, leave with ~.
```

`cnuas-tools vm console` keeps working alongside it, because the chardev logs
to `serial.log` as well as writing to the socket.

On a stock image, which has neither the service nor the line names, drive the
pins by hand instead, remembering that the aspeed controller keeps driving a
line after `gpioset` exits, so a press needs an explicit release:

```sh
gpioset -m time -s 1 gpiochip0 64=0; gpioset gpiochip0 64=1   # power on
gpioget gpiochip0 64 65 66 67                                 # 1 1 1 0 once up
gpioset -m time -s 1 gpiochip0 65=0; gpioset gpiochip0 65=1   # reset
gpioset -m time -s 1 gpiochip0 64=0; gpioset gpiochip0 64=1   # power off
gpioset -m time -s 6 gpiochip0 64=0; gpioset gpiochip0 64=1   # hard off
```

Two caveats. QEMU's QMP socket serves one client at a time, so `sledbmc status`
cannot run while `bridge` holds it. And QEMU's `aspeed_gpio` model needed a fix
before any of this worked: a pin that became an output kept its stale input
level, because the direction-write path never re-ran `aspeed_gpio_update()`,
and Linux writes the value before flipping the direction. That fix lives in the
QEMU submodule.

## Development

```bash
poetry run poe check        # fmt + lint + test
poetry run poe fmt          # black + isort
poetry run poe lint         # flake8 + mypy
poetry run poe test         # pytest
poetry run pre-commit install
```

## Stack

| Slot                | Tool                                |
|---------------------|-------------------------------------|
| Project + env       | Poetry                              |
| Build backend       | poetry-core                         |
| Linter              | flake8 (+ bugbear)                  |
| Formatter           | black, isort                        |
| Type checker        | mypy (strict)                       |
| Test runner         | pytest                              |
| CLI framework       | Typer                               |
| Templates           | Jinja2                              |
| YAML                | PyYAML                              |
| Task runner         | poethepoet                          |

All directly-curated tooling is pure Python (no Rust binaries in our
chosen toolchain).
