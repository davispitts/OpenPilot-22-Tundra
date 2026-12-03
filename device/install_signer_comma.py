#!/usr/bin/env python3
"""Install the RAM-resident SecOC signer on the EPS via the comma panda (bus 0, ELM327).

EPS application is 8965F3401200/8965F3402200 (confirmed on the truck via F181), so the
bench resident + SA secret + addresses apply unchanged.

MODES (argv[1]):
  dryrun        : running-EPS sessions + SA attempt, stop. Non-destructive.
  bootrace      : boot-race into programming session + SA, stop. Non-destructive.
                  (blip ignition OFF~4s/ON when prompted; comma rides through, EPS reboots)
  full          : dryrun path, then upload resident + verify + probe (needs RESIDENT_PAYLOAD).
  bootrace-full : boot-race + SA, then upload resident + verify + probe.

Run PARKED, engine on. ELM327 int mode = 3. RESIDENT_PAYLOAD env -> 4096-byte payload.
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
STATE_ADDR = 0xFEBFF9F0; STATE_SIZE = 0x24; STATE_MAGIC = 0x4C433841
PAYLOAD = os.environ.get("RESIDENT_PAYLOAD", "/data/payload.bin")
NRC = {0x11:"serviceNotSupported",0x12:"subFuncNotSupported",0x22:"conditionsNotCorrect",
       0x31:"requestOutOfRange",0x33:"securityAccessDenied",0x35:"invalidKey",
       0x36:"exceedAttempts",0x7E:"notSupportedInSession",0x7F:"notSupportedInSession"}

def log(*a): print(*a, flush=True)

def _rx(p):
    return [bytes(m[-2]) for m in p.can_recv() if m[-1] == BUS and m[0] == RX]

FC_DEBUG = os.environ.get("FC_DEBUG")
def isotp_send(p, data, timeout=0.6):
    if len(data) <= 7:
        p.can_send(TX, bytes([len(data)]) + data + b'\x00' * (7 - len(data)), BUS); return
    p.can_send(TX, bytes([0x10 | ((len(data) >> 8) & 0x0F), len(data) & 0xFF]) + data[:6], BUS)
    bs = stmin = 0; t = time.time(); got_fc = False
    while time.time() - t < timeout:
        fc = [b for b in _rx(p) if b and (b[0] >> 4) == 3]
        if fc:
            bs, stmin = fc[0][1], fc[0][2]; got_fc = True
            if FC_DEBUG: log(f"    [FC {fc[0][:3].hex()}]")
            break
        time.sleep(0.001)
    if not got_fc and FC_DEBUG:
        log("    [no FC received; sending CFs anyway]")
    idx, sn, cnt = 6, 1, 0
    delay = (stmin / 1000.0) if 0 < stmin <= 0x7F else 0.001
    while idx < len(data):
        cf = bytes([0x20 | (sn & 0x0F)]) + data[idx:idx + 7]
        p.can_send(TX, cf + b'\x00' * (8 - len(cf)), BUS)
        idx += 7; sn = (sn + 1) & 0x0F; cnt += 1
        if bs and cnt >= bs:  # honor flow control if a block size was given (EPS uses BS=0)
            cnt = 0; t = time.time()
            while time.time() - t < timeout:
                if any(b and (b[0] >> 4) == 3 for b in _rx(p)): break
                time.sleep(0.001)
        else:
            # drain incoming bus noise each frame so the panda RX buffer never overflows
            # and the EPS response lands in a clean buffer after the last CF
            try: p.can_recv()
            except Exception: pass
            time.sleep(delay)
    try: p.can_recv()   # final drain right before the caller reads the response
    except Exception: pass

def isotp_recv(p, timeout=2.0):
    data = b""; expected = None; t = time.time()
    while time.time() - t < timeout:
        for b in _rx(p):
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

def uds(p, req, label, to=2.0, raise_on_nrc=True, quiet=False, retries=1):
    """Match the response to the request SID; ignore crossed/stale frames on the busy bus."""
    sid = req[0]; exp_pos = (sid + 0x40) & 0xFF
    for attempt in range(retries):
        p.can_clear(0xFFFF); isotp_send(p, bytes(req))
        t = time.time(); r = None
        while time.time() - t < to + 1.0:
            rr = isotp_recv(p, to)
            if rr is None:
                break
            if len(rr) >= 3 and rr[0] == 0x7F and rr[1] == sid:
                if rr[2] == 0x78:   # response pending
                    t = time.time(); continue
                r = rr; break
            if len(rr) >= 1 and rr[0] == exp_pos:
                r = rr; break
            # otherwise: a crossed/stale frame for another service -> keep reading
        if r is not None:
            break
        if attempt + 1 < retries:
            if not quiet: log(f"  {label}: timeout, retry {attempt+1}")
            time.sleep(0.1)
    if r is None:
        if not quiet: log(f"  {label}: TIMEOUT")
        if raise_on_nrc: raise RuntimeError(f"{label} timeout")
        return None
    if r[0] == 0x7F:
        if not quiet: log(f"  {label}: NRC {NRC.get(r[2], hex(r[2]))} ({bytes(r).hex()})")
        if raise_on_nrc: raise RuntimeError(f"{label} NRC")
        return r
    if not quiet: log(f"  {label}: ok {bytes(r).hex()}")
    return r

def boot_race(p, window=150):
    p.set_safety_mode(3); p.can_clear(0xFFFF)
    log(">>> BOOT RACE armed. Blip ignition OFF ~4s then ON now. (window %ds) <<<" % window)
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
                    return True
        time.sleep(0.001)
    log("boot race: no fresh boot (saw %d)" % n); return False

def security_access(p, attempts=8):
    """Full seed+key exchange, retried (busy bus drops frames). Fresh seed each attempt."""
    for a in range(attempts):
        seed = None
        for i in range(12):
            r = uds(p, [0x27, 0x01] + [0] * 16, "27 01 seed", to=0.5, raise_on_nrc=False, quiet=True)
            if r is not None and r[0] == 0x67:
                seed = bytes(r[2:]); break
            if r is not None and r[0] == 0x7F and r[2] == 0x7E:
                log("  27 01: notSupportedInSession (not in programming session)"); return False
            time.sleep(0.2)
        if seed is None:
            continue
        key = AES.new(SECRET, AES.MODE_ECB).decrypt(b'\x00' * 16)
        key = AES.new(key, AES.MODE_ECB).encrypt(seed)
        r = uds(p, [0x27, 0x02] + list(key), "27 02 send key", to=1.5, raise_on_nrc=False, quiet=True)
        if r is not None and r[0] == 0x67:
            log(f"  SA ok (attempt {a+1}, seed {seed.hex()})"); log("  *** SECURITY ACCESS UNLOCKED ***")
            return True
        log(f"  SA attempt {a+1}: key {'rejected '+bytes(r).hex() if r is not None else 'timeout'}, retrying")
        time.sleep(0.2)
    return False

def transfer_block(p, counter, data, tries=6):
    """0x36 TransferData with lost-response tolerance: a requestSequenceError (0x24) on a
    resend means the block was already accepted (response eaten by the busy bus) -> success."""
    for attempt in range(tries):
        p.can_clear(0xFFFF)
        isotp_send(p, bytes([0x36, counter]) + data)
        t = time.time(); r = None
        while time.time() - t < 3.5:
            rr = isotp_recv(p, 3.0)
            if rr is None: break
            if len(rr) >= 3 and rr[0] == 0x7F and rr[1] == 0x36:
                if rr[2] == 0x78: t = time.time(); continue
                r = rr; break
            if len(rr) >= 1 and rr[0] == 0x76:
                r = rr; break
            # stale/crossed frame -> keep reading
        if r is not None:
            if r[0] == 0x76:
                return True
            if r[0] == 0x7F and len(r) >= 3 and r[1] == 0x36 and r[2] == 0x24:
                log(f"    block {counter}: seq-error on resend -> already accepted"); return True
            if r[0] == 0x7F and len(r) >= 3 and r[1] == 0x36:
                log(f"    block {counter}: NRC {hex(r[2])}"); return False
        log(f"    block {counter}: timeout, resend {attempt+1}")
    return False

p = Panda(); p.set_safety_mode(3); time.sleep(0.3)
log(f"== install_signer_comma  mode={MODE}  bus={BUS}  (ELM327) ==")

if MODE in ("bootrace", "bootrace-full"):
    if not boot_race(p):
        log("== no fresh boot caught =="); raise SystemExit(1)
    # bench-faithful: wait for the EPS to reappear, then re-enter the full session sequence
    log("-- reappearance --")
    for _ in range(80):
        r = uds(p, [0x22, 0xF1, 0x81], "22 F181", to=0.3, raise_on_nrc=False, quiet=True)
        if r is not None:
            log(f"   reappeared: {bytes(r).hex()[:48]}"); break
        time.sleep(0.1)
    uds(p, [0x10, 0x01], "10 01", raise_on_nrc=False, retries=2)
    uds(p, [0x10, 0x03], "10 03", raise_on_nrc=False, retries=2)
    uds(p, [0x10, 0x02], "10 02", raise_on_nrc=False, retries=2)
    time.sleep(0.3)
else:
    uds(p, b"\x3e\x00", "tester present", raise_on_nrc=False)
    uds(p, [0x10, 0x01], "10 01", raise_on_nrc=False)
    uds(p, [0x10, 0x03], "10 03", raise_on_nrc=False)
    pr = uds(p, [0x10, 0x02], "10 02", raise_on_nrc=False)
    log("   10 02 " + ("accepted" if pr is not None and pr[0] == 0x50 else "rejected (boot race needed)"))

log("-- security access --")
sa_ok = security_access(p)

if MODE not in ("full", "bootrace-full"):
    log(f"\n== DRY RUN complete == security_access={'ok' if sa_ok else 'failed'}")
    raise SystemExit(0)

if not sa_ok:
    log("!! SA not unlocked; not safe to write. stopping."); raise SystemExit(1)
if not os.path.exists(PAYLOAD):
    log(f"!! payload missing: {PAYLOAD}"); raise SystemExit(1)

time.sleep(0.3)
log("-- DID writes + upload --")
uds(p, [0x2E, 0x02, 0x03, 0x01, 0, 0, 0, 0], "DID 203", retries=4, raise_on_nrc=False)
r203 = uds(p, [0x2E, 0x02, 0x01] + list(K201), "DID 201", retries=4, raise_on_nrc=False)
uds(p, [0x2E, 0x02, 0x02] + list(IV202), "DID 202", retries=4, raise_on_nrc=False)
log("-- RequestDownload (also works as a diag if the DID writes NRC'd) --")
rd = uds(p, [0x34] + list(b"\x01\x46\x01\x01" + struct.pack('!I', PRAM) + struct.pack('!I', 0x1000)), "RequestDownload", retries=4, raise_on_nrc=False)
if rd is None or rd[0] != 0x74:
    log("!! RequestDownload not accepted; cannot upload. stopping for analysis."); raise SystemExit(1)
pl = open(PAYLOAD, "rb").read(); assert len(pl) == 0x1000, f"payload len {len(pl)}"
for i in range(4):
    if not transfer_block(p, i + 1, pl[i*0x400:(i+1)*0x400]):
        log(f"!! TransferData block {i+1} failed; stopping."); raise SystemExit(1)
    log(f"  TransferData {i}: ok")
uds(p, [0x37], "TransferExit", retries=4)
uds(p, [0x31, 0x01, 0x10, 0xF0] + list(b"\x45\x01" + struct.pack('!I', PRAM) + struct.pack('!I', 0x1000)), "verify 45 01", retries=4)
log("  *** signer uploaded + verified ***")
p.can_clear(0xFFFF)
isotp_send(p, bytes([0x31, 0x01, 0xFF, 0x00]) + b"\x45\x01" + struct.pack('!I', 0xE0000) + struct.pack('!I', 0x8000))
log("  trigger sent"); time.sleep(1.0)

# primary verify: SID 0x23 resident state read (over 0x7A1, works under ELM327)
try:
    r = uds(p, list(bytes([0x23, 0x15, 0x01]) + struct.pack(">I", STATE_ADDR) + bytes([STATE_SIZE])),
            "SID 23 state", to=1.0, raise_on_nrc=False)
    if r and r[0] == 0x63:
        raw = bytes(r[1:1 + STATE_SIZE]); mg = int.from_bytes(raw[0:4], 'little')
        log(f"  STATE magic={hex(mg)} ok={mg==STATE_MAGIC} init={raw[5]==1} raw={raw.hex()}")
except Exception as e:
    log("  state read err:", e)

# secondary: 0x777 signing probe (may be blocked by ELM327 for arbitrary 0x777 TX)
def build_request(app, seq):
    lo, hi = seq & 0xF, (seq >> 4) & 0xF
    return [bytes([t]) + app[i*7:i*7+7] for i, t in enumerate([0x80|lo, 0x90|hi, 0xA0|lo, 0xB0|hi])]
def tss_app(did, p4, seq):
    a = bytearray(28); a[0] = (did >> 8) & 0xFF; a[1] = did & 0xFF; a[2:6] = bytes(p4); a[26] = seq & 0x3F
    return bytes(a)
log("-- signing probe (0x777 -> 0x7A9) --")
tests = [("2E4_P1", 0x2E4, [0,0,0,8]), ("131_P1", 0x131, [0,0,0,8]),
         ("2E4_P2", 0x2E4, [0x80,0,0,0]), ("2E4_P1b", 0x2E4, [0,0,0,8])]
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
        log(f"  {label}: no 0xC9")
    seq += 1
log(f"== {okc}/{len(tests)} signed with LIVE truck freshness ==")
for a, b, nm in [("2E4_P1","131_P1","DataID"),("2E4_P1","2E4_P2","payload"),("2E4_P1","2E4_P1b","freshness")]:
    if a in seen and b in seen:
        log(f"  {nm} affects MAC: {'YES' if seen[a]!=seen[b] else 'NO(!!)'}")
log("== done ==")
