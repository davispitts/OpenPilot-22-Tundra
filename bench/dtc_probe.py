import sys, time, threading, collections
import os as _os
sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "opendbc"))
if _os.environ.get("OPENDBC_PATH"):
    sys.path.insert(0, _os.environ["OPENDBC_PATH"])  # path to a comma opendbc checkout
import can, isotp
from tss3_signer import SignerTransport, tss_application, assemble_secoc_frame, STEERING_LKA

bus = can.Bus(interface="socketcan", channel="can0")
buf = collections.deque(maxlen=200000); lk = threading.Lock(); stop=[False]; pause=[False]
def rx():
    while not stop[0]:
        if pause[0]: time.sleep(0.005); continue
        try: m = bus.recv(0.02)
        except Exception: continue
        if m is not None:
            with lk: buf.append((m.arbitration_id, bytes(m.data)))
threading.Thread(target=rx, daemon=True).start()
def send_one(addr, data): bus.send(can.Message(arbitration_id=addr, data=bytes(data), is_extended_id=False))
def recv():
    with lk:
        out=[(a,d) for (a,d) in list(buf)]; buf.clear()
    return out
st = SignerTransport(send_one, recv)

def uds(req, total=4.0):
    pause[0]=True; time.sleep(0.03)        # give isotp exclusive bus access
    try:
        addr=isotp.Address(isotp.AddressingMode.Normal_11bits, txid=0x7A1, rxid=0x7A9)
        stack=isotp.CanStack(bus=bus, address=addr, params={'tx_padding':0xCC,'blocking_send':False})
        stack.send(bytes(req))
        t=time.time()
        while time.time()-t < total:
            stack.process()
            if stack.available():
                resp=stack.recv()
                if resp and len(resp)>=3 and resp[0]==0x7f and resp[2]==0x78:
                    continue   # response pending, keep waiting
                return resp
            time.sleep(0.005)
        return None
    finally:
        pause[0]=False

def read_dtcs(tag):
    r=uds([0x19,0x02,0xFF])
    if r is None: print(f"  [{tag}] no response"); return None
    if r[0]!=0x59: print(f"  [{tag}] raw/NRC: {bytes(r).hex()}"); return None
    body=r[3:]; dtcs=set()
    for i in range(0,len(body)-3,4):
        dtcs.add((body[i]<<16|body[i+1]<<8|body[i+2], body[i+3]))
    print(f"  [{tag}] {len(dtcs)} DTCs: " + (", ".join(f"{c:06X}:{s:02X}" for c,s in sorted(dtcs)) or "none"))
    return dtcs

# quick session probe first
print("=== session/tester-present sanity ===")
print("  0x3E:", (lambda r: bytes(r).hex() if r else "no resp")(uds([0x3E,0x00],1.5)))

ZERO=bytes([0,0,0,0])
print("=== pre-signing 40 valid + tampered ===")
signed=[]
for i in range(40):
    r=st.sign(tss_application(STEERING_LKA, ZERO, (i%250)+1),(i%250)+1)
    if r.status==0: signed.append(assemble_secoc_frame(ZERO,r))
tampered=[f[:4]+bytes([f[4]^0x01])+f[5:] for f in signed]
print(f"    {len(signed)} valid")
def burst(frames):
    for k in range(80): send_one(STEERING_LKA, frames[k%len(frames)]); time.sleep(0.024)

d0=read_dtcs("baseline")
print("--- inject 80 VALID ---"); burst(signed); time.sleep(0.3); d1=read_dtcs("after valid")
print("--- inject 80 TAMPERED ---"); burst(tampered); time.sleep(0.3); d2=read_dtcs("after tampered")
if None not in (d0,d1,d2):
    print("=== DIFF ===")
    print("  new after VALID    :", ", ".join(f"{c:06X}:{s:02X}" for c,s in sorted(d1-d0)) or "(none)")
    print("  new after TAMPERED :", ", ".join(f"{c:06X}:{s:02X}" for c,s in sorted(d2-d1)) or "(none)")
stop[0]=True; time.sleep(0.1); bus.shutdown()
print("=== done ===")
