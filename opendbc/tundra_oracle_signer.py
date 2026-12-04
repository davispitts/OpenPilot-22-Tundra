"""Key-less SecOC MAC source for the Toyota carcontroller (Tundra TSS2.5).

Mainline opendbc signs steering inline with the SecOC key:

    from opendbc.car.secoc import add_mac
    steer_command = add_mac(self.secoc_key, trip, reset, self.secoc_lka_message_counter, steer_command)

We do not have the key (HSM-resident). Instead the EPS runs our RAM-resident signer,
which computes the CMAC with the EPS's own key via an 0x777->0x7A9 oracle round-trip.
This module exposes that oracle behind an add_mac-compatible call so the carcontroller
change is a one-line swap (see TUNDRA_CARCONTROLLER_PATCH.md).

IMPORTANT -- freshness ownership
  mainline builds freshness from (trip_cnt, reset_cnt, msg_cnt) and tracks msg_cnt in
  software. Our resident instead supplies the freshness itself (it uses the EPS's own
  SecOC state), so the (trip, reset, msg_cnt) args here are accepted for signature
  compatibility but NOT used to build the MAC -- the resident guarantees the freshness
  the EPS expects. This is why the resident path is correct-by-construction for the
  receive side, and why it must be validated by acceptance_test_zero_torque.py first.

IMPORTANT -- real-time feasibility (read before wiring into live steering)
  Toyota sends STEERING_LKA at 42-100Hz and STEERING_LTA_2 at ~50Hz. One oracle
  round-trip is 4 CAN frames out + a response wait (best case ~8ms, timeout 80ms) on a
  shared 500k bus. openpilot's control loop runs at 100Hz (10ms) and MUST NOT BLOCK.
  Therefore:
    * SyncOracleMac (below) is a correct REFERENCE for low-rate use (acceptance tests,
      bench, single-shot). Do NOT call it inline in the 100Hz loop -- it will stall
      controls.
    * AsyncOracleMac runs the oracle in a worker thread and hands the control loop the
      most-recently-signed frame without blocking. BUT a lagged MAC carries an older
      freshness counter and the EPS may reject it as out-of-window. Whether the window
      is wide enough for the achieved latency is EXACTLY what the lot test measures
      (acceptance_test_zero_torque.py prints oracle p90 latency vs the 42Hz budget).
    * If the oracle proves too slow / the freshness window too tight for closed-loop
      steering, the real solution is the SecOC key (software add_mac, microseconds,
      host-tracked counter identical to mainline). The resident remains the bring-up,
      acceptance, and low-rate tool. Do not pretend an 80ms-tail oracle is a 100Hz
      signer; measure, then decide.

Nothing here commands steering. It only attaches a MAC to a steer_command the
carcontroller already built. All torque/angle authority stays in the carcontroller
and its safety limits; this module is signing only.
"""
from __future__ import annotations

# Dual-context import: as an openpilot package module (opendbc.car.toyota.tundra_oracle_signer)
# OR standalone with the signer on sys.path (bench / acceptance test).
try:
    from opendbc.car.toyota import tss3_signer as _tss
except Exception:  # pragma: no cover
    import tss3_signer as _tss

SignerTransport = _tss.SignerTransport
STEERING_LKA = _tss.STEERING_LKA
STEERING_LTA_2 = _tss.STEERING_LTA_2


class SyncOracleMac:
    """add_mac-compatible synchronous signer. Correct but blocking -- low-rate only."""

    def __init__(self, transport: SignerTransport):
        self.st = transport
        self._seq = 0

    def _next_seq(self) -> int:
        self._seq = (self._seq % 250) + 1
        return self._seq

    def add_mac(self, key, trip_cnt, reset_cnt, msg_cnt, msg):
        """Signature matches opendbc.car.secoc.add_mac. key/trip/reset/msg_cnt are
        ignored (resident owns freshness). Returns (addr, signed_payload8, bus)."""
        addr, payload, bus = msg
        signed = self.st.sign_message(addr, bytes(payload), self._next_seq())
        return (addr, signed, bus)


