"""Unit tests for PultTransport with a fake serial port and injectable clock."""

from __future__ import annotations

import pathlib
import sys
import threading
import time
import unittest
from typing import List, Optional
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import transport as tr  # noqa: E402


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start
        self._lock = threading.Lock()

    def __call__(self) -> float:
        with self._lock:
            return self.t

    def advance(self, dt: float) -> None:
        with self._lock:
            self.t += dt


class FakeSerial:
    def __init__(self) -> None:
        self.port = None
        self.baudrate = 115200
        self.timeout = 0.02
        self.write_timeout = 0.10
        self.dtr = None
        self.rts = None
        self.writes: List[bytes] = []
        self.closed = False
        self.write_fail = False
        self._rx = bytearray()
        self._lock = threading.Lock()
        self.dtr_at_open: Optional[bool] = None
        self.rts_at_open: Optional[bool] = None

    def open(self) -> None:
        self.dtr_at_open = self.dtr
        self.rts_at_open = self.rts
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def push(self, data: bytes) -> None:
        with self._lock:
            self._rx.extend(data)

    def read(self, size: int = 1) -> bytes:
        time.sleep(0.002)
        with self._lock:
            if not self._rx:
                return b""
            out = bytes(self._rx[:size])
            del self._rx[:size]
            return out

    def write(self, data: bytes) -> int:
        if self.write_fail:
            raise tr.serial.SerialException("write failed")
        raw = bytes(data)
        with self._lock:
            self.writes.append(raw)
        return len(raw)

    def flush(self) -> None:
        return None


class RecordingCallbacks:
    def __init__(self) -> None:
        self.connections: List[tuple] = []
        self.pongs: List[dict] = []
        self.volumes: List[dict] = []
        self.meters: List[dict] = []
        self.events: List[dict] = []
        self.logs: List[dict] = []
        self.stats: List[dict] = []
        self.errors: List[dict] = []
        self.volume_acks: List[dict] = []
        self.loads: List[Optional[dict]] = []
        self.load_diags: List[dict] = []
        self.params: List[dict] = []
        self.param_acks: List[dict] = []
        self.blocks: List[Optional[dict]] = []
        self.block_events: List[dict] = []
        self.block_acks: List[dict] = []
        self.eq_curves: List[Optional[dict]] = []
        self.eq_curve_diags: List[dict] = []
        self.bypass_acks: List[dict] = []
        self.boom = False

    def as_callbacks(self) -> tr.TransportCallbacks:
        return tr.TransportCallbacks(
            on_connection=self._conn,
            on_pong=self._maybe_boom(self.pongs),
            on_volume=self._maybe_boom(self.volumes),
            on_meters=self._maybe_boom(self.meters),
            on_event=self._maybe_boom(self.events),
            on_log=self._maybe_boom(self.logs),
            on_stats=self._maybe_boom(self.stats),
            on_error=self._maybe_boom(self.errors),
            on_volume_ack=self._maybe_boom(self.volume_acks),
            on_load=self._maybe_boom(self.loads),
            on_load_diag=self._maybe_boom(self.load_diags),
            on_param=self._maybe_boom(self.params),
            on_param_ack=self._maybe_boom(self.param_acks),
            on_blocks=self._maybe_boom(self.blocks),
            on_block=self._maybe_boom(self.block_events),
            on_block_ack=self._maybe_boom(self.block_acks),
            on_eq_curve=self._maybe_boom(self.eq_curves),
            on_eq_curve_diag=self._maybe_boom(self.eq_curve_diags),
            on_bypass_ack=self._maybe_boom(self.bypass_acks),
        )

    def _conn(self, ok: bool, port: str) -> None:
        if self.boom:
            raise RuntimeError("callback boom")
        self.connections.append((ok, port))

    def _maybe_boom(self, bucket: list):
        def _cb(payload):
            if self.boom:
                raise RuntimeError("callback boom")
            bucket.append(payload)
        return _cb


def decode_tx(writes: List[bytes]) -> List[codec.Frame]:
    dec = codec.SlipDecoder()
    frames: List[codec.Frame] = []
    for blob in writes:
        for b in blob:
            f = dec.feed(b)
            if f is not None:
                frames.append(f)
    return frames


def wait_until(pred, timeout_s: float = 1.5, step_s: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step_s)
    return pred()


