#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
VM_DIR="${REPO_ROOT}/vm"
QEMU_DIR="${REPO_ROOT}/qemu"
UBUNTU_VERSION="24.04"
UBUNTU_CODENAME="noble"
CLOUD_IMG_URL="https://cloud-images.ubuntu.com/${UBUNTU_CODENAME}/current/${UBUNTU_CODENAME}-server-cloudimg-amd64.img"
CLOUD_IMG="${VM_DIR}/ubuntu-base.img"
VM_DISK_SIZE="20G"
VM_RAM="4G"
VM_CPUS="4"

usage() {
    echo "Usage: $0 <command>"
    echo ""
    echo "Commands:"
    echo "  create-base       Download Ubuntu cloud image and prepare base disk"
    echo "  create-vm <name>  Create a VM instance from the base image"
    echo "  build-qemu        Build QEMU with Cnuas RoCE-IB-vNIC support"
    echo "  build-drivers     Build kernel modules for installation in VMs"
    echo "  provision <name>  Install drivers, rdma-core, and examples into a VM"
    echo "  boot <name> <port> Boot a VM connected to switch port N"
    echo "  lab               Full lab: switch + 2 VMs on ports 0 and 1"
    echo "  clean             Remove all VM images"
    echo ""
}

check_deps() {
    local missing=()
    for cmd in qemu-img qemu-system-x86_64 cloud-localds wget; do
        command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
    done
    if [ ${#missing[@]} -gt 0 ]; then
        echo "Missing dependencies: ${missing[*]}"
        echo "Install with: sudo apt install qemu-system-x86 qemu-utils cloud-image-utils wget"
        exit 1
    fi
}

create_base() {
    mkdir -p "$VM_DIR"

    if [ ! -f "$CLOUD_IMG" ]; then
        echo "Downloading Ubuntu ${UBUNTU_VERSION} cloud image..."
        wget -O "$CLOUD_IMG" "$CLOUD_IMG_URL"
    else
        echo "Base image already exists: $CLOUD_IMG"
    fi

    echo "Base image ready: $CLOUD_IMG"
}

create_cloud_init() {
    local name="$1"
    local vm_dir="${VM_DIR}/${name}"
    local ip_last_octet="$2"

    mkdir -p "$vm_dir"

    cat > "${vm_dir}/user-data" << 'USERDATA'
#cloud-config
hostname: VMNAME
manage_etc_hosts: true
users:
  - name: cnuas
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    lock_passwd: false
    plain_text_passwd: cnuas
    ssh_authorized_keys: []
packages:
  - build-essential
  - linux-headers-generic
  - rdma-core
  - libibverbs-dev
  - ibverbs-utils
  - perftest
  - librdmacm-dev
  - ethtool
  - net-tools
  - pciutils
runcmd:
  - echo "Cnuas VM ready"
USERDATA

    sed -i "s/VMNAME/${name}/g" "${vm_dir}/user-data"

    cat > "${vm_dir}/meta-data" << EOF
instance-id: ${name}
local-hostname: ${name}
EOF

    cat > "${vm_dir}/network-config" << EOF
version: 2
ethernets:
  enp0s2:
    dhcp4: true
  enp0s3:
    dhcp4: false
    addresses:
      - 10.0.0.${ip_last_octet}/24
EOF

    cloud-localds "${vm_dir}/seed.img" \
        "${vm_dir}/user-data" \
        "${vm_dir}/meta-data" \
        --network-config "${vm_dir}/network-config"
}

create_vm() {
    local name="${1:?VM name required}"
    local vm_dir="${VM_DIR}/${name}"
    local disk="${vm_dir}/disk.qcow2"

    if [ ! -f "$CLOUD_IMG" ]; then
        echo "Base image not found. Run '$0 create-base' first."
        exit 1
    fi

    mkdir -p "$vm_dir"

    if [ -f "$disk" ]; then
        echo "VM disk already exists: $disk"
        return
    fi

    echo "Creating VM '${name}'..."
    qemu-img create -f qcow2 -b "$CLOUD_IMG" -F qcow2 "$disk" "$VM_DISK_SIZE"

    local ip_octet=1
    case "$name" in
        vm-a|vm1) ip_octet=1 ;;
        vm-b|vm2) ip_octet=2 ;;
        *) ip_octet=$((RANDOM % 250 + 2)) ;;
    esac

    create_cloud_init "$name" "$ip_octet"

    echo "VM '${name}' created: $disk"
}

