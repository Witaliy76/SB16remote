"""Connection session tests: PING -> PROTOCOL_INFO -> DEVICE_INFO -> SESSION_OPEN.

``DFE_proto`` ``docs/PROTOCOL.md`` (``v1.0.0-rc1``) §1.1-§1.4, §2.1-§2.2, §27.
Every test drives a :class:`connection_session.ConnectionSession` directly with
frames and a fake clock, and a scripted ``send`` that records what went out: no
threads, no ports, so a failure points at the state machine.

The contract points the stage brief calls out are one test each:

* the step order of §1.1, and that the implicit session of §2.1 is enough when
  bit 0 is not announced;
* §1.2 "one PONG does not prove DFE" — a PONG with another protocol version ends
  the probe instead of asking for PROTOCOL_INFO;
* §2.1 BOOTED may come before the handshake, and the host must not wait for it;
* a refused SESSION_OPEN degrades to the implicit session, a lost one is retried;
* §2.2 the heartbeat goes out every ``heartbeat_s``;
* ACK BUSY waits and retries, malformed frames restart instead of raising.
"""

import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import connection_session as cs  # noqa: E402
import proto_v1  # noqa: E402

CLIENT_ID = bytes(range(0xA0, 0xB0))
DEVICE_ID = b"SB16DEMO-0000001"


def pong_payload(proto: int = proto_v1.DSP_PROTO_VERSION_V1) -> bytes:
    return struct.pack("<BBBH", proto, 0, 1, 1)


def protocol_info_payload(
    *, major: int = 1, features: int = proto_v1.PROTO_FEAT_SESSION, session_id: int = 7
) -> bytes:
    return struct.pack(
        "<BBBBHBHIII", major, 0, 0, 0, 520, 4, 1, features, session_id, 1
    )


def device_info_payload(*, boot_id: int = 0x1234ABCD, name: str = "SB16") -> bytes:
    out = bytearray(DEVICE_ID)
    out += struct.pack("<I", boot_id)
    out += bytes([1, 1, 1, 0])
    out += codec.encode_tlv(codec.TLV_NAME, name.encode("utf-8"))
    out += codec.encode_tlv(codec.TLV_FW_VERSION, b"0.1.1")
    return bytes(out)


def session_info_payload(
    *, session_id: int = 11, role: int = proto_v1.ROLE_CONTROLLER, heartbeat: int = 0
) -> bytes:
    return struct.pack("<IBBBBI", session_id, role, 4, heartbeat, 0, 0x1234ABCD)


def frame(msg_type: int, payload: bytes = b"", seq: int = 0, flags: int = 0) -> codec.Frame:
    return codec.Frame(type=msg_type, flags=flags, seq=seq, payload=payload)


class Harness:
    """A session plus the frames it sent and the links it produced."""

    def __init__(self, now: float = 1000.0, **kwargs) -> None:
        self.now = now
        self.sent = []          # (msg_type, payload, want_ack, seq)
        self.links = []
        self.seq = 0
        self.session = cs.ConnectionSession(
            self._send, clock=self.clock, client_id=CLIENT_ID,
            on_link=self.links.append, **kwargs
        )

    def clock(self) -> float:
        return self.now

    def _send(self, msg_type: int, payload: bytes, want_ack: bool, seq=None):
        if seq is None:
            self.seq = (self.seq + 1) & 0xFF
            seq = self.seq
        self.sent.append((msg_type, payload, want_ack, seq))
        return seq

    def advance(self, dt: float) -> None:
        self.now += dt

    def last_seq(self) -> int:
        return self.sent[-1][3]

    def sent_types(self):
        return [t for t, _p, _a, _s in self.sent]

    def feed(self, f: codec.Frame) -> bool:
        return self.session.on_frame(f, self.now)

    def tick(self) -> None:
        self.session.tick(self.now)

    def ack(self, seq: int, result: int = codec.ACK_OK) -> None:
        self.feed(frame(codec.MSG_ACK, bytes([seq, result]), flags=codec.FLAG_IS_ACK))

    def run_to_device_info(self, *, features: int = proto_v1.PROTO_FEAT_SESSION) -> None:
        """Drive the handshake as far as DEVICE_INFO answered."""
        self.session.start(self.now)
        self.tick()
        self.feed(frame(proto_v1.MSG_PONG, pong_payload()))
        self.tick()
        self.feed(frame(proto_v1.MSG_PROTOCOL_INFO, protocol_info_payload(features=features)))
        self.tick()
        self.feed(frame(proto_v1.MSG_DEVICE_INFO, device_info_payload()))


