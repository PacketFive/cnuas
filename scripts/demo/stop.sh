#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Stop everything scripts/demo/start.sh started.
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN="${CNUAS_RUN_DIR:-$ROOT/.demo-run}"

for name in rackui sleds shelfd vswitchd cnuaslinkd; do
	f="$RUN/$name.pid"
	[ -f "$f" ] || continue
	pid="$(cat "$f")"
	if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
		kill "$pid" 2>/dev/null || true
		sleep 1
		kill -9 "$pid" 2>/dev/null || true
		echo "stopped $name (pid $pid)"
	fi
	rm -f "$f"
done
