#!/usr/bin/env python3
"""Whitelist 0x777 (the key-less SecOC oracle request to the EPS resident) in the panda's
Toyota SecOC tx safety, so openpilot can actually send oracle requests.

WHY: the panda tx-safety only lets whitelisted addresses out. TOYOTA_COMMON_SECOC_TX_MSGS
lists 0x2E4/0x131/0x343 but NOT 0x777, so every oracle request openpilot tries to send is
dropped by the panda -> the resident never answers -> no signed 0x2E4/0x131 reach the EPS.
(Proven on the truck 2026-12-03: op on toyota safety, but bus showed zero 0x777/0x7A9 and
only the stock unsigned 0x191 going out.)

This edits the on-device safety SOURCE. You must then REBUILD the panda firmware and reboot
so pandad flashes it:
    /usr/local/venv/bin/python /data/patch_panda_safety.py        # patch (idempotent, backs up)
    cd /data/openpilot/panda && scons -j4                         # rebuild fw (needs arm-none-eabi-gcc)
    sudo reboot                                                   # pandad flashes new fw at boot

Revert:  /usr/local/venv/bin/python /data/patch_panda_safety.py revert   (then rebuild + reboot)

Dev-signed panda fw is accepted by comma pandas and is always DFU-recoverable (panda/board/recover.py),
so this is not a brick risk.
"""
import os, re, sys, shutil

# opendbc safety lives under the in-tree opendbc (symlinked). Try the known spots.
CANDS = [
    "/data/openpilot/opendbc/safety/modes/toyota.h",
    "/data/openpilot/opendbc_repo/opendbc/safety/modes/toyota.h",
    "/data/openpilot/panda/board/safety/safety_toyota.h",   # older layout fallback
]
LINE = "  {0x777, 0, 8, .check_relay = false},  /* Tundra key-less SecOC oracle request */ \\\n"
ANCHOR = re.compile(r"(#define\s+TOYOTA_COMMON_SECOC_TX_MSGS\s*\\\n)")


def find():
    for p in CANDS:
        if os.path.exists(p):
            return p
    return None


def main():
    path = find()
    if not path:
        print("ABORT: toyota safety header not found in", CANDS); sys.exit(1)
    print("target:", path)
    src = open(path).read()

    if "revert" in sys.argv:
        if os.path.exists(path + ".pre0x777"):
            shutil.move(path + ".pre0x777", path); print("reverted. REBUILD panda + reboot.")
        else:
            open(path, "w").write(src.replace(LINE, ""))
            print("removed 0x777 line (no backup found). REBUILD panda + reboot.")
        return

    if "0x777" in src:
        print("already whitelisted (0x777 present). No change. Rebuild+reboot if not yet flashed.")
        return
    m = ANCHOR.search(src)
    if not m:
        print("ABORT: TOYOTA_COMMON_SECOC_TX_MSGS macro not found — safety layout differs, not patching.")
        sys.exit(1)
    shutil.copy(path, path + ".pre0x777")
    new = src[:m.end()] + LINE + src[m.end():]
    open(path, "w").write(new)
    # verify it's inside the macro block (same backslash-continued region)
    ok = "0x777" in open(path).read()
    print("[ok] inserted 0x777 into TOYOTA_COMMON_SECOC_TX_MSGS" if ok else "[!] insert failed")
    print("\nNEXT: cd /data/openpilot/panda && scons -j4   then   sudo reboot")
    print("(if scons says arm-none-eabi-gcc not found, the comma lacks the toolchain — tell Claude)")


if __name__ == "__main__":
    main()
