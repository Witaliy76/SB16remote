"""Failing-then-fixed tests for step 3b volume safety bugs."""

from __future__ import annotations

import pathlib
import struct
import sys
import time
import unittest
from typing import List, Optional, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import transport as tr  # noqa: E402
from bridge import PultBridge  # noqa: E402
from demo_module import FakeModule, DemoSerial  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from test_transport import FakeClock, wait_until  # noqa: E402


def unlock(b: PultBridge, cdb: int = -1400, mute: int = 0, bal: int = 0) -> None:
    b._on_volume({"volume_cdb": cdb, "mute": mute, "balance_db": bal, "owner": 0})


class TestStaleAckGeneration(unittest.TestCase):
    """Bug 1: ACK of an older value must not drop a newer intent (A→B→A via gen)."""

    def setUp(self) -> None:
        self.clock = FakeClock()
        self.bridge = PultBridge(
            demo=True, clock=self.clock, settings_path=temp_settings_path("safety")
        )

    def tearDown(self) -> None:
        self.bridge.close()

    def test_stale_ack_keeps_newer_intent(self):
        unlock(self.bridge, -1400)
        self.bridge.apply_volume(volume_cdb=-500, gesture="move")
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -500)
        gen1 = self.bridge._vol_intent_gen
        self.bridge.apply_volume(volume_cdb=-4000, gesture="move")
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -4000)
        gen2 = self.bridge._vol_intent_gen
        self.assertGreater(gen2, gen1)

        self.bridge._on_volume_ack({
            "ok": True,
            "volume": (-500, 0, 0),
            "gen": gen1,
            "result": 0,
        })
        self.assertTrue(self.bridge.get_state()["volume_ui"]["has_intent"])
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -4000)
        self.bridge._on_volume({"volume_cdb": -500, "mute": 0, "balance_db": 0, "owner": 0})
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -4000)

        self.bridge._on_volume_ack({
            "ok": True,
            "volume": (-4000, 0, 0),
            "gen": gen2,
            "result": 0,
        })
        self.bridge._on_volume({"volume_cdb": -3999, "mute": 0, "balance_db": 0, "owner": 0})
        self.assertFalse(self.bridge.get_state()["volume_ui"]["has_intent"])
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -3999)

    def test_aba_generation_not_value_equality(self):
        unlock(self.bridge, -1000)
        self.bridge.apply_volume(volume_cdb=-500, gesture="move")  # A
        g_a1 = self.bridge._vol_intent_gen
        self.bridge.apply_volume(volume_cdb=-4000, gesture="move")  # B
        g_b = self.bridge._vol_intent_gen
        self.bridge.apply_volume(volume_cdb=-500, gesture="move")  # A again
        g_a2 = self.bridge._vol_intent_gen
        self.assertEqual(len({g_a1, g_b, g_a2}), 3)

        self.bridge._on_volume_ack({"ok": True, "volume": (-500, 0, 0), "gen": g_a1, "result": 0})
        self.bridge._on_volume({"volume_cdb": -500, "mute": 0, "balance_db": 0, "owner": 0})
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -500)
        self.assertTrue(self.bridge.get_state()["volume_ui"]["has_intent"])

        self.bridge._on_volume_ack({"ok": True, "volume": (-500, 0, 0), "gen": g_a2, "result": 0})
        self.bridge._on_volume({"volume_cdb": -500, "mute": 0, "balance_db": 0, "owner": 0})
        self.assertFalse(self.bridge.get_state()["volume_ui"]["has_intent"])

    def test_stale_failed_ack_keeps_newer_intent(self):
        unlock(self.bridge, -1400)
        self.bridge.apply_volume(volume_cdb=-500, gesture="move")
        g1 = self.bridge._vol_intent_gen
        self.bridge.apply_volume(volume_cdb=-4000, gesture="move")
        self.bridge._on_volume_ack({
            "ok": False,
            "volume": (-500, 0, 0),
            "gen": g1,
            "result": codec.ACK_FAILED,
        })
        self.assertTrue(self.bridge.get_state()["volume_ui"]["has_intent"])
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -4000)

        self.bridge._on_error({
            "kind": "ack",
            "msg": "DSP_SET_VOLUME",
            "volume": (-500, 0, 0),
            "gen": g1,
            "result": codec.ACK_FAILED,
        })
        self.assertTrue(self.bridge.get_state()["volume_ui"]["has_intent"])
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -4000)


