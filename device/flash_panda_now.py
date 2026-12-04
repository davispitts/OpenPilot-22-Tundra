#!/usr/bin/env python3
"""Detached: definitively check/flash the panda from board/obj and report.

The 0x777 whitelist only takes effect if the panda is actually running our rebuilt fw.
pandad SHOULD auto-flash (up_to_date() compares the binary signature), but this proves it:
it stops op (so it can open the panda), compares the RUNNING signature to our built
board/obj/panda_h7.bin.signed, flashes if they differ, verifies, logs, and reboots.

Run detached (stopping op drops SSH; it reboots at the end to restore it):
  sudo nohup /usr/local/venv/bin/python /data/flash_panda_now.py >/dev/null 2>&1 & disown
Then wait ~90s, reconnect, and:  cat /data/flash_out.txt
"""
import os, sys, time, subprocess, hashlib

LOG = "/data/flash_out.txt"
FN = "/data/openpilot/panda/board/obj/panda_h7.bin.signed"


def log(m):
    with open(LOG, "a") as f:
        f.write(m + "\n")


open(LOG, "w").write(f"=== panda flash check {time.strftime('%H:%M:%S')} ===\n")
os.environ["PYTHONPATH"] = "/data/openpilot"
sys.path.insert(0, "/data/openpilot")

# stop openpilot so we can own the panda
subprocess.run("sudo pkill -f pandad; tmux kill-session -t comma 2>/dev/null; pkill -f manager",
               shell=True)
time.sleep(6)

try:
    from panda import Panda
    exp = open(FN, "rb").read()[-128:]
    log(f"binary: {FN}")
    log(f"binary sig (last16B hex): {exp[:16].hex()}  len={os.path.getsize(FN)}")
    p = Panda()
    log(f"panda type={p.get_type()!r}  bootstub={p.bootstub}  version={p.get_version()!r}")
    cur = p.get_signature()
    log(f"running sig (first16B hex): {cur[:16].hex()}")
    utd = (cur == exp)
    log(f"up_to_date BEFORE: {utd}  <- False means panda was NOT running our 0x777 fw")
    if not utd:
        log("FLASHING our rebuilt fw ...")
        p.flash(fn=FN)
        log("flash done, reconnecting")
        p.close(); time.sleep(2)
        p = Panda()
        cur2 = p.get_signature()
        log(f"up_to_date AFTER: {cur2 == exp}  version={p.get_version()!r}")
    p.close()
except Exception as e:
    log(f"ERROR: {type(e).__name__}: {e}")

log("=== rebooting to restore op/ssh (forced-zero stays active) ===")
subprocess.run("sudo reboot", shell=True)