class TestHappyPath(unittest.TestCase):
    def test_step_order_of_section_1_1(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        self.assertEqual(h.sent_types(), [proto_v1.MSG_PING])
        self.assertTrue(h.sent[0][2], "PING must ask for an ACK")

        h.feed(frame(proto_v1.MSG_PONG, pong_payload()))
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_GET_PROTOCOL_INFO)

        h.feed(frame(proto_v1.MSG_PROTOCOL_INFO, protocol_info_payload()))
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_GET_DEVICE_INFO)

        h.feed(frame(proto_v1.MSG_DEVICE_INFO, device_info_payload()))
        # Bit 0 is announced, so SESSION_OPEN is the next step (§1.1 step 4).
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_SESSION_OPEN)
        self.assertEqual(h.session.phase, cs.SESSION_OPEN)

        seq = h.last_seq()
        h.ack(seq, codec.ACK_OK)
        h.feed(frame(proto_v1.MSG_SESSION_INFO, session_info_payload()))

        self.assertTrue(h.session.done)
        self.assertEqual(len(h.links), 1)
        link = h.links[0]
        self.assertEqual(link.session_id, 11)
        self.assertEqual(link.granted_role, proto_v1.ROLE_CONTROLLER)
        self.assertTrue(link.can_write)
        self.assertFalse(link.implicit_session)

    def test_session_open_payload_shape(self):
        h = Harness()
        h.run_to_device_info()
        h.tick()
        payload = h.sent[-1][1]
        self.assertEqual(payload[:16], CLIENT_ID)
        self.assertEqual(payload[16], proto_v1.ROLE_CONTROLLER)
        self.assertEqual(payload[17], len("SB16remote"))
        self.assertEqual(payload[18:28], b"SB16remote")
        self.assertEqual(payload[28], 3)
        self.assertEqual(payload[29:32], b"0.1")
        self.assertEqual(struct.unpack("<I", payload[32:36])[0], 0)

    def test_no_session_bit_means_implicit_session(self):
        """§2.2: bit 0 absent — §2.1 already gives the channel a session."""
        h = Harness()
        h.run_to_device_info(features=0)
        # Nothing more to ask: the link is ready right after DEVICE_INFO.
        self.assertTrue(h.session.done)
        self.assertEqual(h.sent_types().count(proto_v1.MSG_SESSION_OPEN), 0)
        link = h.links[0]
        self.assertTrue(link.implicit_session)
        self.assertEqual(link.session_id, 7, "PROTOCOL_INFO carries the implicit session id")
        self.assertEqual(link.granted_role, proto_v1.ROLE_CONTROLLER)
        self.assertTrue(link.can_write)
        self.assertEqual(link.heartbeat_s, 0)

    def test_protocol_info_session_id_is_used_when_implicit(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(proto_v1.MSG_PONG, pong_payload()))
        h.tick()
        h.feed(frame(proto_v1.MSG_PROTOCOL_INFO,
                     protocol_info_payload(features=0, session_id=42)))
        h.tick()
        h.feed(frame(proto_v1.MSG_DEVICE_INFO, device_info_payload()))
        self.assertEqual(h.links[0].session_id, 42)

    def test_booted_before_handshake_does_not_change_the_order(self):
        """§2.1: BOOTED may arrive first; the host must not wait for it."""
        h = Harness()
        h.session.start(h.now)
        h.tick()
        # A BOOTED that arrives before any answer is simply not ours to consume.
        self.assertFalse(h.feed(frame(codec.MSG_EVENT, bytes([codec.EVT_BOOTED]))))
        self.assertEqual(h.session.phase, cs.PING)
        h.feed(frame(proto_v1.MSG_PONG, pong_payload()))
        self.assertEqual(h.session.phase, cs.PROTOCOL_INFO)


