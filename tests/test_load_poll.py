"""§21 DSP LOAD host polling — PULT-2 + PULT-2.FIX tests 1–15."""

from __future__ import annotations

import pathlib
import sys
import unittest
from typing import List, Optional

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import load_poll as lp  # noqa: E402
import proto_v1  # noqa: E402
from bridge import LOAD_STALE_AFTER_S, PultBridge  # noqa: E402
from test_handshake_ordering import (  # noqa: E402
    Bench,
    MODEL_TYPES,
    make_module,
)
from test_transport import FakeClock  # noqa: E402

GET_LOAD = proto_v1.MSG_GET_LOAD


class TestLoadPollFixUnit(unittest.TestCase):
    def test_01_load_stale_constant(self) -> None:
        self.assertEqual(lp.LOAD_STALE_AFTER_S, 2.0)
        self.assertEqual(LOAD_STALE_AFTER_S, 2.0)

    def test_02_window_zero_not_measured(self) -> None:
        frame = proto_v1.decode_load(
            proto_v1.encode_load(
                mean_cdeg=9900,
                peak_cdeg=12000,
                overload_count=3,
                window_ms=0,
            )
        )
        snap = lp.load_frame_to_dict(frame)
        self.assertFalse(snap["measured"])
        self.assertIsNone(snap["mean_pct"])
        self.assertIsNone(snap["peak_pct"])
        self.assertEqual(snap["overload_count"], 3)

    def test_03_window_positive_measured(self) -> None:
        frame = proto_v1.decode_load(
            proto_v1.encode_load(mean_cdeg=2150, peak_cdeg=4000, window_ms=500)
        )
        snap = lp.load_frame_to_dict(frame)
        self.assertTrue(snap["measured"])
        self.assertAlmostEqual(snap["mean_pct"], 21.5)
        self.assertAlmostEqual(snap["peak_pct"], 40.0)

    def test_04_one_outstanding_no_catch_up(self) -> None:
        clock = FakeClock()
        sent: List[int] = []
        snaps: List[Optional[dict]] = []

        def send() -> int:
            sent.append(1)
            return len(sent)

        poller = lp.LoadPoller(
            send,
            snaps.append,
            lambda _d: None,
        )
        poller.tick(clock(), gate_ok=True)
        self.assertEqual(len(sent), 1)
        poller.tick(clock.advance(0.2) or clock(), gate_ok=True)
        self.assertEqual(len(sent), 1, "no second GET_LOAD while outstanding")
        clock.advance(0.35)
        poller.tick(clock(), gate_ok=True)
        self.assertEqual(len(sent), 1)
        poller.on_load(proto_v1.encode_load(mean_cdeg=100, peak_cdeg=200, window_ms=500), clock())
        self.assertEqual(len(snaps), 1)
        self.assertIsNotNone(snaps[-1])
        clock.advance(0.5)
        poller.tick(clock(), gate_ok=True)
        self.assertEqual(len(sent), 2)

    def test_05_gate_off_clears_outstanding(self) -> None:
        clock = FakeClock()
        poller = lp.LoadPoller(lambda: 1, lambda _s: None, lambda _d: None)
        poller.tick(clock(), gate_ok=True)
        self.assertTrue(poller.outstanding)
        poller.tick(clock(), gate_ok=False, gate_reason="нет v1 link")
        self.assertFalse(poller.outstanding)

    def test_06_gate_loss_invalidates_snapshot(self) -> None:
        clock = FakeClock()
        snaps: List[Optional[dict]] = []
        poller = lp.LoadPoller(
            lambda: 1,
            snaps.append,
            lambda _d: None,
        )
        poller.tick(clock(), gate_ok=True)
        poller.on_load(
            proto_v1.encode_load(mean_cdeg=100, peak_cdeg=200, window_ms=500),
            clock(),
        )
        self.assertEqual(len(snaps), 1)
        poller.tick(clock(), gate_ok=False, gate_reason="нет v1 link")
        self.assertEqual(snaps[-1], None)

    def test_07_ignore_reply_when_gate_off(self) -> None:
        clock = FakeClock()
        snaps: List[Optional[dict]] = []
        poller = lp.LoadPoller(
            lambda: 1,
            snaps.append,
            lambda _d: None,
        )
        poller.tick(clock(), gate_ok=True)
        poller.tick(clock(), gate_ok=False, gate_reason="ожидание")
        handled = poller.on_load(
            proto_v1.encode_load(mean_cdeg=50, peak_cdeg=60, window_ms=500),
            clock(),
        )
        self.assertFalse(handled)
        self.assertEqual(snaps, [])

    def test_08_diag_only_on_change(self) -> None:
        clock = FakeClock()
        diags: List[lp.LoadDiagnostics] = []
        poller = lp.LoadPoller(
            lambda: 1,
            lambda _s: None,
            diags.append,
        )
        poller.tick(clock(), gate_ok=True)
        after_poll = len(diags)
        self.assertGreaterEqual(after_poll, 1)
        poller.tick(clock.advance(0.1) or clock(), gate_ok=True)
        self.assertEqual(len(diags), after_poll, "unchanged diag must not fire again")
        poller.on_load(
            proto_v1.encode_load(mean_cdeg=10, peak_cdeg=20, window_ms=100),
            clock(),
        )
        self.assertGreater(len(diags), 1)

    def test_09_get_state_hides_stale_load(self) -> None:
        clock = FakeClock(100.0)
        bridge = PultBridge(clock=clock)
        with bridge._lock:
            bridge._state["load"] = {
                "measured": True,
                "mean_cdeg": 100,
                "peak_cdeg": 200,
                "mean_pct": 1.0,
                "peak_pct": 2.0,
                "window_ms": 500,
                "overload_count": 0,
            }
            bridge._state["load_at"] = clock()
        self.assertIsNotNone(bridge.get_state()["load"])
        clock.advance(LOAD_STALE_AFTER_S + 0.05)
        self.assertIsNone(bridge.get_state()["load"])


