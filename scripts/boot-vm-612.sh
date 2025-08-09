#!/bin/bash
set -euo pipefail

LINUX_DIR=${LINUX_DIR:-$(realpath "$(dirname "$0")/../linux")}
QEMU_BIN=${QEMU_BIN:-$(realpath "$(dirname "$0")/../qemu/build/qemu-system-x86_64")}
RUN_DIR=${RUN_DIR:-/tmp/cnuas-e2e}
VM_DIR=${VM_DIR:-/tmp/cnuas-vms}
VM_NAME=${1:-vm-a}
PORT=${2:-0}

SSH_PORT=$((2222 + PORT))

# CNUAS_CNUASGPU_COUNT controls how many CnuasGPU devices to attach to
# this VM. Defaults to 0 (no CnuasGPU). Each VM allocates from a
# dedicated gpu_id range (PORT * 8 + 1 .. PORT * 8 + N) so values
# stay unique across VMs.
CNUASGPU_COUNT=${CNUAS_CNUASGPU_COUNT:-0}
CNUASGPU_ARGS=""
CNUASGPU_BASE_ID=$((PORT * 8 + 1))
for ((i=0; i<CNUASGPU_COUNT; i++)); do
    CNUASGPU_ARGS="$CNUASGPU_ARGS -device cnuasgpu,gpu_id=$((CNUASGPU_BASE_ID + i))"
done

if [ ! -f "$LINUX_DIR/arch/x86/boot/bzImage" ]; then
    echo "ERROR: bzImage not found. Build kernel first:"
    echo "  cd $LINUX_DIR && make -j\$(nproc)"
    exit 1
fi

if [ ! -d "/tmp/modules-6.12/lib/modules/6.12.0" ]; then
    echo "ERROR: Modules not found at /tmp/modules-6.12. Run:"
    echo "  cd $LINUX_DIR && make modules_install INSTALL_MOD_PATH=/tmp/modules-6.12"
    exit 1
fi

echo "Booting $VM_NAME with kernel 6.12..."
echo "  bzImage: $LINUX_DIR/arch/x86/boot/bzImage"
echo "  Modules: /tmp/modules-6.12/lib/modules/6.12.0"
echo "  vNIC:    $RUN_DIR/port_$PORT.sock"
echo "  SSH:     ssh -p $SSH_PORT cnuas@localhost"
if [ "$CNUASGPU_COUNT" -gt 0 ]; then
    echo "  CnuasGPUs:  $CNUASGPU_COUNT (gpu_id $CNUASGPU_BASE_ID..$((CNUASGPU_BASE_ID + CNUASGPU_COUNT - 1)))"
fi

exec sg kvm -c "$QEMU_BIN \
    -machine q35,accel=kvm -cpu host -m 4G -smp 2 \
    -kernel $LINUX_DIR/arch/x86/boot/bzImage \
    -append 'root=/dev/vda1 console=ttyS0 nokaslr' \
    -drive file=$VM_DIR/$VM_NAME/disk.qcow2,format=qcow2,if=virtio \
    -drive file=$VM_DIR/$VM_NAME/seed.img,format=raw,if=virtio \
    -netdev user,id=mgmt,hostfwd=tcp::$SSH_PORT-:22 \
    -device virtio-net-pci,netdev=mgmt \
    -device cnuas-vnic,socket_path=$RUN_DIR/port_$PORT.sock \
    $CNUASGPU_ARGS \
    -display none -daemonize \
    -serial file:$VM_DIR/$VM_NAME/console.log"
