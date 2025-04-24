#!/usr/bin/env bash
# Brings up the rack management controller against the emulated power shelf.
#
#   ./bmc/scripts/run-rmc.sh            start Renode and the BMC, then stop
#   ./bmc/scripts/run-rmc.sh --stop     stop whatever this script started
#   ./bmc/scripts/run-rmc.sh --reflash  start, discarding the RMC's flash first
#   ./bmc/scripts/run-rmc.sh --external-shelf
#                                       attach to an RS-485 segment that is
#                                       already listening, instead of starting
#                                       Renode
#
# Order matters: Renode owns the RS-485 listener, so it has to be up before
# QEMU dials in. reconnect-ms covers the case where it is restarted underneath.
#
# --external-shelf is for running alongside the demonstration stack, where
# orv3_shelfd already serves the segment on RS485_PORT and carries the fault
# injection control channel. It gives every connection its own request stream,
# so the RMC and the Rack UI can both poll the shelf.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN_DIR="${ROOT}/build/run"
SHELF_SCRIPT="${ROOT}/bmc/renode/scripts/cnuas-orv3-power-shelf.resc"
# The flash image to boot. A cnuas-rmc image built from meta-cnuas is
# preferred, because that is the machine this script is really about: its
# device tree makes UART6 an RS-485 segment rather than a second console, and
# it ships cnuas-rackmond enabled. The stock image is the fallback, and works
# because the port is a plain tty either way, but there the console server
# holds it and rackmond has to be run by hand.
BOOT_MTD="${BOOT_MTD:-}"
if [[ -z "${BOOT_MTD}" ]]; then
    for candidate in \
        "${ROOT}/build/openbmc/obmc-phosphor-image-cnuas-rmc.static.mtd" \
        "${ROOT}/build/openbmc/boot.mtd"; do
        [[ -f "${candidate}" ]] && { BOOT_MTD="${candidate}"; break; }
    done
fi
BOOT_MTD="${BOOT_MTD:-${ROOT}/build/openbmc/boot.mtd}"

RENODE="${RENODE:-/opt/renode-portable/renode}"
QEMU="${QEMU:-${ROOT}/qemu/build-arm/qemu-system-arm}"

RS485_PORT="${RS485_PORT:-3485}"
RENODE_PORT="${RENODE_PORT:-1234}"
CONSOLE_PORT="${CONSOLE_PORT:-4440}"
HTTPS_PORT="${HTTPS_PORT:-2443}"
SSH_PORT="${SSH_PORT:-2222}"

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
    stop_pid_file "${RUN_DIR}/qemu.pid"
    stop_pid_file "${RUN_DIR}/renode.pid"
    rm -f "${RUN_DIR}/renode.fifo"
}

REFLASH=0
EXTERNAL_SHELF=0
for arg in "$@"; do
    case "${arg}" in
        --stop) stop_all; echo "stopped"; exit 0 ;;
        --reflash) REFLASH=1 ;;
        --external-shelf) EXTERNAL_SHELF=1 ;;
        *) echo "unknown argument: ${arg}" >&2; exit 1 ;;
    esac
done

tools=("${QEMU}")
[[ "${EXTERNAL_SHELF}" == "1" ]] || tools+=("${RENODE}")
for tool in "${tools[@]}"; do
    [[ -x "${tool}" ]] || { echo "not executable: ${tool}" >&2; exit 1; }
done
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

# The RMC gets its own flash rather than booting the image in build/openbmc
# directly. QEMU treats an mtd drive as writable, so booting the golden image
# in place lets the RMC's persisted settings accumulate in the artifact a
# rebuild is supposed to replace, and a second QEMU on the same raw file
# corrupts it outright.
#
# The copy is refreshed whenever it did not come from the golden image now on
# disk, because otherwise a rebuilt image is silently ignored and the RMC boots
# last week's firmware with this week's expectations. Comparing timestamps is
# not enough: QEMU writes to the copy while it runs, so the copy is almost
# always newer than its own source. A stamp recording which golden image the
# copy was made from is the only reliable test. Pass --reflash to discard the
# RMC's persisted settings without rebuilding anything.
RMC_MTD="${RUN_DIR}/rmc.mtd"
stamp_file="${RMC_MTD}.from"
stamp="$(stat -c '%Y:%s' "${BOOT_MTD}")"
if [[ ! -f "${RMC_MTD}" ]] ||
   [[ "${REFLASH}" == "1" ]] ||
   [[ "$(cat "${stamp_file}" 2>/dev/null)" != "${stamp}" ]]; then
    cp "${BOOT_MTD}" "${RMC_MTD}"
    printf '%s\n' "${stamp}" > "${stamp_file}"
fi

if [[ "${EXTERNAL_SHELF}" == "1" ]]; then
    ss -tln 2>/dev/null | grep -q ":${RS485_PORT} " || {
        echo "--external-shelf was given but nothing is listening on ${RS485_PORT}" >&2
        exit 1
    }
else

