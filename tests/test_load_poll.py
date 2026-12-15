"""§21 DSP LOAD host polling — tests A–E (PULT-2)."""

from __future__ import annotations

import pathlib
import sys
import unittest
from typing import List

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import load_poll as lp  # noqa: E402
import proto_v1  # noqa: E402
from test_handshake_ordering import (  # noqa: E402
    Bench,
    MODEL_TYPES,
    make_module,
)
from test_transport import FakeClock  # noqa: E402

GET_LOAD = proto_v1.MSG_GET_LOAD


class TestLoadPollerUnit(unittest.TestCase):
    def test_one_outstanding_no_catch_up(self) -> None:
        clock = FakeClock()
        sent: List[int] = []
        snaps: List[dict] = []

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
        poller.on_load(proto_v1.encode_load(mean_cdeg=100, peak_cdeg=200), clock())
        self.assertEqual(len(snaps), 1)
        clock.advance(0.5)
        poller.tick(clock(), gate_ok=True)
        self.assertEqual(len(sent), 2)

    def test_gate_off_clears_outstanding(self) -> None:
        clock = FakeClock()
        poller = lp.LoadPoller(lambda: 1, lambda _s: None, lambda _d: None)
        poller.tick(clock(), gate_ok=True)
        self.assertTrue(poller.outstanding)
        poller.tick(clock(), gate_ok=False, gate_reason="нет v1 link")
        self.assertFalse(poller.outstanding)


class TestLoadPollHostABCDE(unittest.TestCase):
    def test_A_no_get_load_before_v1_steady(self) -> None:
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

    def test_B_golden_load_reaches_callback(self) -> None:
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

    def test_C_saturation_preserved_in_snapshot(self) -> None:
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

    def test_D_single_outstanding_on_wire(self) -> None:
        b = Bench()
        b.bring_up()
        initial = sum(1 for f in b.frames() if f.type == GET_LOAD)
        self.assertEqual(initial, 1)
        b.clock.advance(0.25)
        b.quiet()
        self.assertEqual(sum(1 for f in b.frames() if f.type == GET_LOAD), initial)

    def test_E_boot_clears_load_snapshot(self) -> None:
        b = Bench()
        b.bring_up()
        _i, f = b.take({GET_LOAD}, "GET_LOAD", since=0)
        b.answer_with_module(f)
        b.quiet()
        self.assertTrue(b.rec.loads and b.rec.loads[-1] is not None)
        b.boot(make_module(b.clock, v1=True))
        clears = [x for x in b.rec.loads if x is None]
        self.assertTrue(clears, "BOOTED must clear the bridge load snapshot")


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