class TestNotDfe(unittest.TestCase):
    def test_other_protocol_version_stops_the_probe(self):
        """§1.2: the same PING exists elsewhere; one PONG does not prove DFE."""
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(proto_v1.MSG_PONG, pong_payload(proto=1)))
        self.assertEqual(h.session.phase, cs.FAILED)
        self.assertEqual(h.links, [])
        # No further request goes out: the host has nothing to say to v0 here.
        before = list(h.sent_types())
        h.tick()
        self.assertEqual(h.sent_types(), before)

    def test_protocol_info_with_another_major_stops(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(proto_v1.MSG_PONG, pong_payload()))
        h.tick()
        h.feed(frame(proto_v1.MSG_PROTOCOL_INFO, protocol_info_payload(major=2)))
        self.assertEqual(h.session.phase, cs.FAILED)
        self.assertEqual(h.links, [])


class TestSessionRefused(unittest.TestCase):
    def test_unsupported_falls_back_to_the_implicit_session(self):
        """§2.1: the implicit session always exists, so a refusal is not fatal."""
        h = Harness()
        h.run_to_device_info()
        h.tick()
        h.ack(h.last_seq(), codec.ACK_UNSUPPORTED)
        self.assertTrue(h.session.done)
        link = h.links[0]
        self.assertTrue(link.implicit_session)
        self.assertEqual(h.session.stats.unsupported, 1)
        self.assertEqual(h.session.stats.restarts, 0)

    def test_failed_also_falls_back(self):
        h = Harness()
        h.run_to_device_info()
        h.tick()
        h.ack(h.last_seq(), codec.ACK_FAILED)
        self.assertTrue(h.session.done)
        self.assertTrue(h.links[0].implicit_session)

    def test_observer_role_cannot_write(self):
        h = Harness()
        h.run_to_device_info()
        h.tick()
        h.ack(h.last_seq(), codec.ACK_OK)
        h.feed(frame(proto_v1.MSG_SESSION_INFO,
                     session_info_payload(role=proto_v1.ROLE_OBSERVER)))
        self.assertFalse(h.links[0].can_write)

    def test_bad_arg_restarts_instead_of_falling_back(self):
        """BAD_ARG on a request we built ourselves is a host/firmware disagreement."""
        h = Harness()
        h.run_to_device_info()
        h.tick()
        h.ack(h.last_seq(), codec.ACK_BAD_ARG)
        self.assertEqual(h.session.stats.restarts, 1)
        self.assertEqual(h.session.phase, cs.PING)


