#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Bring up the Cnuas demonstration on this host.
#
# Starts the ORv3 power shelf on its RS-485 segment and the Rack UI that
# reads it, then waits until both answer before reporting success. Safe to
# run repeatedly; anything already running is stopped first.
#
#   ./scripts/demo/start.sh [--port 8500] [--racks 2]
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UI_PORT="${CNUAS_UI_PORT:-8500}"
SHELF_PORT="${CNUAS_SHELF_PORT:-3485}"
SHELF_CONTROL_PORT="${CNUAS_SHELF_CONTROL_PORT:-3486}"
# Charge at which a rack running on batteries is shut down.
SHED_SOC="${CNUAS_SHED_SOC:-70}"
# Pack capacity. A shelf can be populated with different packs, and hold-up
# time follows from this and the load, so it is set explicitly here rather
# than left to the model's default.
BBU_CAPACITY_AH="${CNUAS_BBU_CAPACITY_AH:-0.35}"
RACKS="${CNUAS_RACK_COUNT:-2}"
RUN="${CNUAS_RUN_DIR:-$ROOT/.demo-run}"

while [ $# -gt 0 ]; do
	case "$1" in
	--port)  UI_PORT="$2"; shift 2 ;;
	--racks) RACKS="$2"; shift 2 ;;
	--shelf-port) SHELF_PORT="$2"; shift 2 ;;
	-h|--help)
		sed -n '4,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
		exit 0 ;;
	*) echo "unknown option $1" >&2; exit 2 ;;
	esac
done

mkdir -p "$RUN"

stop_pidfile() {
	local f="$RUN/$1.pid" pid
	[ -f "$f" ] || return 0
	pid="$(cat "$f")"
	if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
		kill "$pid" 2>/dev/null || true
		sleep 1
		kill -9 "$pid" 2>/dev/null || true
	fi
	rm -f "$f"
}

wait_for_port() {
	local port="$1" name="$2" tries=40
	while [ "$tries" -gt 0 ]; do
		if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
			exec 3>&- 3<&-
			return 0
		fi
		sleep 0.25
		tries=$((tries - 1))
	done
	echo "$name did not come up on port $port" >&2
	return 1
}

stop_pidfile rackui
stop_pidfile shelfd

# --- ORv3 power shelf ------------------------------------------------------
#
# The load tracks this machine's CPU utilisation, so the watts the shelf
# reports move with the work actually running on the sleds.

SHELFD="$ROOT/bmc/firmware/orv3/build/orv3_shelfd"
if [ ! -x "$SHELFD" ]; then
	make -C "$ROOT/bmc/firmware/orv3" shelfd
fi

"$SHELFD" --port "$SHELF_PORT" --racks "$RACKS" --track-host-load \
	--control-port "$SHELF_CONTROL_PORT" --shed-soc "$SHED_SOC" \
	--bbu-capacity-ah "$BBU_CAPACITY_AH" \
	> "$RUN/shelfd.log" 2>&1 &
echo $! > "$RUN/shelfd.pid"
wait_for_port "$SHELF_PORT" "ORv3 power shelf"

# --- Fabric daemons --------------------------------------------------------
#
# The control plane reports a component as down when its management socket
# is absent, so both daemons run before the Rack UI is asked for health.

RUN_DIR_CNUAS="${CNUAS_SOCKET_DIR:-$RUN/cnuas}"
RUN_DIR_LINK="${CNUAS_LINK_SOCKET_DIR:-$RUN/cnuaslink}"
mkdir -p "$RUN_DIR_CNUAS" "$RUN_DIR_LINK"

VSWITCHD="$ROOT/src/cnuasswitch/switch/build/cnuas-vswitchd"
if [ -x "$VSWITCHD" ]; then
	"$VSWITCHD" --run-dir "$RUN_DIR_CNUAS" --personality hybrid \
		--foreground > "$RUN/vswitchd.log" 2>&1 &
	echo $! > "$RUN/vswitchd.pid"
else
	echo "note: cnuas-vswitchd not built, switch will report down" >&2
fi

LINKD="$ROOT/src/cnuaslink/switch/cnuasgpu-link-switchd"
if [ -x "$LINKD" ]; then
	"$LINKD" --run-dir "$RUN_DIR_LINK" --foreground \
		> "$RUN/cnuaslinkd.log" 2>&1 &
	echo $! > "$RUN/cnuaslinkd.pid"
else
	echo "note: cnuasgpu-link-switchd not built, fabric will report down" >&2
fi
sleep 1

# Fabric ports report their link down until something is plugged in, so
# attach endpoints to make the switch show a populated fabric.
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"

if [ -f "$ROOT/scripts/demo/attach_sleds.py" ]; then
	"$PY" "$ROOT/scripts/demo/attach_sleds.py" \
		--run-dir "$RUN_DIR_CNUAS" --ports 8 \
		> "$RUN/sleds.log" 2>&1 &
	echo $! > "$RUN/sleds.pid"
	sleep 1
fi

# --- Rack UI ---------------------------------------------------------------

CNUAS_RACK_COUNT="$RACKS" CNUAS_SHELF_PORT="$SHELF_PORT" \
CNUAS_SHELF_CONTROL_PORT="$SHELF_CONTROL_PORT" \
CNUAS_SMI="${CNUAS_SMI:-$ROOT/src/cnuasgpu/tools/cnuassmi/cnuassmi}" \
CNUAS_HOST_ARENA_MB="${CNUAS_HOST_ARENA_MB:-65536}" \
CNUAS_SWITCH_SOCKET="$RUN_DIR_CNUAS/mgmt.sock" \
CNUAS_CNUASLINK_SOCKET="$RUN_DIR_LINK/mgmt.sock" \
PYTHONPATH="$ROOT:$ROOT/facility/src:$ROOT/control/src:${PYTHONPATH:-}" \
	"$PY" -m uvicorn rackui.server:app \
	--host 0.0.0.0 --port "$UI_PORT" --log-level warning \
	> "$RUN/rackui.log" 2>&1 &
echo $! > "$RUN/rackui.pid"
wait_for_port "$UI_PORT" "Rack UI"

printf '\n'
printf 'ORv3 power shelf   RS-485 segment on TCP %s, %s rack(s)\n' \
	"$SHELF_PORT" "$RACKS"
printf 'Shelf control      TCP %s, scripts/demo/shelfctl.py\n' \
	"$SHELF_CONTROL_PORT"
printf 'Rack UI            http://%s:%s\n' "$(hostname)" "$UI_PORT"
printf 'REST API           http://%s:%s/api/rack\n' "$(hostname)" "$UI_PORT"
printf 'Logs               %s\n' "$RUN"
printf '\nFor the CLI, export these in the shell you demonstrate from:\n'
printf '  export CNUAS_SWITCH_SOCKET=%s/mgmt.sock\n' "$RUN_DIR_CNUAS"
printf '  export CNUAS_CNUASLINK_SOCKET=%s/mgmt.sock\n' "$RUN_DIR_LINK"
printf '  export PATH=%s/src/cnuasgpu/tools/cnuassmi:$PATH\n' "$ROOT"
printf '\nStop with scripts/demo/stop.sh\n'
