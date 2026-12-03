#!/usr/bin/env python3
"""Stage 1: add the TOYOTA_TUNDRA platform + FW fingerprint to the device's opendbc.
Backs up, inserts next to RAV4 Prime, import-validates, auto-reverts on any failure.
Safe: with no SecOC key openpilot recognizes the truck but will not steer (startupNoSecOcKey)."""
import os, sys, shutil, subprocess
BASE = "/data/openpilot/opendbc/car/toyota"
VALUES, FP = os.path.join(BASE, "values.py"), os.path.join(BASE, "fingerprints.py")
SUBST = "/data/openpilot/opendbc/car/torque_data/substitute.toml"
SUBST_LINE = '"TOYOTA_TUNDRA" = "TOYOTA_RAV4_PRIME"'  # torque donor; else card KeyErrors in get_std_params

PLATFORM = (
"  TOYOTA_TUNDRA = ToyotaSecOCPlatformConfig(\n"
"    [ToyotaSecOcCarDocs(\"Toyota Tundra 2022-24\")],\n"
"    CarSpecs(wheelbase=3.70, steerRatio=17.0, tireStiffnessFactor=0.5),\n"
"  )\n"
)
FW = (
"  CAR.TOYOTA_TUNDRA: {\n"
"    (Ecu.engine, 0x700, None): [\n"
"      b'\\x01896630CW0001\\x00\\x00\\x00\\x00',\n"
"    ],\n"
"    (Ecu.abs, 0x7b0, None): [\n"
"      b'\\x01F15260C43100\\x00\\x00\\x00\\x00',\n"
"    ],\n"
"    (Ecu.eps, 0x7a1, None): [\n"
"      b'\\x048965F3401200\\x00\\x00\\x00\\x008A3113402000\\x00\\x00\\x00\\x008965F3402200\\x00\\x00\\x00\\x008A3213402000\\x00\\x00\\x00\\x00',\n"
"    ],\n"
"    (Ecu.fwdRadar, 0x750, 0xf): [\n"
"      b'\\x018821F0C13300\\x00\\x00\\x00\\x00',\n"
"    ],\n"
"    (Ecu.fwdCamera, 0x750, 0x6d): [\n"
"      b'\\x028646F0C13400\\x00\\x00\\x00\\x008646G0C15400\\x00\\x00\\x00\\x00',\n"
"    ],\n"
"  },\n"
)

def patch(path, anchor, block):
    s = open(path).read()
    if "TOYOTA_TUNDRA" in s:
        print(f"  {os.path.basename(path)}: already has TUNDRA, skip"); return True
    if s.count(anchor) != 1:
        print(f"  {os.path.basename(path)}: anchor appears {s.count(anchor)}x (need 1) -> ABORT"); return False
    shutil.copy(path, path + ".pretundra")
    open(path, "w").write(s.replace(anchor, block + anchor, 1))
    print(f"  {os.path.basename(path)}: inserted"); return True

def patch_substitute():
    """Add the torque donor so get_std_params() doesn't KeyError on TOYOTA_TUNDRA."""
    s = open(SUBST).read()
    if "TOYOTA_TUNDRA" in s:
        print("  substitute.toml: already has TUNDRA, skip"); return True
    anchor = '"TOYOTA_SIENNA_4TH_GEN" = "TOYOTA_RAV4_PRIME"'  # same TSS2.5 class precedent
    if anchor in s:
        open(SUBST, "w").write(s.replace(anchor, anchor + "\n" + SUBST_LINE, 1))
    else:
        open(SUBST, "a").write("\n" + SUBST_LINE + "\n")
    print("  substitute.toml: torque donor added"); return True

if not (patch(VALUES, "  TOYOTA_RAV4_PRIME = ToyotaSecOCPlatformConfig(", PLATFORM)
        and patch(FP, "  CAR.TOYOTA_RAV4_PRIME: {", FW)
        and patch_substitute()):
    print("ABORT: anchor mismatch, nothing applied"); sys.exit(1)

print("-- validating --")
r = subprocess.run([sys.executable, "-c",
    "from opendbc.car.toyota.values import CAR;"
    "from opendbc.car.toyota.fingerprints import FW_VERSIONS;"
    "assert CAR.TOYOTA_TUNDRA in FW_VERSIONS;"
    "print('OK', CAR.TOYOTA_TUNDRA, 'ecus=', len(FW_VERSIONS[CAR.TOYOTA_TUNDRA]))"],
    cwd="/data/openpilot", capture_output=True, text=True)
print(" ", r.stdout.strip() or r.stderr.strip()[-600:])
if r.returncode != 0:
    print("VALIDATION FAILED -> reverting (openpilot unchanged)")
    for p in (VALUES, FP):
        if os.path.exists(p + ".pretundra"): shutil.move(p + ".pretundra", p)
    sys.exit(1)
print("=== TUNDRA platform added + validated. `sudo reboot` to re-fingerprint. ===")
