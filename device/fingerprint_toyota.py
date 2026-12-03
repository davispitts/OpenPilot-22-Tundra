#!/usr/bin/env python3
"""Collect the Toyota FW fingerprint from all ECUs over the comma panda (bus 0, ELM327).

Read-only: enters extended session and reads APPLICATION_SOFTWARE_IDENTIFICATION (22 F181,
what openpilot fingerprints on), plus KWP 1A88 and OBD 0904, from every known Toyota ECU
address. No boot race, no writes. Run parked (engine on or off). Prints the fingerprint to
paste back so we can define the Tundra platform in opendbc.
"""
import sys, time
from panda import Panda

# (name, tx, rx, subaddr)
ECUS = [
    ("engine",    0x700, 0x708, None), ("engine_e0", 0x7e0, 0x7e8, None),
    ("trans",     0x701, 0x709, None), ("trans_e1",  0x7e1, 0x7e9, None),
    ("hybrid_e2", 0x7e2, 0x7ea, None), ("hybrid_d2", 0x7d2, 0x7da, None),
    ("abs",       0x7b0, 0x7b8, None), ("abs2",      0x7d1, 0x7d9, None),
    ("eps",       0x7a1, 0x7a9, None),
    ("dsu_radar", 0x791, 0x799, None),
    ("srs",       0x780, 0x788, None), ("srs2",      0x784, 0x78c, None),
    ("sas",       0x7b3, 0x7bb, None), ("meter",     0x7c0, 0x7c8, None),
    ("fwdCamera", 0x750, 0x758, 0x6d), ("fwdRadar",  0x750, 0x758, 0x0f),
]
REQS = [("22F181", b"\x22\xf1\x81"), ("1A8801", b"\x1a\x88\x01"), ("0904", b"\x09\x04")]

def send(p, tx, data, sub):
    body = (bytes([sub]) if sub is not None else b"") + bytes([len(data)]) + data
    p.can_send(tx, body + b"\x00" * (8 - len(body)), 0)

def recv_isotp(p, rx, sub, timeout=0.6):
    data = b""; expected = None; t = time.time()
    while time.time() - t < timeout:
        for m in p.can_recv():
            if m[-1] != 0 or m[0] != rx: continue
            b = bytes(m[-2])
            if sub is not None:
                if not b or b[0] != sub: continue
                b = b[1:]
            if not b: continue
            k = b[0] >> 4
            if k == 0: return b[1:1 + (b[0] & 0x0F)]
            if k == 1:
                expected = ((b[0] & 0x0F) << 8) | b[1]; data = b[2:]
                fc = (bytes([sub]) if sub is not None else b"") + bytes([0x30, 0, 0])
                p.can_send(tx, fc + b"\x00" * (8 - len(fc)), 0)
            elif k == 2:
                data += b[1:]
                if expected and len(data) >= expected: return data[:expected]
        time.sleep(0.003)
    return data or None

def query(p, tx, rx, sub, req, to=0.7):
    p.can_clear(0xFFFF); send(p, tx, req, sub)
    t = time.time()
    while time.time() - t < to:
        r = recv_isotp(p, rx, sub, 0.4)
        if r is None: break
        if len(r) >= 1 and r[0] != 0x7F:
            return r
        if len(r) >= 3 and r[0] == 0x7F and r[2] != 0x78:
            return r
    return None

p = Panda(); p.set_safety_mode(3); time.sleep(0.3)
print("== Toyota FW fingerprint (bus 0, ELM327) ==")
for name, tx, rx, sub in ECUS:
    tag = f"{name} tx=0x{tx:X}" + (f" sub=0x{sub:02X}" if sub is not None else "")
    # enter extended session (needed for F181 on many ECUs)
    query(p, tx, rx, sub, b"\x10\x03", to=0.5)
    found = False
    for rname, req in REQS:
        r = query(p, tx, rx, sub, req)
        if r is None: continue
        if r[0] == 0x7F: continue
        asc = "".join(chr(c) if 32 <= c < 127 else "." for c in r)
        print(f"  {tag:<26} {rname}: {bytes(r).hex()}  |{asc}|"); found = True
    if not found:
        print(f"  {tag:<26} (no response)")
print("== done ==")
