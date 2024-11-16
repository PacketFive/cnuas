#!/bin/sh
set -e
systemctl stop cnuas-vswitchd 2>/dev/null || true
systemctl disable cnuas-vswitchd 2>/dev/null || true
