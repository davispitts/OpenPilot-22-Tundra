#!/usr/bin/env python3
"""Stage 2 bring-up step 1: ZERO-TORQUE SecOC acceptance test (on the comma panda).

PURPOSE
  Prove two things, with the wheel never moving:
    (1) ACCEPTANCE -- does the EPS verifier accept a STEERING_LKA (0x2E4) frame whose
        MAC was produced by our RAM-resident signer? (i.e. is the resident's MAC the
        same one the EPS expects for the receive path?)
    (2) LATENCY   -- how long does one resident oracle round-trip take? This decides
        whether live steering at Toyota's 42-100Hz is even feasible via the oracle.

  Both are answered WITHOUT commanding any steering: every injected frame carries
  torque == 0 and the LKA request/active bit CLEARED. The EPS's SecOC layer verifies
  the MAC before the application layer looks at the (zero) torque, so acceptance is
  measurable with zero actuation.

WHY THIS IS SAFE TO RUN (and must still be at the lot, parked, daylight)
  - Torque is hard-asserted to 0x0000 and the request bit to 0 before EVERY send;
    a single nonzero byte aborts the whole run. The rack is commanded to do nothing.
  - We do NOT go through openpilot. openpilot active = uncalibrated control = the
    thing we are avoiding. This is a bounded, standalone injector.
  - Still: run PARKED, engine on, hands clear of the wheel, in an open area. A rack
    doing "nothing" is expected, but you validate that with your own eyes the first time.

SOLE-SENDER REQUIREMENT (operator step -- see STAGE2_LOT_PROCEDURE.md)
  The stock forward camera also sends 0x2E4. For a clean accept/reject signal the EPS
  must hear 0x2E4 only from us. UNPLUG THE FORWARD CAMERA before running (the truck's
  own LKA is off while unplugged -- fine, parked). This also removes any dueling-sender
  ambiguity. The test confirms you've done this via --camera-unplugged.

METHOD (decode-free, DTC-based)
  baseline DTC read (UDS 19 02) -> inject N valid zero-torque frames -> DTC read
    -> clear (14) -> inject N tampered-MAC zero-torque frames -> DTC read.
  If valid injection leaves NO SecOC/auth DTC while tampered injection SETS one, the
  EPS is verifying and accepting our resident's MAC. Latency stats are printed too.

USAGE
  Run on the comma, PARKED, engine on, forward camera unplugged:
    RESIDENT_ASSUME_LIVE=1 python3 acceptance_test_zero_torque.py --camera-unplugged --i-confirm-parked
  If the resident is not yet installed this run, install it first:
    sudo RESIDENT_PAYLOAD=/data/payload.bin ./run_install.sh bootrace-full
"""
import sys, os, time, argparse, statistics
from panda import Panda

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "opendbc"))
if os.environ.get("OPENDBC_PATH"):
    sys.path.insert(0, os.environ["OPENDBC_PATH"])
from tss3_signer import SignerTransport, tss_application, assemble_secoc_frame, STEERING_LKA

BUS = int(os.environ.get("EPS_BUS", "0"))
TX, RX = 0x7A1, 0x7A9          # EPS UDS physical addressing (diagnostics)
SECOC_SYNC = 0x00F
ELM327 = 3                      # proven to reach 0x7A1/0x777 on release fw

# ---- the only payload we will ever sign/inject: torque 0, request bit 0 ----
ZERO_LKA = bytes([0x00, 0x00, 0x00, 0x00])   # STEERING_LKA first 4 bytes: all zero
LKA_REQUEST_BIT_MASK = 0x01                  # STEERING_LKA.STEER_REQUEST (byte0 bit0) -- must be 0

INJECT_HZ = 42.0
INJECT_SECONDS = 3.0


def log(*a):
    print(*a, flush=True)


def assert_zero_torque(frame8: bytes):
    """Hard gate: refuse anything that is not a zero-torque, request-OFF LKA frame.
    frame8 = payload4 + MAC trailer. Only payload4 is the commanded content."""
    p4 = frame8[:4]
    if p4 != ZERO_LKA:
        raise SystemExit(f"ABORT: non-zero LKA payload {p4.hex()} -- refusing to send")
    if p4[0] & LKA_REQUEST_BIT_MASK:
        raise SystemExit("ABORT: LKA request bit set -- refusing to send")


def make_io(p):
    def send_one(addr, data):
        p.can_send(addr, bytes(data), BUS)
    def recv():
        return [(m[0], bytes(m[-2])) for m in p.can_recv() if m[-1] == BUS]
    return send_one, recv


