#!/usr/bin/env python3
"""Install the RAM-resident SecOC signer on the EPS via the comma panda (bus 0, ELM327).

Port of the bench install_signer.py to the comma panda + hand-rolled ISO-TP. The EPS
application is 8965F3401200/8965F3402200 (confirmed on the truck via F181), so the bench
resident + SA secret + addresses apply unchanged.

MODES (argv[1]):
  dryrun (default) : enter sessions (10 01/03/02) + security access (27 01/02) and STOP.
                     Non-destructive: no DID writes, no RequestDownload, no RAM write.
                     Tells us if SA unlocks and whether 10 02 works on the running EPS.
  full             : dryrun steps, then upload the resident to PRAM + verify + trigger,
                     then the 0x777->0x7A9 signing probe. Needs RESIDENT_PAYLOAD (4096 B).

Run PARKED, engine on. Read/handshake only in dryrun. ELM327 int mode = 3.
"""
import sys, os, time, struct
from panda import Panda
from Crypto.Cipher import AES

MODE = sys.argv[1] if len(sys.argv) > 1 else "dryrun"
BUS = int(os.environ.get("EPS_BUS", "0"))
TX, RX = 0x7A1, 0x7A9
REQ, RESP = 0x777, 0x7A9
SECRET = b'\xf0\x5f\x36\xb7\xd7\x8c\x03\xe2\x4a\xb4\xfa\xef\x2a\x57\xd0\x44'
K201 = b'\x00' * 16; IV202 = b'\x00' * 16; PRAM = 0xFEBF0000
STATE_ADDR = 0xFEBFF9F0; STATE_SIZE = 0x24
PAYLOAD = os.environ.get("RESIDENT_PAYLOAD", "/data/tss3_8965F3401200_request_signer_payload.bin")
NRC = {0x11:"serviceNotSupported",0x12:"subFuncNotSupported",0x22:"conditionsNotCorrect",
       0x31:"requestOutOfRange",0x33:"securityAccessDenied",0x35:"invalidKey",
       0x36:"exceedAttempts",0x7E:"notSupportedInSession",0x7F:"notSupportedInSession"}

def log(*a): print(*a, flush=True)

# ---- ISO-TP over panda ----
def _rx_frames(p):
    out = []
    for m in p.can_recv():
        if m[-1] == BUS and m[0] == RX:
            out.append(bytes(m[-2]))
    return out

def isotp_send(p, data, timeout=1.0):
    if len(data) <= 7:
        p.can_send(TX, bytes([len(data)]) + data + b'\x00' * (7 - len(data)), BUS); return
    p.can_send(TX, bytes([0x10 | ((len(data) >> 8) & 0x0F), len(data) & 0xFF]) + data[:6], BUS)
    bs = stmin = 0; t = time.time()
    while time.time() - t < timeout:
        fc = [b for b in _rx_frames(p) if b and (b[0] >> 4) == 3]
        if fc:
            bs, stmin = fc[0][1], fc[0][2]; break
        time.sleep(0.001)
    idx, sn, cnt = 6, 1, 0
    delay = (stmin / 1000.0) if 0 < stmin <= 0x7F else 0.0003
    while idx < len(data):
        cf = bytes([0x20 | (sn & 0x0F)]) + data[idx:idx + 7]
        p.can_send(TX, cf + b'\x00' * (8 - len(cf)), BUS)
        idx += 7; sn = (sn + 1) & 0x0F; cnt += 1
        if bs and cnt >= bs:
            cnt = 0; t = time.time()
            while time.time() - t < timeout:
                if any(b and (b[0] >> 4) == 3 for b in _rx_frames(p)): break
                time.sleep(0.001)
        else:
            time.sleep(delay)

def isotp_recv(p, timeout=2.0):
    data = b""; expected = None; t = time.time()
    while time.time() - t < timeout:
        for b in _rx_frames(p):
            if not b: continue
            k = b[0] >> 4
            if k == 0: return b[1:1 + (b[0] & 0x0F)]
            if k == 1:
                expected = ((b[0] & 0x0F) << 8) | b[1]; data = b[2:8]
                p.can_send(TX, bytes([0x30, 0, 0, 0, 0, 0, 0, 0]), BUS)
            elif k == 2:
                data += b[1:8]
                if expected and len(data) >= expected: return data[:expected]
        time.sleep(0.002)
    return data or None

