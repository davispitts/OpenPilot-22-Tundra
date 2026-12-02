"""TSS3 EPS-resident request signer transport (key-less SecOC via on-ECU oracle).

Model (per kai ghidra_rh850 + bench-proven 2026-12-01; TSS2.5 SecOC):
The Tundra EPS belongs to the TSS2.5 SecOC family (RAV4 Prime / Sienna). It
authenticates the stock steering messages STEERING_LKA (0x2E4, torque) and
STEERING_LTA_2 (0x131, angle). For each, the SecOC "data to authenticate" is
    [CAN_ID (16b)] [first 4 payload bytes (32b)] [full freshness (48b)]
and the on-wire frame is (mainline opendbc add_mac, Step 4)
    [payload (32b)] [msg_cnt_flag<<2 | reset_flag (4b)] [truncated MAC (28b)].

openpilot has no SecOC key (it lives in the EPS HSM), so instead of computing
the CMAC it hands the resident the authenticated prefix [CAN_ID][payload4] in
application[0..5]; the resident appends its own freshness at application[6..11],
runs the stock SecOC encoder over the 12-byte input, and replies on 0x7A9 with
magic 0xC9, the 28-bit MAC (mac28) and the 4-bit freshness nibble (fv4 ==
msg_cnt_flag<<2 | reset_flag). The host assembles the completed frame with
assemble_secoc_frame(), which is byte-identical to mainline add_mac Step 4 with
the resident's mac28/fv4 substituted -- no part of the wire format is guessed.

This transport is CAN-interface-agnostic: it takes send_one(addr, data) and
recv() callables so it runs over a comma panda in openpilot and over python-can
on the bench. Freshness is owned entirely by the resident (the EPS's own
auth_trip/auth_reset + message counter); the host neither tracks nor supplies it.
"""
from __future__ import annotations
import struct, time

REQUEST_ID = 0x777
RESPONSE_ID = 0x7A9
RESPONSE_MAGIC = 0xC9
SEQUENCE_MAX = 0xFF

# SecOC-authenticated steering messages this signer serves (DataID == CAN ID).
STEERING_LKA = 0x2E4    # torque command
STEERING_LTA_2 = 0x131  # angle command
SECOC_SYNC = 0x00F       # SECOC_SYNCHRONIZATION (trip/reset broadcast)


def tss_application(data_id: int, payload4: bytes, seq: int) -> bytes:
    """Build the 28-byte oracle application for a TSS2.5 SecOC message.

    Layout consumed by the retargeted resident:
        app[0:2] = DataID (CAN ID), big-endian
        app[2:6] = first 4 payload bytes to authenticate
        app[6:12]= freshness slot (resident overwrites with its own 6-byte FV)
        app[26]  = sequence tag (oracle codec bookkeeping only; not authenticated)
    The resident's CMAC input is exactly app[0:12] = [CAN_ID][payload4][FV6].
    """
    if not 1 <= seq <= SEQUENCE_MAX:
        raise ValueError("seq must be 1..255")
    if len(payload4) < 4:
        raise ValueError("payload4 must be at least 4 bytes")
    a = bytearray(28)
    a[0] = (data_id >> 8) & 0xFF
    a[1] = data_id & 0xFF
    a[2:6] = bytes(payload4[:4])
    a[26] = seq & 0x3F
    return bytes(a)


def build_sync_application(trip_cnt: int, reset_cnt: int) -> bytes:
    """28-byte oracle application whose first 7 bytes are build_sync_mac's to_auth:
        [id=0x000f][trip (16b)][reset_cnt<<12 as top 3 of 4 big-endian bytes]
    The resident signs application[0:7] verbatim (DataID 0x000F path, no freshness),
    yielding the SECOC_SYNCHRONIZATION authenticator (== opendbc build_sync_mac)."""
    to_auth = struct.pack(">H", 0x000F) + struct.pack(">H", trip_cnt) + struct.pack(">I", reset_cnt << 12)[:-1]
    a = bytearray(28); a[0:7] = to_auth; return bytes(a)


