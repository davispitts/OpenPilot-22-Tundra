#!/usr/bin/env python3
"""READ-ONLY panda relay/harness/fault dump — why is tx rejected (src 0xC0)?

The panda rejects ALL tx when relay_malfunction is set. This reads the live pandaState to
pin the cause: latched faults, harness detection (notConnected/flipped => relay can't be
driven), tx-blocked count, rx-check validity, and bus-0 error state. No tx, nothing written.

Run (op up):  cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python /data/diag_panda_state.py
"""
import time
from openpilot.cereal import messaging

HARNESS = {0: "notConnected", 1: "normal", 2: "flipped"}
sm = messaging.SubMaster(['pandaStates'])
t0 = time.time()
while time.time() - t0 < 2.0:
    sm.update(100)

ps = sm['pandaStates']
if not ps or not len(ps):
    print("no pandaStates"); raise SystemExit
for i, p in enumerate(ps):
    print(f"--- panda[{i}]  type={p.pandaType} ---")
    print(f"safetyModel      = {p.safetyModel}  param={p.safetyParam}")
    print(f"controlsAllowed  = {p.controlsAllowed}")
    print(f"harnessStatus    = {HARNESS.get(int(p.harnessStatus), p.harnessStatus)}   <- flipped/notConnected => relay path wrong")
    print(f"ignitionLine     = {p.ignitionLine}   ignitionCan={p.ignitionCan}")
    print(f"faultStatus      = {p.faultStatus}")
    try:
        print(f"faults           = {[str(f) for f in p.faults]}   <- relayMalfunction here = latched, blocks ALL tx")
    except Exception as e:
        print("faults read err:", e)
    print(f"safetyRxChecksInvalid = {p.safetyRxChecksInvalid}")
    print(f"safetyRxInvalid  = {p.safetyRxInvalid}   safetyTxBlocked={p.safetyTxBlocked}  <- tx the safety model dropped")
    print(f"rxBufferOverflow = {p.rxBufferOverflow}  txBufferOverflow={p.txBufferOverflow}  spiErrorCount={p.spiErrorCount}")
    for b in (0, 1, 2):
        cs = getattr(p, f"canState{b}")
        print(f"  can{b}: busOff={cs.busOff} busOffCnt={cs.busOffCnt} errWarn={cs.errorWarning} "
              f"errPassive={cs.errorPassive} rxErr={cs.receiveErrorCnt} txErr={cs.transmitErrorCnt} "
              f"lastErr={cs.lastError}")
print("\nKEY: relayMalfunction in faults => panda blocks every tx (why 0x191/0x777 came back 0xC0=rejected).")
print("     harnessStatus flipped/notConnected => the comma relay can't isolate the FRC on this install.")
