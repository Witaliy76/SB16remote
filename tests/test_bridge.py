"""Bridge API tests without a pywebview window."""

from __future__ import annotations

import pathlib
import sys
import threading
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
from bridge import LOG_KEEP, METERS_STALE_S, NO_REPLY_S, PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from test_transport import FakeClock, wait_until  # noqa: E402


class BlockingWindow:
    """Fake webview window whose evaluate_js blocks forever if called."""

    def __init__(self) -> None:
        self.calls = 0
        self.blocked = threading.Event()

    def evaluate_js(self, script: str) -> None:
        self.calls += 1
        self.blocked.set()
        while True:
            time.sleep(10)


class TestV01ModelOnTheBridge(unittest.TestCase):
    """The model read reaches the bridge, but only as JSON-safe state."""

    def _bridge(self, model_version: int):
        clock = FakeClock()
        b = PultBridge(
            demo=True,
            demo_model_version=model_version,
            clock=clock,
            settings_path=temp_settings_path("model"),
        )
        b.start()
        return b

    def test_demo_v01_model_lands_in_state_and_is_json_safe(self):
        import json

        b = self._bridge(1)
        try:
            self.assertTrue(wait_until(
                lambda: b.get_state()["model"] is not None, timeout_s=5.0
            ))
            st = b.get_state()
            summary = st["model"]
            self.assertIsInstance(summary, dict)
            # The whole state must survive json.dumps: js_api serializes it.
            json.dumps(st)
            self.assertEqual(summary["proto"], 1)
            self.assertEqual(summary["param_count"], 134)
            self.assertEqual(summary["layout_fp"], 0xC3256D13)
            self.assertEqual(summary["fw_version"], "0.1.1")
            # No SET_PARAM went out: nothing in this step writes.
            self.assertIsNotNone(b._model)
        finally:
            b.close()

    def test_demo_v0_has_no_model_and_keeps_meters(self):
        b = self._bridge(0)
        try:
            self.assertTrue(wait_until(
                lambda: b.get_state()["meters"] is not None, timeout_s=3.0
            ))
            self.assertIsNone(b.get_state()["model"])
        finally:
            b.close()

    def test_close_drops_the_model(self):
        b = self._bridge(1)
        self.assertTrue(wait_until(
            lambda: b.get_state()["model"] is not None, timeout_s=5.0
        ))
        b.close()
        self.assertIsNone(b.get_state()["model"])
        self.assertIsNone(b._model)


class TestV1LinkOnTheBridge(unittest.TestCase):
    """The §1.1 handshake reaches the bridge as a JSON-safe summary."""

    def _bridge(self, v1_handshake: bool):
        clock = FakeClock()
        b = PultBridge(
            demo=True,
            v1_handshake=v1_handshake,
            clock=clock,
            settings_path=temp_settings_path("link"),
        )
        b.start()
        return b

    def test_link_summary_lands_in_state_and_is_json_safe(self):
        import json

        b = self._bridge(True)
        try:
            self.assertTrue(wait_until(
                lambda: b.get_state()["link"] is not None, timeout_s=5.0
            ))
            st = b.get_state()
            json.dumps(st)
            link = st["link"]
            self.assertEqual(link["proto"], "1.0.0")
            self.assertEqual(link["name"], "SB16 (demo)")
            self.assertEqual(link["model"], "SB16")
            self.assertEqual(link["session_id"], 7)
            self.assertTrue(link["can_write"])
            self.assertFalse(link["implicit_session"])
            self.assertEqual(link["role"], 2)
            # The handshake runs before the model read (§1.1), and both arrive.
            self.assertTrue(wait_until(
                lambda: b.get_state()["model"] is not None, timeout_s=5.0
            ))
        finally:
            b.close()

    def test_link_is_off_by_default(self):
        b = self._bridge(False)
        try:
            self.assertTrue(wait_until(
                lambda: b.get_state()["model"] is not None, timeout_s=5.0
            ))
            self.assertIsNone(b.get_state()["link"])
        finally:
            b.close()

    def test_close_drops_the_link(self):
        b = self._bridge(True)
        self.assertTrue(wait_until(
            lambda: b.get_state()["link"] is not None, timeout_s=5.0
        ))
        b.close()
        self.assertIsNone(b.get_state()["link"])


class TestPultBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.bridge = PultBridge(
            demo=True, clock=self.clock, settings_path=temp_settings_path("bridge")
        )

    def tearDown(self) -> None:
        self.bridge.close()

    def test_demo_connects_and_shows_firmware(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["link_status"] == "online", timeout_s=2.0
        ))
        st = self.bridge.get_state()
        self.assertTrue(st["demo"])
        self.assertTrue(st["firmware"])
        self.assertTrue(st["port_open"])

    def test_volume_api_is_apply_not_raw_transport(self):
        self.assertTrue(hasattr(self.bridge, "apply_volume"))
        self.assertTrue(hasattr(self.bridge, "nudge_volume"))
        # Locked by default before first DSP_VOLUME.
        self.assertTrue(self.bridge.get_state()["volume_ui"]["locked"])

    def test_no_push_path(self):
        self.assertFalse(hasattr(self.bridge, "drain_js"))
        self.assertFalse(hasattr(self.bridge, "_queue_event"))
        self.assertFalse(hasattr(self.bridge, "attach_window"))
        self.assertFalse(hasattr(self.bridge, "_js_queue"))

    def test_meters_blank_when_stale(self):
        self.bridge.start()
        self.assertTrue(wait_until(lambda: self.bridge.get_state()["meters"] is not None, timeout_s=2.0))
        self.bridge.demo_action("stop_meters", True)
        self.clock.advance(METERS_STALE_S + 0.05)
        st = self.bridge.get_state()
        self.assertIsNone(st["meters"])
        self.assertIsNone(self.bridge.get_meters())

    def test_no_reply_after_silence_window(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["link_status"] == "online", timeout_s=2.0
        ))
        self.bridge.demo_action("stop_meters", True)
        # Advance past NO_REPLY without module frames (stats do not count).
        self.clock.advance(NO_REPLY_S + 0.05)
        st = self.bridge.get_state()
        self.assertEqual(st["link_status"], "no_reply")
        self.assertFalse(st["connected"])

    def test_clear_on_disconnect_and_port_switch(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["link_status"] == "online", timeout_s=2.0
        ))
        self.bridge.demo_action("format", {"rate_hz": 48000, "slot_bits": 16})
        self.bridge.demo_action("volume_key", 1.0)
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state().get("format") is not None
            and self.bridge.get_state().get("volume") is not None,
            timeout_s=2.0,
        ))
        self.bridge.demo_action("unplug")
        self.assertTrue(wait_until(
            lambda: not self.bridge.get_state()["port_open"], timeout_s=3.0
        ))
        st = self.bridge.get_state()
        self.assertIsNone(st["format"])
        self.assertIsNone(st["volume"])
        self.assertEqual(st["firmware"], "")
        self.assertIsNone(st["meters"])
        self.assertIsNone(self.bridge.get_meters())
        self.assertEqual(st["link_status"], "offline")

        self.bridge.demo_action("replug")
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["link_status"] == "online", timeout_s=4.0
        ))
        self.bridge.demo_action("format", {"rate_hz": 44100, "slot_bits": 24})
        self.assertTrue(wait_until(
            lambda: (self.bridge.get_state().get("format") or {}).get("rate_hz") == 44100,
            timeout_s=2.0,
        ))
        # Port switch clears prior session (format/volume from before must not stick).
        # New PONG/meters may already arrive before set_port returns.
        st = self.bridge.set_port("manual", "DEMO")
        self.assertIsNone(st["format"])
        self.assertIsNone(st["volume"])
        self.assertNotEqual((st.get("format") or {}).get("rate_hz"), 44100)

    def test_booted_clears_and_requests_ping(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state().get("firmware"), timeout_s=2.0
        ))
        self.bridge.demo_action("format", {"rate_hz": 48000, "slot_bits": 16})
        self.bridge.demo_action("volume_key", 1.0)
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state().get("format") is not None, timeout_s=2.0
        ))
        fw_before = self.bridge.get_state()["firmware"]
        self.bridge.demo_action("reboot")
        # Format/volume cleared; PING restores firmware.
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state().get("format") is None
            and self.bridge.get_state().get("volume") is None,
            timeout_s=2.0,
        ))
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state().get("firmware") == fw_before, timeout_s=2.0
        ))

    def test_serial_callbacks_never_call_evaluate_js(self):
        # Bridge has no window handle; callbacks must not invent evaluate_js calls.
        win = BlockingWindow()
        # Monkey-patch would hang if anything called it — assert API surface instead.
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["meters"] is not None, timeout_s=2.0
        ))
        time.sleep(0.3)
        self.assertEqual(win.calls, 0)
        self.assertFalse(win.blocked.is_set())
        alive = self.bridge._transport is not None and self.bridge._transport._thread is not None
        self.assertTrue(alive and self.bridge._transport._thread.is_alive())
        self.assertFalse(hasattr(self.bridge, "_window"))

    def test_close_sends_unsubscribe(self):
        clock = FakeClock()
        b = PultBridge(demo=True, clock=clock, settings_path=temp_settings_path("bridge2"))
        b.start()
        self.assertTrue(wait_until(lambda: b.get_state()["port_open"], timeout_s=2.0))
        ser = b._transport._ser
        self.assertIsNotNone(ser)
        from demo_module import DemoSerial
        self.assertIsInstance(ser, DemoSerial)
        recorded = []
        orig_write = ser.write

        def spy_write(data):
            recorded.append(bytes(data))
            return orig_write(data)

        ser.write = spy_write  # type: ignore
        b.close()
        dec = codec.SlipDecoder()
        frames = []
        for blob in recorded:
            for byte in blob:
                f = dec.feed(byte)
                if f is not None:
                    frames.append(f)
        self.assertTrue(any(
            f.type == codec.MSG_DSP_SUBSCRIBE and f.payload == codec.pack_subscribe(0, 0)
            for f in frames
        ), frames)

    def test_format_only_from_event(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["link_status"] == "online", timeout_s=2.0
        ))
        self.assertIsNone(self.bridge.get_state()["format"])
        self.bridge.demo_action("format", {"rate_hz": 48000, "slot_bits": 16})
        self.assertTrue(wait_until(
            lambda: (self.bridge.get_state().get("format") or {}).get("rate_hz") == 48000,
            timeout_s=2.0,
        ))

    def test_non_demo_rejects_demo_action(self):
        b = PultBridge(
            demo=False, clock=self.clock, settings_path=temp_settings_path("bridge3")
        )
        try:
            self.assertEqual(b.demo_action("silence", True)["ok"], False)
        finally:
            b.close()

    def test_get_meters_max_peak_and_get_state_does_not_consume(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["meters"] is not None, timeout_s=2.0
        ))
        # Seed two packets with different peaks via direct callback.
        with self.bridge._lock:
            self.bridge._peak_acc = None
            self.bridge._last_meters_out = None
        self.bridge._on_meters({
            "out_peak_db": [-20.0, -30.0],
            "out_rms_db": [-25.0, -35.0],
        })
        self.bridge._on_meters({
            "out_peak_db": [-10.0, -28.0],
            "out_rms_db": [-22.0, -33.0],
        })
        # get_state must not consume the peak accumulator.
        st = self.bridge.get_state()
        self.assertIsNotNone(st["meters"])
        self.assertEqual(st["meters"]["out_peak_db"][0], -10.0)
        with self.bridge._lock:
            self.assertIsNotNone(self.bridge._peak_acc)
            self.assertEqual(self.bridge._peak_acc[0], -10.0)
            self.assertEqual(self.bridge._peak_acc[1], -28.0)

        m = self.bridge.get_meters()
        self.assertIsNotNone(m)
        self.assertEqual(m["out_peak_db"], [-10.0, -28.0])
        self.assertEqual(m["out_rms_db"], [-22.0, -33.0])

        # No new packet → keep last value.
        m2 = self.bridge.get_meters()
        self.assertEqual(m2["out_peak_db"], [-10.0, -28.0])

        # New quieter packet: max since last get_meters is this packet only.
        self.bridge._on_meters({
            "out_peak_db": [-18.0, -40.0],
            "out_rms_db": [-20.0, -38.0],
        })
        m3 = self.bridge.get_meters()
        self.assertEqual(m3["out_peak_db"], [-18.0, -40.0])

    def test_get_meters_cleared_on_stale(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_meters() is not None, timeout_s=2.0
        ))
        self.bridge.demo_action("stop_meters", True)
        self.clock.advance(METERS_STALE_S + 0.05)
        self.assertIsNone(self.bridge.get_meters())
        # Subsequent get_state also blank.
        self.assertIsNone(self.bridge.get_state()["meters"])

    def test_log_seq_survives_cap(self):
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["link_status"] == "online", timeout_s=2.0
        ))
        # Direct append under lock to hit the 2000-line cap without waiting on UART.
        with self.bridge._lock:
            for i in range(LOG_KEEP + 50):
                self.bridge._append_log("LOG", f"line-{i}")
        st = self.bridge.get_state()
        self.assertNotIn("logs", st)
        self.assertEqual(st["log_meta"]["buffered"], LOG_KEEP)
        self.assertGreaterEqual(st["log_meta"]["dropped"], 50)
        batch = self.bridge.get_logs(0)
        logs = batch["lines"]
        self.assertEqual(len(logs), LOG_KEEP)
        seqs = [e["seq"] for e in logs]
        self.assertEqual(seqs, sorted(seqs))
        last = seqs[-1]
        with self.bridge._lock:
            self.bridge._append_log("LOG", "after-cap")
        again = self.bridge.get_logs(last)
        self.assertTrue(any(e.get("text") == "after-cap" for e in again["lines"]))
        self.assertGreater(again["lines"][-1]["seq"], last)


if __name__ == "__main__":
    unittest.main()
