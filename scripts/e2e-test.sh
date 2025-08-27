#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_DIR="/tmp/cnuas-e2e"
VM_DIR="/tmp/cnuas-vms"

echo "=============================================="
echo " Cnuas - End-to-End Test"
echo "=============================================="
echo ""
echo "Repo:     $REPO_ROOT"
echo "Run dir:  $RUN_DIR"
echo "VM dir:   $VM_DIR"
echo ""

check_kvm() {
    if [ ! -e /dev/kvm ]; then
        echo "ERROR: /dev/kvm not found. KVM required for QEMU VMs."
        echo "Enable nested virtualization or run on bare metal."
        exit 1
    fi
    echo "[✓] KVM available"
}

check_deps() {
    local missing=()
    for cmd in gcc make python3 wget cloud-localds qemu-img; do
        command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
    done
    if [ ${#missing[@]} -gt 0 ]; then
        echo "Missing: ${missing[*]}"
        echo "Install: sudo apt install -y build-essential python3-pip qemu-utils cloud-image-utils wget libjansson-dev libcurl4-openssl-dev"
        exit 1
    fi
    echo "[✓] Dependencies available"
}

step_1_build_switch() {
    echo ""
    echo "=== Step 1: Build Switch Daemon ==="
    cd "$REPO_ROOT/src/cnuasswitch/switch"
    make clean && make
    echo "[✓] Switch daemon built: $REPO_ROOT/src/cnuasswitch/switch/build/cnuas-vswitchd"
}

step_2_test_switch() {
    echo ""
    echo "=== Step 2: Run Switch Tests ==="
    cd "$REPO_ROOT"
    python3 -m pytest tests/ -v --tb=short
    echo "[✓] All switch tests passed"
}

step_3_build_qemu() {
    echo ""
    echo "=== Step 3: Build QEMU with Cnuas RoCE-IB-vNIC ==="
    cd "$REPO_ROOT/qemu"

    if [ -f build/qemu-system-x86_64 ]; then
        echo "[✓] QEMU already built"
        return
    fi

    mkdir -p build && cd build
    ../configure \
        --target-list=x86_64-softmmu \
        --enable-kvm \
        --disable-docs \
        --disable-werror \
        --prefix=/usr/local
    make -j"$(nproc)"
    echo "[✓] QEMU built: $REPO_ROOT/qemu/build/qemu-system-x86_64"
}

step_4_create_vms() {
    echo ""
    echo "=== Step 4: Create VM Images ==="

    mkdir -p "$VM_DIR"
    local BASE_IMG="$VM_DIR/ubuntu-base.img"

    if [ ! -f "$BASE_IMG" ]; then
        echo "Downloading Ubuntu 24.04 cloud image..."
        wget -q -O "$BASE_IMG" \
            https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
    fi

    for vm in vm-a vm-b; do
        local VM_PATH="$VM_DIR/$vm"
        mkdir -p "$VM_PATH"

        if [ ! -f "$VM_PATH/disk.qcow2" ]; then
            qemu-img create -f qcow2 -b "$BASE_IMG" -F qcow2 "$VM_PATH/disk.qcow2" 10G
        fi

        local ip_last=1
        [ "$vm" = "vm-b" ] && ip_last=2

        cat > "$VM_PATH/user-data" << EOF
#cloud-config
hostname: $vm
manage_etc_hosts: true
users:
  - name: cnuas
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    lock_passwd: false
    plain_text_passwd: cnuas
packages:
  - build-essential
  - rdma-core
  - libibverbs-dev
  - ibverbs-utils
  - perftest
  - librdmacm-dev
  - ethtool
  - net-tools
  - pciutils
runcmd:
  - ip addr add 10.0.0.${ip_last}/24 dev enp0s4 || true
  - ip link set enp0s4 up || true
  - echo "Cnuas VM $vm ready"
EOF

        cat > "$VM_PATH/meta-data" << EOF
instance-id: $vm
local-hostname: $vm
EOF

        cloud-localds "$VM_PATH/seed.img" "$VM_PATH/user-data" "$VM_PATH/meta-data"

        echo "[✓] VM '$vm' image created"
    done
}

step_5_start_switch() {
    echo ""
    echo "=== Step 5: Start Switch Daemon ==="

    rm -rf "$RUN_DIR" && mkdir -p "$RUN_DIR"

    "$REPO_ROOT/src/cnuasswitch/switch/build/cnuas-vswitchd" \
        --run-dir "$RUN_DIR" \
        --foreground \
        --log-level info &
    SWITCH_PID=$!

    sleep 1
    if [ ! -S "$RUN_DIR/mgmt.sock" ]; then
        echo "ERROR: Switch failed to start"
        exit 1
    fi

    echo "[✓] Switch daemon running (PID $SWITCH_PID)"
    echo "    Sockets: $RUN_DIR/port_*.sock"
    echo ""
    echo "    To test CLI: cnuas-cli --socket $RUN_DIR/mgmt.sock port status"
}

step_6_boot_vms() {
    echo ""
    echo "=== Step 6: Boot VMs ==="
    echo ""
    echo "Open TWO separate terminals and run:"
    echo ""
    echo "--- Terminal 1 (VM A) ---"
    echo "$REPO_ROOT/qemu/build/qemu-system-x86_64 \\"
    echo "    -machine q35,accel=kvm -cpu host -m 4G -smp 2 \\"
    echo "    -drive file=$VM_DIR/vm-a/disk.qcow2,format=qcow2,if=virtio \\"
    echo "    -drive file=$VM_DIR/vm-a/seed.img,format=raw,if=virtio \\"
    echo "    -netdev user,id=mgmt,hostfwd=tcp::2222-:22 \\"
    echo "    -device virtio-net-pci,netdev=mgmt \\"
    echo "    -device cnuas-vnic,socket_path=$RUN_DIR/port_0.sock \\"
    echo "    -nographic"
    echo ""
    echo "--- Terminal 2 (VM B) ---"
    echo "$REPO_ROOT/qemu/build/qemu-system-x86_64 \\"
    echo "    -machine q35,accel=kvm -cpu host -m 4G -smp 2 \\"
    echo "    -drive file=$VM_DIR/vm-b/disk.qcow2,format=qcow2,if=virtio \\"
    echo "    -drive file=$VM_DIR/vm-b/seed.img,format=raw,if=virtio \\"
    echo "    -netdev user,id=mgmt,hostfwd=tcp::2223-:22 \\"
    echo "    -device virtio-net-pci,netdev=mgmt \\"
    echo "    -device cnuas-vnic,socket_path=$RUN_DIR/port_1.sock \\"
    echo "    -nographic"
    echo ""
    echo "Login: cnuas / cnuas"
    echo "SSH:   ssh -p 2222 cnuas@localhost (VM A)"
    echo "       ssh -p 2223 cnuas@localhost (VM B)"
}

step_7_test_instructions() {
    echo ""
    echo "=== Step 7: Inside the VMs - Test RDMA ==="
    echo ""
    echo "After both VMs boot and cloud-init completes (~2-3 min):"
    echo ""
    echo "--- 7a. Verify Cnuas vNIC is detected ---"
    echo "  lspci -d 1b36:0015"
    echo "  # Should show: XX:XX.X Network controller: Device 1b36:0015"
    echo ""
    echo "--- 7b. Load kernel modules ---"
    echo "  # Copy modules to VMs (from host):"
    echo "  scp -P 2222 $REPO_ROOT/src/cnuasnic/kernel/cnuas_net.ko cnuas@localhost:~/"
    echo "  scp -P 2222 $REPO_ROOT/src/cnuasnic/kernel/cnuas_ib.ko cnuas@localhost:~/"
    echo ""
    echo "  # Inside VM:"
    echo "  sudo insmod cnuas_net.ko"
    echo "  sudo insmod cnuas_ib.ko"
    echo "  ip link show        # Should show cnuas0 interface"
    echo "  ibv_devinfo          # Should show cnuas_ib0 device"
    echo ""
    echo "--- 7c. Configure IP (if not done by cloud-init) ---"
    echo "  # VM A:"
    echo "  sudo ip addr add 10.0.0.1/24 dev cnuas0"
    echo "  sudo ip link set cnuas0 up"
    echo ""
    echo "  # VM B:"
    echo "  sudo ip addr add 10.0.0.2/24 dev cnuas0"
    echo "  sudo ip link set cnuas0 up"
    echo ""
    echo "--- 7d. Test basic connectivity ---"
    echo "  # From VM A:"
    echo "  ping 10.0.0.2"
    echo ""
    echo "--- 7e. Test RDMA (ibv_rc_pingpong) ---"
    echo "  # VM A (server):"
    echo "  ibv_rc_pingpong -d cnuas_ib0 -g 0"
    echo ""
    echo "  # VM B (client):"
    echo "  ibv_rc_pingpong -d cnuas_ib0 -g 0 10.0.0.1"
    echo ""
    echo "--- 7f. Test bandwidth ---"
    echo "  # VM A: ib_send_bw -d cnuas_ib0 --report_gbits"
    echo "  # VM B: ib_send_bw -d cnuas_ib0 --report_gbits 10.0.0.1"
    echo ""
    echo "--- 7g. Monitor from host ---"
    echo "  cnuas-cli --socket $RUN_DIR/mgmt.sock port status"
    echo "  cnuas-cli --socket $RUN_DIR/mgmt.sock telemetry show"
    echo "  # WebUI: http://localhost:3000"
}

step_8_build_drivers() {
    echo ""
    echo "=== Step 8: Build Kernel Modules ==="
    echo ""
    echo "The drivers must be built against the VM's running kernel."
    echo "Option A: Build inside the VM after boot:"
    echo "  cd /tmp && git clone <repo_url>"
    echo "  cd cnuas/src/cnuasnic/kernel"
    echo "  make KDIR=/lib/modules/\$(uname -r)/build"
    echo ""
    echo "Option B: Cross-build on host with matching headers:"
    echo "  make KDIR=/path/to/linux-headers-\$(VM_KERNEL_VERSION)"
    echo ""
    echo "Note: Our out-of-tree modules target kernel 6.12."
    echo "Ubuntu 24.04 ships kernel ~6.8. If APIs differ,"
    echo "build inside the VM against its installed headers."
}

main() {
    echo "Pre-flight checks..."
    check_kvm
    check_deps

    step_1_build_switch
    step_2_test_switch
    step_3_build_qemu
    step_4_create_vms
    step_5_start_switch
    step_6_boot_vms
    step_7_test_instructions
    step_8_build_drivers

    echo ""
    echo "=============================================="
    echo " Setup complete!"
    echo "=============================================="
    echo ""
    echo "Switch PID: $SWITCH_PID"
    echo "Kill switch: kill $SWITCH_PID"
    echo "Clean up:    rm -rf $RUN_DIR $VM_DIR"
    echo ""
}

main "$@"
