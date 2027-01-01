import unittest
from types import SimpleNamespace
from unittest.mock import Mock
import input_panel as ip
from transport import PultTransport, TransportCallbacks


class InputTest(unittest.TestCase):
    def setUp(self):
        self.t = PultTransport(TransportCallbacks(*([lambda *args: None]*8)), clock=lambda: 0.)
        self.t._connected = self.t._link_ready = self.t._model_ready = True
        self.t._device_state_done = True
        self.t._dsp_caps = SimpleNamespace(has=lambda bit: bit == ip.CAP)
        self.t._granted_role = 2
        self.panel = self.t.inputs
        self.send = Mock(return_value=11)

    def reply(self, payload):
        self.panel.tick(0, self.send, True)
        self.send.assert_called_with(0x5F, payload[:2], 0)
        self.t._handle_frame(SimpleNamespace(type=0xCE, flags=0, seq=11, payload=payload))

    def load(self):
        for frame in (ip._STATE_R, ip._RADIO, ip._BOARD):
            self.reply(frame)
        self.assertEqual(self.panel.snapshot()["board"]["scheme"], 2)

    def test_select_requires_state(self):
        self.load()
        for bad in [True, 1, 3, 4, -1, 256]:
            self.assertFalse(self.t.select_input(bad))
        self.assertTrue(self.t.select_input(2))
        self.panel.tick(0, self.send, True)
        self.send.assert_called_with(0x5F, bytes([3,3,2]), 1)
        self.assertFalse(self.panel.ack(12,0))
        self.assertTrue(self.panel.ack(11,0))
        self.assertEqual(self.panel.snapshot()["state"]["active"],1)
        self.assertFalse(self.t.select_input(2))
        self.reply(ip._STATE_A)
        self.assertFalse(self.panel.snapshot()["pending"])
        self.assertEqual(self.panel.snapshot()["state"]["active"],2)

    def test_cap_and_read_only(self):
        self.load()
        self.t._can_write = False
        self.assertFalse(self.t.select_input(2))
        self.t._can_write = True
        self.t._dsp_caps = None
        self.assertFalse(self.t.inputs_available())
        self.assertFalse(self.t.select_input(2))

    def test_busy_and_timeout_do_not_repeat(self):
        self.load()
        for result in (2,5):
            self.assertTrue(self.t.select_input(2))
            self.panel.tick(0,self.send,True)
            if result == 2:
                self.panel.ack(11,2)
            self.panel.tick(2,self.send,True)
            self.assertEqual(self.panel.snapshot()["error"],result)
        self.assertEqual(sum(c.args[1][1]==3 for c in self.send.call_args_list),2)

    def test_sck_and_forward_compatibility(self):
        state = ip._STATE_R + bytes([2,0,1])
        board = ip._BOARD + bytes([1,255])
        for frame in (ip._RADIO, state, board):
            self.assertEqual(ip.parse(frame),ip.parse(frame + bytes([99,42,11])))
        self.assertEqual(ip.parse(state)["sck_ratio"],256)
        self.assertEqual(ip.parse(state)["sck"],2)
        self.assertEqual(ip.parse(board)["pins"],ip.parse(ip._BOARD)["pins"])
        self.assertTrue(ip.parse(board)["requires_sck"])
        self.assertEqual(ip.parse(board)["held_gpio"],255)
        self.assertNotIn("sck",ip.parse(ip._STATE_R))
        view = ip.Demo().snapshot()
        view["state"] = ip.parse(ip._STATE_A)
        view["items"][0]["why"] = 9
        self.assertFalse(ip.allowed(view,1))

    def test_bad_payloads(self):
        for data in (ip._STATE_R,ip._RADIO,ip._BOARD):
            for i in range(len(data)):
                self.assertIsNone(ip.parse(data[:i]))
            self.assertIsNone(ip.parse(bytes([1])+data[1:]))
            self.assertIsNone(ip.parse(data[:2]+bytes([2])+data[3:]))

    def test_demo(self):
        demo = ip.Demo()
        self.assertTrue(demo.select(2,0))
        self.assertEqual(demo.read(1)["state"]["active"],1)
        self.assertEqual(demo.read(2)["state"]["active"],2)
        self.assertTrue(demo.select(1,3))
        self.assertEqual(demo.read(5)["state"]["active"],1)
