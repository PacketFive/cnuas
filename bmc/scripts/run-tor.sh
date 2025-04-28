#!/usr/bin/env bash
# Brings up the top of rack switch BMC.
#
#   ./bmc/scripts/run-tor.sh            start the switch BMC
#   ./bmc/scripts/run-tor.sh --stop     stop whatever this script started
#   ./bmc/scripts/run-tor.sh --reflash  start, discarding the BMC's flash first
#
# Unlike the other two machines this one starts alone. The RMC needs Renode up
# first because it dials into the shelf's RS-485 listener, and the sled BMC
# needs the power bridge because it drives a blade; the switch BMC's peers are
# its optics, and those are I2C targets that answer when polled rather than
# processes that have to be running beforehand.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN_DIR="${ROOT}/build/run"
# The flash image to boot. A cnuas-tor image built from meta-cnuas is
# preferred, because that is the machine this script is really about: its
# device tree carries the optics mux and names the per cage control lines. The
# stock image is the fallback and boots, but has neither, so there is nothing
# to look at beyond a login prompt.
BOOT_MTD="${BOOT_MTD:-}"
if [[ -z "${BOOT_MTD}" ]]; then
    for candidate in \
        "${ROOT}/build/openbmc/obmc-phosphor-image-cnuas-tor.static.mtd" \
        "${ROOT}/build/openbmc/boot.mtd"; do
        [[ -f "${candidate}" ]] && { BOOT_MTD="${candidate}"; break; }
    done
fi
BOOT_MTD="${BOOT_MTD:-${ROOT}/build/openbmc/boot.mtd}"

QEMU="${QEMU:-${ROOT}/qemu/build-arm/qemu-system-arm}"

CONSOLE_PORT="${CONSOLE_PORT:-4442}"
HTTPS_PORT="${HTTPS_PORT:-2445}"
SSH_PORT="${SSH_PORT:-2224}"

stop_pid_file() {
    local file="$1"
    [[ -f "${file}" ]] || return 0
    local pid
    pid="$(cat "${file}")"
    if kill -0 "${pid}" 2>/dev/null; then
        kill "${pid}"
        for _ in $(seq 1 20); do
            kill -0 "${pid}" 2>/dev/null || break
            sleep 0.5
        done
    fi
    rm -f "${file}"
}

stop_all() {
    stop_pid_file "${RUN_DIR}/tor-qemu.pid"
}

REFLASH=0
for arg in "$@"; do
    case "${arg}" in
        --stop) stop_all; echo "stopped"; exit 0 ;;
        --reflash) REFLASH=1 ;;
        *) echo "unknown argument: ${arg}" >&2; exit 1 ;;
    esac
done

[[ -x "${QEMU}" ]] || { echo "not executable: ${QEMU}" >&2; exit 1; }
[[ -f "${BOOT_MTD}" ]] || {
    echo "missing ${BOOT_MTD}; build or fetch the OpenBMC image first" >&2
    exit 1
}

# The flash image must be exactly 64 MiB or the ast2600 model rejects it.
size="$(stat -c %s "${BOOT_MTD}")"
[[ "${size}" -eq $((64 * 1024 * 1024)) ]] || {
    echo "${BOOT_MTD} is ${size} bytes; the ast2600 mtd drive needs exactly 64 MiB" >&2
    exit 1
}

stop_all
mkdir -p "${RUN_DIR}"

# The BMC gets its own flash rather than booting the image in build/openbmc
# directly, for the same reasons the other two scripts do: QEMU treats an mtd
# drive as writable, so persisted settings would accumulate in the artifact a
# rebuild is supposed to replace. The stamp records which golden image the copy
# came from, because a plain mtime comparison cannot work when QEMU keeps
# writing to the copy while it runs.
TOR_MTD="${RUN_DIR}/tor.mtd"
stamp_file="${TOR_MTD}.from"
stamp="$(stat -c '%Y:%s' "${BOOT_MTD}")"
if [[ ! -f "${TOR_MTD}" ]] ||
   [[ "${REFLASH}" == "1" ]] ||
   [[ "$(cat "${stamp_file}" 2>/dev/null)" != "${stamp}" ]]; then
    cp "${BOOT_MTD}" "${TOR_MTD}"
    printf '%s\n' "${stamp}" > "${stamp_file}"
fi

