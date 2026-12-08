# Cnuas Installation Guide

This guide installs Cnuas on a Linux host. It covers two paths that are useful
on their own and can be installed independently.

| Path | Installs | Needs a guest kernel |
|---|---|---|
| Host only | Soft-GPU, soft switch, control plane, facility twin | No |
| Rack scale | The emulated ORV3 rack under QEMU and Renode | Yes |

Read [Minimum System Requirements](Cnuas_System_Requirements.md) first. The
commonest installation failure is a host with too little RAM for the declared
GPU device memory, which surfaces much later as a device that will not open.

## 1. Host prerequisites

Cnuas is developed and validated on Ubuntu 24.04. Other distributions work if
the equivalent packages are present.

```bash
sudo apt update
sudo apt install -y build-essential git git-lfs pkg-config \
    libjansson-dev libcurl4-openssl-dev libglib2.0-dev libpixman-1-dev \
    ninja-build python3-venv python3-pip
```

Confirm the compiler and Python are new enough. Cnuas C code is C99 with GNU
extensions and the Python packages need 3.11 or newer.

```bash
gcc --version | head -1
python3 --version
```

## 2. Getting the source

Cnuas is a superproject with submodules. The accelerator lives in its own
repository and a clone without submodules will not build.

```bash
git clone https://github.com/PacketFive/cnuas.git
cd cnuas
git submodule update --init --recursive
```

If a checkout already exists and the accelerator directory looks empty, the
submodules were skipped. The same command repairs it.

## 3. Python environment

The control plane, the facility twin and the tooling package are Python. Use
one virtual environment for all of them so that versions stay consistent.

```bash
python3 -m venv .venv-cnuas
source .venv-cnuas/bin/activate
pip install --upgrade pip
```

Install the packages in editable mode from the repository.

```bash
pip install -e ./cnuas
pip install -e ./facility
pip install -e ./tools
```

Check that the entry points resolve. Each prints its own help.

```bash
cnuas --help
cnuas-facility --help
cnuas-tools --help
```

The virtual environment must be active in every shell that runs these
commands. Activating it in one terminal does not affect another.

## 4. Host-only installation

The default node-less Soft-GPU needs no QEMU, guest, root, or kernel module.
An optional host character-device mode is covered in section 4.4.

### 4.1 Build the accelerator libraries and tools

```bash
make -C src/cnuasgpu/lib
make -C src/cnuasgpu/tools
```

This produces the device library, the runtime, the BLAS and collective
libraries, the compiler and the management tools.

| Component | Role |
|---|---|
| `libcnuasdev` | Device access, host arena and emulated device backends |
| `libcnuasrt` | Runtime, kernel launch and memory management |
| `libcnuasblas` | Dense linear algebra used by model execution |
| `libcnuasccl` | Collectives across devices |
| `cnuascc` | CnuasIR compiler |
| `cnuassmi` | Device status tool, the analogue of a vendor SMI tool |

### 4.2 Confirm the Soft-GPU works

`cnuassmi` opens the device and prints what it found. On a host with no
character device it announces that it is using the host arena, which is the
expected message for a host-only installation.

```bash
./src/cnuasgpu/tools/cnuassmi/cnuassmi
```

Expect a notice on stderr that no `/dev/cnuasgpuN` is present, followed by a
table showing the device and its memory usage. A table of zeroes means the
device failed to open.

### 4.3 Set the device memory

The default arena is 512 MiB, which is enough for the test suite and for small
models. Larger models need a larger arena.

```bash
export CNUAS_HOST_ARENA_MB=16384      # 16 GiB
cnuassmi
```

Accepted values are 1 to 1048576 MiB. A rejected value prints a notice and the
default is used, so check stderr rather than assuming the setting took.

To require the emulated character device and refuse the host fallback, set the
backend explicitly. This is useful in tests that must not silently pass on the
wrong backend.

```bash
export CNUAS_DEVICE_BACKEND=device
```

### 4.4 Optional host character-device backend

Build and load `/dev/cnuasgpu_hostN` when driver-ABI testing, pinned
allocations, DMA-BUF sharing, zero-copy mappings, or batched asynchronous
queues are needed without QEMU:

