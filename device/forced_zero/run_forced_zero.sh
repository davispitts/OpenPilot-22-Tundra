#!/bin/bash
# Stage + apply the forced-zero build (runs while op is up; SSH stays). Reboot after to activate.
set -e
mkdir -p /data/fz; cd /data/fz
base=https://raw.githubusercontent.com/davispitts/OpenPilot-22-Tundra/main/device/forced_zero
for f in carcontroller.py carstate.py interface.py signer_response.dbc tss3_signer.py tundra_oracle_signer.py install_forced_zero.py; do
  curl -fsSL -o "$f" "$base/$f"
done
echo "--- staged, running installer ---"
/usr/local/venv/bin/python /data/fz/install_forced_zero.py
