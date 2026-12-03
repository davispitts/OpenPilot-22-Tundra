#!/bin/bash
OUT=/data/fingerprint_out.txt
exec >"$OUT" 2>&1
echo "=== fingerprint run (UTC $(date -u +%H:%M:%S)) ==="
sudo pkill -f pandad 2>/dev/null; tmux kill-session -t comma 2>/dev/null; pkill -f manager 2>/dev/null
sleep 5
cd /data/openpilot
timeout 120 python /data/fingerprint_toyota.py || echo "(errored/timeout)"
echo "=== complete — rebooting ==="
sync; sleep 2; sudo reboot
