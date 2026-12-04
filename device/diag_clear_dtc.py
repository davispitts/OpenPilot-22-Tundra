#!/usr/bin/env python3
"""Detached: clear EPS DTCs, read back what remains, reboot.

The EPS malfunction DTCs (C15E3 System-2 voltage-low, C1511/C151A torque-sensor supply/compare,
U023A camera-lost-comm) look like boot-race power-cycle + camera-cut artifacts, NOT SecOC rejects.
This clears them (UDS 14 FF FF FF to the EPS under extended session), re-reads 19 02 to show what
is immediately ACTIVE again, then reboots. After it comes back with op active (signed stream), the
dash tells us: if C15E3 stays gone, the light was stale and our steering is accepted.

Run detached:  sudo nohup /usr/local/venv/bin/python /data/diag_clear_dtc.py >/dev/null 2>&1 & disown
Then wait ~90s, reconnect:  cat /data/cleardtc_out.txt   and watch the dash.
"""
import sys, os, time, struct, subprocess
LOG = "/data/cleardtc_out.txt"
def log(*a): open(LOG, "a").write(" ".join(str(x) for x in a) + "\n")
open(LOG, "w").write(f"=== clear-dtc {time.strftime('%H:%M:%S')} ===\n")
os.environ["PYTHONPATH"] = "/data/openpilot"; sys.path.insert(0, "/data/openpilot")
subprocess.run("sudo pkill -f pandad; tmux kill-session -t comma 2>/dev/null; pkill -f manager", shell=True)
time.sleep(6)
from panda import Panda
BUS=0; TX,RX=0x7A1,0x7A9

def _rx(p): return [bytes(m[-2]) for m in p.can_recv() if m[-1]==BUS and m[0]==RX]
def isotp_send(p, data):
    if len(data)<=7: p.can_send(TX, bytes([len(data)])+data+b'\x00'*(7-len(data)), BUS); return
    p.can_send(TX, bytes([0x10|((len(data)>>8)&0x0F), len(data)&0xFF])+data[:6], BUS); time.sleep(0.01)
    idx,sn=6,1
    while idx<len(data):
        cf=bytes([0x20|(sn&0x0F)])+data[idx:idx+7]; p.can_send(TX, cf+b'\x00'*(8-len(cf)), BUS); idx+=7; sn=(sn+1)&0x0F; time.sleep(0.002)
def isotp_recv(p, timeout=2.0):
    data=b""; expected=None; t=time.time()
    while time.time()-t<timeout:
        for b in _rx(p):
            if not b: continue
            k=b[0]>>4
            if k==0: return b[1:1+(b[0]&0x0F)]
            if k==1: expected=((b[0]&0x0F)<<8)|b[1]; data=b[2:8]; p.can_send(TX, bytes([0x30,0,0,0,0,0,0,0]), BUS)
            elif k==2:
                data+=b[1:8]
                if expected and len(data)>=expected: return data[:expected]
        time.sleep(0.002)
    return data or None
def uds(p, req, label, to=2.0):
    sid=req[0]; p.can_clear(0xFFFF); isotp_send(p, bytes(req)); t=time.time()
    while time.time()-t<to+1.0:
        rr=isotp_recv(p, to)
        if rr is None: break
        if len(rr)>=3 and rr[0]==0x7F and rr[1]==sid:
            if rr[2]==0x78: t=time.time(); continue
            log(f"  {label}: NRC {rr[2]:#x}"); return None
        if rr and rr[0]==(sid+0x40)&0xFF: return rr
    log(f"  {label}: timeout"); return None

def decode(code3):
    b=code3; A=b[0]
    letter="PCBU"[(A>>6)&3]
    return f"{letter}{(A>>4)&3}{A&0xF:X}{(b[1]>>4)&0xF:X}{b[1]&0xF:X}-{b[2]:02X}"
def read_dtcs(p, tag):
    d=uds(p,[0x19,0x02,0xFF],f"19 02 ({tag})",to=2.0)
    if d and d[0]==0x59:
        body=bytes(d[3:]); recs=[body[i:i+4] for i in range(0,len(body)-len(body)%4,4)]
        log(f"  DTCs {tag} ({len(recs)}): " + ", ".join(f"{decode(x[:3])}@{x[3]:#02x}" for x in recs))
    else: log(f"  DTCs {tag}: none/err")

try:
    p=Panda(); p.set_safety_mode(3,1); time.sleep(0.5)
    log(f"panda {p.get_type()!r}")
    uds(p,[0x10,0x03],"10 03 extended",to=1.0)
    read_dtcs(p,"before")
    r=uds(p,[0x14,0xFF,0xFF,0xFF],"14 clear all",to=2.0)
    log(f"  clear resp: {'ok' if r and r[0]==0x54 else 'see above'}")
    time.sleep(1.0)
    read_dtcs(p,"after-clear")
    p.close()
except Exception as e:
    log(f"ERROR: {type(e).__name__}: {e}")
log("=== rebooting; after boot watch the dash with op active ===")
subprocess.run("sudo reboot", shell=True)
