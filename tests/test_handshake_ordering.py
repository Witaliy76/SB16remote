"""PRE-G1.A: handshake ordering regression tests at the ``PultTransport`` boundary.

DFE v1 (``DFE_proto`` tag ``v1.0.0-rc2``, §1.1) fixes the order in which a host
talks to a module after it connects:

    PING -> PONG, GET_PROTOCOL_INFO -> PROTOCOL_INFO, GET_DEVICE_INFO ->
    DEVICE_INFO, SESSION_OPEN -> SESSION_INFO (only when announced), the DSP
    model read (CAPS / DESC / STATE), and only then the meter list and
    SUBSCRIBE.

These tests pin that order on the wire. Everything runs through the real
``PultTransport`` thread, with the same ``FakeSerial`` and ``FakeClock`` as
``tests/test_transport.py``; the module side is scripted frame by frame, so a
test can hold a reply back and assert that nothing forbidden is sent meanwhile.
The clock is frozen unless a test advances it, which keeps every retry timer
out of the picture: any frame that shows up is there because of an ordering
decision, not because of a timeout.

What is "ready" (the interpretation these tests pin):

* ``GET_METER_DESC`` may go out only after the handshake produced a link
  (``on_link``), never before.
* ``SUBSCRIBE`` and ``SET_VOLUME`` may go out only after the model read is
  complete (``on_model``).
* A ``SUBSCRIBE`` carrying BLOCK_METERS needs the ``meters_fp | mask`` tail of
  the *current* session, so it may go out only after ``on_meter_list``.
* BOOTED / reconnect start the whole sequence over and forget meter numbers and
  any queued volume.

Several of these tests are expected to fail against the current transport: they
document the defects PRE-G1.B has to fix. They must not be "fixed" by relaxing
the assertions.
"""

from __future__ import annotations

import dataclasses
import pathlib
import struct
import sys
import time
import unittest
from typing import Dict, List, Optional, Tuple

_TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS.parent))
sys.path.insert(0, str(_TESTS))
import codec  # noqa: E402
import demo_module as dm  # noqa: E402
import proto_v1  # noqa: E402
import transport as tr  # noqa: E402
from test_connection_session import (  # noqa: E402
    device_info_payload,
    pong_payload,
    protocol_info_payload,
    session_info_payload,
)
from test_transport import (  # noqa: E402
    FakeClock,
    FakeSerial,
    RecordingCallbacks,
    decode_tx,
    wait_until,
)

PING = codec.MSG_PING
GET_PROTOCOL_INFO = proto_v1.MSG_GET_PROTOCOL_INFO
GET_DEVICE_INFO = proto_v1.MSG_GET_DEVICE_INFO
SESSION_OPEN = proto_v1.MSG_SESSION_OPEN
GET_CAPS = codec.MSG_DSP_GET_CAPS
GET_DESC = codec.MSG_DSP_GET_DESC
GET_STATE = codec.MSG_DSP_GET_STATE
GET_METER_DESC = proto_v1.MSG_GET_METER_DESC
GET_BYPASS = proto_v1.MSG_BYPASS
GET_VOLUME_STATE = proto_v1.MSG_VOLUME
SUBSCRIBE = codec.MSG_DSP_SUBSCRIBE
SET_VOLUME = codec.MSG_DSP_SET_VOLUME

DEVICE_STATE_TYPES = frozenset({GET_BYPASS, GET_VOLUME_STATE})

MODEL_TYPES = frozenset({GET_CAPS, GET_DESC, GET_STATE})
V1_ONLY_TYPES = frozenset({
    GET_PROTOCOL_INFO, GET_DEVICE_INFO, SESSION_OPEN, GET_METER_DESC,
})

_NAMES = {
    PING: "PING",
    GET_PROTOCOL_INFO: "GET_PROTOCOL_INFO",
    GET_DEVICE_INFO: "GET_DEVICE_INFO",
    SESSION_OPEN: "SESSION_OPEN",
    GET_CAPS: "GET_CAPS",
    GET_DESC: "GET_DESC",
    GET_STATE: "GET_STATE",
    GET_METER_DESC: "GET_METER_DESC",
    GET_BYPASS: "GET_BYPASS",
    GET_VOLUME_STATE: "GET_VOLUME_READ",
    SUBSCRIBE: "SUBSCRIBE",
    SET_VOLUME: "SET_VOLUME",
    codec.MSG_ACK: "ACK",
}

FEAT_SESSION = proto_v1.PROTO_FEAT_SESSION
FEAT_NONE = 0

WAIT_S = 2.0
QUIET_S = 0.06