class TestLoadPollHostABCDE(unittest.TestCase):
    def test_10_A_no_get_load_before_v1_steady(self) -> None:
        """Gate: no poll until validated v1 + CAPS bit 10 + traffic ready."""
        b = Bench()
        b.start()
        b.serve_handshake()
        b.quiet()
        for f in b.frames():
            self.assertNotEqual(f.type, GET_LOAD)
        b.serve_until("model", MODEL_TYPES)
        b.quiet()
        for f in b.frames():
            self.assertNotEqual(f.type, GET_LOAD)

    def test_11_B_golden_load_reaches_callback(self) -> None:
        b = Bench()
        b.rec.loads.clear()
        b.bring_up()
        _i, f = b.take({GET_LOAD}, "GET_LOAD", since=0)
        b.answer_with_module(f)
        b.quiet()
        self.assertTrue(b.rec.loads)
        last = b.rec.loads[-1]
        self.assertIsNotNone(last)
        self.assertEqual(last["mean_cdeg"], 2150)
        self.assertEqual(last["peak_cdeg"], 4000)
        self.assertTrue(last["measured"])

    def test_12_C_saturation_preserved_in_snapshot(self) -> None:
        b = Bench()
        b.module._load_peak_cdeg = 12000
        b.module._load_mean_cdeg = 10500
        b.rec.loads.clear()
        b.bring_up()
        _i, f = b.take({GET_LOAD}, "GET_LOAD", since=0)
        b.answer_with_module(f)
        b.quiet()
        snap = b.rec.loads[-1]
        self.assertEqual(snap["peak_cdeg"], 12000)
        self.assertAlmostEqual(snap["peak_pct"], 120.0)

    def test_13_D_single_outstanding_on_wire(self) -> None:
        b = Bench()
        b.bring_up()
        initial = sum(1 for f in b.frames() if f.type == GET_LOAD)
        self.assertEqual(initial, 1)
        b.clock.advance(0.25)
        b.quiet()
        self.assertEqual(sum(1 for f in b.frames() if f.type == GET_LOAD), initial)

    def test_14_E_boot_clears_load_snapshot(self) -> None:
        b = Bench()
        b.bring_up()
        _i, f = b.take({GET_LOAD}, "GET_LOAD", since=0)
        b.answer_with_module(f)
        b.quiet()
        self.assertTrue(b.rec.loads and b.rec.loads[-1] is not None)
        b.boot(make_module(b.clock, v1=True))
        clears = [x for x in b.rec.loads if x is None]
        self.assertTrue(clears, "BOOTED must clear the bridge load snapshot")

    def test_15_window_zero_idle_poll_not_zero_percent(self) -> None:
        b = Bench()
        b.module._load_window_ms = 0
        b.module._load_mean_cdeg = 0
        b.module._load_peak_cdeg = 0
        b.module._load_overload_count = 7
        b.rec.loads.clear()
        b.bring_up()
        _i, f = b.take({GET_LOAD}, "GET_LOAD", since=0)
        b.answer_with_module(f)
        b.quiet()
        snap = b.rec.loads[-1]
        self.assertIsNotNone(snap)
        self.assertFalse(snap["measured"])
        self.assertIsNone(snap["mean_pct"])
        self.assertEqual(snap["overload_count"], 7)


