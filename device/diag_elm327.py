#!/usr/bin/env python3
"""READ-ONLY Tundra diagnostic — pins down why safety is stuck at elm327.

Runs while openpilot is UP (does NOT stop op, does NOT touch the relay, no reboot,
no truck restart). Prints ~30 lines. Nothing is written or transmitted.

Run on the comma:
  cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python /data/diag_elm327.py

Why: panda only leaves elm327 when card.py sets ControlsReady, which happens only when
CP.passive is False. For the Tundra passive reduces to:
    passive = (not OpenpilotEnabledToggle) or dashcamOnly or (CC is None)
This dumps exactly those, plus the live CarParams, the device's Tundra gear wiring, and
whether the real gear msg 0x3BF is in the DBC. One read ends the guessing.
"""
import os, subprocess, glob

def hr(t): print("\n== " + t + " " + "="*(40-len(t)))

OP = "/data/openpilot"

# ---------- 1. params that decide passive/elm327 ----------
hr("params (decide passive -> elm327)")
try:
    from openpilot.common.params import Params
    p = Params()
    tog = p.get_bool("OpenpilotEnabledToggle")
    print(f"OpenpilotEnabledToggle = {tog}   <- if False, passive=True -> STUCK ELM327")
    print(f"FirmwareQueryDone      = {p.get_bool('FirmwareQueryDone')}")
    print(f"ControlsReady          = {p.get_bool('ControlsReady')}   <- stays False while elm327")
    print(f"ObdMultiplexingEnabled = {p.get_bool('ObdMultiplexingEnabled')}")
    cp_raw = p.get("CarParams") or p.get("CarParamsPersistent")
except Exception as e:
    print("params read failed:", e); cp_raw = None

# ---------- 2. live CarParams ----------
hr("CarParams (live)")
if cp_raw:
    try:
        from openpilot.cereal import car
        CP = car.CarParams.from_bytes(cp_raw)
        print(f"carFingerprint   = {CP.carFingerprint}")
        print(f"brand            = {CP.brand}   (car_recognized = brand!='mock')")
        print(f"dashcamOnly      = {CP.dashcamOnly}   <- if True -> passive -> ELM327")
        print(f"passive          = {CP.passive}   <- THE gate. True => stuck elm327")
        print(f"fuzzyFingerprint = {CP.fuzzyFingerprint}")
        print(f"secOcRequired    = {CP.secOcRequired}   secOcKeyAvailable = {CP.secOcKeyAvailable}")
        sc = CP.safetyConfigs[0]
        print(f"safetyConfig[0]  = model {sc.safetyModel} param {sc.safetyParam}  (stored intent)")
    except Exception as e:
        print("CarParams decode failed:", e)
else:
    print("no CarParams stored (op may not have fingerprinted yet)")

# ---------- 2b. LIVE panda safety model + startup events (the real elm327 truth) ----------
hr("LIVE panda safety + onroad events")
try:
    from openpilot.cereal import messaging
    import time as _t
    sm = messaging.SubMaster(['pandaStates', 'onroadEvents', 'carParams'])
    t0 = _t.time()
    while _t.time() - t0 < 3.0:
        sm.update(100)
        if sm.updated['pandaStates'] or sm.updated['onroadEvents']:
            pass
    ps = sm['pandaStates']
    if ps and len(ps):
        print("panda[0].safetyModel =", ps[0].safetyModel, "   (want 'toyota'; 'elm327' = NOT switched)")
        print("panda[0].controlsAllowed =", ps[0].controlsAllowed)
    else:
        print("no pandaStates yet")
    evs = sm['onroadEvents']
    names = [str(e.name) for e in evs] if evs else []
    print("onroadEvents =", names or "(none)")
    for key in ("dashcamMode","startupNoControl","carUnrecognized","selfdriveInitializing","startupNoSecOcKey"):
        if any(key in n for n in names):
            print(f"   -> {key} PRESENT")
    # live CarParams (authoritative passive/dashcam gate) straight off the wire
    try:
        cpm = sm['carParams']
        print(f"carParams.passive      = {cpm.passive}   <- THE gate (True => stuck elm327)")
        print(f"carParams.dashcamOnly  = {cpm.dashcamOnly}")
        print(f"carParams.carFingerprint = {cpm.carFingerprint}")
        print(f"carParams.safetyConfigs0 = {cpm.safetyConfigs[0].safetyModel}")
    except Exception as e:
        print("carParams msg read failed:", e)
