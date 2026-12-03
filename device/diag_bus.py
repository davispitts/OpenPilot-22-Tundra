#!/usr/bin/env python3
"""READ-ONLY bus locator — where do the stock FRC steering frames live?

Counts, per CAN bus, the check_relay steering addresses (0x2E4 STEERING_LKA,
0x131 STEERING_LTA_2, 0x191 STEERING_LTA) plus a couple of refs, over ~4s,
straight off the live 'can' stream. No tx, nothing written.

Run on the comma (op can be up):
  cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python /data/diag_bus.py

Reading it:
- If 0x2E4/0x131 appear on BUS 0 while op is active -> the FRC is NOT isolated by the
  comma relay (panda sees stock steering on the EPS bus) => relayMalfunction + contention.
- If they're only on BUS 2 -> relay is isolating; the malfunction is elsewhere.
- bus 0 = car/EPS (comma tap), bus 1 = (varies), bus 2 = camera/FRC side of the relay.
"""
import time
from collections import defaultdict
from openpilot.cereal import messaging

WATCH = {0x2E4: "STEERING_LKA", 0x131: "STEERING_LTA_2", 0x191: "STEERING_LTA",
         0x343: "ACC_CONTROL", 0x3BF: "TUNDRA_GEAR", 0x25: "STEER_ANGLE_SENSOR"}

counts = defaultdict(int)          # (bus, addr) -> n
sm = messaging.SubMaster(['can'])
t0 = time.time()
total_frames = 0
while time.time() - t0 < 4.0:
    sm.update(50)
    if sm.updated['can']:
        for m in sm['can']:
            total_frames += 1
            if m.address in WATCH:
                counts[(m.src, m.address)] += 1

print(f"sampled {total_frames} frames over ~4s\n")
print(f"{'bus':>3} {'addr':>6}  {'name':<20} {'count':>6}  {'~Hz':>6}")
for (bus, addr), n in sorted(counts.items()):
    print(f"{bus:>3} 0x{addr:03X}  {WATCH[addr]:<20} {n:>6}  {n/4.0:>6.1f}")
if not counts:
    print("  (none of the watched addrs seen — is op/pandad up and the bus live?)")

# which buses carry ANY traffic (sanity)
busno = defaultdict(int)
sm2 = messaging.SubMaster(['can']); t0 = time.time()
while time.time() - t0 < 1.0:
    sm2.update(50)
    if sm2.updated['can']:
        for m in sm2['can']:
            busno[m.src] += 1
print("\nbus traffic (1s):", {b: busno[b] for b in sorted(busno)})
print("\nKEY: 0x2E4/0x131 on bus 0 while op active = FRC not relay-isolated -> relayMalfunction root.")
