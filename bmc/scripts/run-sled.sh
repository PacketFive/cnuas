#!/usr/bin/env bash
# Brings up a compute sled's BMC and couples it to the blade it manages.
#
#   ./bmc/scripts/run-sled.sh            start the sled BMC and the power bridge
#   ./bmc/scripts/run-sled.sh --stop     stop whatever this script started
#   ./bmc/scripts/run-sled.sh --reflash  start, discarding the sled's flash first
#
# The blade is deliberately not started here. On a real sled the host is off
# until the BMC turns it on, and that is the whole point of this pair: the BMC
# drives POWER_OUT, the bridge sees it on the QEMU GPIO model over QMP, and the
# blade comes up. Starting the blade from the script would hide the seam being
# demonstrated.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN_DIR="${ROOT}/build/run"
# The flash image to boot. A cnuas-sled image built from meta-cnuas is
# preferred, because that is the machine this script is really about: it names
# the power-control lines and runs x86-power-control against them. The stock
# image is the fallback, and works because the lines are on group I, which no
# aspeed peripheral claims.
GOLDEN_MTD="${GOLDEN_MTD:-}"
if [[ -z "${GOLDEN_MTD}" ]]; then
    for candidate in \
        "${ROOT}/build/openbmc/obmc-phosphor-image-cnuas-sled.static.mtd" \
        "${ROOT}/build/openbmc/boot.mtd"; do
        [[ -f "${candidate}" ]] && { GOLDEN_MTD="${candidate}"; break; }
    done
fi
GOLDEN_MTD="${GOLDEN_MTD:-${ROOT}/build/openbmc/boot.mtd}"

QEMU="${QEMU:-${ROOT}/qemu/build-arm/qemu-system-arm}"

SLED="${SLED:-sled0}"
BLADE="${BLADE:-vm-a}"
# Extra arguments the bridge passes to `cnuas-tools vm up`, e.g. BLADE_ARGS="--ssh-port 2224".
BLADE_ARGS="${BLADE_ARGS:-}"

CONSOLE_PORT="${CONSOLE_PORT:-4441}"
HTTPS_PORT="${HTTPS_PORT:-2444}"
SSH_PORT="${SSH_PORT:-2223}"
# RMCP+, so that ipmitool -I lanplus reaches the BMC from the host.
IPMI_PORT="${IPMI_PORT:-6231}"
# obmc-console-ssh, which is Serial over LAN: ssh in and get the blade console.
SOL_PORT="${SOL_PORT:-2200}"

SLED_MTD="${RUN_DIR}/${SLED}.mtd"
QMP_SOCK="${RUN_DIR}/${SLED}-qmp.sock"
SOL_SOCK="${RUN_DIR}/${SLED}-sol.sock"
BMC_PID="${RUN_DIR}/${SLED}-qemu.pid"
BRIDGE_PID="${RUN_DIR}/${SLED}-bridge.pid"

# Line offsets on gpiochip0 matching the gpio-line-names in
# aspeed-bmc-cnuas-sled.dts. Group A is 0, so group I starts at 64. Group I is
# chosen because nothing else on an aspeed board claims those pins, so the same
# offsets work on the stock image this script boots today.
POWER_OUT_LINE=64
RESET_OUT_LINE=65
PWROK_LINE=66
POST_LINE=67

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
    stop_pid_file "${BRIDGE_PID}"
    stop_pid_file "${BMC_PID}"
    rm -f "${QMP_SOCK}" "${SOL_SOCK}"
}

REFLASH=0
if [[ "${1:-}" == "--reflash" ]]; then
    REFLASH=1
    shift
fi

if [[ "${1:-}" == "--stop" ]]; then
    stop_all
    echo "stopped"
    exit 0
fi

[[ -x "${QEMU}" ]] || { echo "not executable: ${QEMU}" >&2; exit 1; }
[[ -f "${GOLDEN_MTD}" ]] || {
    echo "missing ${GOLDEN_MTD}; build or fetch the OpenBMC image first" >&2
    exit 1
}