class TestGestureNoMove(unittest.TestCase):
    """Bug 2: touch without move must not send / must not snap out-of-range."""

    def setUp(self) -> None:
        self.bridge = PultBridge(
            demo=True, clock=FakeClock(), settings_path=temp_settings_path("safety2")
        )
        unlock(self.bridge, -8000)  # -80 dB, outside fader

    def tearDown(self) -> None:
        self.bridge._transport = None
        self.bridge.close()

    def test_start_end_without_move_sends_nothing(self):
        class Spy:
            def __init__(self):
                self.sent = []

            def set_volume(self, cdb, mute, bal, gen=0):
                self.sent.append((cdb, mute, bal, gen))

            def stop(self):
                return None

            def discard_volume(self):
                return None

        spy = Spy()
        self.bridge._transport = spy  # type: ignore
        r1 = self.bridge.apply_volume(volume_cdb=-6000, gesture="start")
        self.assertFalse(r1.get("sent"))
        r2 = self.bridge.apply_volume(volume_cdb=-6000, gesture="end")
        self.assertFalse(r2.get("sent"))
        self.assertEqual(spy.sent, [])
        self.assertEqual(self.bridge.get_state()["volume_ui"]["volume_cdb"], -8000)

    def test_move_then_end_sends(self):
        class Spy:
            def __init__(self):
                self.sent = []

            def set_volume(self, cdb, mute, bal, gen=0):
                self.sent.append((cdb, mute, bal, gen))

            def stop(self):
                return None

            def discard_volume(self):
                return None

        spy = Spy()
        self.bridge._transport = spy  # type: ignore
        unlock(self.bridge, -2000)
        self.bridge.apply_volume(gesture="start")
        self.bridge.apply_volume(volume_cdb=-2500, gesture="move")
        self.bridge.apply_volume(volume_cdb=-2500, gesture="end")
        self.assertGreaterEqual(len(spy.sent), 2)
        self.assertEqual(spy.sent[-1][0], -2500)


class TestDiscardRace(unittest.TestCase):
    """Bug 6: discard from another thread must not allow a re-armed TX."""

    def test_discard_epoch_blocks_inflight_tx(self):
        clock = FakeClock()
        cbs = tr.TransportCallbacks(
            on_connection=lambda *a: None,
            on_pong=lambda *a: None,
            on_volume=lambda *a: None,
            on_meters=lambda *a: None,
            on_event=lambda *a: None,
            on_log=lambda *a: None,
            on_stats=lambda *a: None,
            on_error=lambda *a: None,
        )
        t = tr.PultTransport(callbacks=cbs, clock=clock)
        writes: List[bytes] = []

        class Ser:
            def write(self, data):
                writes.append(bytes(data))
                return len(data)

            def flush(self):
                return None

            def read(self, size=1):
                return b""

            def close(self):
                return None

        t._ser = Ser()  # type: ignore
        t._connected = True
        t.set_volume(-500, 0, 0, gen=1)
        with t._lock:
            epoch = t._vol_epoch
            t._pending_vol = None
            t._pending_gen = 0
        t.discard_volume()
        self.assertNotEqual(epoch, t._vol_epoch)
        with t._lock:
            blocked = epoch != t._vol_epoch
        self.assertTrue(blocked)

        writes.clear()
        t.set_volume(-4000, 0, 0, gen=2)
        t.discard_volume()
        t._tick_volume(clock())
        vol_frames = []
        dec = codec.SlipDecoder()
        for blob in writes:
            for byte in blob:
                f = dec.feed(byte)
                if f and f.type == codec.MSG_DSP_SET_VOLUME:
                    vol_frames.append(f)
        self.assertEqual(vol_frames, [])


class TestPywebviewThreadingCite(unittest.TestCase):
    """js_api threading note — skip when pywebview is not importable (clean checkout)."""

    def test_js_bridge_call_uses_thread(self):
        try:
            import webview.util as util_mod  # noqa: WPS433
        except ImportError:
            self.skipTest("pywebview not installed")
        util = pathlib.Path(util_mod.__file__)
        text = util.read_text(encoding="utf-8")
        self.assertIn("def js_bridge_call", text)
        self.assertIn("thread = Thread(target=_call)", text)