```bash
make -C src/cnuasgpu/driver KDIR=/lib/modules/$(uname -r)/build
sudo insmod src/cnuasgpu/driver/cnuasgpu_host.ko \
  devmem_mb=4096 pinned_max_mb=2048 \
  zerocopy=Y pinned=Y dmabuf=Y async=Y \
  queue_depth=256 batch_max=64

export CNUAS_DEVICE_BACKEND=hostdev
./src/cnuasgpu/tools/cnuassmi/cnuassmi
```

The node defaults to mode `0600`. Use a udev/group policy for shared hosts
rather than making the shared arena world-accessible. Secure Boot requires a
trusted module signature.

See [CnuasGPU Host Character Device](../CnuasGPU_Host_CharDev.md) for all
parameters, APIs, lifetime rules, and the VM-based loaded-module test.

### 4.5 Build the soft switch and fabric

```bash
make -C src/cnuasswitch/switch
make -C src/cnuaslink/switch
```

These are host daemons. They present a RoCE and InfiniBand switch, and the
GPU-to-GPU fabric, without any kernel component on the host.

### 4.5 Run the host test suites

Everything above is covered by tests that need no guest.

```bash
make -C src/cnuasgpu/lib/test check
make -C src/cnuasgpu check
source .venv-cnuas/bin/activate && pytest tests
```

## 5. Rack-scale installation

The rack-scale path adds the emulated sled hardware, which needs a patched
QEMU and a guest kernel with the Cnuas drivers.

### 5.1 Build QEMU

The Cnuas devices live in this repository's QEMU fork and are not in upstream
QEMU. A distribution QEMU will not have them.

```bash
cd qemu
mkdir -p build && cd build
../configure --target-list=x86_64-softmmu --enable-kvm --enable-slirp \
    --disable-docs --disable-werror
ninja
cd ../..
```

Confirm the devices are present. If they are missing the build did not pick up
the Cnuas configuration.

```bash
./qemu/build/qemu-system-x86_64 -device help | grep -i cnuas
```

If the binary predates a change to the device sources, rerun `ninja`. An
incremental rebuild takes about a minute.

CnuasNIC and CnuasGPU are also available as vfio-user device servers, which
unmodified QEMU 10.1 or later attaches through `vfio-user-pci`. Build and run
instructions are in `src/cnuasnic/vfio-user/README.md` and
`src/cnuasgpu/vfio-user/README.md`.

### 5.2 Build the guest kernel

```bash
cd linux
cp /boot/config-$(uname -r) .config
yes '' | make olddefconfig
make -j"$(nproc)"
cd ..
```

### 5.3 Build the guest kernel modules

```bash
make -C src/cnuasnic/kernel KDIR="$PWD/linux"
make -C src/driver KDIR="$PWD/linux"
```

These modules load inside the guest, not on the host. There is no host kernel
module in Cnuas.

### 5.4 Build the golden VM image

The tooling builds a reproducible guest image containing the kernel, the
modules and the userspace.

```bash
cnuas-tools image build
```

The image is what the VM lifecycle commands boot. Without it the guest tests
skip rather than fail.

### 5.5 Start a sled

```bash
cnuas vm up sled0
cnuas-tools vm ssh sled0
```

To attach an accelerator with a specific device memory size, pass the property
through to QEMU. The size must be a power of two between 16 MiB and 1 TiB.

```
-device cnuasgpu,devmem_size=8G
```

Remember that the guest needs its own RAM in addition to this. An 8 GiB device
on a 4 GiB guest asks the host for roughly 14 GiB once overheads are counted.

## 6. ORV3 power shelf

The power shelf is emulated in Renode rather than QEMU, because the shelf is an
RS-485 multi-drop segment and QEMU has no model for one.

### 6.1 Install Renode

Install Renode from the upstream project release for the host distribution.
Renode needs Mono or .NET.

```bash
renode --version
```

### 6.2 Build the satellite firmware

The firmware is shared by the PSU and BBU personalities and runs on Cortex-M.
Cross-building needs `arm-none-eabi-gcc`.

```bash
sudo apt install -y gcc-arm-none-eabi
make -C bmc/firmware/orv3 firmware
```

