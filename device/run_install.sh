#!/bin/bash
# Detached installer runner. Arg: dryrun (default) | full.
# Frees the panda (drops ssh tunnel), runs the installer into /data/install_out.txt,
# then reboots so openpilot/SSH return. Reconnect and cat the file.
OUT=/data/install_out.txt
MODE="${1:-dryrun}"
exec >"$OUT" 2>&1
echo "=== install run (UTC $(date -u +%H:%M:%S)) mode=$MODE ==="
sudo pkill -f pandad 2>/dev/null
tmux kill-session -t comma 2>/dev/null
pkill -f manager 2>/dev/null
sleep 5
cd /data/openpilot
timeout 200 python /data/install_signer_comma.py "$MODE" || echo "(errored or timed out)"
echo "=== complete — rebooting to restore openpilot/SSH ==="
sync; sleep 2
sudo reboot