def parse_subscribe(payload: bytes):
    """``(mask, hz, tail)``; tail is ``(meters_fp, mask_len, bits, well_formed)`` or None."""
    mask, hz = struct.unpack_from("<HB", payload, 0)
    if len(payload) <= 3:
        return mask, hz, None
    fp, mask_len = struct.unpack_from("<IB", payload, 3)
    raw = payload[8:8 + mask_len]
    bits = {
        i * 8 + b for i, byte in enumerate(raw) for b in range(8) if (byte >> b) & 1
    }
    return mask, hz, (fp, mask_len, bits, len(raw) == mask_len and len(payload) == 8 + mask_len)


def label(f: codec.Frame) -> str:
    name = _NAMES.get(f.type, f"0x{f.type:02X}")
    if f.type == SUBSCRIBE and len(f.payload) >= 3:
        mask, hz, tail = parse_subscribe(f.payload)
        extra = f"mask=0x{mask:04X},hz={hz}" + (",tail" if tail else "")
        return f"{name}[{extra}]"
    if f.type == SET_VOLUME and len(f.payload) == 0:
        return "GET_VOLUME_READ"
    if f.type == SET_VOLUME and len(f.payload) >= 4:
        return f"{name}[{struct.unpack_from('<h', f.payload, 0)[0]}]"
    return name


def volume_of(f: codec.Frame) -> int:
    return struct.unpack_from("<h", f.payload, 0)[0]


def make_module(
    clock,
    *,
    v1: bool = True,
    model_version: int = 1,
    drop_meters: int = 0,
) -> dm.FakeModule:
    """The demo module as a response oracle for model / meter list / subscribe.

    ``drop_meters`` removes that many meters from the front of the list and
    renumbers the rest, so a rebooted module has a different ``meters_fp`` and
    different numbers than the one before it.
    """
    mod = dm.FakeModule(clock=clock, model_version=model_version, v1_handshake=v1)
    if drop_meters:
        kept = mod._meter_records[drop_meters:]
        mod._meter_records = tuple(
            dataclasses.replace(rec, index=i) for i, rec in enumerate(kept)
        )
        mod._meters_fp = proto_v1.meters_fingerprint(
            [rec.meter_id for rec in mod._meter_records]
        )
    mod.test_meters_fp = mod._meters_fp
    mod.test_meter_count = len(mod._meter_records)
    return mod


def drain(module: dm.FakeModule) -> bytes:
    out = bytearray()
    while True:
        chunk = module.pop_to_host(4096)
        if not chunk:
            return bytes(out)
        out.extend(chunk)


