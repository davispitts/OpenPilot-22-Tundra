#!/usr/bin/env python3
"""Phase 0 — map the EPS bus + read Tundra EPS software/cal IDs via the comma panda.

This build's panda exposes no SAFETY_* class attributes, so we use the stable integer
safety-mode numbers directly: 0=SILENT, 3=ELM327, 17=ALLOUTPUT. The passive sniff needs
no mode (RX always works); the UDS read needs a TX-permissive mode (try ALLOUTPUT, else
ELM327). Read-only (service 0x22). Run parked, engine on.
"""
import sys, time, collections
from panda import Panda

TX, RX = 0x7A1, 0x7A9
SILENT, ELM327, ALLOUTPUT = 0, 3, 17
DIDS = {0xF187: "mfr spare part#", 0xF188: "ECU software#", 0xF189: "ECU sw version",
        0xF18C: "serial/cal", 0xF191: "hardware#", 0xF194: "supplier sw ver",
        0xF195: "supplier sw ver2", 0xF190: "VIN"}
WATCH = {0x00F: "SECOC_SYNC", 0x2E4: "STEERING_LKA", 0x131: "STEERING_LTA_2", 0x7A9: "EPS_UDS_resp"}

def try_mode(p, mode, name):
    try:
        p.set_safety_mode(mode); time.sleep(0.25)
        sm = None
        try: sm = p.health().get("safety_mode")
        except Exception: pass
        ok = (sm is None or sm == mode)
        print(f"  safety_mode -> {name}({mode})  health={sm}  {'ok' if ok else 'DID NOT TAKE'}")
        return ok
    except Exception as e:
        print(f"  safety_mode {name}({mode}) failed: {e}")
        return False

def sniff(p, bus, dur=2.0):
    p.can_clear(0xFFFF)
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
try: print("panda", p.get_serial()[0], "| health:", {k: p.health().get(k) for k in ("safety_mode","car_harness_status") if isinstance(p.health(), dict)})
except Exception: print("panda", p.get_serial()[0])

# ---- 1) passive sniff (no TX) ----
try_mode(p, SILENT, "SILENT")
buses = [int(sys.argv[1])] if len(sys.argv) > 1 else [0, 1, 2]
bus_traffic = {}
for bus in buses:
    seen = sniff(p, bus); bus_traffic[bus] = seen
    print(f"\n===== BUS {bus} (sniff) =====")
    if seen:
        print("  traffic: " + ", ".join(f"0x{a:X}x{n}" for a, n in seen.most_common(14)))
        for a, name in WATCH.items():
            if a in seen:
                print(f"  * {name} (0x{a:X}) PRESENT x{seen[a]}")
    else:
        print("  (no traffic)")

# ---- 2) UDS read (needs TX-permissive mode) ----
print("\n----- enabling TX for UDS -----")
tx_ok = try_mode(p, ALLOUTPUT, "ALLOUTPUT") or try_mode(p, ELM327, "ELM327")
if not tx_ok:
    print("  !! could not enable a TX mode; UDS read will likely be blocked")
for bus in buses:
    print(f"\n===== BUS {bus} (UDS 0x7A1->0x7A9) =====")
    got = False
    for did, name in DIDS.items():
        r = isotp_read(p, bus, did)
        if r and len(r) >= 3 and r[0] == 0x62:
            payload = r[3:]; asc = "".join(chr(c) if 32 <= c < 127 else "." for c in payload)
            print(f"  0x{did:04X} {name:<16} {payload.hex()} |{asc}|"); got = True
        elif r and r[0] == 0x7F:
            print(f"  0x{did:04X} {name:<16} negative response {bytes(r).hex()}"); got = True
    if not got:
        print("  (no response)")
print("\n=== done ===")