class TestTransport(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.cbs = RecordingCallbacks()
        self.serials: List[FakeSerial] = []
        self.port_calls = 0
        self.port_sequence = ["COM9"]

        def find_port():
            self.port_calls += 1
            idx = min(self.port_calls - 1, len(self.port_sequence) - 1)
            return self.port_sequence[idx]

        def factory(port: str):
            ser = FakeSerial()
            ser.port = port
            ser.dtr = False
            ser.rts = False
            ser.open()
            self.serials.append(ser)
            return ser

        self.find_port = find_port
        self.factory = factory
        self.t = tr.PultTransport(
            self.cbs.as_callbacks(),
            clock=self.clock,
            serial_factory=factory,
            find_port=find_port,
        )

    def tearDown(self) -> None:
        self.t.stop()

    def _start_auto(self) -> FakeSerial:
        self.t.start(port=None)
        self.assertTrue(wait_until(lambda: len(self.serials) >= 1))
        return self.serials[0]

    def test_dtr_rts_false_before_open(self):
        created = []

        class CapturingSerial:
            def __init__(self):
                self.port = None
                self.baudrate = None
                self.timeout = None
                self.write_timeout = None
                self.dtr = True
                self.rts = True
                self.opened = False
                created.append(self)

            def open(self):
                self.dtr_at_open = self.dtr
                self.rts_at_open = self.rts
                self.opened = True

            def close(self):
                pass

            def read(self, size=1):
                time.sleep(0.01)
                return b""

            def write(self, data):
                return len(data)

            def flush(self):
                pass

        with mock.patch.object(tr.serial, "Serial", CapturingSerial):
            ser = tr.PultTransport._default_serial_factory("COM9")
        self.assertTrue(ser.opened)
        self.assertIs(ser.dtr_at_open, False)
        self.assertIs(ser.rts_at_open, False)

    def test_event_booted_resubscribes_and_discards_volume(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SUBSCRIBE for f in decode_tx(ser.writes)
        )))
        before = len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SUBSCRIBE])

        self.t.set_volume(-1200, 0, 0)
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SET_VOLUME for f in decode_tx(ser.writes)
        )))

        booted = codec.encode_frame(codec.MSG_EVENT, bytes([codec.EVT_BOOTED]))
        ser.push(booted)
        self.assertTrue(wait_until(lambda: any(
            e.get("code") == codec.EVT_BOOTED for e in self.cbs.events
        )))
        self.assertTrue(wait_until(
            lambda: len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SUBSCRIBE])
            > before
        ))
        # Pending/in-flight volume discarded: no further SET_VOLUME unless user asks.
        vol_after = len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME])
        self.clock.advance(1.0)
        time.sleep(0.05)
        vol_later = len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME])
        self.assertEqual(vol_after, vol_later)

    def _push_log(self, tag: int, level: int, text: str) -> dict:
        ser = self._start_auto()
        raw = text.encode("utf-8")
        ser.push(codec.encode_frame(
            codec.MSG_LOG, bytes([level, tag, len(raw)]) + raw
        ))
        self.assertTrue(wait_until(lambda: len(self.cbs.logs) >= 1))
        return self.cbs.logs[0]

    def test_log_text_v1_tag_reaches_callback(self):
        # The module sends DFE_TAG_LOG_TEXT = 0x20; reading 0x31 gave empty text.
        self.assertEqual(
            self._push_log(0x20, 1, "ошибка: DAC"),
            {"level": "ERROR", "text": "ошибка: DAC"},
        )

    def test_log_text_v0_tag_still_read(self):
        self.assertEqual(
            self._push_log(0x31, 2, "old module"),
            {"level": "WARN", "text": "old module"},
        )

    def test_subscription_never_gives_up_with_backoff(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SUBSCRIBE for f in decode_tx(ser.writes)
        )))
        # No ACK → advance past several backoff windows; still retrying.
        for _ in range(8):
            self.clock.advance(1.05)
            time.sleep(0.03)
        subs = [f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SUBSCRIBE]
        self.assertGreaterEqual(len(subs), 5)

    def test_meters_watchdog_resubscribes_after_2s(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        # ACK the first subscribe, then deliver meters once.
        frames = decode_tx(ser.writes)
        sub = next(f for f in frames if f.type == codec.MSG_DSP_SUBSCRIBE)
        ser.push(codec.encode_frame(
            codec.MSG_ACK, bytes([sub.seq, codec.ACK_OK]), flags=codec.FLAG_IS_ACK, seq=0
        ))
        import struct
        m_payload = struct.pack("<Hhhhh", codec.STREAM_LEVELS, -600, -600, -1200, -1200)
        ser.push(codec.encode_frame(codec.MSG_DSP_METERS, m_payload))
        self.assertTrue(wait_until(lambda: len(self.cbs.meters) >= 1))

        before = len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SUBSCRIBE])
        # 1.2 s gap is known-safe (D-094); must NOT resubscribe yet.
        self.clock.advance(1.2)
        time.sleep(0.05)
        mid = len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SUBSCRIBE])
        self.assertEqual(before, mid)

        self.clock.advance(1.0)  # total silence 2.2 s → watchdog
        self.assertTrue(wait_until(
            lambda: len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SUBSCRIBE])
            > before
        ))

    def test_volume_throttle_25fps_last_value_wins(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))

        # Queue many volume changes faster than 25/s; only first should TX until interval.
        self.t.set_volume(-100, 0, 0)
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SET_VOLUME for f in decode_tx(ser.writes)
        )))
        first_frames = [f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME]
        first_seq = first_frames[0].seq
        # ACK first so transport can send the next pending value.
        ser.push(codec.encode_frame(
            codec.MSG_ACK, bytes([first_seq, codec.ACK_OK]), flags=codec.FLAG_IS_ACK
        ))

        for cdb in (-200, -300, -400, -500):
            self.t.set_volume(cdb, 0, 0)
        # Still inside throttle window — must not emit another SET_VOLUME yet.
        time.sleep(0.03)
        self.assertEqual(
            len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME]),
            1,
        )

        self.clock.advance(tr.VOLUME_MIN_INTERVAL_S + 0.001)
        self.assertTrue(wait_until(
            lambda: len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME])
            >= 2
        ))
        second = [f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME][1]
        unpacked = codec.unpack_volume(second.payload + b"\x00")
        self.assertEqual(unpacked["volume_cdb"], -500)

    def test_volume_retry_sends_newest_value(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        self.t.set_volume(-100, 0, 0)
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SET_VOLUME for f in decode_tx(ser.writes)
        )))
        # While waiting for ACK, user changes volume; on timeout retry must use newest.
        self.t.set_volume(-999, 1, 3)
        self.clock.advance(tr.ACK_TIMEOUT_S + tr.VOLUME_MIN_INTERVAL_S + 0.01)
        self.assertTrue(wait_until(
            lambda: len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME])
            >= 2
        ))
        retry = [f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME][1]
        got = codec.unpack_volume(retry.payload + b"\x00")
        self.assertEqual(got["volume_cdb"], -999)
        self.assertEqual(got["mute"], 1)
        self.assertEqual(got["balance_db"], 3)

    def test_disconnect_discards_pending_volume_no_replay(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        self.t.set_volume(-777, 0, 0)
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SET_VOLUME for f in decode_tx(ser.writes)
        )))
        # Force write failure → reconnect.
        ser.write_fail = True
        self.t.set_volume(-888, 0, 0)
        self.clock.advance(tr.ACK_TIMEOUT_S + 0.05)
        self.assertTrue(wait_until(lambda: len(self.serials) >= 2, timeout_s=2.0))
        new_ser = self.serials[-1]
        self.assertTrue(wait_until(lambda: bool(new_ser.writes)))
        vols = [f for f in decode_tx(new_ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME]
        self.assertEqual(vols, [])

    def test_auto_mode_rediscovers_port_each_reopen(self):
        self.port_sequence = ["COM9", "COM11"]
        ser = self._start_auto()
        self.assertEqual(ser.port, "COM9")
        ser.write_fail = True
        # Provoke a write (PING already done; force volume TX failure path via tick)
        self.t.set_volume(-1, 0, 0)
        self.clock.advance(0.05)
        self.assertTrue(wait_until(lambda: len(self.serials) >= 2, timeout_s=2.0))
        self.assertEqual(self.serials[-1].port, "COM11")
        self.assertGreaterEqual(self.port_calls, 2)

    def test_manual_port_pref_kept_across_reopen(self):
        def factory(port: str):
            ser = FakeSerial()
            ser.port = port
            ser.dtr = False
            ser.rts = False
            ser.open()
            self.serials.append(ser)
            return ser

        self.t.stop()
        self.serials.clear()
        self.t = tr.PultTransport(
            self.cbs.as_callbacks(),
            clock=self.clock,
            serial_factory=factory,
            find_port=lambda: "COM_SHOULD_NOT_USE",
        )
        self.t.start(port="COM5")
        self.assertTrue(wait_until(lambda: len(self.serials) >= 1))
        self.assertEqual(self.serials[0].port, "COM5")
        self.serials[0].write_fail = True
        self.t.set_volume(-2, 0, 0)
        self.clock.advance(0.05)
        self.assertTrue(wait_until(lambda: len(self.serials) >= 2, timeout_s=2.0))
        self.assertEqual(self.serials[-1].port, "COM5")

    def test_non_ok_ack_and_exhausted_retries_via_on_error(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        frames = decode_tx(ser.writes)
        sub = next(f for f in frames if f.type == codec.MSG_DSP_SUBSCRIBE)
        ser.push(codec.encode_frame(
            codec.MSG_ACK, bytes([sub.seq, codec.ACK_FAILED]), flags=codec.FLAG_IS_ACK
        ))
        self.assertTrue(wait_until(lambda: any(e.get("kind") == "ack" for e in self.cbs.errors)))

        self.t.set_volume(-50, 0, 0)
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SET_VOLUME for f in decode_tx(ser.writes)
        )))
        # Exhaust retries without ACK.
        for _ in range(tr.ACK_MAX_RETRIES + 1):
            self.clock.advance(tr.ACK_TIMEOUT_S + tr.VOLUME_MIN_INTERVAL_S + 0.01)
            time.sleep(0.03)
        self.assertTrue(wait_until(
            lambda: any(e.get("kind") == "volume_retries_exhausted" for e in self.cbs.errors)
        ))

    def test_write_failure_reconnects(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: any(ok for ok, _ in self.cbs.connections)))
        n = len(self.serials)
        ser.write_fail = True
        self.t.set_volume(-3, 0, 0)
        self.clock.advance(0.05)
        self.assertTrue(wait_until(lambda: len(self.serials) > n, timeout_s=2.0))
        self.assertTrue(any(not ok for ok, _ in self.cbs.connections))

    def test_stop_sends_unsubscribe_from_serial_thread(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        writer = threading.current_thread().name
        self.t.stop()
        # After stop, an unsubscribe frame must have been written.
        subs = [f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SUBSCRIBE]
        self.assertTrue(any(f.payload == codec.pack_subscribe(0, 0) for f in subs))
        self.assertTrue(ser.closed)
        # stop() itself is not the serial thread — writes happened before join.
        self.assertNotEqual(writer, "pult-serial")

    def test_callback_exception_does_not_kill_serial_thread(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: self.t._thread is not None and self.t._thread.is_alive()))
        self.cbs.boom = True
        ser.push(codec.encode_frame(codec.MSG_EVENT, bytes([codec.EVT_BOOTED])))
        time.sleep(0.05)
        self.clock.advance(0.3)
        time.sleep(0.05)
        self.assertTrue(self.t._thread is not None and self.t._thread.is_alive())
        # Recover: further frames still processed after boom cleared.
        self.cbs.boom = False
        import struct
        m_payload = struct.pack("<Hhhhh", codec.STREAM_LEVELS, -100, -100, -200, -200)
        ser.push(codec.encode_frame(codec.MSG_DSP_METERS, m_payload))
        self.assertTrue(wait_until(lambda: len(self.cbs.meters) >= 1))

    def test_volume_new_value_after_last_retry_gets_fresh_budget(self):
        """Pending that arrived during the last ACK wait must not be reported exhausted."""
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        self.t.set_volume(-100, 0, 0)
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SET_VOLUME for f in decode_tx(ser.writes)
        )))
        # Burn the retry budget on the first value (1 send + ACK_MAX_RETRIES-1 retries → attempts==MAX).
        for _ in range(tr.ACK_MAX_RETRIES - 1):
            self.clock.advance(tr.ACK_TIMEOUT_S + tr.VOLUME_MIN_INTERVAL_S + 0.01)
            time.sleep(0.03)
        self.assertTrue(wait_until(
            lambda: len([f for f in decode_tx(ser.writes) if f.type == codec.MSG_DSP_SET_VOLUME])
            >= tr.ACK_MAX_RETRIES
        ))
        # Last allowed attempt is waiting for ACK; a new value arrives and must not be lost.
        self.t.set_volume(-999, 1, 2)
        self.clock.advance(tr.ACK_TIMEOUT_S + tr.VOLUME_MIN_INTERVAL_S + 0.01)
        self.assertTrue(wait_until(
            lambda: any(e.get("kind") == "volume_retries_exhausted" for e in self.cbs.errors)
        ))
        exhausted = next(e for e in self.cbs.errors if e.get("kind") == "volume_retries_exhausted")
        self.assertEqual(exhausted["volume"], (-100, 0, 0))

        self.assertTrue(wait_until(
            lambda: any(
                f.type == codec.MSG_DSP_SET_VOLUME
                and codec.unpack_volume(f.payload + b"\x00")["volume_cdb"] == -999
                for f in decode_tx(ser.writes)
            )
        ))
        # Fresh budget: further timeouts on -999 must retry, not immediately exhaust again.
        err_before = len([e for e in self.cbs.errors if e.get("kind") == "volume_retries_exhausted"])
        self.clock.advance(tr.ACK_TIMEOUT_S + tr.VOLUME_MIN_INTERVAL_S + 0.01)
        self.assertTrue(wait_until(
            lambda: sum(
                1 for f in decode_tx(ser.writes)
                if f.type == codec.MSG_DSP_SET_VOLUME
                and codec.unpack_volume(f.payload + b"\x00")["volume_cdb"] == -999
            ) >= 2
        ))
        time.sleep(0.03)
        err_after = len([e for e in self.cbs.errors if e.get("kind") == "volume_retries_exhausted"])
        self.assertEqual(err_before, err_after)

    def test_reconnect_backs_off_after_write_failure(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        ser.write_fail = True
        t0 = time.monotonic()
        self.t.set_volume(-3, 0, 0)
        time.sleep(tr.REOPEN_INTERVAL_S * 0.4)
        self.assertEqual(len(self.serials), 1)
        self.assertTrue(wait_until(
            lambda: len(self.serials) >= 2,
            timeout_s=tr.REOPEN_INTERVAL_S + 1.0,
        ))
        self.assertGreaterEqual(time.monotonic() - t0, tr.REOPEN_INTERVAL_S * 0.85)

    def test_stop_responsive_during_reconnect_backoff(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        ser.write_fail = True
        self.t.set_volume(-4, 0, 0)
        self.assertTrue(wait_until(lambda: ser.closed, timeout_s=1.0))
        t0 = time.monotonic()
        self.t.stop()
        # _stop.wait(REOPEN_INTERVAL_S) must wake on stop; join must not wait the full backoff.
        self.assertLess(time.monotonic() - t0, tr.REOPEN_INTERVAL_S * 0.75)

    def test_set_subscription_zero_sends_unsubscribe_once(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: any(
            f.type == codec.MSG_DSP_SUBSCRIBE for f in decode_tx(ser.writes)
        )))
        self.t.set_subscription(0, 0)
        unsub = codec.pack_subscribe(0, 0)

        def unsub_count() -> int:
            return sum(
                1 for f in decode_tx(ser.writes)
                if f.type == codec.MSG_DSP_SUBSCRIBE and f.payload == unsub
            )

        self.assertTrue(wait_until(lambda: unsub_count() >= 1))
        self.assertEqual(unsub_count(), 1)
        self.clock.advance(2.0)
        time.sleep(0.08)
        self.assertEqual(unsub_count(), 1)

    def test_safe_cb_logs_callback_exception(self):
        ser = self._start_auto()
        self.assertTrue(wait_until(lambda: bool(ser.writes)))
        self.cbs.boom = True
        with self.assertLogs("transport", level="ERROR") as cm:
            ser.push(codec.encode_frame(codec.MSG_EVENT, bytes([codec.EVT_BOOTED])))
            self.assertTrue(wait_until(
                lambda: any("callback" in r.getMessage() for r in cm.records),
                timeout_s=1.0,
            ))
        self.assertTrue(any("Traceback" in r for r in cm.output))
        self.assertTrue(self.t._thread is not None and self.t._thread.is_alive())

    def test_console_reader_logs_callback_exception(self):
        saw_line = threading.Event()

        def boom(_line: str) -> None:
            saw_line.set()
            raise RuntimeError("line boom")

        class LineSerial:
            def __init__(self) -> None:
                self.port = None
                self.baudrate = None
                self.timeout = None
                self.dtr = None
                self.rts = None
                self._sent = False

            def open(self) -> None:
                return None

            def close(self) -> None:
                return None

            def read(self, size: int = 1) -> bytes:
                if not self._sent:
                    self._sent = True
                    return b"log-line\n"
                time.sleep(0.01)
                return b""

        reader = tr.ConsoleLogReader(boom)
        try:
            with mock.patch.object(tr.serial, "Serial", LineSerial):
                with self.assertLogs("transport", level="ERROR") as cm:
                    reader.start("COM6")
                    self.assertTrue(saw_line.wait(1.0))
                    self.assertTrue(wait_until(
                        lambda: any("on_line" in r.getMessage() for r in cm.records),
                        timeout_s=1.0,
                    ))
                self.assertTrue(any(r.exc_info is not None for r in cm.records))
        finally:
            reader.stop()


if __name__ == "__main__":
    unittest.main()