def uds(p, req, label, to=2.0, raise_on_nrc=True):
    p.can_clear(0xFFFF)
    isotp_send(p, bytes(req))
    t = time.time(); r = None
    while time.time() - t < to + 1.0:
        r = isotp_recv(p, to)
        if r and len(r) >= 3 and r[0] == 0x7F and r[2] == 0x78:
            continue
        break
    if r is None:
        log(f"  {label}: TIMEOUT")
        if raise_on_nrc: raise RuntimeError(f"{label} timeout")
        return None
    if r[0] == 0x7F:
        nm = NRC.get(r[2], hex(r[2]))
        log(f"  {label}: NRC {nm} ({bytes(r).hex()})")
        if raise_on_nrc: raise RuntimeError(f"{label} NRC {nm}")
        return r
    log(f"  {label}: ok {bytes(r).hex()}")
    return r

def boot_race(p, window=150):
    """Spam 10 03; when the EPS returns after a >300ms silence (fresh boot) fire 10 02.
    The comma + its internal panda ride through a brief ignition blip; the EPS reboots."""
    p.set_safety_mode(3); p.can_clear(0xFFFF)
    log(">>> BOOT RACE armed. Blip the ignition OFF ~4s then ON now. (window %ds) <<<" % window)
    last = time.time(); nxt = time.time(); end = time.time() + window; n = 0
    while time.time() < end:
        now = time.time()
        if now >= nxt:
            try: p.can_send(TX, bytes([0x02,0x10,0x03,0xCC,0xCC,0xCC,0xCC,0xCC]), BUS)
            except Exception: pass
            nxt = now + 0.020
        try: frames = p.can_recv()
        except Exception: frames = []
        for m in frames:
            if m[-1] != BUS or m[0] != RX: continue
            d = bytes(m[-2])
            if len(d) >= 3 and d[0] == 0x06 and d[1] == 0x50 and d[2] == 0x03:
                n += 1; gap = now - last; last = now
                if gap > 0.30:
                    try: p.can_send(TX, bytes([0x02,0x10,0x02,0xCC,0xCC,0xCC,0xCC,0xCC]), BUS)
                    except Exception: pass
                    log("FRESH BOOT (%dms gap, saw %d) -> fired 10 02" % (gap*1000, n))
                    time.sleep(0.05)
                    return True
        time.sleep(0.001)
    log("boot race: no fresh boot caught (saw %d 50-03 responses)" % n)
    return False

p = Panda(); p.set_safety_mode(3); time.sleep(0.3)   # ELM327
log(f"== install_signer_comma  mode={MODE}  bus={BUS}  (ELM327) ==")
uds(p, b"\x3e\x00", "tester present", raise_on_nrc=False)

if MODE in ("bootrace", "bootrace-full"):
    if not boot_race(p):
        log("== no fresh boot caught =="); raise SystemExit(1)
    # the EPS re-inits after the boot-window 10 02; wait until it answers again
    log("-- waiting for EPS to reappear --")
    t0 = time.time(); alive = False
    while time.time() - t0 < 10.0:
        r = uds(p, b"\x3e\x00", "tester present", to=0.3, raise_on_nrc=False)
        if r is not None and r[0] == 0x7E:
            alive = True; log("   EPS responsive again"); break
        time.sleep(0.1)
    if not alive:
        log("   EPS did not reappear within 10s")
    # re-enter the session sequence (proven bench order), then SA follows
    uds(p, [0x10, 0x01], "10 01 default", raise_on_nrc=False)
    uds(p, [0x10, 0x03], "10 03 extended", raise_on_nrc=False)
    prog = uds(p, [0x10, 0x02], "10 02 programming", raise_on_nrc=False)
    prog_ok = prog is not None and prog[0] == 0x50
    log(f"   -> programming session re-entered: {'ok' if prog_ok else 'FAILED (%s)' % (prog.hex() if prog else 'timeout')}")
else:
    # ---- sessions on the running EPS (dry probe) ----
    log("-- sessions --")
    uds(p, [0x10, 0x01], "10 01 default", raise_on_nrc=False)
    uds(p, [0x10, 0x03], "10 03 extended", raise_on_nrc=False)
    prog = uds(p, [0x10, 0x02], "10 02 programming", raise_on_nrc=False)
    prog_ok = prog is not None and prog[0] == 0x50
    log(f"   -> programming session {'ACCEPTED (no boot race needed)' if prog_ok else 'REJECTED (boot race likely required)'}")

# ---- security access (harmless) ----
log("-- security access --")
sa_ok = False
try:
    r = uds(p, [0x27, 0x01] + [0] * 16, "27 01 request seed")
    seed = r[2:]
    key = AES.new(SECRET, AES.MODE_ECB).decrypt(b'\x00' * 16)
    key = AES.new(key, AES.MODE_ECB).encrypt(bytes(seed))
    uds(p, [0x27, 0x02] + list(key), "27 02 send key")
    sa_ok = True
    log("   *** SECURITY ACCESS UNLOCKED — SA secret transfers to this unit ***")
