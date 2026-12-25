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


    def test_error_level_beats_boot_keywords(self):
        for line in (
            "E (100) esp_image: image at 0x20000 has invalid magic, partition bad",
            "W (120) spi_flash: Detected size larger than the size in header",
            "Brownout detector was triggered",
        ):
            self.assertEqual(cf.classify_uart_kind(line), "problem", line)

    def test_rate_44100_keeps_fraction(self):
        self.assertEqual(cf.format_rate(44100), "44,1 кГц")
        self.assertEqual(cf.format_rate(48000), "48 кГц")

    def test_torn_status_never_breaks_now_line(self):
        for line in (
            "fps= rate= slot= L= R= chunk_avg= ovl=",
            "fps=48000 rate=48x00 slot=1b chunk_avg=22?7us chunk_max=us ovl=2z",
            "fps=1 rate=48000 slot=16 L=-infdBFS R=nandBFS",
        ):
            st = cf.ConsoleDeriveState()
            cf.absorb_status_line(st, line, now=10.0, protocol_overload=False)
            self.assertIsInstance(cf.format_now_line(st.last_status, False), str)

    def test_glitch_between_reports_is_kept(self):
        st = cf.ConsoleDeriveState()
        out = []
        for t, g in ((10.0, 1), (11.0, 4), (12.0, 0), (13.0, 0)):
            line = STATUS_LINE.replace("glitchL=0", f"glitchL={g}")
            out += cf.absorb_status_line(st, line, now=t, protocol_overload=False)[1]
        self.assertEqual([m.rsplit(" ", 1)[1] for m in out], ["+1", "+4"])


class TestBridgeJournal(unittest.TestCase):
    def _bridge(self, name):
        """Bridge with the demo model loaded and its worker stopped."""
        clock = FakeClock()
        b = PultBridge(
            demo=True, clock=clock, settings_path=temp_settings_path(name),
            v1_handshake=True,
        )
        self.addCleanup(b.close)
        b.start()
        deadline = time.time() + 8.0
        while (b._model is None or b._blocks_catalog is None) and time.time() < deadline:
            time.sleep(0.05)
        self.assertIsNotNone(b._model)
        return b, clock

    def _new(self, b, seq, cat):
        return [e["text"] for e in b.get_logs(seq)["lines"] if e["cat"] == cat]

    def test_enum_old_to_new_from_module_names(self):
        b, clock = self._bridge("jf7")
        with b._lock:
            param = next(p for p in b._model.params if len(p.enum_items) >= 3)
            pid, items = param.param_id, param.enum_items
            seq = b._log_seq
            b._param_action_from[pid] = 0.0
            b._schedule_param_action_unlocked(pid, 1.0)
            b._schedule_param_action_unlocked(pid, 2.0)
        clock.advance(0.8)
        b.get_state()
        texts = self._new(b, seq, "action")
        self.assertEqual(len(texts), 1, texts)
        self.assertIn(f"{items[0]} → {items[2]}", texts[0])

    def test_block_toggle_and_refusal_logged(self):
        b, clock = self._bridge("jf8")
        seq = b._log_seq
        b._on_block_ack({"slot_name": "multiband", "kind": "confirmed",
                         "status": "confirmed", "ok": True, "enabled": 0})
        clock.advance(0.8)
        b.get_state()
        for _ in range(5):
            b._on_block_ack({"slot_name": "multiband", "kind": "rejected", "reason": "busy"})
        self.assertEqual(
            self._new(b, seq, "action"),
            ["Мультибенд: выключен", "Мультибенд: модуль занят"],
        )

    def test_external_batch_collapses_across_polls(self):
        b, clock = self._bridge("jf9")
        ids = [p.param_id for p in b._model.params][:12]
        seq = b._log_seq
        for i, pid in enumerate(ids):
            with b._lock:
                b._queue_module_external_unlocked(pid, 1.0, clock())
            if i % 3 == 2:
                clock.advance(0.2)
                b.get_state()
        clock.advance(1.0)
        b.get_state()
        texts = [t for t in self._new(b, seq, "module") if "измен" in t.lower()]
        self.assertEqual(texts, ["Модуль изменил параметры: 12"])

    def test_sound_growth_reported_after_counter_stops(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("jf10"))
        self.addCleanup(b.close)
        with b._lock:
            for cur, now in ((10, 100.0), (11, 100.1), (15, 100.5), (15, 103.0), (15, 106.0)):
                b._accumulate_sound_counter_unlocked("clips", cur, now, "X")
        self.assertEqual(
            self._new(b, 0, "sound"), ["X: +1 (всего 11)", "X: +4 (всего 15)"]
        )

    def test_port_close_is_logged_once(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("jf11"))
        self.addCleanup(b.close)
        b._on_connection(True, "COM9")
        b._on_connection(False, "")
        b._on_connection(False, "")
        self.assertEqual(self._new(b, 0, "link"), ["Порт COM9 открыт", "Порт COM9 закрыт"])

    def test_volume_logs_only_what_changed(self):
        clock = FakeClock()
        b = PultBridge(demo=True, clock=clock, settings_path=temp_settings_path("jf12"))
        self.addCleanup(b.close)
        base = {"volume_cdb": -1400, "mute": 0, "balance_db": 3}
        with b._lock:
            b._vol_journal = dict(base)
            for change in ({"mute": 1}, {"mute": 0}, {"balance_db": 0}):
                base.update(change)
                b._schedule_volume_action_unlocked(dict(base))
                clock.advance(0.8)
                b._flush_action_defer_unlocked(clock())
        self.assertEqual(
            self._new(b, 0, "action"), ["Звук выключен", "Звук включён", "Баланс: центр"]
        )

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