# The optics mux and the modules behind it. Without the mux the pca954x
# driver's probe fails, the eight child buses never register, and the fabric
# cages are unreachable no matter what is behind them; the device tree
# describes a mux the machine has to actually have. QEMU's own pca954x model is
# enough, because nothing here cares how the mux behaves beyond selecting a
# channel.
#
# Each cage then gets a CMIS module at 0x50, the address every optical module
# answers at, which is the reason they need the mux in the first place. The
# eight fabric modules carry serial numbers ending in their port number so a
# reading can be traced back to a cage, and the uplink module sits on bus 5,
# off the mux, matching the device tree.
#
# Modules are given deliberately unequal temperatures so a BMC sweep produces
# something other than eight identical numbers, which is the state in which a
# per-cage bug is invisible.
optics=(-device "pca9548,bus=aspeed.i2c.bus.4,address=0x70")
for port in 0 1 2 3 4 5 6 7; do
    optics+=(-device "cmis-module,bus=i2c.$((port)),address=0x50,\
serial-number=CNUAS-FAB-${port},temperature=$((34000 + port * 750))")
done
optics+=(-device "cmis-module,bus=aspeed.i2c.bus.5,address=0x50,\
part-number=CNUAS-QDD-400G-LR4,serial-number=CNUAS-UPLINK-0,temperature=41500")

# Networking: the Cnuas device trees only enable mac3, so the user network has
# to be attached to the fourth NIC. Three placeholder NICs push it there.
export RUN_DIR QEMU TOR_MTD HTTPS_PORT SSH_PORT CONSOLE_PORT
setsid --fork bash -c '
    echo $$ > "${RUN_DIR}/tor-qemu.pid"
    exec "${QEMU}" -m 1024 -M ast2600-evb -nographic \
        -drive "file=${TOR_MTD},format=raw,if=mtd" \
        "${@}" \
        -netdev "user,id=u3,hostfwd=tcp::${HTTPS_PORT}-:443,hostfwd=tcp::${SSH_PORT}-:22" \
        -net nic -net nic -net nic -net nic,netdev=u3 \
        -serial "telnet:127.0.0.1:${CONSOLE_PORT},server,nowait" \
        -display none > "${RUN_DIR}/tor-qemu.log" 2>&1
' _ "${optics[@]}"

cat <<EOF
top of rack switch BMC starting

  firmware       ${BOOT_MTD}
  flash          ${TOR_MTD}
  bmc log        ${RUN_DIR}/tor-qemu.log
  bmc console    telnet 127.0.0.1 ${CONSOLE_PORT}   (root / 0penBmc)
  redfish        https://127.0.0.1:${HTTPS_PORT}
  ssh            ssh -p ${SSH_PORT} root@127.0.0.1

The BMC takes a couple of minutes to reach a login prompt. Once it does, the
optics sideband is there to look at:

  dmesg | grep pca954x        # 8 multiplexed busses for I2C switch pca9548
  ls /sys/bus/i2c/devices/    # i2c-4 the mux's bus, then the eight it created
  gpiofind QSFP_PRESENT_0     # the per cage control lines, by port number
  gpioget \$(gpiofind QSFP_PRESENT_0)

The eight muxed busses are the rack facing cages, ports 0 to 7, and they come
up as i2c-16 to i2c-23. The uplink cage is on i2c-5, off the mux on purpose, so
a wedged fabric module cannot take the rack's uplink diagnostics down with it.
Every cage holds a CMIS module answering at 0x50, which is why the mux has to
be there at all, and stock i2c-tools read them:

  i2cdetect -y -r 16                        # 0x50 present
  i2cget -y 16 0x50 0x00                    # 0x18, QSFP-DD identifier
  i2cget -y 16 0x50 0x0e                    # temperature, 1/256 C, big endian
  i2cset -y 16 0x50 0x7f 0x00               # select page 00h
  i2cdump -y -r 128-223 16 0x50 b           # vendor, part, serial, date code
  i2cset -y 16 0x50 0x7f 0x11               # select page 11h
  i2cdump -y -r 136-176 16 0x50 b           # per lane Tx bias, Tx and Rx power

Serial numbers end in the port number and temperatures are staggered per cage,
so a reading can be traced back to the cage it came from and a sweep that
returns eight identical numbers is a bug rather than a plausible result.

Stop everything with: ${BASH_SOURCE[0]} --stop
EOF