class DelayedFakeModule(FakeModule):
    """Fake module with delayed ACK / optional drops for e2e tests.

    Delays only SET_VOLUME replies (ACK + DSP_VOLUME echo), not the optional
    subscribe-time DSP_VOLUME used to unlock the UI.
    """

    def __init__(self, *args, reply_delay_s: float = 0.0, **kwargs):
        super().__init__(*args, **kwargs)
        self.reply_delay_s = float(reply_delay_s)
        self.drop_ack = False
        self.drop_volume = False
        self._delayed: List[Tuple[float, bytes]] = []
        self._delay_next_set_volume_replies = False

    def _queue_frame(self, msg_type: int, payload: bytes = b"", flags: int = 0) -> None:
        raw = codec.encode_frame(msg_type, payload, flags, self._seq)
        self._seq = (self._seq + 1) & 0xFF
        if msg_type == codec.MSG_ACK and self.drop_ack:
            return
        if msg_type == codec.MSG_DSP_VOLUME and self.drop_volume:
            return
        delay = (
            self.reply_delay_s > 0
            and self._delay_next_set_volume_replies
            and msg_type in (codec.MSG_ACK, codec.MSG_DSP_VOLUME)
        )
        if delay:
            due = self._clock() + self.reply_delay_s
            self._delayed.append((due, raw))
            if msg_type == codec.MSG_DSP_VOLUME:
                self._delay_next_set_volume_replies = False
            return
        self._tx.extend(raw)

    def _handle_frame(self, f: codec.Frame) -> None:
        if f.type == codec.MSG_DSP_SET_VOLUME and self.reply_delay_s > 0:
            self._delay_next_set_volume_replies = True
        super()._handle_frame(f)

    def tick(self, now: Optional[float] = None) -> None:
        now = self._clock() if now is None else now
        with self._lock:
            keep = []
            for due, raw in self._delayed:
                if now >= due:
                    self._tx.extend(raw)
                else:
                    keep.append((due, raw))
            self._delayed = keep
        super().tick(now)


def collect_set_volume(writes: List[bytes]) -> List[Tuple[int, int, int]]:
    dec = codec.SlipDecoder()
    out = []
    for blob in writes:
        for byte in blob:
            f = dec.feed(byte)
            if f is not None and f.type == codec.MSG_DSP_SET_VOLUME and len(f.payload) >= 4:
                cdb, mute, bal = struct.unpack_from("<hBb", f.payload, 0)
                out.append((int(cdb), int(mute), int(bal)))
    return out