class Bench:
    """A ``PultTransport`` on a ``FakeSerial`` with a hand-driven module on the far end."""

    def __init__(self, *, v1: bool = True, model_version: int = 1) -> None:
        self.clock = FakeClock()
        self.rec = RecordingCallbacks()
        self.serials: List[FakeSerial] = []
        #: (name, epoch, frames written on the current serial when it fired)
        self.marks: List[Tuple[str, int, int]] = []
        self.epoch = 0
        #: epoch -> (serial index, first frame index that belongs to the epoch)
        self._epoch_info: Dict[int, Tuple[int, int]] = {}
        self._served: Dict[int, set] = {}
        self.module = make_module(self.clock, v1=v1, model_version=model_version)
        self._attach(self.module)

        cbs = dataclasses.replace(
            self.rec.as_callbacks(),
            on_link=lambda link: self._mark("link"),
            on_model=lambda model: self._mark("model"),
            on_meter_list=lambda info: self._mark("meter_list"),
        )
        self.t = tr.PultTransport(
            cbs,
            clock=self.clock,
            serial_factory=self._factory,
            find_port=lambda: "COM9",
        )

    # ---- plumbing ---------------------------------------------------------

    def _attach(self, module: dm.FakeModule) -> None:
        module.on_host_connected()
        drain(module)  # the demo's own BOOTED on first contact is not part of the script

    def _factory(self, port: str) -> FakeSerial:
        ser = FakeSerial()
        ser.port = port
        ser.dtr = False
        ser.rts = False
        ser.open()
        if self.serials:
            # A reopen is a new connection: new epoch, new module incarnation.
            self.epoch += 1
        self.serials.append(ser)
        self._epoch_info[self.epoch] = (len(self.serials) - 1, 0)
        self._served[len(self.serials) - 1] = set()
        return ser

    def _mark(self, name: str) -> None:
        self.marks.append((name, self.epoch, len(self.ser.writes)))

    @property
    def ser(self) -> FakeSerial:
        return self.serials[-1]

    def frames(self) -> List[codec.Frame]:
        return decode_tx(self.ser.writes)

    def names(self, since: int = 0) -> List[str]:
        return [label(f) for f in self.frames()[since:]]

    def _served_set(self) -> set:
        return self._served[len(self.serials) - 1]

    def start(self) -> None:
        self.t.start(port=None)
        self.wait(lambda: bool(self.serials) and len(self.ser.writes) >= 1, "first frame")

    def stop(self) -> None:
        self.t.stop()

    # ---- diagnostics ------------------------------------------------------

    def dump(self) -> str:
        frames = self.frames()
        marks_at: Dict[int, List[str]] = {}
        for name, epoch, n in self.marks:
            serial_idx = self._epoch_info[epoch][0]
            if serial_idx == len(self.serials) - 1:
                marks_at.setdefault(n, []).append(f"<{name} e{epoch}>")
        parts: List[str] = []
        for i, f in enumerate(frames):
            parts.extend(marks_at.pop(i, []))
            parts.append(f"#{i} {label(f)}")
        for n in sorted(marks_at):
            parts.extend(marks_at[n])
        return " -> ".join(parts) if parts else "(nothing sent)"

    def wait(self, pred, what: str, timeout_s: float = WAIT_S) -> None:
        if not wait_until(pred, timeout_s=timeout_s):
            raise AssertionError(f"timed out waiting for {what}\n  outbound: {self.dump()}")

    def quiet(self, seconds: float = QUIET_S) -> None:
        """Let the serial thread run a few dozen loops with a frozen clock."""
        time.sleep(seconds)

    # ---- scripted module --------------------------------------------------

    def push_frame(self, msg_type: int, payload: bytes = b"", flags: int = 0, seq: int = 0) -> None:
        self.ser.push(codec.encode_frame(msg_type, payload, flags, seq))

    def _find_unserved(self, types, since: int = 0):
        served = self._served_set()
        for i, f in enumerate(self.frames()):
            if i >= since and i not in served and f.type in types:
                return i, f
        return None

    def take(self, types, what: str, since: int = 0):
        """Wait for the oldest unserved frame of one of ``types`` and mark it served."""
        hit_box: list = []

        def found() -> bool:
            hit = self._find_unserved(types, since)
            if hit:
                hit_box.append(hit)
            return bool(hit)

        self.wait(found, what)
        i, f = hit_box[0]
        self._served_set().add(i)
        return i, f

    def answer_with_module(self, f: codec.Frame) -> None:
        raw = codec.encode_frame(f.type, f.payload, f.flags, f.seq)
        self.module.feed_from_host(raw)
        data = drain(self.module)
        if data:
            self.ser.push(data)

    def serve_pong(self, proto: int = proto_v1.DSP_PROTO_VERSION_V1) -> None:
        _i, f = self.take({PING}, "PING")
        self.push_frame(proto_v1.MSG_PONG, pong_payload(proto))

    def serve_protocol_info(self, features: int = FEAT_SESSION) -> None:
        self.take({GET_PROTOCOL_INFO}, "GET_PROTOCOL_INFO")
        self.push_frame(proto_v1.MSG_PROTOCOL_INFO, protocol_info_payload(features=features))

    def serve_device_info(self) -> None:
        self.take({GET_DEVICE_INFO}, "GET_DEVICE_INFO")
        self.push_frame(proto_v1.MSG_DEVICE_INFO, device_info_payload())

    def serve_session_open(self, role: int = proto_v1.ROLE_CONTROLLER) -> None:
        _i, f = self.take({SESSION_OPEN}, "SESSION_OPEN")
        self.push_frame(
            codec.MSG_ACK, bytes([f.seq, codec.ACK_OK]), flags=codec.FLAG_IS_ACK
        )
        self.push_frame(proto_v1.MSG_SESSION_INFO, session_info_payload(role=role))

    def serve_handshake(
        self, *, session: bool = True, role: int = proto_v1.ROLE_CONTROLLER
    ) -> None:
        self.serve_pong()
        self.serve_protocol_info(FEAT_SESSION if session else FEAT_NONE)
        self.serve_device_info()
        if session:
            self.serve_session_open(role)

    def has_mark(self, name: str, epoch: Optional[int] = None) -> bool:
        epoch = self.epoch if epoch is None else epoch
        return any(n == name and e == epoch for n, e, _c in self.marks)

    def serve_until(self, mark: str, types, *, since: int = 0) -> None:
        """Answer frames of ``types`` through the module until ``mark`` fires."""
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            if self.has_mark(mark):
                return
            hit = self._find_unserved(types, since)
            if hit:
                i, f = hit
                self._served_set().add(i)
                self.answer_with_module(f)
                continue
            time.sleep(0.003)
        raise AssertionError(f"never reached {mark!r}\n  outbound: {self.dump()}")

    def _find_device_state_read(self, since: int = 0):
        served = self._served_set()
        for i, f in enumerate(self.frames()):
            if i < since or i in served:
                continue
            if f.type == GET_BYPASS and len(f.payload) == 0:
                return i, f
            if f.type == GET_VOLUME_STATE and len(f.payload) == 0:
                return i, f
        return None

    def serve_device_state_reads(self, since: int = 0) -> None:
        """§16 / §17 reads that precede the first SUBSCRIBE on a v1 link."""
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            if getattr(self.t, "_device_state_done", True):
                return
            hit = self._find_device_state_read(since)
            if hit:
                i, f = hit
                self._served_set().add(i)
                self.answer_with_module(f)
                continue
            time.sleep(0.003)
        raise AssertionError(
            f"device state reads did not finish\n  outbound: {self.dump()}"
        )

    def serve_subscribe_with_tail(self, since: int = 0) -> int:
        """Answer the first BLOCK_METERS SUBSCRIBE; earlier plain ones stay unanswered."""
        box: list = []

        def found() -> bool:
            served = self._served_set()
            for i, f in enumerate(self.frames()):
                if i < since or i in served or f.type != SUBSCRIBE:
                    continue
                if parse_subscribe(f.payload)[0] & proto_v1.STREAM_BLOCK_METERS:
                    box.append((i, f))
                    return True
            return False

        self.wait(found, "SUBSCRIBE with BLOCK_METERS")
        i, f = box[0]
        served = self._served_set()
        for j, g in enumerate(self.frames()):
            if j < i and g.type == SUBSCRIBE:
                served.add(j)
        served.add(i)
        self.answer_with_module(f)
        return i

    def pump_meters(self) -> None:
        before = len(self.rec.meters)
        self.clock.advance(0.1)
        self.module.tick(self.clock())
        data = drain(self.module)
        self.ser.push(data)
        self.wait(lambda: len(self.rec.meters) > before, "a METERS frame")

    def bring_up(self, *, session: bool = True) -> None:
        """Connect and run every stage to a steady, subscribed link."""
        self.start()
        self.serve_handshake(session=session)
        self.serve_until("model", MODEL_TYPES)
        self.serve_until("meter_list", {GET_METER_DESC})
        self.serve_device_state_reads()
        self.serve_subscribe_with_tail()
        self.pump_meters()

    def boot(self, new_module: dm.FakeModule) -> int:
        """The module restarts: a fresh incarnation says BOOTED. Returns the first new frame index."""
        boot_idx = len(self.ser.writes)
        served = self._served_set()
        served.update(range(boot_idx))
        self.epoch += 1
        self._epoch_info[self.epoch] = (len(self.serials) - 1, boot_idx)
        self.module = new_module
        self._attach(new_module)
        seen = len(self.rec.events)
        self.push_frame(codec.MSG_EVENT, bytes([codec.EVT_BOOTED]))
        self.wait(lambda: len(self.rec.events) > seen, "the BOOTED event to be handled")
        return boot_idx

    # ---- ordering checks --------------------------------------------------

    def ordering_violations(
        self, epoch: int, module: dm.FakeModule, only=None
    ) -> List[str]:
        """Frames of ``epoch`` that broke the order; ``only`` limits which types are judged."""
        serial_idx, start = self._epoch_info[epoch]
        frames = decode_tx(self.serials[serial_idx].writes)
        first: Dict[str, int] = {}
        for name, e, n in self.marks:
            if e == epoch:
                first.setdefault(name, n)
        link, model, mlist = first.get("link"), first.get("model"), first.get("meter_list")
        out: List[str] = []
        for i, f in enumerate(frames):
            if i < start or (only is not None and f.type not in only):
                continue
            tag = f"#{i} {label(f)}"
            if f.type == GET_METER_DESC and (link is None or i < link):
                out.append(f"{tag} sent before the handshake completed")
            if f.type == SET_VOLUME and (model is None or i < model):
                out.append(f"{tag} sent before the model read completed")
            if f.type == SUBSCRIBE:
                if model is None or i < model:
                    out.append(f"{tag} sent before the model read completed")
                mask, _hz, tail = parse_subscribe(f.payload)
                if mask & proto_v1.STREAM_BLOCK_METERS:
                    if tail is None:
                        out.append(f"{tag} has BLOCK_METERS but no meters_fp/mask tail")
                    else:
                        fp, _n, bits, ok = tail
                        if mlist is None or i < mlist:
                            out.append(f"{tag} carries a tail before the meter list was read")
                        if not ok:
                            out.append(f"{tag} has a malformed tail")
                        if fp != module.test_meters_fp:
                            out.append(
                                f"{tag} carries meters_fp 0x{fp:08X}, module has "
                                f"0x{module.test_meters_fp:08X}"
                            )
                        if any(b >= module.test_meter_count for b in bits):
                            out.append(f"{tag} selects a meter number the module does not have")
                elif tail is not None:
                    out.append(f"{tag} has a tail without BLOCK_METERS")
        return out

    def assert_ordered(
        self, testcase: unittest.TestCase, epoch: int, module: dm.FakeModule, only=None
    ) -> None:
        bad = self.ordering_violations(epoch, module, only)
        if bad:
            testcase.fail(
                "ordering violations in epoch %d:\n  - %s\n  outbound: %s"
                % (epoch, "\n  - ".join(bad), self.dump())
            )


class BenchTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def assertSent(self, expected: List[str], since: int = 0, msg: str = "") -> None:
        got = self.b.names(since)
        if got != expected:
            self.fail(
                f"{msg}\n  expected: {expected}\n  got:      {got}\n  outbound: {self.b.dump()}"
            )

    def assertNoneOf(self, forbidden, since: int = 0, msg: str = "") -> None:
        bad = []
        for i, f in enumerate(self.b.frames()[since:], start=since):
            if f.type not in forbidden:
                continue
            if f.type == SET_VOLUME and len(f.payload) == 0:
                continue
            bad.append(f"#{i} {label(f)}")
        if bad:
            self.fail(f"{msg}: forbidden frames {bad}\n  outbound: {self.b.dump()}")


# ---- T01: first frame ------------------------------------------------------


class TestT01Initial(BenchTestCase):
    def test_first_frame_is_ping_and_nothing_else_until_the_pong(self):
        """§1.1 step 1: PING only. No SUBSCRIBE, METER_DESC, SET or model read yet."""
        self.b.start()
        self.b.quiet()
        self.assertSent(["PING"], msg="connect must open with PING alone")

    def test_user_intents_do_not_jump_the_handshake(self):
        """A volume or subscription request made right after open waits for the link."""
        self.b.start()
        self.b.t.set_volume(-1000, 0, 0)
        self.b.t.set_subscription(proto_v1.STREAM_LEVELS | proto_v1.STREAM_BLOCK_METERS, 20)
        self.b.clock.advance(0.3)  # below every retry timeout: no PING retry either
        self.b.quiet()
        self.assertSent(["PING"], msg="only the handshake request may be in flight")


