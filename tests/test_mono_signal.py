"""Checks for the synthetic source only. No transport or hardware."""
import math
import unittest

from demo_signal import InputDemo


class SignalTests(unittest.TestCase):
    def test_silence_and_one_channel(self):
        for a,b,expected,loss in [(0,0,1,0),(1,0,0,-3.0103),(0,1,0,-3.0103)]:
            v = InputDemo().measure(a,b,0,.1,1,1)
            self.assertEqual(v['mono.corr'],expected)
            self.assertAlmostEqual(v['mono.loss_db'],loss,4)

    def test_averaging(self):
        signal = InputDemo()
        signal.measure(1,1,1,.5,1,1)
        self.assertAlmostEqual(signal.energy[0],1-math.exp(-1))

    def test_hold_and_mode(self):
        signal = InputDemo()
        for _ in range(29):
            self.assertFalse(signal.measure(1,1,-1,.1,1,1)['mono.flipped'])
        self.assertFalse(signal.measure(1,1,-1,.1,0,1)['mono.flipped'])
        for mode in (0,1,2,3):
            for polarity in (0,1,2):
                v = signal.measure(1,1,-1,.1,mode,polarity)
                self.assertEqual(v['mono.flipped'],polarity==2 or (polarity==1 and mode==1))
                self.assertEqual(v['mono.corr'],-1)
                self.assertEqual(v['mono.loss_db'],-60)
        for _ in range(50):
            self.assertTrue(signal.measure(1,1,-.65,.1,1,1)['mono.flipped'])
        for _ in range(40):
            v = signal.measure(1,1,1,.1,1,1)
        self.assertFalse(v['mono.flipped'])

    def test_pairs(self):
        s = InputDemo()
        for n in range(200):
            s.advance(n*.05,False,1,1)
            data = s.frame[1]
            self.assertEqual(len(data),128)
            self.assertTrue(all(-32768<=x<32768 for x in data))
        self.assertEqual(data[::2],[-x for x in data[1::2]])
