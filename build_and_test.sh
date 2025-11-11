#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"

echo "=== Cnuas Virtual Datacenter - Build & Test ==="

# Component source lives in submodules. Initialize them if needed.
if [ ! -f "$REPO_ROOT/src/cnuasswitch/switch/Makefile" ]; then
    echo "Initialising submodules..."
    cd "$REPO_ROOT"
    git submodule update --init --recursive src/cnuasgpu src/cnuaslink src/cnuasswitch src/cnuasnic
fi

echo ""
echo "[1/6] Building CnuasSwitch (RoCE/IB) daemon..."
cd "$REPO_ROOT/src/cnuasswitch/switch"
make clean
make
echo "    ✓ Build successful: src/cnuasswitch/switch/build/cnuas-vswitchd"

echo ""
echo "[2/6] Building CnuasLink switch daemon..."
cd "$REPO_ROOT/src/cnuaslink/switch"
make clean
make
echo "    ✓ Build successful: src/cnuaslink/switch/cnuasgpu-link-switchd"

echo ""
echo "[3/6] Building and testing ORV3 power-shelf firmware..."
cd "$REPO_ROOT"
python3 scripts/gen-orv3-regmap.py --check
make -C bmc/firmware/orv3 test
echo "    ✓ ORV3 PSU/BBU Modbus models pass"

echo ""
echo "[4/6] Checking Python dependencies..."
python3 -c "import pytest" 2>/dev/null || {
    echo "    Installing pytest..."
    pip3 install pytest --break-system-packages -q
}
echo "    ✓ pytest available"

echo ""
echo "[5/6] Running tests..."
cd "$REPO_ROOT"
python3 -m pytest tests/ -v --tb=short
python3 src/cnuaslink/switch/tests/test_cnuaslink_phase1.py
python3 src/cnuaslink/cli/tests/test_cli_e2e.py

echo ""
echo "[6/6] Testing the facility twin generator..."
cd "$REPO_ROOT"
python3 -c "import pxr" 2>/dev/null || {
    echo "    Installing usd-core..."
    pip3 install usd-core --break-system-packages -q
}
PYTHONPATH="$REPO_ROOT/facility/src" python3 -m pytest facility/tests -q
echo "    ✓ Campus planner, power model and USD emission pass"

echo ""
echo "=== Done ==="