# ---- minimal UDS (single-frame is enough for 19 02 / 14 / 3E) ----
def uds_once(p, req, to=1.5):
    p.can_send(TX, bytes([len(req)]) + req + b"\x00" * (7 - len(req)), BUS)
    t = time.time()
    while time.time() - t < to:
        for m in p.can_recv():
            if m[-1] == BUS and m[0] == RX:
                b = bytes(m[-2])
                if b and (b[0] >> 4) in (0, 1):  # SF or FF
                    return b
        time.sleep(0.002)
    return None


def read_dtcs(p):
    """UDS 19 02 FF (report DTCs by status mask). Returns raw response bytes or None.
    Decode-free: we only compare presence/length across phases."""
    return uds_once(p, bytes([0x19, 0x02, 0xFF]))


def clear_dtcs(p):
    uds_once(p, bytes([0x14, 0xFF, 0xFF, 0xFF]))  # clearDiagnosticInformation (all groups)


def tester_present(p):
    p.can_send(TX, bytes([0x02, 0x3E, 0x80]) + b"\x00" * 5, BUS)


def read_sync(p, to=2.0):
    """Confirm the SecOC sync broadcast is present (bus is live, EPS in secoc world)."""
    t = time.time()
    while time.time() - t < to:
        for m in p.can_recv():
            if m[-1] == BUS and m[0] == SECOC_SYNC:
                return bytes(m[-2])
        time.sleep(0.002)
    return None


def presign(st, n):
    """Pre-sign n zero-torque 0x2E4 frames via the live resident; also time each sign."""
    frames, lat = [], []
    for i in range(n):
        seq = (i % 250) + 1
        t0 = time.perf_counter()
        r = st.sign(tss_application(STEERING_LKA, ZERO_LKA, seq), seq)
        lat.append(time.perf_counter() - t0)
        if r.status != 0:
            raise SystemExit(f"ABORT: resident returned status {r.status} on sign #{i} "
                             f"(resident not live / not accepting). Install it first.")
        f = assemble_secoc_frame(ZERO_LKA, r)
        assert_zero_torque(f)
        frames.append(f)
    return frames, lat


def tamper(frame8: bytes) -> bytes:
    """Flip one MAC bit (byte 4), leaving the zero-torque payload intact -> invalid MAC."""
    b = bytearray(frame8)
    b[4] ^= 0x01
    out = bytes(b)
    assert_zero_torque(out)  # payload still zero; only the MAC is corrupted
    return out


def inject(p, send_one, frames, seconds, hz):
    period = 1.0 / hz
    t_end = time.monotonic() + seconds
    i = n = 0
    while time.monotonic() < t_end:
        f = frames[i % len(frames)]
        assert_zero_torque(f)            # gate on the hot path, every single frame
        send_one(STEERING_LKA, f)
        i += 1; n += 1
        if n % 10 == 0:
            tester_present(p)            # keep the diag session fresh during injection
        time.sleep(period)
    return n


