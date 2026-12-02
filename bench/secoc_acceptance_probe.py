"""SAFE SecOC acceptance probe v2 (zero-torque, pre-signed, clean capture).

Pre-signs a batch of zero-torque STEERING_LKA (0x2E4) frames via the live resident,
then injects them at ~42Hz during a capture that never calls the signer (so the rx
buffer is not clobbered). Diffs every bench ID's bytes across three phases:
  1) baseline (no injection)
  2) valid-MAC injection
  3) tampered-MAC injection (one MAC bit flipped) -- control
Reports which IDs/bytes move only under the valid MAC = EPS acting on our signed cmd.
No decode is assumed; raw bytes are shown.
"""
import sys, time, threading, collections
import os as _os
sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "opendbc"))
if _os.environ.get("OPENDBC_PATH"):
    sys.path.insert(0, _os.environ["OPENDBC_PATH"])  # path to a comma opendbc checkout
import can
from tss3_signer import SignerTransport, tss_application, assemble_secoc_frame, STEERING_LKA

try:
    bus = can.Bus(interface="socketcan", channel="can0", fd=True)
except Exception:
    bus = can.Bus(interface="socketcan", channel="can0")
buf = collections.deque(maxlen=400000); lk = threading.Lock(); stop = [False]
def rx():
    while not stop[0]:
        try: m = bus.recv(0.02)
        except Exception: continue
        if m is not None:
            with lk: buf.append((time.monotonic(), m.arbitration_id, bytes(m.data)))
threading.Thread(target=rx, daemon=True).start()
def send_one(addr, data): bus.send(can.Message(arbitration_id=addr, data=bytes(data), is_extended_id=False))
def recv():
    with lk:
        out = [(a, d) for (_, a, d) in list(buf)]
    return out
st = SignerTransport(send_one, recv)

ZERO = bytes([0, 0, 0, 0])
print("=== pre-signing 60 zero-torque 0x2E4 frames via live resident ===")
signed = []
for i in range(60):
    r = st.sign(tss_application(STEERING_LKA, ZERO, (i % 250) + 1), (i % 250) + 1)
    if r.status == 0:
        signed.append(assemble_secoc_frame(ZERO, r))
print(f"    pre-signed {len(signed)}/60 frames")
tampered = [bytes([f[4] ^ 0x01]).join([f[:4], f[5:]]) for f in signed]  # flip one MAC bit

def capture_window(dur):
    t0 = time.monotonic()
    time.sleep(dur)
    with lk: rows = [(a, d) for (t, a, d) in list(buf) if t >= t0]
    return rows
def inject(frames, dur):
    t_end = time.monotonic() + dur; i = 0
    while time.monotonic() < t_end:
        send_one(STEERING_LKA, frames[i % len(frames)]); i += 1
        time.sleep(0.024)
    return i
def analyze(rows):
    ids = collections.Counter(a for (a, _) in rows)
    # per-id: set of distinct payloads + first/last
    byid = collections.defaultdict(list)
    for a, d in rows: byid[a].append(d)
    return ids, byid

def run_phase(name, frames, dur):
    res = {}
    th = threading.Thread(target=lambda: res.setdefault('rows', capture_window(dur)))
    th.start()
    n = inject(frames, dur) if frames else (time.sleep(dur) or 0)
    th.join()
    ids, byid = analyze(res['rows'])
    print(f"--- {name}: {sum(ids.values())} frames, ids={ {hex(k):v for k,v in sorted(ids.items())} }, injected={n}")
    return byid

base = run_phase("baseline", None, 1.5)
val  = run_phase("valid-MAC", signed, 1.5)
tam  = run_phase("tampered", tampered, 1.5)

# compare per-id distinct payloads across phases
allids = sorted(set(base) | set(val) | set(tam))
print("=== per-ID distinct-payload counts (baseline / valid / tampered) ===")
for a in allids:
    if a == STEERING_LKA: continue
    b = len(set(base.get(a, []))); v = len(set(val.get(a, []))); t = len(set(tam.get(a, [])))
    mark = ""
    # flag ids whose content varies under valid but not baseline (candidate accept signal)
    if v > 1 and b <= 1: mark = "  <-- changes under VALID"
    if v != t: mark += "  [valid != tampered]"
    print(f"  0x{a:03X}: base={b} valid={v} tamp={t}{mark}")
    if mark:
        print(f"        base sample: {(set(base.get(a,[])) or {b''}).pop().hex() if base.get(a) else '-'}")
        vs = list(dict.fromkeys(d.hex() for d in val.get(a, [])))[:4]
        print(f"        valid samples: {vs}")
        ts = list(dict.fromkeys(d.hex() for d in tam.get(a, [])))[:4]
        print(f"        tamp samples : {ts}")
stop[0] = True; time.sleep(0.1); bus.shutdown()
print("=== done ===")