# ---- T02: handshake stage by stage ----------------------------------------


class TestT02HandshakeStages(BenchTestCase):
    def test_explicit_session_one_stage_at_a_time(self):
        b = self.b
        b.start()
        b.quiet()
        self.assertSent(["PING"], msg="stage 1")

        b.serve_pong()
        b.wait(lambda: len(b.ser.writes) >= 2, "GET_PROTOCOL_INFO")
        b.quiet()
        self.assertSent(["PING", "GET_PROTOCOL_INFO"], msg="after PONG")

        b.serve_protocol_info(FEAT_SESSION)
        b.wait(lambda: len(b.ser.writes) >= 3, "GET_DEVICE_INFO")
        b.quiet()
        self.assertSent(["PING", "GET_PROTOCOL_INFO", "GET_DEVICE_INFO"], msg="after PROTOCOL_INFO")

        b.serve_device_info()
        b.wait(lambda: len(b.ser.writes) >= 4, "SESSION_OPEN")
        b.quiet()
        self.assertSent(
            ["PING", "GET_PROTOCOL_INFO", "GET_DEVICE_INFO", "SESSION_OPEN"],
            msg="after DEVICE_INFO with the session bit announced",
        )
        self.assertFalse(b.has_mark("link"), "no link before SESSION_INFO")

    def test_implicit_session_skips_session_open_but_not_the_model_read(self):
        """§2.2: bit 0 absent means the implicit session; the DSP model read still follows."""
        b = self.b
        b.start()
        b.serve_pong()
        b.serve_protocol_info(FEAT_NONE)
        b.wait(lambda: len(b.ser.writes) >= 3, "GET_DEVICE_INFO")
        b.quiet()
        self.assertSent(["PING", "GET_PROTOCOL_INFO", "GET_DEVICE_INFO"], msg="before DEVICE_INFO")

        b.serve_device_info()
        b.wait(lambda: len(b.ser.writes) >= 4, "GET_CAPS")
        b.quiet()
        self.assertSent(
            ["PING", "GET_PROTOCOL_INFO", "GET_DEVICE_INFO", "GET_CAPS"],
            msg="implicit session: no SESSION_OPEN, but the model read must come next",
        )
        self.assertTrue(b.has_mark("link"))


# ---- T03: model readiness before subscribe -------------------------------


