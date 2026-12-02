#!/bin/bash
# Phase 0 runner, detached: frees the panda (which drops the ssh.comma.ai tunnel),
# reads the EPS IDs on buses 0/1/2, saves to /data/eps_swid_out.txt, then reboots so
# openpilot + athenad + SSH come back. Reconnect afterward and cat the output file.
OUT=/data/eps_swid_out.txt
exec >"$OUT" 2>&1
echo "=== Phase 0 run (UTC $(date -u +%H:%M:%S)) ==="
sudo pkill -f pandad 2>/dev/null
tmux kill-session -t comma 2>/dev/null
pkill -f manager 2>/dev/null
sleep 5
cd /data/openpilot
for BUS in 0 1 2; do
  echo "----- bus $BUS -----"
  timeout 90 python /data/read_eps_swid.py "$BUS" || echo "(bus $BUS: timed out or errored)"
done
echo "=== Phase 0 complete — rebooting to restore openpilot/SSH ==="
sync; sleep 2
sudo reboot
