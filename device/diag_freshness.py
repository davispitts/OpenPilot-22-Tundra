#!/usr/bin/env python3
"""Detached freshness diagnostic: why does the EPS reject our (status-0) signed MACs?

Stops op (quiet bus so UDS reads land), opens the panda in ELM327, then:
  1. captures live SECOC_SYNCHRONIZATION 0x00F -> EPS TRIP_CNT / RESET_CNT
  2. reads the resident state (SID 0x23 @ 0xFEBFF9F0) -> freshness_initialized, trip, reset,
     message, last_fv4, request/success/response counts
  3. reads EPS SecOC DTCs (19 02 FF, extended session)
Compares the resident's freshness to the EPS's live trip/reset. Mismatch => the resident is
signing over the wrong freshness (Tundra freshness-state addresses wrong) => EPS rejects.
Logs to /data/freshness_out.txt and reboots to restore op/ssh. Resident is RAM-only (truck must
stay powered).

Run detached:  sudo nohup /usr/local/venv/bin/python /data/diag_freshness.py >/dev/null 2>&1 & disown
Then wait ~90s, reconnect:  cat /data/freshness_out.txt
"""
import sys, os, time, struct, subprocess
LOG = "/data/freshness_out.txt"
def log(*a): open(LOG, "a").write(" ".join(str(x) for x in a) + "\n")
open(LOG, "w").write(f"=== freshness diag {time.strftime('%H:%M:%S')} ===\n")
os.environ["PYTHONPATH"] = "/data/openpilot"; sys.path.insert(0, "/data/openpilot")

subprocess.run("sudo pkill -f pandad; tmux kill-session -t comma 2>/dev/null; pkill -f manager", shell=True)
time.sleep(6)
from panda import Panda

BUS = 0; TX, RX = 0x7A1, 0x7A9; SYNC = 0x00F
STATE_ADDR = 0xFEBFF9F0; STATE_SIZE = 0x24; STATE_MAGIC = 0x4C433841

def _rx(p): return [bytes(m[-2]) for m in p.can_recv() if m[-1] == BUS and m[0] == RX]
def isotp_send(p, data):
    if len(data) <= 7:
        p.can_send(TX, bytes([len(data)]) + data + b'\x00'*(7-len(data)), BUS); return
    p.can_send(TX, bytes([0x10|((len(data)>>8)&0x0F), len(data)&0xFF]) + data[:6], BUS)
    time.sleep(0.01)
    idx, sn = 6, 1
    while idx < len(data):
        cf = bytes([0x20|(sn&0x0F)]) + data[idx:idx+7]
        p.can_send(TX, cf + b'\x00'*(8-len(cf)), BUS); idx += 7; sn = (sn+1)&0x0F; time.sleep(0.002)
def isotp_recv(p, timeout=2.0):
    data=b""; expected=None; t=time.time()
    while time.time()-t < timeout:
        for b in _rx(p):
            if not b: continue
            k=b[0]>>4
            if k==0: return b[1:1+(b[0]&0x0F)]
            if k==1:
                expected=((b[0]&0x0F)<<8)|b[1]; data=b[2:8]; p.can_send(TX, bytes([0x30,0,0,0,0,0,0,0]), BUS)
            elif k==2:
                data+=b[1:8]
                if expected and len(data)>=expected: return data[:expected]
        time.sleep(0.002)
    return data or None
def uds(p, req, label, to=2.0):
    sid=req[0]
    p.can_clear(0xFFFF); isotp_send(p, bytes(req)); t=time.time()
    while time.time()-t < to+1.0:
        rr=isotp_recv(p, to)
        if rr is None: break
        if len(rr)>=3 and rr[0]==0x7F and rr[1]==sid:
            if rr[2]==0x78: t=time.time(); continue
            log(f"  {label}: NRC {rr[2]:#x}"); return None
        if rr and rr[0]==(sid+0x40)&0xFF: return rr
    log(f"  {label}: timeout"); return None

try:
    p = Panda()
    p.set_safety_mode(Panda.SAFETY_ELM327, 1); time.sleep(0.5)
    log(f"panda {p.get_type()!r} fw {p.get_version()!r}")

    # 1. live 0x00F EPS trip/reset
    p.can_clear(0xFFFF); t=time.time(); sync=None
    while time.time()-t < 2.0:
        for m in p.can_recv():
            if m[-1]==BUS and m[0]==SYNC: sync=bytes(m[-2])
        time.sleep(0.005)
    if sync:
        trip=(sync[0]<<8)|sync[1]
        reset=(sync[2]<<12)|(sync[3]<<4)|(sync[4]>>4)
        log(f"0x00F EPS sync: raw={sync.hex()}  TRIP_CNT={trip:#x} ({trip})  RESET_CNT={reset:#x} ({reset})")
    else:
        log("0x00F: not seen on bus 0")

    # 2. resident state
    p.set_safety_mode(Panda.SAFETY_ELM327, 1)
    r = uds(p, [0x23,0x15,0x01]+list(struct.pack(">I",STATE_ADDR))+[STATE_SIZE], "SID23 state", to=1.0)
    if r and len(r) >= 1+STATE_SIZE:
        raw=bytes(r[1:1+STATE_SIZE])
        mg=int.from_bytes(raw[0:4],'little')
        log(f"resident raw={raw.hex()}")
        log(f"  magic={mg:#x} ok={mg==STATE_MAGIC}  version={raw[4]} initialized={raw[5]==1}")
        log(f"  seq={raw[6]} next_frag={raw[7]}  request_count={int.from_bytes(raw[8:12],'little')}"
            f" success_count={int.from_bytes(raw[12:16],'little')} response_count={int.from_bytes(raw[16:20],'little')}")
        log(f"  last_cmd5_rc={raw[20]} last_done={raw[21]} last_status={raw[22]} last_outlen={raw[23]}")
        fr_reset=int.from_bytes(raw[24:28],'little'); fr_trip=int.from_bytes(raw[28:30],'little')
        log(f"  FRESHNESS: reset={fr_reset:#x} ({fr_reset})  trip={fr_trip:#x} ({fr_trip})"
            f"  message={raw[30]}  initialized={raw[31]==1}  tap_cursor={int.from_bytes(raw[32:34],'little')} last_fv4={raw[34] if len(raw)>34 else '?'}")
    else:
        log("  resident state read failed")

    # 3. EPS SecOC DTCs
    uds(p, [0x10,0x03], "10 03 extended", to=1.0)
    d = uds(p, [0x19,0x02,0xFF], "19 02 DTC", to=2.0)
    if d and d[0]==0x59:
        body=bytes(d[3:]); dtcs=[body[i:i+4] for i in range(0,len(body)-len(body)%4,4)]
        log(f"  EPS DTCs ({len(dtcs)}): " + ", ".join(f"{x[:3].hex()}@{x[3]:#02x}" for x in dtcs[:30]))
    p.close()
except Exception as e:
    log(f"ERROR: {type(e).__name__}: {e}")

log("=== rebooting to restore op/ssh ===")
subprocess.run("sudo reboot", shell=True)