class TestT03ModelBeforeSubscribe(BenchTestCase):
    def test_nothing_subscribes_or_reads_meters_until_the_link_and_model_exist(self):
        b = self.b
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        b.serve_subscribe_with_tail()
        b.assert_ordered(self, b.epoch, b.module)

    def test_block_meters_waits_for_the_meter_list_and_its_fingerprint(self):
        """§18: bit 6 needs ``meters_fp | mask``; the list that defines them comes first."""
        b = self.b
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        # The model is complete but the meter list has not been answered: a
        # SUBSCRIBE may exist, but it must not select BLOCK_METERS yet.
        b.quiet()
        for f in b.frames():
            if f.type == SUBSCRIBE:
                mask, _hz, tail = parse_subscribe(f.payload)
                self.assertFalse(
                    mask & proto_v1.STREAM_BLOCK_METERS,
                    f"BLOCK_METERS selected before METER_DESC\n  outbound: {b.dump()}",
                )
        self.assertFalse(b.has_mark("meter_list"))
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        i = b.serve_subscribe_with_tail()
        _mask, _hz, tail = parse_subscribe(b.frames()[i].payload)
        fp, _n, bits, ok = tail
        self.assertTrue(ok)
        self.assertEqual(fp, b.module.test_meters_fp)
        self.assertEqual(bits, set(range(b.module.test_meter_count)))

    def test_meter_list_follows_caps_and_the_model_read(self):
        """§19 METER_DESC is a DSP read: it comes after DSP_CAPS, not beside the handshake."""
        b = self.b
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        frames = b.frames()
        caps_at = next(i for i, f in enumerate(frames) if f.type == GET_CAPS)
        desc_at = [i for i, f in enumerate(frames) if f.type == GET_METER_DESC]
        model_mark = next(n for name, _e, n in b.marks if name == "model")
        self.assertTrue(desc_at, "the meter list must be read on a v1 link")
        self.assertGreater(
            min(desc_at), caps_at, f"METER_DESC before GET_CAPS\n  outbound: {b.dump()}"
        )
        self.assertGreaterEqual(
            min(desc_at), model_mark,
            f"METER_DESC before the model read finished\n  outbound: {b.dump()}",
        )

    def test_meter_list_is_not_requested_before_the_handshake_is_done(self):
        b = self.b
        b.start()
        b.serve_pong()
        b.serve_protocol_info(FEAT_SESSION)
        # DEVICE_INFO is still outstanding: the handshake is not complete.
        b.wait(lambda: len(b.ser.writes) >= 3, "GET_DEVICE_INFO")
        b.quiet()
        self.assertNoneOf(
            {GET_METER_DESC, SUBSCRIBE, SET_VOLUME} | MODEL_TYPES,
            msg="mid-handshake (DEVICE_INFO outstanding)",
        )


# ---- T04: BOOTED -----------------------------------------------------------


class TestT04Booted(BenchTestCase):
    def _steady_with_volume_in_flight(self) -> None:
        b = self.b
        b.bring_up()
        b.t.set_volume(-800, 0, 0)
        b.wait(lambda: any(f.type == SET_VOLUME for f in b.frames()), "SET_VOLUME")
        # -800 is now in flight without an ACK; -700 queues behind it.
        b.t.set_volume(-700, 0, 0)

    def _reboot(self) -> int:
        fresh = make_module(self.b.clock, drop_meters=3)
        return self.b.boot(fresh)

    def test_booted_restarts_with_ping_and_sends_no_subscribe_or_meter_desc(self):
        self._steady_with_volume_in_flight()
        boot_idx = self._reboot()
        self.b.quiet()
        self.assertSent(
            ["PING"], since=boot_idx,
            msg="after BOOTED nothing but the new handshake's PING may go out",
        )

    def test_booted_does_not_replay_a_pending_volume(self):
        b = self.b
        self._steady_with_volume_in_flight()
        boot_idx = self._reboot()
        b.quiet()
        b.clock.advance(0.3)  # beyond the ACK timeout of the in-flight value
        b.quiet()
        self.assertNoneOf({SET_VOLUME}, since=boot_idx, msg="right after BOOTED")

        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads(since=boot_idx)
        b.serve_subscribe_with_tail(since=boot_idx)
        b.quiet()
        b.clock.advance(0.3)
        b.quiet()
        self.assertNoneOf({SET_VOLUME}, since=boot_idx, msg="after the re-handshake")

    def test_booted_discards_old_meter_numbers_and_resubscribes_only_when_ready(self):
        b = self.b
        self._steady_with_volume_in_flight()
        old_fp = b.module.test_meters_fp
        boot_idx = self._reboot()
        new_module = b.module
        self.assertNotEqual(old_fp, new_module.test_meters_fp)

        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads(since=boot_idx)
        i = b.serve_subscribe_with_tail(since=boot_idx)
        b.quiet()
        _mask, _hz, tail = parse_subscribe(b.frames()[i].payload)
        fp, _n, bits, ok = tail
        self.assertEqual(fp, new_module.test_meters_fp, "tail must use the new session's fingerprint")
        self.assertEqual(bits, set(range(new_module.test_meter_count)))
        for j, f in enumerate(b.frames()):
            if j >= boot_idx and f.type == SUBSCRIBE:
                t = parse_subscribe(f.payload)[2]
                if t is not None:
                    self.assertNotEqual(t[0], old_fp, f"#{j} used the old meters_fp")
        b.assert_ordered(self, b.epoch, new_module)

    def test_booted_asks_for_the_first_meter_page_at_most_once_without_a_timeout(self):
        """A re-armed meter list read is one request; a repeat needs a lost answer first."""
        b = self.b
        self._steady_with_volume_in_flight()
        boot_idx = self._reboot()
        b.serve_handshake()
        b.quiet()  # frozen clock: no retry timer can have fired
        first_page = proto_v1.encode_get_meter_desc(0, 0)
        asked = [
            f"#{i}" for i, f in enumerate(b.frames())
            if i >= boot_idx and f.type == GET_METER_DESC and f.payload == first_page
        ]
        self.assertLessEqual(
            len(asked), 1,
            f"GET_METER_DESC(first=0) repeated without a timeout: {asked}\n"
            f"  outbound: {b.dump()}",
        )

    def test_booted_orders_the_whole_second_handshake(self):
        b = self.b
        self._steady_with_volume_in_flight()
        self._reboot()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads(since=b._epoch_info[b.epoch][1])
        b.serve_subscribe_with_tail(since=b._epoch_info[b.epoch][1])
        b.assert_ordered(self, b.epoch, b.module)


