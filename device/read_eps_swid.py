#!/usr/bin/env python3
"""Phase 0 (v3) — app-software identification DIDs + OBD Mode 09 on the Toyota EPS.

EPS on bus 0; extended session works but standard mfr DIDs are out-of-range. Try the
boot/app software identification DIDs (F180-F183), re-read the serial (F18C), and OBD
Mode 09 (VIN/CALID/CVN) which is openpilot's other Toyota fingerprint path. ELM327, read-only.
"""
import sys, time
from panda import Panda

TX, RX = 0x7A1, 0x7A9
BUS = int(sys.argv[1]) if len(sys.argv) > 1 else 0
NRC = {0x11:"serviceNotSupported",0x12:"subFuncNotSupported",0x22:"conditionsNotCorrect",
       0x31:"requestOutOfRange",0x33:"securityAccessDenied",0x7F:"notSupportedInSession"}

def iso_req(p, payload, timeout=1.0):
    frame = bytes([len(payload)]) + payload
    frame = frame + b"\x00" * (8 - len(frame))
    p.can_clear(0xFFFF)
    p.can_send(TX, frame, BUS)
    data = b""; expected = None; t = time.time()
    while time.time() - t < timeout:
        for m in p.can_recv():
            if m[-1] != BUS or m[0] != RX:
                continue
            b = bytes(m[-2])
            if not b:
                continue
            k = b[0] >> 4
            if k == 0:
                return b[1:1 + (b[0] & 0x0F)]
            if k == 1:
                expected = ((b[0] & 0x0F) << 8) | b[1]; data = b[2:8]
                p.can_send(TX, bytes([0x30, 0, 0, 0, 0, 0, 0, 0]), BUS)
            elif k == 2:
                data += b[1:8]
                if expected and len(data) >= expected:
                    return data[:expected]
        time.sleep(0.003)
    return data or None

def show(tag, r):
    if not r:
        print(f"  {tag:<24} (no response)"); return
    asc = "".join(chr(c) if 32 <= c < 127 else "." for c in r)
    note = f"  <neg {NRC.get(r[2], hex(r[2]))}>" if len(r) >= 3 and r[0] == 0x7F else ""
    print(f"  {tag:<24} {bytes(r).hex()} |{asc}|{note}")

p = Panda(); p.set_safety_mode(3); time.sleep(0.3)   # ELM327
print(f"EPS bus {BUS}  (ELM327)")
show("extended session 1003", iso_req(p, b"\x10\x03")); time.sleep(0.1)
for did in (0xF180, 0xF181, 0xF182, 0xF183, 0xF18C, 0xF192, 0xF194, 0xF1F0):
    show(f"22 {did:04X}", iso_req(p, bytes([0x22, (did >> 8) & 0xFF, did & 0xFF])))
# OBD Mode 09 (vehicle info): 02=VIN, 04=CALID, 06=CVN, 08/0A
for pid in (0x02, 0x04, 0x06, 0x0A):
    show(f"09 {pid:02X} (OBD)", iso_req(p, bytes([0x09, pid])))
print("=== done ===")