class TestRetries(unittest.TestCase):
    def test_timeout_retries_then_fails(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        self.assertEqual(len(h.sent), 1)
        for _ in range(cs.MAX_ATTEMPTS):
            h.advance(cs.REQUEST_TIMEOUT_S + 0.01)
            h.tick()
        self.assertEqual(h.session.phase, cs.FAILED)
        self.assertEqual(h.session.stats.timeouts, cs.MAX_ATTEMPTS)
        self.assertEqual(len(h.sent), cs.MAX_ATTEMPTS)

    def test_retry_reuses_the_same_seq(self):
        """§4.2: a repeat must repeat ``seq`` and content, or it is a new command."""
        h = Harness()
        h.session.start(h.now)
        h.tick()
        first = h.sent[0]
        h.advance(cs.REQUEST_TIMEOUT_S + 0.01)
        h.tick()
        second = h.sent[1]
        self.assertEqual(second[0], first[0], "same message type")
        self.assertEqual(second[1], first[1], "same payload")
        self.assertEqual(second[3], first[3], "same seq")

    def test_busy_waits_then_retries_the_same_request(self):
        h = Harness()
        h.run_to_device_info()
        h.tick()
        seq = h.last_seq()
        h.ack(seq, codec.ACK_BUSY)
        self.assertEqual(h.session.stats.busy, 1)
        # Nothing goes out during the BUSY wait, then the same request repeats.
        h.advance(cs.BUSY_WAIT_S / 2)
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_SESSION_OPEN)
        self.assertEqual(h.sent[-1][1], h.session._open_payload)
        h.advance(cs.BUSY_WAIT_S)
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_SESSION_OPEN)

    def test_malformed_reply_restarts_without_raising(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        # PONG needs 5 bytes; 3 is a damaged frame, not an exception.
        h.feed(frame(proto_v1.MSG_PONG, b"\x03\x00\x01"))
        self.assertEqual(h.session.stats.bad_frames, 1)
        self.assertEqual(h.session.stats.restarts, 1)
        self.assertEqual(h.session.phase, cs.PING)

    def test_garbage_after_restart_budget_fails(self):
        h = Harness()
        h.session.start(h.now)
        for _ in range(cs.MAX_RESTARTS + 1):
            h.tick()
            h.feed(frame(proto_v1.MSG_PONG, b"\x03\x00\x01"))
        self.assertEqual(h.session.phase, cs.FAILED)
        self.assertEqual(h.links, [])

    def test_late_reply_from_a_previous_phase_is_ignored(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(proto_v1.MSG_PONG, pong_payload()))
        h.tick()
        self.assertEqual(h.session.phase, cs.PROTOCOL_INFO)
        # A second PONG is late, not an answer to GET_PROTOCOL_INFO.
        self.assertFalse(h.feed(frame(proto_v1.MSG_PONG, pong_payload())))
        self.assertEqual(h.session.phase, cs.PROTOCOL_INFO)


class TestHeartbeat(unittest.TestCase):
    def test_heartbeat_pings_at_the_announced_interval(self):
        """§2.2: with ``heartbeat_s > 0`` the module closes the session on silence."""
        h = Harness()
        h.run_to_device_info()
        h.tick()
        h.ack(h.last_seq(), codec.ACK_OK)
        h.feed(frame(proto_v1.MSG_SESSION_INFO, session_info_payload(heartbeat=5)))
        self.assertEqual(h.links[0].heartbeat_s, 5)

        before = h.sent_types().count(proto_v1.MSG_PING)
        h.advance(4.0)
        h.tick()
        self.assertEqual(h.sent_types().count(proto_v1.MSG_PING), before,
                         "no heartbeat before the interval")
        h.advance(1.5)
        h.tick()
        self.assertEqual(h.sent_types().count(proto_v1.MSG_PING), before + 1)
        self.assertEqual(h.session.stats.heartbeats, 1)

    def test_no_heartbeat_when_the_module_says_zero(self):
        h = Harness()
        h.run_to_device_info()
        h.tick()
        h.ack(h.last_seq(), codec.ACK_OK)
        h.feed(frame(proto_v1.MSG_SESSION_INFO, session_info_payload(heartbeat=0)))
        h.advance(60.0)
        h.tick()
        self.assertEqual(h.sent_types().count(proto_v1.MSG_PING), 1)
        self.assertEqual(h.session.stats.heartbeats, 0)


class TestVolumeOwner(unittest.TestCase):
    """§27: VOLUME_OWNER is answered with DSP_VOLUME, and owner 1 blocks host writes."""

    def test_owner_comes_from_the_volume_state(self):
        payload = struct.pack("<hBbBII", -1400, 0, 0, proto_v1.OWNER_MODULE, 5, 11)
        owner = cs.decode_volume_owner_reply(payload)
        self.assertEqual(owner.owner, proto_v1.OWNER_MODULE)
        self.assertEqual(owner.name, "module")
        self.assertFalse(owner.host_may_write)

    def test_shared_owner_allows_writes(self):
        payload = struct.pack("<hBbBII", -1400, 0, 0, proto_v1.OWNER_SHARED, 5, 11)
        owner = cs.decode_volume_owner_reply(payload)
        self.assertEqual(owner.name, "shared")
        self.assertTrue(owner.host_may_write)

    def test_host_owner_allows_writes(self):
        payload = struct.pack("<hBbBII", -1400, 0, 0, proto_v1.OWNER_HOST, 5, 11)
        self.assertTrue(cs.decode_volume_owner_reply(payload).host_may_write)

    def test_unknown_owner_is_named_not_guessed(self):
        payload = struct.pack("<hBbBII", -1400, 0, 0, 9, 5, 11)
        owner = cs.decode_volume_owner_reply(payload)
        self.assertEqual(owner.name, "owner 9")
        self.assertTrue(owner.host_may_write)


class TestConstruction(unittest.TestCase):
    def test_bad_client_id_fails_at_construction(self):
        with self.assertRaises(ValueError):
            cs.ConnectionSession(
                lambda *a: 0, clock=lambda: 0.0, client_id=b"short"
            )

    def test_stop_forgets_the_link(self):
        h = Harness()
        h.run_to_device_info(features=0)
        self.assertTrue(h.session.done)
        h.session.stop()
        self.assertEqual(h.session.phase, cs.IDLE)
        self.assertIsNone(h.session.link)
        self.assertFalse(h.feed(frame(proto_v1.MSG_PONG, pong_payload())))


if __name__ == "__main__":
    unittest.main()