class TestT04bEarlyBooted(BenchTestCase):
    """§2.1: BOOTED may arrive before the first handshake has finished."""

    HANDSHAKE_TYPES = {PING, GET_PROTOCOL_INFO, GET_DEVICE_INFO, SESSION_OPEN}

    def _finish_and_check(self, boot_idx: int) -> None:
        b = self.b
        fresh = b.module
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads(since=boot_idx)
        b.serve_subscribe_with_tail(since=boot_idx)
        b.assert_ordered(self, b.epoch, fresh)
        b.pump_meters()

    def test_booted_before_the_first_pong(self):
        b = self.b
        b.start()
        b.t.set_volume(-700, 0, 0)
        boot_idx = b.boot(make_module(b.clock, drop_meters=3))
        b.quiet()
        got = {f.type for f in b.frames()}
        self.assertTrue(got <= self.HANDSHAKE_TYPES, f"outbound: {b.dump()}")
        self.assertNoneOf({SET_VOLUME}, msg="a value queued before BOOTED is not replayed")
        self._finish_and_check(boot_idx)
        self.assertNoneOf({SET_VOLUME}, since=boot_idx, msg="after the restarted handshake")

    def test_booted_in_the_middle_of_the_handshake(self):
        b = self.b
        b.start()
        b.serve_pong()
        b.serve_protocol_info(FEAT_SESSION)
        b.wait(lambda: len(b.ser.writes) >= 3, "GET_DEVICE_INFO")
        boot_idx = b.boot(make_module(b.clock, drop_meters=3))
        b.quiet()
        got = {f.type for f in b.frames()}
        self.assertTrue(got <= self.HANDSHAKE_TYPES, f"outbound: {b.dump()}")
        self.assertEqual(
            b.names(boot_idx), ["PING"],
            f"BOOTED restarts the handshake from PING\n  outbound: {b.dump()}",
        )
        self._finish_and_check(boot_idx)

    def test_booted_during_the_model_read_restarts_before_any_subscribe(self):
        b = self.b
        b.start()
        b.serve_handshake()
        b.wait(lambda: any(f.type == GET_CAPS for f in b.frames()), "GET_CAPS")
        boot_idx = b.boot(make_module(b.clock, drop_meters=3))
        b.quiet()
        self.assertNoneOf(
            {SUBSCRIBE, GET_METER_DESC, SET_VOLUME}, since=boot_idx, msg="after BOOTED"
        )
        self.assertEqual(b.names(boot_idx), ["PING"])
        self._finish_and_check(boot_idx)


# ---- T05: SET while the handshake is incomplete --------------------------


class TestT05PendingSet(BenchTestCase):
    def _volumes_after(self, since: int) -> List[int]:
        return [
            volume_of(f) for f in self.b.frames()[since:]
            if f.type == SET_VOLUME and len(f.payload) >= 4
        ]

    def test_set_queued_during_handshake_waits_and_keeps_last_value(self):
        b = self.b
        b.start()
        b.t.set_volume(-1000, 0, 0)
        b.t.set_volume(-900, 0, 0)  # last value wins
        b.quiet()
        self.assertNoneOf({SET_VOLUME}, msg="handshake not started yet")

        b.serve_pong()
        b.serve_protocol_info(FEAT_SESSION)
        b.serve_device_info()
        b.serve_session_open()
        b.quiet()
        self.assertNoneOf({SET_VOLUME}, msg="link up, model not read")

        b.serve_until("model", MODEL_TYPES)
        b.quiet()
        b.assert_ordered(self, b.epoch, b.module, only={SET_VOLUME})
        sent = self._volumes_after(0)
        self.assertLessEqual(len(sent), 1, f"one intent, one frame: {sent}")
        self.assertEqual([v for v in sent if v != -900], [], "only the last value may ever be sent")

    def test_reconnect_does_not_replay_a_value_queued_on_the_old_connection(self):
        b = self.b
        b.start()
        b.t.set_volume(-900, 0, 0)
        b.serve_pong()
        b.wait(lambda: len(b.ser.writes) >= 2, "GET_PROTOCOL_INFO")
        first = b.ser
        first.write_fail = True
        b.clock.advance(0.6)  # the GET_PROTOCOL_INFO retry hits the dead port
        b.wait(lambda: len(b.serials) >= 2, "a reopened port", timeout_s=3.0)
        b.module = make_module(b.clock)
        b._attach(b.module)

        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.quiet()
        self.assertNoneOf({SET_VOLUME}, msg="new connection must not inherit the old intent")

    def test_observer_session_never_sends_a_volume(self):
        """§2.2: an Observer has no write rights; a queued value is dropped, not held."""
        b = self.b
        b.start()
        b.t.set_volume(-900, 0, 0)
        b.serve_handshake(role=proto_v1.ROLE_OBSERVER)
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        b.serve_subscribe_with_tail()
        b.t.set_volume(-800, 0, 0)
        b.clock.advance(0.3)
        b.quiet()
        self.assertNoneOf({SET_VOLUME}, msg="observer session")

    def test_set_made_while_rehandshaking_after_booted_waits_for_ready(self):
        b = self.b
        b.bring_up()
        boot_idx = b.boot(make_module(b.clock, drop_meters=3))
        b.wait(lambda: len(b.ser.writes) > boot_idx, "the first frame after BOOTED")
        b.t.set_volume(-600, 0, 0)
        b.t.set_volume(-500, 0, 0)
        b.quiet()
        self.assertNoneOf({SET_VOLUME}, since=boot_idx, msg="re-handshake incomplete")

        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads(since=boot_idx)
        b.quiet()
        b.assert_ordered(self, b.epoch, b.module, only={SET_VOLUME})
        sent = self._volumes_after(boot_idx)
        self.assertLessEqual(len(sent), 1, f"one intent, one frame: {sent}")
        self.assertEqual([v for v in sent if v != -500], [], "only the last value may be sent")