class PipelinedOracleSigner:
    """Non-blocking, loop-driven pipelined signer. Model: spanconstant5 tss3.py.

    The proven TSS3 integration does NOT block and does NOT need the key: it keeps a few
    requests in flight (SIGNER_MAX_PENDING) so the 17-32ms signer latency is hidden, and
    publishes one signed frame per control frame, in request order. It drops lost/stale
    requests and exposes `available`; when `available` goes False the carcontroller must
    raise signerUnavailable -> IMMEDIATE_DISABLE (see TUNDRA_CARCONTROLLER_PATCH.md). This
    class is the TSS2.5 (0x2E4/0x131, resident 0x777->0x7A9) analogue of that design.

    The control loop drives it each frame (do NOT call blocking sign() here):
        collect_responses(frames)  # feed (addr,data) seen on the bus this frame
        signed = step(addr, payload4, now_ns)  # -> newest ready signed frame or None
        if signed is None: send nothing (panda falls back to stock after ~100ms)
        if not signer.available: carcontroller raises signerUnavailable (disengage)

    NOTE: this is loop/CAN-timing dependent; it must be validated on-device (the lot
    acceptance test measures the latency this pipeline relies on). The resident owns the
    freshness counter and answers in order, so publishing in sign-order keeps the EPS
    receive-counter monotonic -- the invariant span depends on, applied to our messages.
    """

    MAX_PENDING = 4
    TIMEOUT_NS = 90_000_000  # 90ms: no valid response within this -> available=False -> disengage

    # Process-wide bus arbiter. The EPS resident reassembles ONE 4-fragment 0x777 request at a
    # time (its state has a single assembly_seq/next_fragment), so two signers (0x2E4 + 0x131)
    # must NOT interleave their fragments on the bus. Only the signer holding _bus_owner transmits
    # its four fragments; the other waits. _last_owner + the per-instance yield alternate them.
    _bus_owner = None
    _last_owner = None

    def __init__(self, seq_lo=1, seq_hi=250):
        """Transport-free: the caller feeds responses (collect_*) and sends what step()
        returns. In openpilot the carcontroller appends step()'s request frames to
        can_sends; on the bench/acceptance test the caller sends them over the panda.

        seq_lo/seq_hi: the oracle sequence range this signer uses. When two signers share
        one resident (e.g. 0x2E4 and 0x131), give them DISJOINT ranges so responses can't be
        cross-matched -- each signer's collect_* only ingests seqs that are in its own pending."""
        from collections import OrderedDict
        self._build_request = _tss.build_request
        self._tss_application = _tss.tss_application
        self._parse_response = _tss.parse_response
        self._assemble = _tss.assemble_secoc_frame
        self._seq_lo, self._seq_hi = seq_lo, seq_hi
        self._seq = seq_lo - 1
        self._pending = OrderedDict()   # seq -> {"payload4":bytes, "queued_ns":int, "resp":ns|None}
        self.available = False
        self._last_ok_ns = 0
        # One request = four 0x777 fragments. The resident reassembles them and needs the
        # fragments spaced (bench SignerTransport sleeps 2ms between them). openpilot can't
        # sleep in the 100Hz loop, so we emit ONE fragment per control frame (~10ms apart) via
        # this outbox instead of dumping all four into can_sends at once (which the resident
        # cannot reassemble -> never answers -> pipeline stalls). The pending entry is only
        # registered once its last fragment has gone out.
        self._outbox = []               # [(REQUEST_ID, frame), ...] remaining frags of in-flight request
        self._outbox_seq = None
        self._outbox_payload = b""
        self._yielded = False           # arbiter fairness: yield one cycle after completing a request

    def _next_seq(self) -> int:
        self._seq = self._seq_lo if self._seq >= self._seq_hi else self._seq + 1
        return self._seq

    def _ingest(self, seq: int, status: int, mac28: int, fv4: int, now_ns: int):
        """Match one resident response to a pending sign; update availability (shared core)."""
        from types import SimpleNamespace
        if seq not in self._pending:
            return
        # responses come in order: earlier unanswered requests were lost -> drop them
        for older in list(self._pending):
            if older == seq:
                break
            if self._pending[older]["resp"] is None:
                del self._pending[older]
        if status != 0 or now_ns - self._pending[seq]["queued_ns"] > self.TIMEOUT_NS:
            self._pending.pop(seq, None)
        else:
            self._pending[seq]["resp"] = SimpleNamespace(status=status, mac28=mac28, fv4=fv4)
            self.available = True
            self._last_ok_ns = now_ns

    def _staleness(self, now_ns: int):
        if self._last_ok_ns and now_ns - self._last_ok_ns > self.TIMEOUT_NS:
            self.available = False  # -> carcontroller raises signerUnavailable (disengage)

    def collect_responses(self, frames, now_ns: int):
        """Raw path (acceptance test / bench): feed (addr, data) tuples seen this frame."""
        RESPONSE_ID, RESPONSE_MAGIC = _tss.RESPONSE_ID, _tss.RESPONSE_MAGIC
        for addr, data in frames:
            if addr != RESPONSE_ID or len(data) < 8 or data[0] != RESPONSE_MAGIC:
                continue
            try:
                r = self._parse_response(bytes(data))
            except ValueError:
                continue
            self._ingest(r.seq, r.status, r.mac28, r.fv4, now_ns)
        self._staleness(now_ns)

    def collect_decoded(self, responses, now_ns: int):
        """openpilot path: feed DBC-decoded SIGNER_RESPONSE dicts from carstate, each with
        int keys 'seq','status','mac28','fv4' (see tundra_integration/INTEGRATION.md)."""
        for r in responses:
            self._ingest(int(r["seq"]), int(r["status"]), int(r["mac28"]), int(r["fv4"]), now_ns)
        self._staleness(now_ns)

    def step(self, data_id: int, payload4: bytes, now_ns: int):
        """Publish the oldest ready signed frame and emit ONE request fragment this frame.
        Returns (published_frame_or_None, request_frames) where request_frames is a list of
        0 or 1 (REQUEST_ID, bytes) carrier frames to send to the resident (0x777) this cycle.
        The caller sends/appends them; nothing here blocks or touches the bus directly.

        Emitting one fragment per frame paces the four-frame request (~10ms apart at 100Hz) so
        the resident can reassemble it, and expiring stale pending entries keeps requests going
        out even if responses are missed (no permanent stall)."""
        REQUEST_ID = _tss.REQUEST_ID

        # 1. expire stale unanswered pending so slots free up even with zero responses
        for seq in list(self._pending):
            e = self._pending[seq]
            if e["resp"] is None and now_ns - e["queued_ns"] > self.TIMEOUT_NS:
                del self._pending[seq]

        # 2. publish the oldest ANSWERED pending frame (byte-identical to add_mac wire format)
        out = None
        for seq in list(self._pending):
            if self._pending[seq]["resp"] is not None:
                out = self._assemble(self._pending[seq]["payload4"], self._pending[seq]["resp"])
                del self._pending[seq]
                break

        # 3. emit one fragment per frame, but only ONE signer transmits a request at a time
        # (the resident reassembles a single request) -> hold/own the bus across the 4 fragments.
        cls = PipelinedOracleSigner
        reqs = []
        if self._outbox:
            reqs = [self._outbox.pop(0)]
            if not self._outbox:              # last fragment sent -> request fully transmitted
                cls._bus_owner = None         # release the bus for the other signer
                cls._last_owner = id(self)
                self._pending[self._outbox_seq] = {"payload4": self._outbox_payload,
                                                   "queued_ns": now_ns, "resp": None}
        elif cls._bus_owner is None and len(self._pending) < self.MAX_PENDING:
            if cls._last_owner == id(self) and not self._yielded:
                self._yielded = True          # I just transmitted; yield one cycle for fairness
            else:
                self._yielded = False
                cls._bus_owner = id(self)     # claim the bus for this whole 4-fragment request
                seq = self._next_seq()
                frames = self._build_request(self._tss_application(data_id, payload4, seq), seq)
                self._outbox = [(REQUEST_ID, fr) for fr in frames]
                self._outbox_seq = seq
                self._outbox_payload = bytes(payload4[:4])
                reqs = [self._outbox.pop(0)]
        return out, reqs
