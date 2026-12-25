"""Step 4a: incremental logs, buffer cap, UI settings, FORMAT_CHANGED text, filter helpers."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path  # noqa: F401  (kept for readability of path usage)

from bridge import LOG_KEEP, PultBridge
from pult_test_support import temp_settings_path
from ui_settings import DEFAULTS, load_settings, save_settings


class TestUiSettings(unittest.TestCase):
    def test_defaults_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "missing.json"
            s = load_settings(path)
            self.assertEqual(s, DEFAULTS)

    def test_broken_json_returns_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ui_settings.json"
            path.write_text("{not-json", encoding="utf-8")
            s = load_settings(path)
            self.assertEqual(s, DEFAULTS)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ui_settings.json"
            self.assertTrue(save_settings({"log_drawer_open": True, "log_drawer_height_px": 280}, path))
            s = load_settings(path)
            self.assertTrue(s["log_drawer_open"])
            self.assertEqual(s["log_drawer_height_px"], 280)

    def test_bridge_settings_api(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ui_settings.json"
            b = PultBridge(demo=True, settings_path=path)
            self.assertEqual(b.get_ui_settings()["log_drawer_open"], False)
            out = b.set_ui_settings({"log_drawer_open": True, "log_drawer_height_px": 180})
            self.assertTrue(out["ok"])
            self.assertTrue(out["settings"]["log_drawer_open"])
            self.assertEqual(out["settings"]["log_drawer_height_px"], 180)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(raw["log_drawer_open"])


class TestIncrementalLogs(unittest.TestCase):
    def setUp(self):
        self.bridge = PultBridge(demo=True, settings_path=temp_settings_path("logs"))

    def tearDown(self):
        self.bridge.close()

    def test_get_state_omits_full_log_list(self):
        with self.bridge._lock:
            self.bridge._append_log("LOG", "a")
            self.bridge._append_log("WARN", "b")
        st = self.bridge.get_state()
        self.assertNotIn("logs", st)
        self.assertEqual(st["log_meta"]["buffered"], 2)
        self.assertEqual(st["log_meta"]["last_seq"], 2)

    def test_incremental_fetch(self):
        with self.bridge._lock:
            self.bridge._append_log("LOG", "one")
            self.bridge._append_log("LOG", "two")
            self.bridge._append_log("ERROR", "three")
        all_lines = self.bridge.get_logs(0)["lines"]
        self.assertEqual([e["text"] for e in all_lines], ["one", "two", "three"])
        mid = all_lines[0]["seq"]
        rest = self.bridge.get_logs(mid)["lines"]
        self.assertEqual([e["text"] for e in rest], ["two", "three"])
        empty = self.bridge.get_logs(all_lines[-1]["seq"])["lines"]
        self.assertEqual(empty, [])

    def test_clear_logs_keeps_seq_monotonic(self):
        with self.bridge._lock:
            self.bridge._append_log("LOG", "x")
            self.bridge._append_log("LOG", "y")
        before = self.bridge.get_logs(0)["last_seq"]
        cleared = self.bridge.clear_logs()
        self.assertTrue(cleared["ok"])
        self.assertEqual(self.bridge.get_logs(0)["lines"], [])
        with self.bridge._lock:
            self.bridge._append_log("LOG", "z")
        again = self.bridge.get_logs(0)["lines"]
        self.assertEqual(len(again), 1)
        self.assertEqual(again[0]["text"], "z")
        self.assertGreater(again[0]["seq"], before)

    def test_buffer_limit_and_dropped(self):
        with self.bridge._lock:
            for i in range(LOG_KEEP + 120):
                self.bridge._append_log("LOG", f"n{i}")
        batch = self.bridge.get_logs(0)
        self.assertEqual(batch["buffered"], LOG_KEEP)
        self.assertEqual(len(batch["lines"]), LOG_KEEP)
        self.assertGreaterEqual(batch["dropped"], 120)
        self.assertTrue(batch["lines"][0]["text"].startswith("n"))
        self.assertEqual(batch["lines"][-1]["text"], f"n{LOG_KEEP + 119}")

    def test_format_changed_log_shows_rate_and_bits(self):
        self.bridge._on_event(
            {
                "code": 0x41,
                "name": "FORMAT_CHANGED",
                "rate_hz": 48000,
                "slot_bits": 16,
            }
        )
        lines = self.bridge.get_logs(0)["lines"]
        self.assertTrue(
            any(
                "Частота: 48 кГц, 16 бит" in str(e.get("text"))
                and e.get("cat") == "sound"
                for e in lines
            ),
            lines,
        )
        st = self.bridge.get_state()
        self.assertEqual(st["format"]["rate_hz"], 48000)
        self.assertEqual(st["format"]["slot_bits"], 16)


class TestLogFilterHelpers(unittest.TestCase):
    """Mirror of ui/app.js logMatchesFilter rules (kept in sync for unit tests)."""

    CATS = {c: True for c in ("action", "link", "sound", "module", "console")}

    @staticmethod
    def matches(
        level: str,
        text: str,
        filter_level: str,
        query: str,
        cat: str = "action",
        cats=None,
        console_mode: str = "all",
        kind: str = "",
    ) -> bool:
        u = (level or "").upper()
        if u in ("ERR",):
            u = "ERROR"
        if u == "WARNING":
            u = "WARN"
        if filter_level == "error" and u != "ERROR":
            return False
        if filter_level == "warn" and u not in ("ERROR", "WARN"):
            return False
        cats = cats or TestLogFilterHelpers.CATS
        if cats.get(cat) is False:
            return False
        if cat == "console" and console_mode != "all":
            if kind not in ("event", "settings", "problem"):
                return False
        if query and query.lower() not in (text or "").lower():
            return False
        return True

    def test_level_all(self):
        self.assertTrue(self.matches("LOG", "hi", "all", ""))
        self.assertTrue(self.matches("ERROR", "x", "all", ""))

    def test_level_warn_includes_errors(self):
        self.assertTrue(self.matches("WARN", "a", "warn", ""))
        self.assertTrue(self.matches("ERROR", "a", "warn", ""))
        self.assertFalse(self.matches("EVENT", "a", "warn", ""))

    def test_level_error_only(self):
        self.assertTrue(self.matches("ERROR", "boom", "error", ""))
        self.assertFalse(self.matches("WARN", "soft", "error", ""))

    def test_text_case_insensitive(self):
        self.assertTrue(self.matches("LOG", "Format_Changed", "all", "format"))
        self.assertFalse(self.matches("LOG", "hello", "all", "FORMAT"))


class TestLogThroughputDemo(unittest.TestCase):
    """Measured append+incremental poll rate (report numbers; assert a floor)."""

    def test_burst_200_lines_per_second_floor(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("burst"))
        try:
            n = 400
            t0 = time.perf_counter()
            with b._lock:
                for i in range(n):
                    b._append_log("LOG", f"burst-{i}")
            t_append = time.perf_counter() - t0
            t1 = time.perf_counter()
            after = 0
            got = 0
            while got < n:
                batch = b.get_logs(after)
                lines = batch["lines"]
                if not lines:
                    break
                got += len(lines)
                after = lines[-1]["seq"]
            t_fetch = time.perf_counter() - t1
            append_rate = n / t_append if t_append > 0 else float("inf")
            fetch_rate = got / t_fetch if t_fetch > 0 else float("inf")
            # Numbers are reported in the log only — tests must not write repo files.
            print(
                f"\n[demo burst] n={n} append={append_rate:.0f} lines/s "
                f"fetch={fetch_rate:.0f} lines/s"
            )
            self.assertEqual(got, n)
            # Floor well below 200 lines/s target — machine must clear this easily.
            self.assertGreaterEqual(append_rate, 200.0)
            self.assertGreaterEqual(fetch_rate, 200.0)
        finally:
            b.close()


if __name__ == "__main__":
    unittest.main()
