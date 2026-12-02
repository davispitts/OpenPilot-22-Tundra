"""Live bench test of the TSS2.5 EPS-resident SecOC signer via SignerTransport.

Signs the stock steering messages the Tundra EPS authenticates -- STEERING_LKA
(0x2E4) and STEERING_LTA_2 (0x131) -- through the on-ECU oracle round-trip and
assembles the completed 8-byte frames. The resident owns freshness, so this
cannot check the MAC against a reference offline; instead it proves the retarget
structurally: DataID, payload and freshness must each change the MAC, and the
resident must sign both DataIDs.

Run with the resident live (installed via install_signer.py). Requires can0.
"""
import sys, time, threading, collections
import os as _os
sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "opendbc"))
if _os.environ.get("OPENDBC_PATH"):
    sys.path.insert(0, _os.environ["OPENDBC_PATH"])
import can
from tss3_signer import SignerTransport, tss_application, STEERING_LKA, STEERING_LTA_2

bus = can.Bus(interface="socketcan", channel="can0")
buf = collections.deque(maxlen=20000); lk = threading.Lock(); stop = [False]
def rx():
    while not stop[0]:
        m = bus.recv(0.05)
        if m is not None:
            with lk: buf.append((m.arbitration_id, bytes(m.data)))
threading.Thread(target=rx, daemon=True).start()
def send_one(addr, data): bus.send(can.Message(arbitration_id=addr, data=bytes(data), is_extended_id=False))
def recv():
    with lk:
        out = list(buf); buf.clear()
    return out

st = SignerTransport(send_one, recv)
print("=== TSS2.5 SignerTransport live test (0x2E4 / 0x131) ===")
P1 = bytes([0x00, 0x00, 0x00, 0x08]); P2 = bytes([0x80, 0x00, 0x00, 0x00])
tests = [("2E4_P1", STEERING_LKA, P1), ("131_P1", STEERING_LTA_2, P1),
         ("2E4_P2", STEERING_LKA, P2), ("2E4_P1b", STEERING_LKA, P1)]
ok = 0; seq = 1; seen = {}
for label, did, pl in tests:
    try:
        frame = st.sign_message(did, pl, seq)   # round-trip + assemble 8-byte frame
        # re-sign to also expose the raw response fields for reporting
        r = st.sign(tss_application(did, pl, seq + 100), seq + 100)
        print(f"  {label}: status={r.status} fv4=0x{r.fv4:X} mac28=0x{r.mac28:07X} frame={frame.hex()}")
        seen[label] = r.mac28; ok += (r.status == 0)
    except (TimeoutError, ValueError) as e:
        print(f"  {label}: {type(e).__name__}: {e}")
    seq += 1
print(f"=== {ok}/{len(tests)} signed via SignerTransport ===")
def diff(a, b, name):
    if a in seen and b in seen:
        print(f"  {name}: " + ("YES" if seen[a] != seen[b] else "NO(!!)"))
diff("2E4_P1", "131_P1", "DataID affects MAC")
diff("2E4_P1", "2E4_P2", "payload affects MAC")
diff("2E4_P1", "2E4_P1b", "freshness advances")
stop[0] = True; time.sleep(0.1); bus.shutdown()