# cnuas-tools carries the bridge. Prefer it on PATH; fall back to the Poetry
# environment in tools/ so a source checkout works with no install step.
if command -v cnuas-tools >/dev/null 2>&1; then
    CNUAS_TOOLS=(cnuas-tools)
elif command -v poetry >/dev/null 2>&1; then
    CNUAS_TOOLS=(poetry --directory "${ROOT}/tools" run cnuas-tools)
else
    echo "neither cnuas-tools nor poetry found; cannot start the power bridge" >&2
    exit 1
fi

stop_all
mkdir -p "${RUN_DIR}"

# Each BMC needs its own flash. Writing the shared golden image would let one
# machine's persisted settings leak into every other sled, and two QEMUs on one
# raw mtd file corrupt it outright.
#
# The copy is refreshed whenever it did not come from the golden image now on
# disk, because otherwise a rebuilt image is silently ignored and the sled
# boots last week's firmware with this week's expectations. Comparing
# timestamps is not enough: QEMU writes to the copy while it runs, so the copy
# is almost always newer than its own source. A stamp recording which golden
# image the copy was made from is the only reliable test. Pass --reflash to
# discard the sled's persisted settings without rebuilding anything.
stamp_file="${SLED_MTD}.from"
stamp="$(stat -c '%Y:%s' "${GOLDEN_MTD}")"
if [[ ! -f "${SLED_MTD}" ]] ||
   [[ "${REFLASH}" == "1" ]] ||
   [[ "$(cat "${stamp_file}" 2>/dev/null)" != "${stamp}" ]]; then
    cp "${GOLDEN_MTD}" "${SLED_MTD}"
    printf '%s\n' "${stamp}" > "${stamp_file}"
fi
size="$(stat -c %s "${SLED_MTD}")"
[[ "${size}" -eq $((64 * 1024 * 1024)) ]] || {
    echo "${SLED_MTD} is ${size} bytes; the ast2600 mtd drive needs exactly 64 MiB" >&2
    exit 1
}

# Serial ordering on ast2600-evb: index 0 is UART5, the BMC's own console.
# Index 1 is UART1, which on a sled carries the host's console; it is offered
# here as a UNIX socket so the blade's serial port can be bridged onto it.
#
# The QMP monitor is what makes this machine a sled rather than an island: the
# power bridge reaches the GPIO model through it.
export RUN_DIR SLED QEMU SLED_MTD HTTPS_PORT SSH_PORT IPMI_PORT SOL_PORT CONSOLE_PORT QMP_SOCK SOL_SOCK BMC_PID
setsid --fork bash -c '
    echo $$ > "${BMC_PID}"
    exec "${QEMU}" -m 1024 -M ast2600-evb -nographic \
        -drive "file=${SLED_MTD},format=raw,if=mtd" \
        -netdev "user,id=u3,hostfwd=tcp::${HTTPS_PORT}-:443,hostfwd=tcp::${SSH_PORT}-:22,hostfwd=udp::${IPMI_PORT}-:623,hostfwd=tcp::${SOL_PORT}-:2200" \
        -net nic -net nic -net nic -net nic,netdev=u3 \
        -serial "telnet:127.0.0.1:${CONSOLE_PORT},server,nowait" \
        -serial "unix:${SOL_SOCK},server=on,wait=off" \
        -qmp "unix:${QMP_SOCK},server=on,wait=off" \
        -display none > "${RUN_DIR}/${SLED}-qemu.log" 2>&1
' 

for _ in $(seq 1 60); do
    [[ -S "${QMP_SOCK}" ]] && break
    sleep 0.5
done
[[ -S "${QMP_SOCK}" ]] || {
    echo "the QMP monitor never appeared at ${QMP_SOCK}; see ${RUN_DIR}/${SLED}-qemu.log" >&2
    exit 1
}