except Exception as e:
    print("messaging read failed:", e)

# ---------- 3. device's Tundra gear wiring ----------
hr("device gear wiring")
vals = os.path.join(OP, "opendbc/car/toyota/values.py")
cs   = os.path.join(OP, "opendbc/car/toyota/carstate.py")
for tag, path, pat in [("values.py TUNDRA", vals, "TUNDRA"),
                       ("carstate gear",   cs,   "gear\\|GEAR\\|shifter_values")]:
    r = subprocess.run(["grep","-n",pat,path], capture_output=True, text=True)
    print(f"--- {tag} ---")
    print(r.stdout.strip()[:900] or "(none)")

# ---------- 4. is the REAL gear msg 0x3BF (959) in the generated DBC? ----------
hr("generated DBC gear/angle messages")
try:
    from opendbc import get_generated_dbcs
    dbc = get_generated_dbcs()["toyota_secoc_pt_generated"]
    import re
    for addr, name in re.findall(r'BO_ (\d+) (\w+):', dbc):
        a = int(addr)
        if a in (959, 956, 295, 37, 0x25) or name in ("GEAR_PACKET","GEAR_PACKET_HYBRID","TUNDRA_GEAR","STEER_ANGLE_SENSOR"):
            print(f"  0x{a:03X} ({a:>4})  {name}")
    print("  TUNDRA_GEAR present:", "TUNDRA_GEAR" in dbc)
    print("  SIGNER_RESPONSE present:", "SIGNER_RESPONSE" in dbc)
except Exception as e:
    print("dbc introspection failed:", e)

# ---------- 5. recent swaglog: safety-set / startup / tracebacks ----------
hr("swaglog tail (safety / startup / errors)")
logs = sorted(glob.glob("/data/log/swaglog*") + glob.glob("/tmp/openpilot/log/swaglog*"),
              key=lambda f: os.path.getmtime(f))[-3:]
pats = ["setting safety model","Finished FW query","Waiting for params",
        "ControlsReady","car_fingerprint","fingerprinted","Traceback",
        "startupNoControl","dashcamMode","carUnrecognized","selfdrived.initialized"]
hits=[]
for lf in logs:
    try:
        raw = subprocess.run(["strings",lf], capture_output=True, text=True).stdout
        for line in raw.splitlines():
            if any(k in line for k in pats):
                hits.append(line.strip()[:160])
    except Exception:
        pass
for h in hits[-18:]:
    print(" ", h)
if not hits:
    print("  (no matching log lines — check process liveness below)")

# ---------- 6. are card / selfdrived actually running? ----------
hr("process liveness")
ps = subprocess.run(["ps","-ef"], capture_output=True, text=True).stdout
for proc in ["card","selfdrived","controlsd","pandad"]:
    alive = any(proc in l and "grep" not in l for l in ps.splitlines())
    print(f"  {proc:12s} {'RUNNING' if alive else 'NOT RUNNING'}")

print("\n== VERDICT HINT " + "="*24)
print("If OpenpilotEnabledToggle=False  -> turn ON 'Enable openpilot' in comma settings (no flash needed).")
print("elif dashcamOnly=True            -> interface patch not active / cached CP; re-check install.")
print("elif passive=False & still elm327-> card not reaching controls_update (see process liveness / Traceback).")
print("Gear: if TUNDRA_GEAR not in DBC or carstate reads GEAR_PACKET -> apply the 0x3BF gear fix.")