build_qemu() {
    echo "Building QEMU with Cnuas RoCE-IB-vNIC..."

    cd "$QEMU_DIR"

    if [ ! -f build/qemu-system-x86_64 ]; then
        mkdir -p build
        cd build
        ../configure \
            --target-list=x86_64-softmmu \
            --enable-kvm \
            --disable-docs \
            --disable-werror
        make -j"$(nproc)"
    else
        echo "QEMU already built. Run 'cd qemu/build && make' to rebuild."
    fi

    echo "QEMU binary: ${QEMU_DIR}/build/qemu-system-x86_64"
}

build_drivers() {
    echo "Building kernel modules..."

    cd "${REPO_ROOT}/src/cnuasnic/kernel"
    make KDIR="${REPO_ROOT}/linux"

    echo "Building userspace provider..."
    cd userspace
    make

    echo "Building examples..."
    cd "${REPO_ROOT}/examples"
    make

    echo "Driver build complete."
}

provision_vm() {
    local name="${1:?VM name required}"
    local vm_dir="${VM_DIR}/${name}"
    local provision_dir="${vm_dir}/provision"

    echo "Preparing provisioning payload for '${name}'..."

    mkdir -p "$provision_dir"

    cp "${REPO_ROOT}/src/cnuasnic/kernel/cnuas_net.ko" "$provision_dir/" 2>/dev/null || true
    cp "${REPO_ROOT}/src/cnuasnic/kernel/cnuas_ib.ko" "$provision_dir/" 2>/dev/null || true
    cp "${REPO_ROOT}/src/cnuasnic/userspace/libcnuas-rdmav34.so" "$provision_dir/" 2>/dev/null || true
    cp "${REPO_ROOT}/examples/roce_send_recv" "$provision_dir/" 2>/dev/null || true
    cp "${REPO_ROOT}/examples/ib_send_recv" "$provision_dir/" 2>/dev/null || true

    cat > "${provision_dir}/install.sh" << 'INSTALL'
#!/bin/bash
set -euo pipefail

PROV_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "Installing Cnuas drivers and tools..."

sudo cp "$PROV_DIR/cnuas_net.ko" /lib/modules/$(uname -r)/extra/ 2>/dev/null || \
    echo "Note: cnuas_net.ko not found (build inside VM if kernel differs)"

sudo cp "$PROV_DIR/cnuas_ib.ko" /lib/modules/$(uname -r)/extra/ 2>/dev/null || \
    echo "Note: cnuas_ib.ko not found (build inside VM if kernel differs)"

sudo depmod -a 2>/dev/null || true

if [ -f "$PROV_DIR/libcnuas-rdmav34.so" ]; then
    sudo mkdir -p /usr/lib/libibverbs
    sudo cp "$PROV_DIR/libcnuas-rdmav34.so" /usr/lib/libibverbs/
fi

if [ -f "$PROV_DIR/roce_send_recv" ]; then
    sudo cp "$PROV_DIR/roce_send_recv" /usr/local/bin/
    sudo cp "$PROV_DIR/ib_send_recv" /usr/local/bin/
fi

echo "Cnuas installation complete."
echo "Load modules with: sudo modprobe cnuas_net && sudo modprobe cnuas_ib"
INSTALL

    chmod +x "${provision_dir}/install.sh"

    local provision_iso="${vm_dir}/provision.img"
    genisoimage -o "$provision_iso" -V PROVISION -r -J "$provision_dir" 2>/dev/null || \
    mkisofs -o "$provision_iso" -V PROVISION -r -J "$provision_dir" 2>/dev/null || \
    echo "Warning: Could not create provision ISO. Copy files manually via SSH."

    echo "Provision payload ready: ${provision_dir}/"
}

get_qemu_bin() {
    if [ -f "${QEMU_DIR}/build/qemu-system-x86_64" ]; then
        echo "${QEMU_DIR}/build/qemu-system-x86_64"
    else
        echo "qemu-system-x86_64"
    fi
}

