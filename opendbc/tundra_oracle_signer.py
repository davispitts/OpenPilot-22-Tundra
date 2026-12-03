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
import threading
import time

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


class AsyncOracleMac:
    """Non-blocking MAC source for the 100Hz loop.

    The control loop calls submit(msg) each frame with the freshly-built (unsigned)
    steer_command; a worker thread signs continuously and latest() returns the newest
    completed signed frame (or None if none ready yet). The loop decides what to do when
    no fresh MAC is available -- typically send the stock no-op / hold, NEVER block.

    Caveat repeated: a returned frame may be a few ms old. If the EPS rejects lagged
    freshness this will show up as auth DTCs / dropped LKA in the lot test. This class
    exists to characterize that, not to assert it works.
    """

    def __init__(self, transport: SignerTransport):
        self.st = transport
        self._seq = 0
        self._pending = None          # (addr, payload_bytes)
        self._latest = {}             # addr -> (signed8, monotonic_ts)
        self._lock = threading.Lock()
        self._stop = False
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _next_seq(self) -> int:
        self._seq = (self._seq % 250) + 1
        return self._seq

    def submit(self, msg):
        addr, payload, _bus = msg
        with self._lock:
            self._pending = (addr, bytes(payload))

    def latest(self, addr, max_age_s=0.05):
        """Newest signed frame for addr if fresher than max_age_s, else None."""
        with self._lock:
            got = self._latest.get(addr)
        if not got:
            return None
        signed, ts = got
        return signed if (time.monotonic() - ts) <= max_age_s else None

    def _run(self):
        while not self._stop:
            with self._lock:
                job = self._pending
                self._pending = None
            if job is None:
                time.sleep(0.001)
                continue
            addr, payload = job
            try:
                signed = self.st.sign_message(addr, payload, self._next_seq())
                with self._lock:
                    self._latest[addr] = (signed, time.monotonic())
            except Exception:
                # swallow -- control loop treats "no fresh MAC" as hold; never crash controls
                time.sleep(0.001)

    def close(self):
        self._stop = True
