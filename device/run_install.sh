#!/bin/bash
# Detached installer runner. Arg: dryrun (default) | bootrace-full.
# Frees the panda (drops ssh tunnel), runs the installer into /data/install_out.txt,
# then reboots so openpilot/SSH return. Reconnect and cat the file.
# PREREQS (see docs/RUNBOOK.md): truck IGNITION-ON / ENGINE OFF (engine running => the EPS
# refuses programming, conditionsNotCorrect). After launch, ~15s in it logs "BOOT RACE armed";
# then blip ignition fully OFF ~4s and back ON (no crank) to let the race catch the fresh boot.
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
