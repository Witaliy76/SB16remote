"""D-204 wire simulator. No ports, wall-clock sleeps only for thread handoff."""
import io
import struct
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import codec
from transport import PultTransport, TransportCallbacks


class SpectrumTest(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.mask = (1 << 30) | (1 << 25)
        self.t = t = PultTransport(TransportCallbacks(*([lambda *args: None]*8)), clock=lambda: self.now)
        t._connected = t._link_ready = t._device_state_done = t._model_ready = True
        t._ser = io.BytesIO()
        t._dsp_caps = SimpleNamespace(has=lambda bit: bool(self.mask & bit))
        self.pool = ThreadPoolExecutor(2)
        self.addCleanup(self.pool.shutdown)

    def start(self, pair=False):
        t = self.t
        f = self.pool.submit(t.scope_pair) if pair else self.pool.submit(t.spectrum_frame, lambda: True)
        for _ in range(300):
            if (t._scope_ticket if pair else t._spectrum_ticket):
                break
            time.sleep(.001)
        (t._tick_scope if pair else t._tick_spectrum)(self.now)
        return f

    def frames(self):
        decoder = codec.SlipDecoder()
        return [v for b in self.t._ser.getvalue() if (v := decoder.feed(b))]

    def reply(self, seq, empty=False):
        payload = struct.pack("<HBBBBIHHHH", 1, 2, 2, 2, 1, *(
            (0,0,0,0,0) if empty else (48000,64,0,64,128)))
        if not empty:
            payload += struct.pack("<64h", -2350, -14000, 127, *([0]*61))
        self.t._handle_frame(codec.Frame(0xc7, 0, seq, payload))

    def test_both_orders(self):
        for first in (True,False):
            a = self.start(True)
            b = self.start()
            pair, spec = self.frames()[-2:]
            self.assertEqual((spec.type,spec.flags,spec.payload),(0x58,0,bytes.fromhex("02 02 40 00")))
            self.assertTrue(self.t._pictures_full(self.now))
            self.reply(pair.seq)
            self.assertIsNotNone(self.t._spectrum_ticket)
            payload = struct.pack("<HBBBBIHHHH128h",1,1,3,1,1,2756,128,0,128,256,*range(128))
            send_pair = lambda: self.t._handle_frame(codec.Frame(0xc7,0,pair.seq,payload))
            if first:
                send_pair()
            else:
                self.reply(spec.seq)
            self.assertFalse(self.t._pictures_full(self.now))
            if first:
                self.reply(spec.seq)
            else:
                send_pair()
            self.assertEqual(a.result(),list(range(128)))
            self.assertEqual(b.result()[:3],[-23.5,-140.,1.27])
            self.now += .1

    def test_timeout_and_empty(self):
        f = self.start()
        self.reply(self.frames()[0].seq,True)
        self.assertIsNone(f.result())
        self.now += .049
        self.assertIsNone(self.t.spectrum_frame(lambda: True))
        self.now += .002
        f = self.start()
        self.now += .499
        self.assertIsNone(self.t.spectrum_frame(lambda: True))
        self.assertFalse(f.done())
        self.now += .002
        self.t._tick_spectrum(self.now)
        self.assertIsNone(f.result())
        f = self.start()
        self.reply(self.frames()[-2].seq)
        self.assertIsNotNone(self.t._spectrum_ticket)
        self.t._reset_device_state()
        self.assertIsNone(f.result())

    def test_gate_priority(self):
        self.mask = 1 << 25
        self.assertIsNone(self.t.spectrum_frame(lambda: True))
        self.mask = 1 << 30
        self.assertIsNone(self.t.spectrum_frame(lambda: False))
        self.assertIsNone(self.t.scope_pair())
        for name, busy in (("_preset_job","apply"),("_meter_read_wanted",True),("_param_queue",[object()])):
            old = getattr(self.t,name)
            setattr(self.t,name,busy)
            self.assertIsNone(self.start().result())
            setattr(self.t,name,old)
        self.assertFalse(self.frames())
