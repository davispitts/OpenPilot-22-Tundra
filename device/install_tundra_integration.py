#!/usr/bin/env python3
"""Stage the Tundra TSS2.5 oracle control integration onto the device (safe parts only).

Does the mechanical, low-risk pieces automatically and import-validates them:
  1. copies tss3_signer.py + tundra_oracle_signer.py into the device opendbc toyota dir
  2. appends SIGNER_RESPONSE (0x7A9) to the toyota_secoc_pt DBC (warns: regenerate)
  3. backs up carcontroller.py / carstate.py / car_events.py / events.py / car.capnp

It does NOT auto-edit the safety-critical code files (carcontroller/carstate/events/capnp) --
those edits are applied by hand from opendbc/tundra_integration/INTEGRATION.md, because a
wrong anchored replace in steering code is worse than a manual diff. After you apply them,
re-run with --verify to import-check.

GATE: only run this at the lot, after device/acceptance_test_zero_torque.py passes. Staging
the files changes nothing on its own (nothing imports them until you apply the code edits).

Usage:  python3 device/install_tundra_integration.py            # stage + validate modules
        python3 device/install_tundra_integration.py --verify   # import-check after manual edits
"""
import os, sys, shutil, subprocess

OPENDBC = "/data/openpilot/opendbc"
TOYOTA = os.path.join(OPENDBC, "opendbc/car/toyota")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "opendbc")
MODULES = ["tss3_signer.py", "tundra_oracle_signer.py"]
BACKUP_FILES = [
    os.path.join(TOYOTA, "carcontroller.py"),
    os.path.join(TOYOTA, "carstate.py"),
    os.path.join("/data/openpilot/openpilot/selfdrive/car", "car_events.py"),
    os.path.join("/data/openpilot/openpilot/selfdrive/selfdrived", "events.py"),
    os.path.join("/data/openpilot/opendbc", "cereal/car.capnp"),
]


def log(*a): print(*a, flush=True)


def verify():
    log("-- import-checking the integrated car code --")
    r = subprocess.run([sys.executable, "-c",
        "from opendbc.car.toyota.tundra_oracle_signer import PipelinedOracleSigner;"
        "from opendbc.car.toyota.carcontroller import CarController;"
        "from opendbc.car.toyota.carstate import CarState;"
        "print('OK imports')"],
        cwd="/data/openpilot", capture_output=True, text=True)
    log(" ", (r.stdout or r.stderr).strip()[-800:])
    return r.returncode == 0


def main():
    if "--verify" in sys.argv:
        sys.exit(0 if verify() else 1)

    if not os.path.isdir(TOYOTA):
        log(f"ABORT: {TOYOTA} not found (is opendbc in-tree at {OPENDBC}?)"); sys.exit(1)

    # 1. copy modules
    for m in MODULES:
        src = os.path.join(SRC, m)
        if not os.path.exists(src):
            log(f"ABORT: source module missing: {src}"); sys.exit(1)
        shutil.copy(src, os.path.join(TOYOTA, m))
        log(f"  copied {m} -> opendbc/car/toyota/")

    # 2. append DBC message (best-effort; regeneration is a separate build step)
    dbc_src = os.path.join(SRC, "tundra_integration", "signer_response.dbc")
    cand = [os.path.join(OPENDBC, "opendbc/dbc", n) for n in
            ("toyota_secoc_pt.dbc", "toyota_secoc_pt_generated.dbc")]
    dbc_dst = next((p for p in cand if os.path.exists(p)), None)
    if dbc_dst and os.path.exists(dbc_src):
        body = open(dbc_dst).read()
        if "SIGNER_RESPONSE" in body:
            log("  DBC: SIGNER_RESPONSE already present, skip")
        else:
            shutil.copy(dbc_dst, dbc_dst + ".pretundra")
            open(dbc_dst, "a").write("\n" + open(dbc_src).read())
            log(f"  DBC: appended SIGNER_RESPONSE -> {os.path.basename(dbc_dst)} "
                f"(REGENERATE the DBC if your build uses *_generated)")
    else:
        log("  DBC: toyota_secoc_pt dbc not found -> add signer_response.dbc by hand")

    # 3. back up the files the manual edits touch
    log("-- backing up files the manual edits touch (.pretundra) --")
    for f in BACKUP_FILES:
        if os.path.exists(f) and not os.path.exists(f + ".pretundra"):
            shutil.copy(f, f + ".pretundra"); log(f"  backed up {f}")
        elif not os.path.exists(f):
            log(f"  (not found, skip) {f}")

    # validate modules import on their own
    r = subprocess.run([sys.executable, "-c",
        "from opendbc.car.toyota.tundra_oracle_signer import PipelinedOracleSigner;"
        "s=PipelinedOracleSigner(); o,req=s.step(0x2e4,b'\\x00\\x00\\x00\\x00',0);"
        "print('OK module import, step reqs=', len(req))"],
        cwd="/data/openpilot", capture_output=True, text=True)
    log(" ", (r.stdout or r.stderr).strip()[-500:])

    log("")
    log("=== staged. NEXT (manual, from opendbc/tundra_integration/INTEGRATION.md): ===")
    log("  - car.capnp: add CarState.signerUnavailable + EventName.signerUnavailable, rebuild cereal")
    log("  - carstate.py / carcontroller.py: apply the signer wiring (sections 3 & 4)")
    log("  - car_events.py + events.py: add the signerUnavailable event (sections 5 & 6)")
    log("  Then: python3 device/install_tundra_integration.py --verify")
    log("  Revert any file: mv <file>.pretundra <file>")


if __name__ == "__main__":
    main()