boot_vm() {
    local name="${1:?VM name required}"
    local port="${2:?Switch port number required}"
    local vm_dir="${VM_DIR}/${name}"
    local disk="${vm_dir}/disk.qcow2"
    local seed="${vm_dir}/seed.img"
    local provision="${vm_dir}/provision.img"
    local qemu_bin
    qemu_bin="$(get_qemu_bin)"

    local switch_sock="${CNUAS_RUN_DIR:-/tmp/cnuas}/port_${port}.sock"

    # CNUAS_CNUASGPU_COUNT controls how many CnuasGPU devices are attached
    # to this VM. Defaults to 0 (no GPUs). Each GPU gets gpu_id=
    # (port * MAX_PER_VM + i + 1) so GPUs across VMs have unique IDs.
    local cnuasgpu_count="${CNUAS_CNUASGPU_COUNT:-0}"
    local cnuasgpu_max_per_vm=8
    local cnuasgpu_args=""
    local i base_id
    base_id=$(( port * cnuasgpu_max_per_vm + 1 ))
    for ((i=0; i<cnuasgpu_count; i++)); do
        cnuasgpu_args="${cnuasgpu_args} -device cnuasgpu,gpu_id=$((base_id + i))"
    done

    if [ ! -f "$disk" ]; then
        echo "VM '${name}' not found. Run '$0 create-vm ${name}' first."
        exit 1
    fi

    local ssh_port=$((2222 + port))
    local monitor_port=$((4440 + port))

    local extra_drives=""
    [ -f "$seed" ] && extra_drives="-drive file=${seed},format=raw,if=virtio"
    [ -f "$provision" ] && extra_drives="${extra_drives} -drive file=${provision},format=raw,if=virtio,media=cdrom"

    echo "Booting VM '${name}' on switch port ${port}..."
    echo "  SSH:     ssh -p ${ssh_port} cnuas@localhost"
    echo "  Monitor: telnet localhost ${monitor_port}"
    echo "  vNIC:    ${switch_sock}"
    if [ "$cnuasgpu_count" -gt 0 ]; then
        echo "  CnuasGPUs:  ${cnuasgpu_count} (gpu_id $(seq -s, ${base_id} $((base_id + cnuasgpu_count - 1))))"
    fi
    echo ""

    exec "$qemu_bin" \
        -machine q35,accel=kvm \
        -cpu host \
        -m "$VM_RAM" \
        -smp "$VM_CPUS" \
        -drive file="$disk",format=qcow2,if=virtio \
        ${extra_drives} \
        -netdev user,id=mgmt,hostfwd=tcp::${ssh_port}-:22 \
        -device virtio-net-pci,netdev=mgmt \
        -device cnuas-vnic,socket_path="$switch_sock" \
        ${cnuasgpu_args} \
        -monitor telnet:localhost:${monitor_port},server,nowait \
        -serial mon:stdio \
        -display none
}

run_lab() {
    local run_dir="${CNUAS_RUN_DIR:-/tmp/cnuas}"

    echo "=== Cnuas Two-Rack Lab ==="
    echo ""

    create_base
    create_vm vm-a
    create_vm vm-b

    echo ""
    echo "Starting virtual switch..."
    "${REPO_ROOT}/src/cnuasswitch/switch/build/cnuas-vswitchd" \
        --run-dir "$run_dir" \
        --foreground \
        --log-level info &
    SWITCH_PID=$!
    sleep 1

    echo ""
    echo "Switch running (PID ${SWITCH_PID})"
    echo ""
    echo "Now boot VMs in separate terminals:"
    echo "  Terminal 1: $0 boot vm-a 0"
    echo "  Terminal 2: $0 boot vm-b 1"
    echo ""
    echo "After VMs boot, SSH in and run:"
    echo "  VM-A: ibv_rc_pingpong -d cnuas_ib0 -g 0"
    echo "  VM-B: ibv_rc_pingpong -d cnuas_ib0 -g 0 10.0.0.1"
    echo ""
    echo "Press Ctrl-C to stop the switch."

    trap "kill $SWITCH_PID 2>/dev/null; wait" INT TERM
    wait $SWITCH_PID
}

do_clean() {
    echo "Removing VM directory..."
    rm -rf "$VM_DIR"
    echo "Clean complete."
}

case "${1:-}" in
    create-base)
        check_deps
        create_base
        ;;
    create-vm)
        check_deps
        create_vm "${2:-}"
        ;;
    build-qemu)
        build_qemu
        ;;
    build-drivers)
        build_drivers
        ;;
    provision)
        provision_vm "${2:-}"
        ;;
    boot)
        boot_vm "${2:-}" "${3:-}"
        ;;
    lab)
        check_deps
        run_lab
        ;;
    clean)
        do_clean
        ;;
    *)
        usage
        exit 1
        ;;
esac
