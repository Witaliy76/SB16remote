"""Contract tests for the synthetic optional EQ, no serial hardware."""
import math
import unittest

from demo_module import FakeModule
from demo_signal import AdaptiveDemo


class TestAdaptive(unittest.TestCase):
    def setUp(self):
        self.mod = FakeModule(adaptive_eq=True)
        self.p = {r.param_id.split('.')[1]: r.default for r in self.mod._params
                  if r.param_id.startswith('adaptive_eq.')}

    def test_compositions(self):
        for mono in (True, False):
            for adaptive in (True, False):
                m = FakeModule(mono=mono, adaptive_eq=adaptive)
                self.assertEqual(len(m._params), 134 + 2*mono + 11*adaptive)
                if mono and not adaptive:
                    self.assertEqual(m.layout_fp, 0x4AA5483D)
                records = [r for r in m._meter_records if r.meter_id.startswith('adaptive_eq.')]
                self.assertEqual(len(records), 10 if adaptive else 0)
                for r in records:
                    self.assertEqual(r.slot, int(mono))
                    self.assertEqual(r.kind, 2 if '.held_' in r.meter_id else 3)

    def test_station_and_protection(self):
        def read(at, **kw):
            return AdaptiveDemo(0.).advance(at, {**self.p, **kw})
        self.assertEqual(read(22), read(22, color_db=3))
        self.assertTrue(all(v == 0 for v in read(22, amount=0).values()))
        self.assertEqual(read(22)['adaptive_eq.gain_5_db'], 2)
        self.assertEqual(read(22)['adaptive_eq.held_5_db'], -1)
        self.assertEqual(read(22, protect_db=12)['adaptive_eq.gain_5_db'], 3)
        self.assertEqual(read(22, protect_db=12,max_boost_db=1)['adaptive_eq.gain_5_db'], 1)
        self.assertEqual(read(10, max_cut_db=1)['adaptive_eq.gain_5_db'], -1)
        self.assertGreater(read(10, target_3_db=2)['adaptive_eq.gain_3_db'], 1)
        self.assertLess(read(2,speed=1)['adaptive_eq.gain_5_db'],read(2)['adaptive_eq.gain_5_db'])
        self.assertTrue(all(v == 0 for v in read(50).values()))

    def test_silence_button_and_scheduled_pause(self):
        for manual, start in ((True, 22.), (False, 48.)):
            with self.subTest(manual=manual):
                signal = AdaptiveDemo(0.)
                params = dict(self.p, target_1_db=6., target_2_db=-6.)
                active = signal.advance(start - .1, params)
                if manual:
                    self.assertLess(active["adaptive_eq.held_5_db"], 0)
                for seconds in (0., 2.95, 3., 3.25, 3.9):
                    frame = signal.advance(start + seconds, params, silent=manual)
                    for key, value in active.items():
                        expected = max(0., abs(value) - max(0., seconds - 3.))
                        self.assertAlmostEqual(frame[key], 0. if ".held_" in key
                                               else math.copysign(expected, value))
                if manual:
                    self.assertTrue(all(v == 0 for v in
                                        signal.advance(start + 8, params, True).values()))
                else:
                    signal.advance(52.1, params)
                    self.assertIsNone(signal.quiet_since)

    def test_quiet_sources_overlap(self):
        signal = AdaptiveDemo(0.)
        params = dict(self.p, target_1_db=6.)
        signal.advance(46., params)
        signal.advance(47., params, True)
        self.assertAlmostEqual(signal.advance(51., params)["adaptive_eq.gain_1_db"], 2.)
        self.assertTrue(all(math.isnan(v) for v in
                            signal.advance(51.5, params, True, unavailable=True).values()))

    def test_unavailable(self):
        mod = self.mod
        mod._selected = bytes([255]*6)
        for bypass, enabled in ((1,True),(0,False)):
            mod._bypass_on = bypass
            if not enabled:
                mod._slot_flags[1] = 0
            pairs = [p for p in mod._block_pairs() if mod._meter_records[p.index].slot == 1]
            self.assertEqual(len(pairs),10)
            self.assertTrue(all(p.bits & 0x7fffffff > 0x7f800000 for p in pairs))
