#!/usr/bin/env python3
"""Phase 0 — read the Tundra EPS software + calibration IDs over the comma panda.

Read-only UDS (service 0x22) to the EPS (tx 0x7A1 / rx 0x7A9) over the harness the
comma4 is already on. Prints every DID that answers, hex + ASCII, so we can compare the
EPS software number to 8965F3401200 / 8965F3402200 and the cal to 8A3113405000 and decide
reuse-vs-re-resolve of the resident. Sends nothing but diagnostic reads. Run PARKED.

On the comma4 (SSH):
    tmux kill-server 2>/dev/null; sudo pkill -f manager 2>/dev/null; sudo pkill -f pandad 2>/dev/null
    sleep 2
    cd /data/openpilot && python read_eps_swid.py            # default bus 0
    #   if nothing answers, try another bus:  python read_eps_swid.py 1   (then 2)
Re-enable openpilot afterward by rebooting the device.
"""
import sys, time
from panda import Panda

TX, RX = 0x7A1, 0x7A9
BUS = int(sys.argv[1]) if len(sys.argv) > 1 else 0

# DIDs that carry software / part / calibration identifiers on Toyota ECUs.
DIDS = {
    0xF180: "boot software id",       0xF181: "app software id",
    0xF182: "app data id",            0xF187: "mfr spare part number",
    0xF188: "ECU software number",    0xF189: "ECU software version",
    0xF18A: "system supplier id",     0xF18C: "ECU serial / cal",
    0xF191: "ECU hardware number",    0xF194: "supplier sw version",
    0xF195: "supplier sw version 2",  0xF100: "toyota id 0xF100",
}

def rx_frames():
    out = []
    for m in p.can_recv():
        addr = m[0]; dat = bytes(m[-2]); bus = m[-1]
        out.append((addr, dat, bus))
    return out

def isotp_read(did, timeout=1.0):
    p.can_clear(0xFFFF)
    req = bytes([0x03, 0x22, (did >> 8) & 0xFF, did & 0xFF, 0, 0, 0, 0])
    p.can_send(TX, req, BUS)
    data = b""; expected = None; t = time.time()
    while time.time() - t < timeout:
        for addr, b, bus in rx_frames():
            if bus != BUS or addr != RX or len(b) < 1:
                continue
            pci = b[0] >> 4
            if pci == 0:                                   # single frame
                ln = b[0] & 0x0F
                return b[1:1 + ln]
            elif pci == 1:                                 # first frame
                expected = ((b[0] & 0x0F) << 8) | b[1]
                data = b[2:8]
                p.can_send(TX, bytes([0x30, 0x00, 0x00, 0, 0, 0, 0, 0]), BUS)  # flow control CTS
            elif pci == 2:                                 # consecutive frame
                data += b[1:8]
                if expected is not None and len(data) >= expected:
                    return data[:expected]
        time.sleep(0.004)
    return data or None

p = Panda()
print(f"panda {p.get_serial()[0]}  bus={BUS}  tx=0x{TX:X} rx=0x{RX:X}")
p.set_safety_mode(Panda.SAFETY_ALLOUTPUT)     # parked diagnostic; read-only UDS below
try: p.set_heartbeat_disabled()
except Exception: pass
time.sleep(0.2)

print("=== EPS identifiers ===")
got = False
for did, name in DIDS.items():
    r = isotp_read(did)
    if not r:
        continue
    if r[0] == 0x7F:                                       # negative response
        continue
    if len(r) >= 3 and r[0] == 0x62 and (r[1] << 8 | r[2]) == did:
        payload = r[3:]
        ascii_ = "".join(chr(c) if 32 <= c < 127 else "." for c in payload)
        print(f"  0x{did:04X} {name:<24} {payload.hex()}  |{ascii_}|")
        got = True
if not got:
    print(f"  (no DID answered on bus {BUS} — try `python read_eps_swid.py 1` then `2`)")
print("=== done — reboot the device to restore openpilot ===")