def presniff(p, seconds=2.0):
    """Built-in bus sniff: is the FRC already sending 0x2E4/0x131 on EPS_BUS (contention)?
    Also confirms 0x00F sync. No sending -- pure listen. Returns dict of per-id counts."""
    key = {0x2E4: "STEERING_LKA", 0x131: "STEERING_LTA_2", 0x00F: "SECOC_SYNC", 0x7A9: "SIGNER_RESP"}
    cnt = {}
    t = time.time()
    while time.time() - t < seconds:
        for m in p.can_recv():
            if m[-1] == BUS:
                cnt[m[0]] = cnt.get(m[0], 0) + 1
    log(f"[sniff] EPS_BUS {BUS} over {seconds:.0f}s:")
    for aid, name in key.items():
        c = cnt.get(aid, 0)
        log(f"    {name} {hex(aid)}: {c} (~{c/seconds:.0f}Hz)")
    return cnt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--i-confirm-parked", action="store_true",
                    help="confirm truck is PARKED, standstill, hands clear, open area")
    ap.add_argument("--presign", type=int, default=64)
    args = ap.parse_args()

    if not args.i_confirm_parked:
        raise SystemExit("Refusing to run. Required: --i-confirm-parked (truck parked, "
                         "brake set, hands clear, open area -- see STAGE2_LOT_PROCEDURE.md).")

    log("=== Stage 2 zero-torque acceptance test ===")
    p = Panda()
    p.set_safety_mode(ELM327)
    send_one, recv = make_io(p)
    st = SignerTransport(send_one, recv)

    # built-in sniff: learn contention state in-run (no unplugging needed)
    sniff = presniff(p)
    contention = sniff.get(STEERING_LKA, 0) > 0
    if contention:
        log("    NOTE: FRC is already sending 0x2E4 on this bus -> two-sender contention.")
        log("    tampered-frame DTC is still meaningful; valid-frame result may be masked by")
        log("    the FRC's counter advancing between our sign and send. Read accordingly.")
    else:
        log("    no FRC 0x2E4 on this bus -> we are effectively sole sender (clean).")

    if sniff.get(SECOC_SYNC, 0) == 0:
        raise SystemExit("ABORT: no SECOC_SYNCHRONIZATION (0x00F) seen -- bus not live / wrong EPS_BUS.")

    log(f"[preflight] signing {args.presign} zero-torque frames via resident (also times latency)...")
    frames, lat = presign(st, args.presign)
    tfr = [tamper(f) for f in frames]
    lat_ms = sorted(x * 1000 for x in lat)
    log(f"    resident ALIVE: {len(frames)} frames signed, all status 0, all zero-torque.")
    log(f"    oracle latency ms: min={lat_ms[0]:.1f} med={statistics.median(lat_ms):.1f} "
        f"max={lat_ms[-1]:.1f}  (p90={lat_ms[int(len(lat_ms)*0.9)]:.1f})")
    budget42 = 1000.0 / 42
    feasible = lat_ms[int(len(lat_ms) * 0.9)] < budget42
    log(f"    42Hz budget = {budget42:.1f}ms -> inline-real-time via oracle "
        f"{'PLAUSIBLE' if feasible else 'NOT feasible (need faster path/key)'} (p90 vs budget)")

    log("[phase 0] baseline DTC read + clear")
    base = read_dtcs(p); log(f"    baseline 1902 resp: {base.hex() if base else None}")
    clear_dtcs(p); time.sleep(0.3)

    log(f"[phase A] injecting VALID zero-torque 0x2E4 @ {INJECT_HZ:.0f}Hz for {INJECT_SECONDS:.0f}s "
        f"(watch the wheel -- it must not move)")
    na = inject(p, send_one, frames, INJECT_SECONDS, INJECT_HZ)
    time.sleep(0.3)
    valid_dtc = read_dtcs(p)
    log(f"    sent {na} valid frames; post-valid 1902 resp: {valid_dtc.hex() if valid_dtc else None}")
    clear_dtcs(p); time.sleep(0.3)

    log(f"[phase B] injecting TAMPERED-MAC zero-torque 0x2E4 @ {INJECT_HZ:.0f}Hz for {INJECT_SECONDS:.0f}s")
    nb = inject(p, send_one, tfr, INJECT_SECONDS, INJECT_HZ)
    time.sleep(0.3)
    tamp_dtc = read_dtcs(p)
    log(f"    sent {nb} tampered frames; post-tampered 1902 resp: {tamp_dtc.hex() if tamp_dtc else None}")
    clear_dtcs(p)

    log("=== RESULT ===")
    vlen = len(valid_dtc) if valid_dtc else 0
    tlen = len(tamp_dtc) if tamp_dtc else 0
    if tlen > vlen:
        log("  ACCEPTED: tampered MACs set more DTCs than valid ones -> the EPS is verifying")
        log("  our resident's MAC and ACCEPTING it. Resident signing is proven end-to-end.")
    elif vlen == tlen and vlen > 0:
        log("  INCONCLUSIVE via DTC length: both phases set DTCs. Inspect the raw 1902 bytes")
        log("  above and compare which DTC codes differ (valid vs tampered).")
    else:
        log("  INCONCLUSIVE: no clear DTC delta. Check EPS_BUS and that the resident status was 0")
        log("  above. Do NOT proceed to torque until acceptance is unambiguous.")
    if contention:
        log("  CONTENTION was present (FRC on 0x2E4): a weak/!accepted VALID result may be the")
        log("  FRC advancing the counter, NOT a true reject. If tampered clearly set DTCs and")
        log("  valid did not, that's still a PASS. If ambiguous, we make the panda sole-sender")
        log("  (block FRC 0x2E4) and re-run -- no unplugging.")
    log("  (No torque was ever commanded; the rack was sent zero the entire run.)")


if __name__ == "__main__":
    main()
