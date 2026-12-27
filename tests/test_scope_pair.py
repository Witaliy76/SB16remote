import io
import struct
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import codec
from transport import PultTransport, TransportCallbacks


class ScopeTest(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.mask = 1 << 25
        self.t = t = PultTransport(TransportCallbacks(*([lambda *args: None]*8)), clock=lambda: self.now)
        t._connected = t._link_ready = t._device_state_done = t._model_ready = True
        t._ser = io.BytesIO()
        t._dsp_caps = SimpleNamespace(has=lambda bit: bool(self.mask & bit))
        self.pool = ThreadPoolExecutor(1)
        self.addCleanup(self.pool.shutdown)

    def request(self):
        f = self.pool.submit(self.t.scope_pair)
        for _ in range(200):
            if self.t._scope_ticket:
                break
            time.sleep(.001)
        self.assertIsNotNone(self.t._scope_ticket)
        self.t._tick_scope(self.now)
        return f

    def test_gate_priority(self):
        self.mask = 1 << 17
        self.assertIsNone(self.t.scope_pair())
        self.mask = 1 << 25
        self.t._param_queue.append(object())
        self.assertIsNone(self.request().result())
        self.assertEqual(self.t._ser.getvalue(), b'')

    def test_wire(self):
        f = self.request()
        d = codec.SlipDecoder()
        req, = [v for b in self.t._ser.getvalue() if (v := d.feed(b))]
        self.assertEqual((req.type, req.payload), (0x58, bytes.fromhex('01 03 80 00')))
        self.assertIsNone(self.t.scope_pair())
        samples = [-32768, 32767]*64
        data = struct.pack('<HBBBBIHHHH128h', 1, 1, 3, 1, 1, 2756, 128, 0, 128, 256, *samples)
        for seq, payload in [(req.seq ^ 1, data), (req.seq, data[:-1]),
                             (req.seq, data[:3]+b'\x02'+data[4:])]:
            self.t._handle_frame(codec.Frame(0xc7, 0, seq, payload))
            self.assertIsNotNone(self.t._scope_ticket)
        self.t._handle_frame(codec.Frame(0xc7, 0, req.seq, data))
        self.assertEqual(f.result(), samples)
        self.assertIsNone(self.t.scope_pair())

    def test_timeout_and_disconnect(self):
        f = self.request()
        self.now += .501
        self.t._tick_scope(self.now)
        self.assertIsNone(f.result())
        f = self.request()
        self.t._connected = False
        self.t._tick_scope(self.now)
        self.assertIsNone(f.result())
        self.assertIsNone(self.t.scope_pair())
