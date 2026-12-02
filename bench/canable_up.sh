#!/usr/bin/env bash
# Bring up the real CANable as can0 with CAN FD timing (for the real rack).
set -u
IFACE=can0
ARB="${1:-500000}"
DATA="${2:-2000000}"
if ! ip link show "$IFACE" >/dev/null 2>&1; then
  echo "ERROR: $IFACE not found. Check: dmesg | grep -i gs_usb ; ip link"
  exit 1
fi
sudo ip link set "$IFACE" down 2>/dev/null
sudo ip link set "$IFACE" type can bitrate "$ARB" dbitrate "$DATA" fd on
sudo ip link set "$IFACE" up
echo "=== $IFACE up (arb=$ARB data=$DATA) ==="
ip -details link show "$IFACE"
