#!/usr/bin/env python3
"""Phase 0 (v2) — read the Toyota EPS part/software/cal IDs the way openpilot fingerprints.

EPS confirmed on bus 0. Enters an extended diagnostic session, then uses Toyota's KWP
part-number request (1A 88) plus standard DIDs. ELM327 safety (int 3) reaches 0x7A1.
Read-only. Run parked, engine on.
"""
import sys, time
from panda import Panda

TX, RX = 0x7A1, 0x7A9
BUS = int(sys.argv[1]) if len(sys.argv) > 1 else 0
NRC = {0x10:"generalReject",0x11:"serviceNotSupported",0x12:"subFuncNotSupported",
       0x22:"conditionsNotCorrect",0x31:"requestOutOfRange",0x33:"securityAccessDenied",
       0x7E:"serviceNotSupportedInSession",0x7F:"serviceNotSupportedInSession"}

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
        print(f"  {tag:<26} (no response)"); return
    asc = "".join(chr(c) if 32 <= c < 127 else "." for c in r)
    note = ""
    if len(r) >= 3 and r[0] == 0x7F:
        note = f"  <neg: {NRC.get(r[2], hex(r[2]))}>"
    print(f"  {tag:<26} {bytes(r).hex()} |{asc}|{note}")

p = Panda()
p.set_safety_mode(3); time.sleep(0.3)   # ELM327
print(f"EPS UDS bus {BUS}  tx=0x{TX:X} rx=0x{RX:X}  (ELM327)")
show("tester present 3E00", iso_req(p, b"\x3e\x00"))
show("TOYOTA 1A88 (default)", iso_req(p, b"\x1a\x88\x01"))
show("extended session 1003", iso_req(p, b"\x10\x03")); time.sleep(0.1)
show("tester present 3E00", iso_req(p, b"\x3e\x00"))
show("TOYOTA 1A88 (extended)", iso_req(p, b"\x1a\x88\x01"))
show("TOYOTA 1A87", iso_req(p, b"\x1a\x87"))
for did in (0xF188, 0xF195, 0xF193, 0xF18C, 0xF18A, 0xF190, 0xF1A0, 0xF100, 0xF18B, 0xF191):
    show(f"22 {did:04X}", iso_req(p, bytes([0x22, (did >> 8) & 0xFF, did & 0xFF])))
print("=== done ===")
