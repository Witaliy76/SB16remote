"""Section 4 over a fake link. Bytes are those of DSP_for_ESP test_line_wire.c."""
import io
import struct
import unittest
from types import SimpleNamespace

import codec
from line_control import CAP, CHECK, REPAIR
from transport import PultTransport, TransportCallbacks


def state(repair=0, good=300, bad=2, found=7, bclk=1, rate=48000):
    return bytes((4, 0, 1, 3*repair, 48*repair, bclk, 1, 0)) + struct.pack(
        "<4Ii5I", rate, good, bad, 1, -4, found, 5, 1, 9, 0x01020304)


class LineControlTest(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.mask = CAP
        self.t = t = PultTransport(TransportCallbacks(*([lambda *a: None]*8)), clock=lambda: self.now)
        t._connected = t._link_ready = t._device_state_done = t._model_ready = True
        t._can_write, t._granted_role = True, 3
        t._ser = io.BytesIO()
        t._dsp_caps = SimpleNamespace(has=lambda bit: bool(self.mask & bit))

    def tick(self, dt=0.):
        self.now += dt
        self.t._tick_line(self.now)
        dec = codec.SlipDecoder()
        frames = [v for b in self.t._ser.getvalue() if (v := dec.feed(b))]
        self.t._ser = io.BytesIO()
        return frames

    def reply(self, seq, data):
        self.t._handle_frame(codec.Frame(0xCE, 0, seq, bytes(data)))

    def ack(self, seq, code=0):
        self.t._handle_ack(codec.Frame(codec.MSG_ACK, 0, 0, bytes((seq, code))))

    def ready(self, **kw):
        f, = self.tick()
        self.assertEqual((f.type, f.flags, f.payload), (0x5F, 0, bytes(2)))
        self.reply(f.seq, (0, 0, 1, 2, 2, 4))
        f, = self.tick()
        self.assertEqual((f.flags, f.payload), (0, b"\4\0"))
        self.reply(f.seq, state(**kw))

    def test_old_firmware_is_never_asked(self):
        self.mask = 0
        self.assertEqual(self.tick(), [])
        self.assertIsNone(self.t.line_view())
        self.assertFalse(self.t.line_ask(CHECK))

    def test_section_missing_or_silent(self):
        f, = self.tick()
        self.reply(f.seq, (0, 0, 1, 1, 2))
        self.assertIsNone(self.t.line_view())
        self.assertEqual(self.tick(9), [])
        self.t.line.reset()
        self.assertEqual(sum(len(self.tick(1.1)) for _ in range(9)), 3)
        self.assertIsNone(self.t.line_view())

    def test_state(self):
        self.ready()
        v = self.t.line_view()
        self.assertEqual((v["status"], v["repair"], v["rate"], v["clk_last"], v["lost_steps"]),
                         ("ok", False, 48000, -4, 0x01020304))
        self.assertEqual(self.tick(.5), [])
        for kw, want in ((dict(found=8), "click"), (dict(found=8, bad=3), "fault"),
                         (dict(found=8, bad=3, bclk=0), "missing")):
            f, = self.tick(1)
            self.reply(f.seq, state(**kw) + b"later")
            self.assertEqual(self.t.line_view()["status"], want)
        self.now += 5.1
        self.assertEqual(self.t.line_view()["status"], "unknown")

    def test_repair(self):
        self.ready()
        self.assertTrue(self.t.line_ask(REPAIR, True))
        self.assertFalse(self.t.line_ask(CHECK))
        f, = self.tick()
        self.assertEqual((f.flags, f.payload), (codec.FLAG_WANT_ACK, b"\4\1\1"))
        self.ack(f.seq)
        self.assertEqual(self.t.line_view()["pending"], REPAIR)
        self.reply(f.seq, (4, 1, 1, 0, 1))
        v = self.t.line_view()
        self.assertEqual((v["repair"], v["pending"], v["error"]), (True, None, ""))
        f, = self.tick()                      # read back at once
        self.reply(f.seq, state(repair=1))
        self.assertEqual(self.t.line_view()["delay"], 48)

    def test_wires(self):
        self.ready()
        self.assertTrue(self.t.line_ask(CHECK))
        f, = self.tick()
        self.ack(f.seq)
        self.reply((f.seq + 1) & 255, (4, 2, 1, 0, 0, 0))   # not ours
        self.assertIsNone(self.t.line_view()["wires"])
        self.reply(f.seq, (4, 2, 1, 1, 0, 2))
        self.assertEqual(self.t.line_view()["wires"], dict(BCLK="OK", LRCK="NO", DIN="UNSURE"))

    def test_errors(self):
        self.ready()
        for act, want in (("busy", "busy"), ("fail", "failed"), ("lost", "timeout")):
            self.assertTrue(self.t.line_ask(REPAIR, True))
            f, = self.tick()
            if act == "busy":
                self.ack(f.seq, codec.ACK_BUSY)
            elif act == "fail":
                self.reply(f.seq, (4, 1, 1, 4, 1))
            else:
                self.now += 4.1
                self.t._tick_line(self.now)
                self.t._ser = io.BytesIO()
            v = self.t.line_view()
            self.assertEqual((v["error"], v["pending"]), (want, None))
            self.t.line.flight = None
            self.t.line.next_at = self.now + 99

    def test_observer_and_reset(self):
        self.ready()
        self.t._can_write = False
        self.assertFalse(self.t.line_ask(REPAIR, True))
        self.t._can_write = True
        self.assertTrue(self.t.line_ask(REPAIR, True))
        self.t._reset_device_state()
        self.assertIsNone(self.t.line.wish)
        self.assertIsNone(self.t.line_view())


if __name__ == "__main__":
    unittest.main()
