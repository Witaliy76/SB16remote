"""PULT-5: §22 EQ_CURVE host fetch — tests 1–11."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import eq_curve_poll as eqp  # noqa: E402
import codec  # noqa: E402
import proto_v1  # noqa: E402
from test_handshake_ordering import Bench  # noqa: E402
from test_transport import FakeClock  # noqa: E402

GET_EQ_CURVE = proto_v1.MSG_GET_EQ_CURVE


class TestEqCurveUnit(unittest.TestCase):
    def test_01_cdeg_to_db(self) -> None:
        frame = proto_v1.EqCurve(slot=1, f_min_hz=20, f_max_hz=20000, points=(-1200, 0, 350))
        snap = eqp.eq_curve_to_dict(frame)
        self.assertAlmostEqual(snap["points"][0]["db"], -12.0)
        self.assertAlmostEqual(snap["points"][2]["db"], 3.5)

    def test_02_one_point_centered(self) -> None:
        frame = proto_v1.EqCurve(slot=1, f_min_hz=20, f_max_hz=20000, points=(0,))
        snap = eqp.eq_curve_to_dict(frame)
        self.assertEqual(len(snap["points"]), 1)
        self.assertAlmostEqual(snap["points"][0]["x"], 0.5)

    def test_03_coalesce_dirty_while_outstanding(self) -> None:
        clock = FakeClock()
        sent = []

        def send(slot: int, n: int):
            sent.append((slot, n))
            return 1

        snaps = []
        fetcher = eqp.EqCurveFetcher(send, snaps.append, lambda _d: None)
        fetcher.configure(slot=1)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=1)
        self.assertEqual(len(sent), 1)
        fetcher.mark_dirty()
        payload = proto_v1.encode_eq_curve(1, 20, 20000, (0, 0, 0))
        fetcher.on_eq_curve(payload, clock(), expected_slot=1)
        clock.advance(0.25)
        fetcher.tick(clock(), gate_ok=True, slot=1)
        self.assertEqual(len(sent), 2, "final curve after outstanding")

    def test_04_gate_off_invalidates(self) -> None:
        clock = FakeClock()
        snaps = []
        fetcher = eqp.EqCurveFetcher(lambda *_a: 1, snaps.append, lambda _d: None)
        fetcher.configure(slot=1)
        fetcher.tick(clock(), gate_ok=True, slot=1)
        fetcher.on_eq_curve(
            proto_v1.encode_eq_curve(1, 20, 20000, (0,)), clock(), expected_slot=1,
        )
        fetcher.tick(clock(), gate_ok=False, gate_reason="нет v1 link", slot=1)
        self.assertEqual(snaps[-1], None)

    def test_05_timeout_rearms_dirty(self) -> None:
        clock = FakeClock()
        fetcher = eqp.EqCurveFetcher(lambda *_a: 1, lambda _s: None, lambda _d: None)
        fetcher.configure(slot=1)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=1)
        clock.advance(eqp.EQ_RESPONSE_TIMEOUT_S + 0.01)
        fetcher.tick(clock(), gate_ok=True, slot=1)
        self.assertGreaterEqual(fetcher.diagnostics().requests_timeout, 1)


class TestEqCurveHost(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ready(self) -> None:
        self.b.bring_up()
        from test_block_control import GET_BLOCK_DESC

        _i, frame = self.b.take({GET_BLOCK_DESC}, "GET_BLOCK_DESC")
        self.b.answer_with_module(frame)
        self.b.wait(lambda: self.b.rec.blocks and self.b.rec.blocks[-1], "BLOCK_DESC")

    def _eq_requests(self, since: int = 0):
        return [
            f for f in self.b.frames()[since:]
            if f.type == GET_EQ_CURVE and not (f.flags & codec.FLAG_IS_ACK)
        ]

    def test_06_model_and_caps_trigger_get(self) -> None:
        self._ready()
        self.b.wait(lambda: self._eq_requests(), "GET_EQ_CURVE")
        self.assertTrue(self._eq_requests())

    def test_07_confirmed_param_repulls(self) -> None:
        self._ready()
        self._answer_eq_pending()
        before = len(self.b.frames())
        self.b.t._eq_curve.mark_dirty()
        self.b.clock.advance(0.25)
        self.b.quiet(0.05)
        self.b.wait(lambda: len(self._eq_requests(before)) >= 1, "EQ after dirty")

    def _answer_eq_pending(self) -> None:
        hit = self.b._find_unserved({GET_EQ_CURVE})
        if hit:
            _i, frame = hit
            self.b._served_set().add(_i)
            self.b.answer_with_module(frame)
            self.b.quiet(0.05)

    def test_08_accepts_fewer_points(self) -> None:
        self._ready()
        self.b.wait(lambda: self.b._find_unserved({GET_EQ_CURVE}), "GET_EQ_CURVE")
        self._answer_eq_pending()
        self.b.wait(lambda: self.b.rec.eq_curves and self.b.rec.eq_curves[-1], "eq snapshot")
        snap = self.b.rec.eq_curves[-1]
        self.assertLessEqual(snap["count"], proto_v1.EQ_POINTS_MAX)
        self.assertGreaterEqual(snap["count"], 1)

    def test_09_disconnect_clears(self) -> None:
        self._ready()
        self.b.t._reset_eq_curve()
        if self.b.rec.eq_curves:
            self.assertIsNone(self.b.rec.eq_curves[-1])

    def test_10_no_eq_cap_no_requests(self) -> None:
        self.b.module.caps_feature_bits = (
            self.b.module._model_caps().feature_bits & ~proto_v1.FEAT_EQ_CURVE
        )
        self._ready()
        self.b.quiet(0.3)
        self.assertEqual(self._eq_requests(), [])

    def test_11_wrong_slot_reply_ignored(self) -> None:
        clock = FakeClock()
        snaps = []
        fetcher = eqp.EqCurveFetcher(lambda *_a: 1, snaps.append, lambda _d: None)
        fetcher.configure(slot=1)
        fetcher.tick(clock(), gate_ok=True, slot=1)
        payload = proto_v1.encode_eq_curve(9, 20, 20000, (0,))
        self.assertFalse(
            fetcher.on_eq_curve(payload, clock(), expected_slot=1),
        )