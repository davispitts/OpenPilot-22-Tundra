import can, isotp, time, struct, os, sys, json
from udsoncan.connections import PythonIsoTpConnection
from Crypto.Cipher import AES
CH="can0"; TX=0x7A1; RX=0x7A9; PAD=0xCC
SECRET=b'\xf0\x5f\x36\xb7\xd7\x8c\x03\xe2\x4a\xb4\xfa\xef\x2a\x57\xd0\x44'
K201=b'\x00'*16; IV202=b'\x00'*16; PRAM=0xfebf0000
PAYLOAD=os.environ.get("RESIDENT_PAYLOAD",
    # built from resident/ (see resident/README.md); not shipped as a binary
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "..","resident","build","tss3_8965F3401200_request_signer_payload.bin"))
REQ=0x777; RESP=0x7A9; STATE_ADDR=0xFEBFF9F0; STATE_SIZE=0x24; STATE_MAGIC=0x4C433841; STATE_VER=3
SAFE=bytes.fromhex("0000000880002d4700000000007fff007fff0000c000100032000000")
def safe_app(seq):
    a=bytearray(SAFE); a[26]=seq&0x3F; return bytes(a)
def tss_app(data_id, payload4, seq):
    # TSS2.5 general-signer layout: host supplies [DataID_be16][payload4];
    # resident appends 6-byte full freshness at app[6..11]; CMAC input=app[0..11].
    a=bytearray(28)
    a[0]=(data_id>>8)&0xFF; a[1]=data_id&0xFF
    a[2:6]=bytes(payload4)
    a[26]=seq&0x3F
    return bytes(a)
def build_request(app,seq):
    lo=seq&0xF; hi=(seq>>4)&0xF; tags=[0x80|lo,0x90|hi,0xA0|lo,0xB0|hi]
    return [bytes([tags[i]])+app[i*7:i*7+7] for i in range(4)]
def decode_state(raw):
    if len(raw)!=STATE_SIZE: return {"err":"len %d"%len(raw),"raw":raw.hex()}
    mg=int.from_bytes(raw[0:4],'little')
    return dict(raw=raw.hex(),magic=hex(mg),magic_ok=(mg==STATE_MAGIC),ver=raw[4],init=(raw[5]==1),
        seq=raw[6],req_count=int.from_bytes(raw[8:12],'little'),succ_count=int.from_bytes(raw[12:16],'little'),
        resp_count=int.from_bytes(raw[16:20],'little'),last_status=raw[22],fresh_init=(raw[31]==1),last_fv4=raw[34])
EXT=bytes([0x02,0x10,0x03,0xCC,0xCC,0xCC,0xCC,0xCC]); PROG=bytes([0x02,0x10,0x02,0xCC,0xCC,0xCC,0xCC,0xCC])
def log(*a): print(*a,flush=True)
bus=can.Bus(interface="socketcan",channel=CH); bus.set_filters([{"can_id":RX,"can_mask":0x7FF}])
def rs(d):
    try: bus.send(can.Message(arbitration_id=TX,data=d,is_extended_id=False),timeout=0.0)
    except: pass
log(">>> RACE: 10 03 - POWER-CYCLE NOW (150s) <<<")
last=time.monotonic(); fired=False; end=time.monotonic()+150; nxt=time.monotonic(); n=0
while time.monotonic()<end and not fired:
    now=time.monotonic()
    if now>=nxt: rs(EXT); nxt=now+0.020
    try: m=bus.recv(timeout=0.002)
    except: m=None
    if m is None: continue
    d=bytes(m.data)
    if len(d)>=3 and d[0]==0x06 and d[1]==0x50 and d[2]==0x03:
        n+=1; gap=now-last; last=now
        if gap>0.30: rs(PROG); fired=True; log(f"FRESH BOOT ({gap*1000:.0f}ms) -> 10 02"); break
bus.shutdown()
if not fired: log(f"no boot (saw {n})"); raise SystemExit(1)
def mkstack():
    b=can.Bus(interface="socketcan",channel=CH)
    nf=can.Notifier(b,[]); rdr=can.BufferedReader(); nf.add_listener(rdr)
    st=isotp.NotifierBasedCanStack(bus=b,notifier=nf,address=isotp.Address(isotp.AddressingMode.Normal_11bits,txid=TX,rxid=RX),params={'tx_padding':PAD,'override_receiver_stmin':0.003})
    conn=PythonIsoTpConnection(st); conn.open(); return b,nf,rdr,conn
b,nf,rdr,conn=mkstack()
def sr(req,to=0.4):
    conn.send(bytes(req)); t=time.time()
    while time.time()-t<to+0.4:
        r=conn.wait_frame(timeout=to)
        if r is None: return None
        r=bytes(r)
        if len(r)>=3 and r[0]==0x7f and r[2]==0x78: continue
        return r
    return None
boot=False; tp=time.monotonic()
while time.monotonic()-tp<8.0:
    r=sr([0x22,0xF1,0x81],to=0.3)
    if r is not None: log(f"reappeared F181={bytes(r[3:]).hex() if len(r)>3 else r.hex()}"); boot=True; break
    time.sleep(0.1)
