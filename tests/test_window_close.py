"""Regression checks for desktop shutdown and idle demo reads. No hardware."""
import threading
import unittest
from unittest.mock import Mock, patch

from app import WindowClose
from demo_module import DemoSerial


class TestWindowClose(unittest.TestCase):
    def test_drain_before_destroy(self):
        window, bridge = Mock(), Mock()
        closing = WindowClose(window, bridge)
        done = threading.Event()
        waiting = threading.Event()
        reply = threading.Event()
        order = []

        def pending(script):
            order.append("poll")
            waiting.set()
            return int(not reply.is_set())

        def destroy():
            order.append("destroy")
            done.set()

        window.run_js.side_effect = pending
        window.destroy.side_effect = destroy
        bridge.close.side_effect = lambda: order.append("stop")
        closing.start()
        self.assertFalse(closing.request())
        self.assertTrue(waiting.wait(1))
        self.assertFalse(closing.request())
        window.destroy.assert_not_called()
        reply.set()
        self.assertTrue(done.wait(2))
        self.assertTrue(closing.request())
        closing.stop_transport()
        bridge.close.assert_called_once()
        window.destroy.assert_called_once()
        self.assertEqual(order[-3:], ["poll", "stop", "destroy"])

    def test_close_before_start(self):
        window, bridge = Mock(), Mock()
        window.run_js.return_value = 0
        closing = WindowClose(window, bridge)
        self.assertFalse(closing.request())
        closing.start()
        self.assertTrue(closing.ready.wait(2))
        bridge.start.assert_not_called()
        bridge.close.assert_called_once()

    @patch("demo_module.time.sleep")
    def test_only_empty_reads_yield(self, sleep):
        module = Mock()
        module.snapshot.return_value = {"unplugged": False}
        module.pop_to_host.side_effect = [b"abc", b"", b""]
        port = DemoSerial(module)
        self.assertEqual(port.read(3), b"abc")
        self.assertEqual(port.read(0), b"")
        sleep.assert_not_called()
        self.assertEqual(port.read(1), b"")
        sleep.assert_called_once_with(0.002)