# Renode exits when stdin reaches EOF, so it is fed from a fifo held open by a
# long sleep rather than from /dev/null.
mkfifo "${RUN_DIR}/renode.fifo"
(setsid sleep 86400 > "${RUN_DIR}/renode.fifo" 2>/dev/null &)

# setsid --fork so the shelf and the BMC outlive this script and the terminal
# that ran it; each records its own pid because the intermediate process exits.
#
# cd to the repo root first: the .resc refers to the platform, firmware and
# Rs485Segment.cs plugin as @bmc/... and Renode resolves an @path against its
# own working directory, so without this the shelf silently fails to build
# whenever the script is invoked from anywhere but the repo root.
setsid --fork bash -c '
    echo $$ > "$1"
    cd "$7" || exit 1
    exec "$2" --disable-xwt --port "$3" "$4" < "$5" > "$6" 2>&1
' _ "${RUN_DIR}/renode.pid" "${RENODE}" "${RENODE_PORT}" "${SHELF_SCRIPT}" \
    "${RUN_DIR}/renode.fifo" "${RUN_DIR}/renode.log" "${ROOT}"

for _ in $(seq 1 60); do
    if ss -tln 2>/dev/null | grep -q ":${RS485_PORT} "; then
        break
    fi
    sleep 1
done
ss -tln 2>/dev/null | grep -q ":${RS485_PORT} " || {
    echo "the RS-485 segment never came up on ${RS485_PORT}; see ${RUN_DIR}/renode.log" >&2
    exit 1
}

fi

# Serial ordering on ast2600-evb: index 0 is UART5, the console. Indexes 1..4
# are UART1..UART4, UART5 is skipped because it is already the console, and
# index 5 lands on UART6, which is the RS-485 segment to the power shelf.
#
# Networking: the Minerva device tree only enables mac3, so the user network
# has to be attached to the fourth NIC. Three placeholder NICs push it there.
# reconnect-ms replaced the second-granularity reconnect in QEMU 9.2, and the
# older spelling is rejected outright by the newer builds. Ask the binary in
# hand which one it takes.
# The output is captured rather than piped into grep, because grep -q closes
# the pipe on its first match and pipefail then reports the whole pipeline as
# failed, which selects the wrong branch.
probe_out="$("${QEMU}" -chardev 'socket,id=probe,host=127.0.0.1,port=1,reconnect-ms=1000' \
    -M none -display none 2>&1 || true)"
if [[ "${probe_out}" == *"Invalid parameter 'reconnect-ms'"* ]]; then
    RECONNECT="reconnect=1"
else
    RECONNECT="reconnect-ms=1000"
fi

export RUN_DIR QEMU RMC_MTD HTTPS_PORT SSH_PORT CONSOLE_PORT RS485_PORT RECONNECT
setsid --fork bash -c '
    echo $$ > "${RUN_DIR}/qemu.pid"
    exec "${QEMU}" -m 1024 -M ast2600-evb -nographic \
        -drive "file=${RMC_MTD},format=raw,if=mtd" \
        -netdev "user,id=u3,hostfwd=tcp::${HTTPS_PORT}-:443,hostfwd=tcp::${SSH_PORT}-:22" \
        -net nic -net nic -net nic -net nic,netdev=u3 \
        -serial "telnet:127.0.0.1:${CONSOLE_PORT},server,nowait" \
        -serial null -serial null -serial null -serial null \
        -serial "tcp:127.0.0.1:${RS485_PORT},${RECONNECT}" \
        -display none > "${RUN_DIR}/qemu.log" 2>&1
'

cat <<EOF
rack management controller starting

  firmware       ${BOOT_MTD}
  flash          ${RMC_MTD}
  shelf          $([[ "${EXTERNAL_SHELF}" == "1" ]] && echo "external, already on ${RS485_PORT}" || echo "${RUN_DIR}/renode.log")
  bmc log        ${RUN_DIR}/qemu.log
  bmc console    telnet 127.0.0.1 ${CONSOLE_PORT}   (root / 0penBmc)
  redfish        https://127.0.0.1:${HTTPS_PORT}
  rs-485 segment 127.0.0.1:${RS485_PORT}

The BMC takes a couple of minutes to reach a login prompt.

On a cnuas-rmc image the firmware does the rest: cnuas-rackmond is enabled and
declares Conflicts= against the console instance for that port, so it owns the
RS-485 segment from boot and the shelf readings appear on their own.

  cnuas-rackmon status
  curl -sk -u root:0penBmc https://127.0.0.1:${HTTPS_PORT}/redfish/v1/Chassis/chassis/Sensors

On a stock image, which has neither the daemon nor a device tree that says
UART6 is not a console, displace the console server and sweep the bus by hand:

  systemctl stop obmc-console@ttyS5.service   # it would eat the shelf replies
  cnuas-rackmond --bus /dev/ttyS5 --once
  cnuas-rackmon status

Stop everything with: ${BASH_SOURCE[0]} --stop
EOF
