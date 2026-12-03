#!/bin/bash
# Detached installer runner. Arg: dryrun (default) | bootrace-full.
# Frees the panda (drops ssh tunnel), runs the installer into /data/install_out.txt,
# then reboots so openpilot/SSH return. Reconnect and cat the file.
# PREREQS (see docs/RUNBOOK.md): truck running (engine ON is fine — proven). After launch, ~15s
# in it logs "BOOT RACE armed"; catch it by RESTARTING the truck (full engine off->start so the
# EPS reboots), several tries if needed. Busy-bus timeouts are handled by the RX-drain in the
# installer; do NOT force engine-off.
OUT=/data/install_out.txt
MODE="${1:-dryrun}"
exec >"$OUT" 2>&1
PY=/usr/local/venv/bin/python
[ -x "$PY" ] || PY=python3
export PYTHONPATH=/data/openpilot:/data   # nohup shell has neither python on PATH nor PYTHONPATH
echo "=== install run (UTC $(date -u +%H:%M:%S)) mode=$MODE py=$PY ==="
sudo pkill -f pandad 2>/dev/null
tmux kill-session -t comma 2>/dev/null
pkill -f manager 2>/dev/null
sleep 5
cd /data/openpilot
timeout 200 "$PY" /data/install_signer_comma.py "$MODE" || echo "(errored or timed out)"
echo "=== complete — rebooting to restore openpilot/SSH ==="
sync; sleep 2
sudo reboot
