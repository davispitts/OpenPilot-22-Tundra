#!/usr/bin/env python3
"""Apply (or revert) the Tundra FORCED-ZERO oracle-signing openpilot build.

What it does: op goes ACTIVE for the Tundra (panda becomes sole sender of 0x2E4/0x131),
the carcontroller pins lat_active=False (zero torque, zero steer-request) and signs the
zero commands through the resident oracle. Acceptance signal = the dash: clean = EPS
accepts our MAC; LKA/LTA/PCS malfunctions = rejected (still zero motion).

Safety: built against openpilot f7db927 (release-mici). It refuses to replace any of the
three steering files unless its on-disk hash matches that exact stock version, backs up to
*.prefz, import-validates, and auto-reverts if the import fails.

Run (on the comma):  /usr/local/venv/bin/python /data/fz/install_forced_zero.py
Revert:              /usr/local/venv/bin/python /data/fz/install_forced_zero.py revert
Prereq: resident must be live (install it first); truck running, parked.
"""
import os, sys, glob, shutil, hashlib, subprocess

OP = "/data/openpilot"
TOY = os.path.join(OP, "opendbc/car/toyota")
SRC = os.path.dirname(os.path.abspath(__file__))   # /data/fz
STOCK_SHA = {                                       # f7db927 stock, first 16 of sha256
    "carcontroller.py": "99846e1e9a3780a1",
    "carstate.py":      "04292f5bd07d7ac2",
    "interface.py":     "8af0822a74fbc96a",
}
PATCHED = list(STOCK_SHA)
MODULES = ["tss3_signer.py", "tundra_oracle_signer.py"]


def sha16(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]


def find_dbc():
    # The *_generated dbc is built in-memory from this generator SOURCE at runtime
    # (opendbc get_generated_dbcs -> generate_all). So we edit the source, not a built file.
    cands = glob.glob(os.path.join(OP, "opendbc/dbc/generator/toyota/toyota_secoc_pt.dbc")) + \
            glob.glob(os.path.join(OP, "opendbc/**/generator/toyota/toyota_secoc_pt.dbc"), recursive=True)
    return cands[0] if cands else None


def revert():
    for f in PATCHED:
        b = os.path.join(TOY, f) + ".prefz"
        if os.path.exists(b):
            shutil.move(b, os.path.join(TOY, f)); print("  reverted", f)
    for f in MODULES:
        p = os.path.join(TOY, f)
        if os.path.exists(p):
            os.remove(p); print("  removed", f)
    dbc = find_dbc()
    if dbc and os.path.exists(dbc + ".prefz"):
        shutil.move(dbc + ".prefz", dbc); print("  reverted dbc")
    print("REVERTED to passive stock. Reboot to return the truck to passive/dashcam.")


def validate():
    # imports the patched steering code AND builds a CANParser for the regenerated dbc,
    # so a bad dbc edit is caught here (-> auto-revert) instead of crashing card on the truck.
    r = subprocess.run(
        ["/usr/local/venv/bin/python", "-c",
         "from opendbc.car.toyota.carcontroller import CarController;"
         "from opendbc.car.toyota.carstate import CarState;"
         "from opendbc.car.toyota.tundra_oracle_signer import PipelinedOracleSigner;"
         "s=PipelinedOracleSigner(1,120); s.step(0x2e4,b'\\0\\0\\0\\0',0);"
         "from opendbc import get_generated_dbcs;"
         "d=get_generated_dbcs()['toyota_secoc_pt_generated'];"
         "assert 'SIGNER_RESPONSE' in d, 'SIGNER_RESPONSE missing from generated dbc';"
         "assert 'TUNDRA_GEAR' in d, 'TUNDRA_GEAR (0x3BF gear) missing from generated dbc';"
         "from opendbc.can.can_define import CANDefine;"
         "cd=CANDefine('toyota_secoc_pt_generated');"
         "assert cd.dv['TUNDRA_GEAR']['GEAR'][128]=='P', 'TUNDRA_GEAR VAL map wrong';"
         "from opendbc.can.parser import CANParser;"
         "cp=CANParser('toyota_secoc_pt_generated', [('SIGNER_RESPONSE', 0)], 0);"
         "print('IMPORT_OK')"],
        cwd=OP, env={**os.environ, "PYTHONPATH": OP}, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    return ("IMPORT_OK" in out), out[-700:]


def main():
    if "revert" in sys.argv:
        revert(); return

    if not os.path.isdir(TOY):
        print("ABORT: not found:", TOY); sys.exit(1)

    # 1. stock-hash gate — never replace steering code that isn't the exact version we built on
    for f, want in STOCK_SHA.items():
        dev = os.path.join(TOY, f)
        if not os.path.exists(dev):
            print("ABORT: missing", dev); sys.exit(1)
        got = sha16(dev)
        if got != want:
            print(f"ABORT: {f} hash {got} != stock {want}. The device's opendbc is not the "
                  f"f7db927 version this build targets — NOT touching steering code. "
                  f"(If a .prefz exists, run 'revert' first.)")
            sys.exit(1)
    print("[1] stock-hash gate OK (carcontroller/carstate/interface all match f7db927)")

    # 2. backup + patched files
    for f in PATCHED:
        dev = os.path.join(TOY, f)
        if not os.path.exists(dev + ".prefz"):
            shutil.copy(dev, dev + ".prefz")
        shutil.copy(os.path.join(SRC, f), dev)
    print("[2] patched carcontroller/carstate/interface (backups: *.prefz)")

    # 3. modules
    for f in MODULES:
        shutil.copy(os.path.join(SRC, f), os.path.join(TOY, f))
    print("[3] copied signer modules")

    # 4. DBC: add SIGNER_RESPONSE (0x7A9)
    dbc = find_dbc()
    if not dbc:
        print("ABORT: generated dbc not found -> reverting"); revert(); sys.exit(1)
    body = open(dbc).read()
    if "SIGNER_RESPONSE" not in body:
        shutil.copy(dbc, dbc + ".prefz")
        open(dbc, "a").write("\n" + open(os.path.join(SRC, "signer_response.dbc")).read())
        print("[4] appended SIGNER_RESPONSE to", os.path.basename(dbc))
    else:
        print("[4] dbc already has SIGNER_RESPONSE")

    # 5. validate import; auto-revert on any failure
    ok, out = validate()
    print("[5] import validate:", out)
    if not ok:
        print(">>> VALIDATE FAILED -> auto-reverting, no changes active <<<")
        revert(); sys.exit(1)

    print("=== FORCED-ZERO BUILD STAGED OK ===")
    print("Reboot to activate: op goes ACTIVE (sole sender), signs zero cmds via the resident.")
    print("Watch the dash after reboot: CLEAN = EPS accepts our MAC; LKA/LTA/PCS malfunction = rejected.")
    print("Either way zero torque, zero motion. Revert anytime: install_forced_zero.py revert + reboot.")


if __name__ == "__main__":
    main()