except Exception as e:
    log("   SA failed:", e)

if MODE not in ("full", "bootrace-full"):
    log("\n== DRY RUN complete (no writes performed) ==")
    log(f"   programming_session={'ok' if prog_ok else 'rejected'}  security_access={'ok' if sa_ok else 'failed'}")
    raise SystemExit(0)

# ---- full: upload resident ----
if not (prog_ok and sa_ok):
    log("!! not safe to proceed to full install (need prog session + SA). stopping.")
    raise SystemExit(1)
if not os.path.exists(PAYLOAD):
    log(f"!! payload missing: {PAYLOAD}"); raise SystemExit(1)
log("-- writing DIDs + uploading resident --")
uds(p, [0x2E, 0x02, 0x03, 0x01, 0, 0, 0, 0], "DID 203")
uds(p, [0x2E, 0x02, 0x01] + list(K201), "DID 201")
uds(p, [0x2E, 0x02, 0x02] + list(IV202), "DID 202")
uds(p, [0x34] + list(b"\x01\x46\x01\x01" + struct.pack('!I', PRAM) + struct.pack('!I', 0x1000)), "RequestDownload")
pl = open(PAYLOAD, "rb").read(); assert len(pl) == 0x1000, f"payload len {len(pl)}"
for i in range(4):
    uds(p, [0x36, i + 1] + list(pl[i * 0x400:(i + 1) * 0x400]), f"TransferData {i}", to=3.0)
uds(p, [0x37], "TransferExit")
uds(p, [0x31, 0x01, 0x10, 0xF0] + list(b"\x45\x01" + struct.pack('!I', PRAM) + struct.pack('!I', 0x1000)), "verify 45 01")
log("   *** signer uploaded + verified ***")
p.can_clear(0xFFFF)
isotp_send(p, bytes([0x31, 0x01, 0xFF, 0x00]) + b"\x45\x01" + struct.pack('!I', 0xE0000) + struct.pack('!I', 0x8000))
log("   trigger sent")
time.sleep(1.0)

# ---- signing probe over the 0x777 oracle ----
def build_request(app, seq):
    lo, hi = seq & 0xF, (seq >> 4) & 0xF
    tags = [0x80 | lo, 0x90 | hi, 0xA0 | lo, 0xB0 | hi]
    return [bytes([tags[i]]) + app[i*7:i*7+7] for i in range(4)]
def tss_app(did, p4, seq):
    a = bytearray(28); a[0] = (did >> 8) & 0xFF; a[1] = did & 0xFF; a[2:6] = bytes(p4); a[26] = seq & 0x3F
    return bytes(a)
log("-- signing probe (0x777 -> 0x7A9) --")
P1 = [0, 0, 0, 8]; P2 = [0x80, 0, 0, 0]
tests = [("2E4_P1", 0x2E4, P1), ("131_P1", 0x131, P1), ("2E4_P2", 0x2E4, P2), ("2E4_P1b", 0x2E4, P1)]
seen = {}; okc = 0; seq = 1
for label, did, p4 in tests:
    p.can_clear(0xFFFF)
    for fr in build_request(tss_app(did, p4, seq), seq):
        p.can_send(REQ, fr, BUS); time.sleep(0.002)
    t = time.time(); got = None
    while time.time() - t < 0.5:
        for m in p.can_recv():
            if m[-1] == BUS and m[0] == RESP and len(m[-2]) >= 8 and bytes(m[-2])[0] == 0xC9:
                got = bytes(m[-2]); break
        if got: break
        time.sleep(0.003)
    if got:
        okc += (got[2] == 0); seen[label] = got[4:8].hex()
        log(f"  {label}: 0xC9 status={got[2]} mac={got[4:8].hex()}")
    else:
        log(f"  {label}: no 0xC9 (0x777 TX may be blocked by ELM327, or resident not armed)")
    seq += 1
log(f"== {okc}/{len(tests)} signed with LIVE truck freshness ==")
for a, b, name in [("2E4_P1","131_P1","DataID"),("2E4_P1","2E4_P2","payload"),("2E4_P1","2E4_P1b","freshness")]:
    if a in seen and b in seen:
        log(f"  {name} affects MAC: {'YES' if seen[a]!=seen[b] else 'NO(!!)'}")
log("== done ==")
