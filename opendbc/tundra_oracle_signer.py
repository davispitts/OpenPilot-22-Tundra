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

from tss3_signer import SignerTransport, STEERING_LKA, STEERING_LTA_2  # noqa: F401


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

    def __init__(self, transport: SignerTransport):
        from collections import OrderedDict
        from tss3_signer import build_request, tss_application, parse_response, assemble_secoc_frame
        self._build_request = build_request
        self._tss_application = tss_application
        self._parse_response = parse_response
        self._assemble = assemble_secoc_frame
        self.st = transport
        self._seq = 0
        self._pending = OrderedDict()   # seq -> {"payload4":bytes, "queued_ns":int, "resp":Response|None}
        self.available = False
        self._last_ok_ns = 0

    def _next_seq(self) -> int:
        self._seq = (self._seq % 250) + 1
        return self._seq

    def collect_responses(self, frames, now_ns: int):
        """Feed (addr, data) tuples seen on the bus this frame; match to pending signs."""
        from tss3_signer import RESPONSE_ID, RESPONSE_MAGIC
        for addr, data in frames:
            if addr != RESPONSE_ID or len(data) < 8 or data[0] != RESPONSE_MAGIC:
                continue
            try:
                resp = self._parse_response(bytes(data))
            except ValueError:
                continue
            if resp.seq not in self._pending:
                continue
            # responses come in order: earlier unanswered requests were lost -> drop them
            for older in list(self._pending):
                if older == resp.seq:
                    break
                if self._pending[older]["resp"] is None:
                    del self._pending[older]
            if resp.status != 0 or now_ns - self._pending[resp.seq]["queued_ns"] > self.TIMEOUT_NS:
                self._pending.pop(resp.seq, None)
            else:
                self._pending[resp.seq]["resp"] = resp
                self.available = True
                self._last_ok_ns = now_ns
        # staleness: nothing valid within TIMEOUT -> unavailable (carcontroller disengages)
        if self._last_ok_ns and now_ns - self._last_ok_ns > self.TIMEOUT_NS:
            self.available = False

    def step(self, data_id: int, payload4: bytes, now_ns: int):
        """Publish the oldest ready signed frame (or None) and submit a new sign.
        Returns the 8-byte signed frame to send for data_id this cycle, or None (hold)."""
        out = None
        if self._pending:
            first_seq = next(iter(self._pending))
            first = self._pending[first_seq]
            if first["resp"] is not None:
                out = self._assemble(first["payload4"], first["resp"])
                self._pending.pop(first_seq, None)
        if len(self._pending) < self.MAX_PENDING:
            from tss3_signer import REQUEST_ID
            seq = self._next_seq()
            # send the request carrier frames to the resident (0x777) without waiting for the reply
            for fr in self._build_request(self._tss_application(data_id, payload4, seq), seq):
                self.st._send_one(REQUEST_ID, fr)
            self._pending[seq] = {"payload4": bytes(payload4[:4]), "queued_ns": now_ns, "resp": None}
        return out
