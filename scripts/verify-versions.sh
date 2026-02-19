#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

EXPECTED_LINUX_TAG="v6.19"
EXPECTED_QEMU_TAG="cnuas-v0.1.0"

echo "=== Cnuas Submodule Version Check ==="
echo ""

check_submodule() {
    local name=$1
    local path=$2
    local expected_tag=$3

    if [ ! -d "$REPO_ROOT/$path/.git" ] && [ ! -f "$REPO_ROOT/$path/.git" ]; then
        echo "[✗] $name: submodule not initialized"
        echo "    Run: git submodule update --init $path"
        return 1
    fi

    cd "$REPO_ROOT/$path"
    local current_sha
    current_sha=$(git rev-parse HEAD)
    local current_short
    current_short=$(git rev-parse --short HEAD)

    local expected_sha
    expected_sha=$(git rev-list -n 1 "$expected_tag" 2>/dev/null || echo "TAG_NOT_FOUND")

    if [ "$expected_sha" = "TAG_NOT_FOUND" ]; then
        echo "[?] $name: tag $expected_tag not found in submodule"
        echo "    Current: $current_short"
        return 1
    fi

    if [ "$current_sha" = "$expected_sha" ]; then
        echo "[✓] $name: at $expected_tag ($current_short)"
    else
        echo "[✗] $name: MISMATCH"
        echo "    Expected: $expected_tag ($(echo $expected_sha | cut -c1-7))"
        echo "    Current:  $current_short"
        echo "    Fix: cd $path && git checkout $expected_tag"
        return 1
    fi
}

cd "$REPO_ROOT"

ok=0
check_submodule "Linux" "linux" "$EXPECTED_LINUX_TAG" || ok=1
check_submodule "QEMU"  "qemu"  "$EXPECTED_QEMU_TAG"  || ok=1

echo ""
if [ $ok -eq 0 ]; then
    echo "All submodules at expected versions."
else
    echo "Submodule version mismatch - see fixes above."
    exit 1
fi