The same sources build a host test binary that needs no cross toolchain, which
is what CI runs.

```bash
make -C bmc/firmware/orv3 test
```

### 6.3 Start the shelf

```bash
renode bmc/renode/scripts/cnuas-orv3-power-shelf.resc
```

This brings up six PSUs at Modbus unit addresses 0xC0 to 0xC5 and six BBUs at
0x40 to 0x45, all on one RS-485 segment, with a leg of that segment terminated
in a TCP socket on port 3485 for the rack management controller to attach to.

### 6.4 Attach the OpenBMC rack management controller

The management controller runs OpenBMC on an emulated AST2600 under QEMU and
reaches the shelf by pointing a serial port at the RS-485 bridge socket.

```
-serial tcp:127.0.0.1:3485
```

From inside OpenBMC the shelf is read by `rackmon` over Modbus, exactly as it
would be on real ORV3 hardware.

## 7. Datacentre simulation

The facility twin generates an OpenUSD campus and can be driven from live power
measurements. It is part of the host-only path and needs no guest.

### 7.1 Generate the campus

```bash
cnuas-facility build --out out/campus.usda
cnuas-facility rooms
cnuas-facility power
```

`rooms` prints the room programme, which is the list of data halls, telecom
rooms, electrical rooms and support space. `power` prints the power roll-up
from the rack count and per-rack draw.

### 7.2 Drive it from the running shelf

With the ORV3 shelf running, the twin can consume real measurements rather
than a static estimate.

```bash
cnuas-facility live
```

This is the path that connects a rack drawing emulated watts to the facility
power figure, so the campus number moves when the emulated load moves.

### 7.3 Viewing the stage

The output is an OpenUSD stage. Any USD-capable viewer opens it, including
`usdview` and NVIDIA Omniverse. Cnuas does not require a viewer to be installed
and does not ship one.

## 8. Verifying the installation

Run the checks that match the path installed. Each is fast and each fails
loudly rather than skipping.

```bash
# Host only
make -C src/cnuasgpu/lib/test check
source .venv-cnuas/bin/activate && pytest tests

# ORV3 firmware
make -C bmc/firmware/orv3 test

# Documentation and datasheets, if editing them
python scripts/check-doc-format.py
python scripts/datasheet/build.py
```

The [Validation Matrix](../Cnuas_Validation_Matrix.md) records which of these
suites covers which claim, and how many cases each contributes.

## 9. Common problems

| Symptom | Cause | Fix |
|---|---|---|
| `cnuassmi` prints a zeroed row | The device failed to open | Lower `CNUAS_HOST_ARENA_MB` or check stderr |
| Arena silently smaller than requested | Value rejected | Read the stderr notice, use 1 to 1048576 MiB |
| `-device help` shows no Cnuas devices | Stale or wrong QEMU | Rerun `ninja` in `qemu/build` |
| Guest cannot map BAR1 | Old build without the 64-bit BAR | Rebuild QEMU |
| `cnuasgpu.ko` fails to probe the vfio-user server | Driver predates the BAR2 fallback | Update `cnuasgpu.ko` |
| Device realise fails on size | Not a power of two, or out of range | Use a power of two from 16 MiB to 1 TiB |
| `cnuas` command not found | Virtual environment not active | `source .venv-cnuas/bin/activate` |
| Submodule directories empty | Cloned without submodules | `git submodule update --init --recursive` |
| Guest tests skip | No golden image | `cnuas-tools image build` |

## 10. Related reading

| Document | Covers |
|---|---|
| [Minimum System Requirements](Cnuas_System_Requirements.md) | Sizing a host |
| [User Guide](Cnuas_User_Guide.md) | Running and configuring Cnuas |
| [Developer Guide](Cnuas_Developer_Guide.md) | Building, APIs, CI |
| [Extending Cnuas](Cnuas_Extending_Cnuas.md) | Adding emulated hardware |
| [Build System](../Cnuas_Build_System.md) | Bazel targets and packaging |
| [Deployment](../Cnuas_Deployment.md) | Installing from released artefacts |
| [RoCE and InfiniBand How-To](../Cnuas_RoCE_IB_HowTo.md) | Fabric bring-up in detail |