# ---- T06: a module that is not DFE v1 -------------------------------------


class TestT06V0Module(unittest.TestCase):
    MODEL_VERSION = 0

    def setUp(self) -> None:
        self.b = Bench(v1=False, model_version=self.MODEL_VERSION)

    def tearDown(self) -> None:
        self.b.stop()

    def _ask_ping_only(self) -> None:
        b = self.b
        b.start()
        b.quiet()
        got = b.names()
        self.assertEqual(
            got, ["PING"],
            f"nothing may go out before the PONG is judged\n  outbound: {b.dump()}",
        )

    def _serve_v0_link(self) -> None:
        """Answer the PING, then the model probe, until the first SUBSCRIBE is answered."""
        b = self.b
        _i, f = b.take({PING}, "PING")
        b.answer_with_module(f)
        types = MODEL_TYPES | {SUBSCRIBE}
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            hit = b._find_unserved(types)
            if hit:
                j, g = hit
                b._served_set().add(j)
                b.answer_with_module(g)
                if g.type == SUBSCRIBE:
                    return
                continue
            time.sleep(0.003)
        self.fail(f"no SUBSCRIBE after the v0 PONG\n  outbound: {b.dump()}")

    def test_v0_pong_means_nothing_else_goes_out_first(self):
        self._ask_ping_only()

    def test_v0_has_no_v1_continuation_and_no_meter_desc_loop(self):
        b = self.b
        b.start()
        self._serve_v0_link()
        for _ in range(8):
            b.clock.advance(0.6)
            b.quiet(0.03)
        v1_frames = [
            f"#{i} {label(f)}" for i, f in enumerate(b.frames()) if f.type in V1_ONLY_TYPES
        ]
        self.assertEqual(
            v1_frames, [],
            f"a module that answered a v0 PONG must not be asked for v1 messages\n"
            f"  outbound: {b.dump()}",
        )

    def test_v0_levels_and_legacy_volume_still_work(self):
        b = self.b
        b.start()
        self._serve_v0_link()
        subs = [(i, f) for i, f in enumerate(b.frames()) if f.type == SUBSCRIBE]
        self.assertTrue(subs, "the v0 link must subscribe")
        for i, f in subs:
            mask, hz, tail = parse_subscribe(f.payload)
            self.assertEqual(
                mask, codec.STREAM_LEVELS,
                f"v0 subscribes to LEVELS only, no BLOCK_METERS without a meter list: {label(f)}",
            )
            self.assertIsNone(tail)

        b.pump_meters()
        self.assertIn("out_peak_db", b.rec.meters[0])

        b.t.set_volume(-1200, 0, 0)
        b.wait(lambda: any(f.type == SET_VOLUME for f in b.frames()), "SET_VOLUME")
        sv = next(f for f in b.frames() if f.type == SET_VOLUME)
        self.assertEqual(sv.payload, codec.pack_set_volume(-1200, 0, 0), "legacy 4-byte volume")
        b.answer_with_module(sv)
        b.wait(lambda: bool(b.rec.volumes), "DSP_VOLUME reply")
        self.assertEqual(b.rec.volumes[-1]["volume_cdb"], -1200)


class TestT06V01Module(TestT06V0Module):
    """Same contract for a v0.1 module: its PONG says protocol 1, not 3."""

    MODEL_VERSION = 1


if __name__ == "__main__":
    unittest.main()