class TestE2EDelayedVolume(unittest.TestCase):
    """End-to-end: real PultTransport + delayed/lost replies; no replaced SET_VOLUME."""

    def _start(self, mod: DelayedFakeModule, clock: FakeClock, writes: List[bytes]):
        def factory(port="DEMO"):
            ser = DemoSerial(mod, port=port or "DEMO")
            ser.open()
            orig = ser.write

            def spy(data):
                writes.append(bytes(data))
                return orig(data)

            ser.write = spy  # type: ignore
            return ser

        def find_port():
            return None if mod.snapshot()["unplugged"] else "DEMO"

        def transport_factory(**kw):
            return tr.PultTransport(
                callbacks=kw["callbacks"],
                clock=clock,
                serial_factory=factory,
                find_port=find_port,
            )

        b = PultBridge(
            demo=False,
            clock=clock,
            transport_factory=transport_factory,
            settings_path=temp_settings_path("safety3"),
        )
        b._demo_module = mod
        b.start()
        return b

    def test_fast_replace_with_delayed_ack(self):
        clock = FakeClock()
        mod = DelayedFakeModule(clock=clock, reply_delay_s=0.12, volume_on_subscribe=True)
        writes: List[bytes] = []
        b = self._start(mod, clock, writes)
        try:
            self.assertTrue(wait_until(
                lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=3.0
            ))
            writes.clear()
            b.apply_volume(volume_cdb=-500, gesture="move")
            clock.advance(0.05)
            time.sleep(0.03)
            b.apply_volume(volume_cdb=-4000, gesture="move")
            for _ in range(50):
                clock.advance(0.05)
                time.sleep(0.02)
            triples = collect_set_volume(writes)
            seen_4000 = False
            for cdb, _mute, _bal in triples:
                if cdb == -4000:
                    seen_4000 = True
                if seen_4000:
                    self.assertNotEqual(
                        cdb, -500,
                        f"stale -5 dB after -40 was requested: {triples}",
                    )
            self.assertTrue(any(c == -4000 for c, _, _ in triples), triples)
            ui = b.get_state()["volume_ui"]
            self.assertNotEqual(ui["volume_cdb"], -500)
        finally:
            b.close()

    def test_lost_ack_keeps_newest_on_wire(self):
        clock = FakeClock()
        mod = DelayedFakeModule(clock=clock, reply_delay_s=0.0, volume_on_subscribe=True)
        mod.drop_ack = True
        writes: List[bytes] = []
        b = self._start(mod, clock, writes)
        try:
            self.assertTrue(wait_until(
                lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=3.0
            ))
            writes.clear()
            b.apply_volume(volume_cdb=-500, gesture="move")
            clock.advance(0.05)
            time.sleep(0.03)
            b.apply_volume(volume_cdb=-4000, gesture="move")
            # Advance past ACK timeouts so retries fire with last-value-wins.
            for _ in range(30):
                clock.advance(0.1)
                time.sleep(0.02)
            triples = collect_set_volume(writes)
            self.assertTrue(triples, "expected SET_VOLUME retries")
            seen_4000 = False
            for cdb, _m, _b in triples:
                if cdb == -4000:
                    seen_4000 = True
                if seen_4000:
                    self.assertNotEqual(cdb, -500, triples)
            self.assertTrue(seen_4000, triples)
        finally:
            b.close()

    def test_lost_volume_echo_no_snap_on_stale_ack(self):
        clock = FakeClock()
        mod = DelayedFakeModule(clock=clock, reply_delay_s=0.05, volume_on_subscribe=True)
        writes: List[bytes] = []
        b = self._start(mod, clock, writes)
        try:
            self.assertTrue(wait_until(
                lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=3.0
            ))
            writes.clear()
            b.apply_volume(volume_cdb=-500, gesture="move")
            clock.advance(0.02)
            time.sleep(0.02)
            # Lose DSP_VOLUME for the second value; ACK still arrives (delayed).
            mod.drop_volume = True
            b.apply_volume(volume_cdb=-4000, gesture="move")
            for _ in range(40):
                clock.advance(0.05)
                time.sleep(0.02)
            triples = collect_set_volume(writes)
            seen_4000 = False
            for cdb, _m, _b in triples:
                if cdb == -4000:
                    seen_4000 = True
                if seen_4000:
                    self.assertNotEqual(cdb, -500, triples)
            # Intent for -40 must survive until a matching ACK+echo; with echo
            # dropped, UI still shows the newer intent (not -5).
            self.assertEqual(b.get_state()["volume_ui"]["volume_cdb"], -4000)
        finally:
            b.close()

    def test_no_set_volume_replay_after_booted(self):
        clock = FakeClock()
        mod = DelayedFakeModule(clock=clock, volume_on_subscribe=False)
        writes: List[bytes] = []
        b = self._start(mod, clock, writes)
        try:
            mod.console_volume_key(1.0)
            self.assertTrue(wait_until(
                lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0
            ))
            writes.clear()
            b.apply_volume(volume_cdb=-900, gesture="move")
            self.assertTrue(wait_until(
                lambda: bool(collect_set_volume(writes)), timeout_s=2.0
            ))
            writes.clear()
            mod.reboot()
            self.assertTrue(wait_until(
                lambda: b.get_state()["volume_ui"]["locked"], timeout_s=2.0
            ))
            time.sleep(0.4)
            after = collect_set_volume(writes)
            self.assertEqual(after, [], f"host replayed SET_VOLUME after BOOTED: {after}")
        finally:
            b.close()


class TestUiGuardsPresent(unittest.TestCase):
    """JS source guards: custom thumb drag, keyboard complete actions, mute API."""

    def test_app_js_guards(self):
        js = (pathlib.Path(__file__).resolve().parents[1] / "ui" / "app.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("__pult_slider_hit_thumb", js)
        self.assertIn("__pult_slider_value_from_delta", js)
        self.assertIn("bindCustomSlider", js)
        self.assertIn("enqueueMuteToggle", js)
        self.assertIn("toggle_mute", js)
        self.assertIn("balGesture", js)
        self.assertIn("enqueueVolume", js)
        self.assertIn("actionSeq", js)
        self.assertIn("!balGesture", js)


if __name__ == "__main__":
    unittest.main()