class TestLoadCloseout(unittest.TestCase):
    def test_16_monotonic_zero_is_a_real_sample_time(self) -> None:
        clock = FakeClock(0.0)
        bridge = PultBridge(clock=clock)
        with bridge._lock:
            bridge._state["load"] = {
                "measured": True,
                "mean_cdeg": 100,
                "peak_cdeg": 200,
                "mean_pct": 1.0,
                "peak_pct": 2.0,
                "window_ms": 500,
                "overload_count": 0,
            }
            bridge._state["load_at"] = 0.0
            bridge._state["load_diag"] = {"available": True, "gate_reason": ""}
        fresh = bridge.get_state()
        self.assertEqual(fresh["load_status"], "live")
        self.assertIsNotNone(fresh["load"])
        clock.advance(LOAD_STALE_AFTER_S)
        stale = bridge.get_state()
        self.assertIsNone(stale["load"])
        self.assertEqual(stale["load_status"], "stale")

    def test_17_status_splits_stale_waiting_unavailable(self) -> None:
        clock = FakeClock(10.0)
        bridge = PultBridge(clock=clock)
        with bridge._lock:
            bridge._state["load"] = None
            bridge._state["load_at"] = None
            bridge._state["load_diag"] = {"available": False, "gate_reason": "нет v1 link"}
        self.assertEqual(bridge.get_state()["load_status"], "unavailable")
        with bridge._lock:
            bridge._state["load_diag"] = {"available": True, "gate_reason": ""}
        self.assertEqual(bridge.get_state()["load_status"], "waiting")
        with bridge._lock:
            bridge._state["load"] = {
                "measured": False,
                "mean_pct": None,
                "window_ms": 0,
                "overload_count": 4,
            }
            bridge._state["load_at"] = clock()
        waiting = bridge.get_state()
        self.assertEqual(waiting["load_status"], "waiting")
        self.assertIsNotNone(waiting["load"])

    def test_18_receive_time_gate_ignores_a_late_load(self) -> None:
        clock = FakeClock()
        snaps: List[Optional[dict]] = []
        poller = lp.LoadPoller(lambda: 4, snaps.append, lambda _d: None)
        poller.tick(clock(), gate_ok=True)
        handled = poller.on_load(
            proto_v1.encode_load(mean_cdeg=100, peak_cdeg=200, window_ms=500),
            clock(),
            gate_ok=False,
            gate_reason="нет v1 link",
        )
        self.assertFalse(handled)
        self.assertEqual(snaps, [])
        self.assertTrue(poller.outstanding)

    def test_19_saturation_65535_is_655_35_percent(self) -> None:
        frame = proto_v1.decode_load(
            proto_v1.encode_load(
                mean_cdeg=65535,
                peak_cdeg=65535,
                overload_count=1,
                window_ms=500,
            )
        )
        snap = lp.load_frame_to_dict(frame)
        self.assertTrue(snap["measured"])
        self.assertAlmostEqual(snap["mean_pct"], 655.35)
        self.assertAlmostEqual(snap["peak_pct"], 655.35)

    def test_20_load_is_not_matched_to_get_load_seq(self) -> None:
        clock = FakeClock()
        snaps: List[Optional[dict]] = []
        seqs: List[int] = []

        def send() -> int:
            seqs.append(7)
            return 7

        poller = lp.LoadPoller(send, snaps.append, lambda _d: None)
        poller.tick(clock(), gate_ok=True)
        self.assertEqual(seqs, [7])
        # The reply carries no sequence of its own and must still publish.
        self.assertTrue(
            poller.on_load(
                proto_v1.encode_load(mean_cdeg=10, peak_cdeg=20, window_ms=100),
                clock(),
            )
        )
        self.assertEqual(snaps[-1]["mean_cdeg"], 10)

    def test_21_snapshot_at_zero_is_stored(self) -> None:
        clock = FakeClock(5.0)
        bridge = PultBridge(clock=clock)
        bridge._on_load({
            "measured": True,
            "mean_pct": 1.0,
            "peak_pct": 2.0,
            "window_ms": 100,
            "at": 0.0,
        })
        with bridge._lock:
            self.assertEqual(bridge._state["load_at"], 0.0)


class TestEncodeLoadGolden(unittest.TestCase):
    def test_roundtrip_fixed_part(self) -> None:
        payload = proto_v1.encode_load(
            mean_cdeg=2150,
            peak_cdeg=4000,
            overload_count=2,
            window_ms=500,
        )
        self.assertEqual(payload.hex(), "006608a00f02000000f401")
        got = proto_v1.decode_load(payload)
        self.assertEqual(got.mean_cdeg, 2150)
        self.assertEqual(got.overload_count, 2)


if __name__ == "__main__":
    unittest.main()