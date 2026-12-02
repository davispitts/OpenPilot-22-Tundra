#!/usr/bin/env python3
"""Phase 0 — map the EPS bus and read the Tundra EPS software/cal IDs via the comma panda.

Passive sniff (SAFETY_SILENT, no TX) of each bus first: shows which bus carries the car
traffic and whether SECOC_SYNCHRONIZATION(0x00F)/STEERING_LKA(0x2E4)/STEERING_LTA_2(0x131)
are live. Then a UDS read (SAFETY_ELM327) of the EPS (tx 0x7A1 / rx 0x7A9) for SW + cal IDs
to compare to 8965F3401200/8965F3402200 and 8A3113405000. Read-only. Run parked, engine on.
"""
import sys, time, collections
from panda import Panda

TX, RX = 0x7A1, 0x7A9
DIDS = {0xF187: "mfr spare part #", 0xF188: "ECU software #", 0xF189: "ECU sw version",
        0xF18C: "serial/cal", 0xF191: "hardware #", 0xF194: "supplier sw ver",
        0xF195: "supplier sw ver2", 0xF190: "VIN/serial"}
WATCH = {0x00F: "SECOC_SYNC", 0x2E4: "STEERING_LKA", 0x131: "STEERING_LTA_2", 0x7A9: "EPS_UDS_resp"}

def sniff(p, bus, dur=2.0):
    p.set_safety_mode(Panda.SAFETY_SILENT); p.can_clear(0xFFFF)
    seen = collections.Counter(); t = time.time()
    while time.time() - t < dur:
        for m in p.can_recv():
            if m[-1] == bus:
                seen[m[0]] += 1
    return seen

def isotp_read(p, bus, did, timeout=0.6):
    p.can_clear(0xFFFF)
    p.can_send(TX, bytes([0x03, 0x22, (did >> 8) & 0xFF, did & 0xFF, 0, 0, 0, 0]), bus)
    data = b""; expected = None; t = time.time()
    while time.time() - t < timeout:
        for m in p.can_recv():
            if m[-1] != bus or m[0] != RX:
                continue
            b = bytes(m[-2])
            if not b:
                continue
            pci = b[0] >> 4
            if pci == 0:
                return b[1:1 + (b[0] & 0x0F)]
            if pci == 1:
                expected = ((b[0] & 0x0F) << 8) | b[1]; data = b[2:8]
                p.can_send(TX, bytes([0x30, 0x00, 0x00, 0, 0, 0, 0, 0]), bus)
            elif pci == 2:
                data += b[1:8]
                if expected and len(data) >= expected:
                    return data[:expected]
        time.sleep(0.003)
    return data or None

p = Panda()
modes = [a for a in dir(Panda) if a.startswith("SAFETY_")]
print("panda", p.get_serial()[0], "| available safety modes:", ",".join(modes))
has_elm = hasattr(Panda, "SAFETY_ELM327")
buses = [int(sys.argv[1])] if len(sys.argv) > 1 else [0, 1, 2]
for bus in buses:
    print(f"\n===== BUS {bus} =====")
    seen = sniff(p, bus)
    if seen:
        print("  traffic: " + ", ".join(f"0x{a:X}x{n}" for a, n in seen.most_common(14)))
        for a, name in WATCH.items():
            if a in seen:
                print(f"  * {name} (0x{a:X}) PRESENT x{seen[a]}")
    else:
        print("  traffic: (none seen)")
    if has_elm:
        try:
            p.set_safety_mode(Panda.SAFETY_ELM327); time.sleep(0.2)
        except Exception as e:
            print("  ELM327 set failed:", e)
    else:
        print("  (no SAFETY_ELM327 in this build; UDS TX may be blocked)")
    got = False
    for did, name in DIDS.items():
        r = isotp_read(p, bus, did)
        if r and len(r) >= 3 and r[0] == 0x62:
            payload = r[3:]; asc = "".join(chr(c) if 32 <= c < 127 else "." for c in payload)
            print(f"  0x{did:04X} {name:<16} {payload.hex()} |{asc}|"); got = True
    if not got:
        print("  (no UDS 0x62 response on this bus)")
print("\n=== done ===")