conn.close(); nf.stop(); b.shutdown()
if not boot: log("no reappearance"); raise SystemExit(1)
os.system("sudo -n ip link set can0 txqueuelen 4096 2>/dev/null")
b,nf,rdr,conn=mkstack()
def sr2(req,to=0.4):
    conn.send(bytes(req)); t=time.time()
    while time.time()-t<to+0.4:
        r=conn.wait_frame(timeout=to)
        if r is None: return None
        r=bytes(r)
        if len(r)>=3 and r[0]==0x7f and r[2]==0x78: continue
        return r
    return None
def uds(req,label,to=2.0):
    r=sr2(req,to)
    if r is None: raise Exception(f"{label}: timeout")
    if r[0]==0x7f: raise Exception(f"{label}: NRC 0x{r[2]:02X}")
    return r
installed=False
try:
    for s,l in ((0x01,"10 01"),(0x03,"10 03"),(0x02,"10 02")):
        try: uds([0x10,s],l); log(f"  {l} ok")
        except Exception as e: log(f"  {l}: {e}")
    r=uds([0x27,0x01]+[0]*16,"reqseed"); seed=r[2:]
    key=AES.new(SECRET,AES.MODE_ECB).decrypt(b'\x00'*16); key=AES.new(key,AES.MODE_ECB).encrypt(seed)
    uds([0x27,0x02]+list(key),"sendkey"); log("*** SA UNLOCKED ***")
    uds([0x2E,0x02,0x03,0x01,0,0,0,0],"DID203"); uds([0x2E,0x02,0x01]+list(K201),"DID201"); uds([0x2E,0x02,0x02]+list(IV202),"DID202")
    d=b"\x01\x46\x01\x01"+struct.pack('!I',PRAM)+struct.pack('!I',0x1000)
    uds([0x34]+list(d),"reqdl"); log("RequestDownload ok")
    pl=open(PAYLOAD,"rb").read(); assert len(pl)==0x1000, f"payload len {len(pl)}"
    for i in range(4): uds([0x36,i+1]+list(pl[i*0x400:(i+1)*0x400]),f"xfer{i}",to=3.0)
    uds([0x37],"xferexit"); log("signer uploaded")
    d=b"\x45\x01"+struct.pack('!I',PRAM)+struct.pack('!I',0x1000)
    uds([0x31,0x01,0x10,0xf0]+list(d),"verify"); log("*** signer VERIFIED ***")
    while rdr.get_message(timeout=0.0): pass
    log("TRIGGER (run signer)...")
    d=b"\x45\x01"+struct.pack('!I',0xe0000)+struct.pack('!I',0x8000)
    conn.send(bytes([0x31,0x01,0xff,0x00])+d); installed=True
except Exception as e:
    log("ERROR:",type(e).__name__,e)
if installed:
    time.sleep(1.0)
    # drain
    while rdr.get_message(timeout=0.0): pass
    # (A) SID 0x23 resident state read
    try:
        req=bytes([0x23,0x15,0x01])+struct.pack(">I",STATE_ADDR)+bytes([STATE_SIZE])
        r=sr2(list(req),to=1.0)
        if r is None: log("STATE: no response to SID 0x23")
        elif r[0]==0x63: log("STATE:", json.dumps(decode_state(bytes(r[1:1+STATE_SIZE]))))
        else: log("STATE raw:", bytes(r).hex())
    except Exception as e: log("STATE err:",type(e).__name__,e)
    # (B) four-frame signing probe seq 1..8
    log("=== TSS2.5 SIGNING PROBE (0x2E4 / 0x131) ===")
    P1=[0x00,0x00,0x00,0x08]; P2=[0x80,0x00,0x00,0x00]
    tests=[("2E4_P1",0x02E4,P1),("131_P1",0x0131,P1),("2E4_P2",0x02E4,P2),("2E4_P1b",0x02E4,P1)]
    okc=0; seq=1; seen={}
    for label,did,pl in tests:
        while rdr.get_message(timeout=0.0): pass
        for fr in build_request(tss_app(did,pl,seq),seq):
            b.send(can.Message(arbitration_id=REQ,data=fr,is_extended_id=False)); time.sleep(0.002)
        t=time.time(); got=None
        while time.time()-t<0.4:
            m=rdr.get_message(timeout=0.1)
            if m and m.arbitration_id==RESP and len(m.data)>=8 and m.data[0]==0xC9: got=bytes(m.data); break
        if got:
            status=got[2]; tr=got[4:8]; okc+=(status==0); seen[label]=tr.hex()
            log(f"  {label}: 0xC9 status={status} mac={tr.hex()}")
        else: log(f"  {label}: no 0xC9")
        seq+=1
    log(f"=== {okc}/{len(tests)} signed ===")
    def diff(a,b,name):
        if a in seen and b in seen:
            log(f"  {name}: " + ("YES" if seen[a]!=seen[b] else "NO(!!)"))
    diff("2E4_P1","131_P1","DataID affects MAC")
    diff("2E4_P1","2E4_P2","payload affects MAC")
    diff("2E4_P1","2E4_P1b","freshness advances")
try: conn.close()
except: pass
try: nf.stop()
except: pass
b.shutdown()
