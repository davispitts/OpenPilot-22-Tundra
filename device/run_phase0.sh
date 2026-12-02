#!/bin/bash
# Detached Phase 0 runner: frees the panda (drops the ssh.comma.ai tunnel), sniffs + reads
# EPS IDs on all buses into /data/eps_swid_out.txt, then reboots so openpilot/SSH return.
OUT=/data/eps_swid_out.txt
exec >"$OUT" 2>&1
echo "=== Phase 0 run (UTC $(date -u +%H:%M:%S)) ==="
sudo pkill -f pandad 2>/dev/null
tmux kill-session -t comma 2>/dev/null
pkill -f manager 2>/dev/null
sleep 5
cd /data/openpilot
timeout 150 python /data/read_eps_swid.py || echo "(runner timed out or errored)"
echo "=== complete — rebooting to restore openpilot/SSH ==="
sync; sleep 2
sudo reboot
