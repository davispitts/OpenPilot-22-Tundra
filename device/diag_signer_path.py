#!/usr/bin/env python3
"""READ-ONLY signer-path diagnostic — why are no signed 0x2E4/0x131 on the bus?

Watches the oracle request/response IDs (0x777 / 0x7A9) and the steering addrs per bus,
reads live onroadEvents + controlsAllowed, over ~4s. No tx, nothing written.

Run on the comma (forced-zero build active):
  cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python /data/diag_signer_path.py

Decision tree:
- 0x777 SENT (src>=128) but NO 0x7A9 received  -> resident not live/not responding (re-boot-race).
- NO 0x777 sent at all                          -> panda tx-safety is BLOCKING 0x777 (not whitelisted
                                                    in toyota.h) OR signer not issuing requests.
- 0x777 sent AND 0x7A9 received but no signed 0x2E4/0x131 -> pipeline/parse bug (decode path).
"""
import time
from collections import defaultdict
from openpilot.cereal import messaging

WATCH = {0x777: "ORACLE_REQ", 0x7A9: "SIGNER_RESPONSE", 0x2E4: "STEERING_LKA",
         0x131: "STEERING_LTA_2", 0x191: "STEERING_LTA"}

counts = defaultdict(int)
sm = messaging.SubMaster(['can', 'onroadEvents', 'pandaStates'])
t0 = time.time()
while time.time() - t0 < 4.0:
    sm.update(50)
    if sm.updated['can']:
        for m in sm['can']:
            if m.address in WATCH:
                counts[(m.src, m.address)] += 1

print(f"{'src':>4} {'addr':>6}  {'name':<16} {'count':>6}  {'~Hz':>6}   note")
for (src, addr), n in sorted(counts.items()):
    sent = "SENT(tx)" if src >= 128 else f"rx bus{src}"
    print(f"{src:>4} 0x{addr:03X}  {WATCH[addr]:<16} {n:>6}  {n/4.0:>6.1f}   {sent}")
if not counts:
    print("  (no oracle/steer frames seen at all)")

seen = {a for (_s, a) in counts}
req_sent = any(s >= 128 and a == 0x777 for (s, a) in counts)
resp_rx  = any(a == 0x7A9 for (_s, a) in counts)
signed_out = any(s >= 128 and a in (0x2E4, 0x131) for (s, a) in counts)
print("\n--- verdict ---")
print(f"0x777 oracle requests SENT by op : {req_sent}")
print(f"0x7A9 responses RECEIVED          : {resp_rx}")
print(f"signed 0x2E4/0x131 SENT by op     : {signed_out}")
if not req_sent:
    print(">>> op is NOT sending 0x777. Either panda tx-safety blocks it (0x777 not in toyota.h")
    print("    whitelist) or the signer isn't issuing requests. THIS is the likely root.")
elif req_sent and not resp_rx:
    print(">>> requests go out but NO response -> resident not live/responding. Re-boot-race.")
elif resp_rx and not signed_out:
    print(">>> round-trip works but no signed frame published -> pipeline/parse bug.")
else:
    print(">>> signed frames ARE going out; look elsewhere (freshness/accept).")

# live events + panda
try:
    sm.update(200)
    evs = [str(e.name) for e in sm['onroadEvents']] if sm['onroadEvents'] else []
    print("\nonroadEvents =", evs or "(none)")
    ps = sm['pandaStates']
    if ps and len(ps):
        print("safetyModel =", ps[0].safetyModel, " controlsAllowed =", ps[0].controlsAllowed)
except Exception as e:
    print("events read failed:", e)
