"""Journal categories, console_filter, dual buffers, deferred action logs."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

import console_filter as cf
from bridge import LOG_KEEP, PultBridge
from pult_test_support import temp_settings_path
from test_transport import FakeClock
from ui_settings import DEFAULTS, load_settings, save_settings


STATUS_LINE = (
    "I (465542) dsp_module: fps=48001 rate=48000 slot=16 L=-9.8dBFS R=-9.8dBFS "
    "lost=0 rec=0 rxovf=0 txovf=0 zero=0 glitchL=0 glitchR=0 gap=55 "
    "chunk_avg=2247us chunk_max=2697us ovl=202"
)


class TestConsoleFilter(unittest.TestCase):
    def test_classify_samples(self):
        self.assertEqual(cf.classify_uart_kind(STATUS_LINE), "status")
        self.assertEqual(
            cf.classify_uart_kind("I (460387) dsp_module: dsp vol=0.0dB mute=0"),
            "periodic",
        )
        self.assertEqual(
            cf.classify_uart_kind("I (460399) dsp_module: chain preset='gentle'"),
            "periodic",
        )
        self.assertEqual(
            cf.classify_uart_kind("I (448997) dsp_module: event rate 48000 -> 44100"),
            "event",
        )
        self.assertEqual(cf.classify_uart_kind("I (450000) dsp_module: save ok: x"), "settings")
        self.assertEqual(cf.classify_uart_kind("E (441561) task_wdt: Task watchdog"), "problem")
        self.assertEqual(cf.classify_uart_kind("Guru Meditation Error: Core 0 panic'ed"), "problem")
        self.assertEqual(cf.classify_uart_kind(""), "other")
        self.assertEqual(cf.classify_uart_kind("random noise %%"), "other")

    def test_parse_status_and_silence_lr(self):
        fields = cf.parse_status_fields(STATUS_LINE)
        self.assertEqual(fields["rate"], 48000)
        self.assertEqual(fields["slot"], 16)
        self.assertAlmostEqual(float(fields["L"]), -9.8)
        silent = STATUS_LINE.replace("L=-9.8dBFS", "L=silence").replace("R=-9.8dBFS", "R=silence")
        s2 = cf.parse_status_fields(silent)
        self.assertEqual(s2["L"], "silence")

    def test_derive_reset_and_rate_limit(self):
        clock = FakeClock()
        st = cf.ConsoleDeriveState()
        line = STATUS_LINE.replace("ovl=202", "ovl=205").replace("lost=0", "lost=2")
        _, d1 = cf.absorb_status_line(st, line, now=clock(), protocol_overload=False)
        self.assertEqual(d1, [])
        clock.advance(2.1)
        line2 = line.replace("ovl=205", "ovl=210").replace("lost=2", "lost=5")
        _, d2 = cf.absorb_status_line(st, line2, now=clock(), protocol_overload=False)
        self.assertTrue(any("перегрузки UART" in m for m in d2))
        st.reset()
        self.assertIsNone(st.last_cumulative["ovl"])


class TestBridgeJournal(unittest.TestCase):
    def test_cat_on_entries_and_merged_seq(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("jf1"))
        try:
            with b._lock:
                b._append_log("LOG", "action-a", cat="action")
                b._append_log("LOG", "uart-b", cat="console", src="UART")
                b._append_log("LOG", "action-c", cat="action")
            texts = [e["text"] for e in b.get_logs(0)["lines"]]
            self.assertEqual(texts, ["action-a", "uart-b", "action-c"])
            for e in b.get_logs(0)["lines"]:
                self.assertIn("cat", e)
        finally:
            b.close()

    def test_console_buffer_does_not_evict_actions(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("jf2"))
        try:
            with b._lock:
                b._append_log("LOG", "keep-me", cat="action")
                for i in range(LOG_KEEP + 50):
                    b._append_log("LOG", f"uart-{i}", cat="console", src="UART")
            lines = b.get_logs(0)["lines"]
            self.assertTrue(any(e["text"] == "keep-me" for e in lines))
            self.assertEqual(len([e for e in lines if e.get("cat") == "console"]), LOG_KEEP)
        finally:
            b.close()

    def test_format_changed_russian(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("jf3"))
        try:
            b._on_event(
                {"code": 0x41, "name": "FORMAT_CHANGED", "rate_hz": 48000, "slot_bits": 16}
            )
            lines = b.get_logs(0)["lines"]
            self.assertTrue(any("Частота: 48 кГц, 16 бит" in e["text"] for e in lines))
        finally:
            b.close()

    def test_deferred_param_log_once(self):
        clock = FakeClock()
        b = PultBridge(
            demo=True,
            clock=clock,
            settings_path=temp_settings_path("jf4"),
            v1_handshake=True,
        )
        try:
            b.start()
            deadline = time.time() + 8.0
            while b._model is None and time.time() < deadline:
                time.sleep(0.05)
            self.assertIsNotNone(b._model)
            b.get_state()
            base_seq = b.get_logs(0)["last_seq"]
            with b._lock:
                b._schedule_param_action_unlocked("mono.mode", 1.0)
            b.get_state()
            self.assertEqual(b.get_logs(base_seq)["lines"], [])
            clock.advance(0.8)
            b.get_state()
            texts = [e["text"] for e in b.get_logs(base_seq)["lines"]]
            self.assertEqual(len(texts), 1)
            self.assertIn("Моно · Режим", texts[0])
            self.assertIn("подтверждено", texts[0])
        finally:
            b.close()

    def test_reject_logs_warn(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("jf5"))
        try:
            with b._lock:
                b._reject_param_write_unlocked("mono.mode", "busy")
            lines = b.get_logs(0)["lines"]
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["level"], "WARN")
            self.assertIn("модуль занят", lines[0]["text"])
        finally:
            b.close()

    def test_clear_both_buffers(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("jf6"))
        try:
            with b._lock:
                b._append_log("LOG", "a", cat="action")
                b._append_log("LOG", "b", cat="console", src="UART")
            b.clear_logs()
            self.assertEqual(b.get_logs(0)["lines"], [])
        finally:
            b.close()

    def test_old_settings_without_log_cats(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ui_settings.json"
            path.write_text(
                json.dumps({"log_drawer_open": True, "console_mode": "off"}),
                encoding="utf-8",
            )
            s = load_settings(path)
            self.assertEqual(s["log_cats"], DEFAULTS["log_cats"])
            self.assertEqual(s["log_console_mode"], "important")


class TestLogFilterHelpers(unittest.TestCase):
    """Mirror ui/app.js logMatchesFilter (categories + console mode)."""

    LOG_CATS = {c: True for c in ("action", "link", "sound", "module", "console")}

    @staticmethod
    def matches(level, text, filter_level, query, cat, cats, console_mode, kind):
        u = (level or "").upper()
        if u in ("ERR",):
            u = "ERROR"
        if u == "WARNING":
            u = "WARN"
        if filter_level == "error" and u != "ERROR":
            return False
        if filter_level == "warn" and u not in ("ERROR", "WARN"):
            return False
        if cats.get(cat) is False:
            return False
        if cat == "console" and console_mode != "all":
            if kind not in ("event", "settings", "problem"):
                return False
        if query and query.lower() not in (text or "").lower():
            return False
        return True

    def test_console_important_hides_status(self):
        ok = self.matches(
            "LOG", "fps=1", "all", "", "console", self.LOG_CATS, "important", "status"
        )
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()