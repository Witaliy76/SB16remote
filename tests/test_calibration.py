import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import calibration as c
from transport import PultTransport, TransportCallbacks


class CalibrationTest(unittest.TestCase):
    def test_profile(self):
        p=dict(id=2, flags=7, name="Мои колонки", slope=24, cut=900,
               rows=[(120,12,100),(540,-50,70)])
        raw=c.record(p)
        self.assertEqual(len(raw),84)
        self.assertEqual(c.decode(11,raw),p)
        with self.assertRaises(ValueError):
            c.decode(11,raw[:10]+bytes([0])+raw[11:])
        with self.assertRaises(ValueError):
            c.record(dict(p,name="я"*16))

    def test_commands(self):
        self.assertEqual(c.request(17,0),bytes([1,17,0]))
        self.assertEqual(c.request(17,1),bytes([1,17,1]))
        self.assertEqual(c.request(6,None),bytes([1,6]))
        self.assertEqual(c.request(4,dict(session=1,args=[1,1,0,-200,0])),
                         bytes.fromhex("01 04 01 00 01 01 00 38 FF 00 00"))
        with self.assertRaises(ValueError):
            c.request(17,2)

    def test_transport(self):
        t=PultTransport(TransportCallbacks(*([lambda *args:None]*8)))
        t._connected=t._link_ready=t._model_ready=t._device_state_done=True
        self.assertFalse(t.calibration_available())
        t._dsp_caps=SimpleNamespace(has=lambda bit: bit==c.CAP)
        self.assertTrue(t.calibration_available())
        with ThreadPoolExecutor(1) as pool:
            result=pool.submit(c.execute,t.cal,8,None)
            for _ in range(100):
                if t.cal.job:
                    break
                threading.Event().wait(.001)
            t.cal.tick(lambda *args:23,True)
            self.assertTrue(t.cal.ack(23,0))
            payload=bytes.fromhex("01 08 01 04 00 83 00 00 00 00 00 00 00 00 00")
            t.cal.receive(22,payload)
            self.assertFalse(result.done())
            t._handle_frame(SimpleNamespace(flags=0,type=0xCE,payload=payload,seq=23))
            self.assertEqual(result.result()["value"]["flags"],131)