def build_request(application: bytes, seq: int) -> list[bytes]:
    """Four-frame functional-nibble4 carrier: tags 0x8|lo,0x9|hi,0xA|lo,0xB|hi + 7 app bytes each."""
    if len(application) != 28:
        raise ValueError("application must be exactly 28 bytes")
    lo = seq & 0x0F
    hi = (seq >> 4) & 0x0F
    tags = (0x80 | lo, 0x90 | hi, 0xA0 | lo, 0xB0 | hi)
    return [bytes((tags[i],)) + application[i * 7:(i + 1) * 7] for i in range(4)]


class Response:
    __slots__ = ("seq", "status", "trailer", "fv4", "mac28")
    def __init__(self, seq, status, trailer):
        self.seq = seq
        self.status = status
        self.trailer = trailer  # 4 bytes as received (little-endian packed fv4<<28 | mac28)
        tv = int.from_bytes(trailer, "little")
        self.fv4 = (tv >> 28) & 0xF
        self.mac28 = tv & 0x0FFFFFFF


def parse_response(data: bytes, expected_seq: int | None = None) -> Response:
    if len(data) < 8 or data[0] != RESPONSE_MAGIC:
        raise ValueError("not a 0xC9 signer response")
    seq, status = data[1], data[2]
    if data[3] != (seq ^ 0xFF):
        raise ValueError("response sequence complement mismatch")
    if expected_seq is not None and seq != expected_seq:
        raise ValueError(f"seq {seq} != expected {expected_seq}")
    return Response(seq, status, bytes(data[4:8]))


def assemble_secoc_frame(payload4: bytes, resp: Response) -> bytes:
    """Assemble the 8-byte authenticated frame from the stock payload + resident response.

    Byte-identical to mainline opendbc add_mac Step 4:
        [payload (4 bytes)][flag nibble][MAC28 as 7 hex nibbles]
    where flag == (msg_cnt_flag<<2 | reset_flag) == resp.fv4 and the 28-bit MAC
    is the top 28 bits of the CMAC digest == resp.mac28. Nothing here is guessed;
    the resident computed mac28/fv4 with the EPS's own stock SecOC encoder.
    """
    if resp.status != 0:
        raise ValueError(f"signer status {resp.status}, refusing to assemble frame")
    flag = resp.fv4 & 0xF
    trailer = bytes.fromhex(f"{flag:01x}{resp.mac28:07x}")
    return bytes(payload4[:4]) + trailer


class SignerTransport:
    """Drive the EPS-resident signer. send_one(addr:int, data:bytes); recv()->list[(addr,data)]."""
    def __init__(self, send_one, recv, inter_frame=0.002, timeout=0.08):
        self._send_one = send_one
        self._recv = recv
        self.inter_frame = inter_frame
        self.timeout = timeout

    def sign(self, application: bytes, seq: int) -> Response:
        for fr in build_request(application, seq):
            self._send_one(REQUEST_ID, fr)
            time.sleep(self.inter_frame)
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            for addr, data in self._recv():
                if addr == RESPONSE_ID and len(data) >= 8 and data[0] == RESPONSE_MAGIC:
                    try:
                        return parse_response(bytes(data), seq)
                    except ValueError:
                        continue
            time.sleep(0.0005)
        raise TimeoutError(f"no signer response for seq {seq}")

    def sign_message(self, data_id: int, payload: bytes, seq: int) -> bytes:
        """Round-trip one TSS2.5 SecOC message: returns the completed 8-byte authenticated frame.

        data_id is the CAN ID (0x2E4 or 0x131); payload is the stock message's bytes
        (only the first 4 are authenticated). Raises TimeoutError if the resident does
        not answer and ValueError if it answers with a non-zero status.
        """
        resp = self.sign(tss_application(data_id, payload, seq), seq)
        return assemble_secoc_frame(payload, resp)

    def sign_sync(self, trip_cnt: int, reset_cnt: int, seq: int = 1) -> int:
        """Round-trip a SECOC_SYNCHRONIZATION sync-MAC; returns the 28-bit authenticator."""
        resp = self.sign(build_sync_application(trip_cnt, reset_cnt), seq)
        if resp.status != 0:
            raise ValueError(f"sync signer status {resp.status}")
        return resp.mac28