# The bridge can start before the BMC has booted: the pins exist from machine
# creation, and until firmware drives them nothing happens.
export BRIDGE_PID BLADE QMP_SOCK RUN_DIR SLED
BRIDGE_CMD=("${CNUAS_TOOLS[@]}" --verbose sledbmc bridge --qmp "${QMP_SOCK}" --vm "${BLADE}")
# Serial over LAN: the blade's console goes to the BMC's host UART, which is
# UART1 there, so obmc-console publishes it rather than it ending in a file.
BRIDGE_CMD+=(--blade-arg --sol-socket --blade-arg "${SOL_SOCK}")
for arg in ${BLADE_ARGS}; do
    BRIDGE_CMD+=(--blade-arg "${arg}")
done
setsid --fork bash -c '
    echo $$ > "${BRIDGE_PID}"
    exec "$@" > "${RUN_DIR}/${SLED}-bridge.log" 2>&1
' _ "${BRIDGE_CMD[@]}"

cat <<EOF
compute sled ${SLED} starting, managing blade ${BLADE}

  bmc image      ${GOLDEN_MTD}
  bmc log        ${RUN_DIR}/${SLED}-qemu.log
  bridge log     ${RUN_DIR}/${SLED}-bridge.log
  bmc console    telnet 127.0.0.1 ${CONSOLE_PORT}   (root / 0penBmc)
  redfish        https://127.0.0.1:${HTTPS_PORT}
  ipmi           udp 127.0.0.1:${IPMI_PORT}   (ipmitool -I lanplus -p ${IPMI_PORT})
  host console   ssh -p ${SOL_PORT} root@127.0.0.1   (SOL; leave with ~.)
  host serial    ${SOL_SOCK}
  qmp monitor    ${QMP_SOCK}   (held by the bridge; QEMU serves one client)

The BMC takes a couple of minutes to come up. On a cnuas-sled image the
firmware does the rest: x86-power-control owns the lines, so power the blade
from Redfish and never touch a pin by hand.

  curl -sk -u root:0penBmc -X POST -H 'Content-Type: application/json' \\
      -d '{"ResetType":"On"}' \\
      https://127.0.0.1:${HTTPS_PORT}/redfish/v1/Systems/system/Actions/ComputerSystem.Reset

ResetType On, ForceOff and ForceRestart all work. Read the result back from
https://127.0.0.1:${HTTPS_PORT}/redfish/v1/Systems/system.

IPMI drives the same state machine. OpenBMC only offers cipher suite 17, so
-C 17 is required:

  ipmitool -I lanplus -H 127.0.0.1 -p ${IPMI_PORT} -U root -P 0penBmc -C 17 chassis power status

status, on, off, soft and reset all work. off is the hard hold, soft is the
short press.

On a stock image, which has no x86-power-control and no line names, drive the
pins by hand instead. They are active low, so 0 is a press, and the aspeed GPIO
controller keeps driving a line after gpioset exits, so every press needs an
explicit release:

  gpioset -m time -s 1 gpiochip0 ${POWER_OUT_LINE}=0; gpioset gpiochip0 ${POWER_OUT_LINE}=1   # short press: power on
  gpioget gpiochip0 ${PWROK_LINE}                      # PS_PWROK, 1 once the blade runs
  gpioget gpiochip0 ${POST_LINE}                       # POST_COMPLETE, 0 when posted
  gpioset -m time -s 1 gpiochip0 ${RESET_OUT_LINE}=0; gpioset gpiochip0 ${RESET_OUT_LINE}=1   # pulse reset
  gpioset -m time -s 1 gpiochip0 ${POWER_OUT_LINE}=0; gpioset gpiochip0 ${POWER_OUT_LINE}=1   # short press again: graceful off
  gpioset -m time -s 6 gpiochip0 ${POWER_OUT_LINE}=0; gpioset gpiochip0 ${POWER_OUT_LINE}=1   # hold: hard off

Watch the bridge react with: tail -f ${RUN_DIR}/${SLED}-bridge.log

Stop everything with: ${BASH_SOURCE[0]} --stop
EOF
