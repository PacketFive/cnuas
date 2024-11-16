#!/bin/sh
set -e
mkdir -p /var/run/cnuas
systemctl daemon-reload || true
echo "cnuas-switch installed. Start with: systemctl start cnuas-vswitchd"
