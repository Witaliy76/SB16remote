"""Step 4b: read-only UART console — parsing, connect gating, reconnect, no writes."""

from __future__ import annotations

import threading
import time
import unittest

import console_reader as cr
from bridge import PultBridge
from demo_module import DemoConsoleReader
from pult_test_support import temp_settings_path


class FakeSerial:
    """Read-only fake port: records DTR/RTS at open(), never accepts writes."""

    instances: list = []

    def __init__(self, port: str = "COM_FAKE", baud: int = 115200, **_: object) -> None:
        self.port = port
        self.baudrate = baud
        self.timeout = 0.02
        self.is_open = False
        self.dtr = None
        self.rts = None
        # Snapshot inside open(): what the driver saw when the port was taken.
        self.dtr_before_open = None
        self.rts_before_open = None
        self.write_calls = 0
        self.closed = False
        self._queue: list = []
        self._lock = threading.Lock()
        self.chunks: list = []
        self.open_error: BaseException | None = None
        FakeSerial.instances.append(self)

    # --- test control ---------------------------------------------------
    def push(self, data: bytes) -> None:
        with self._lock:
            self._queue.append(bytes(data))

    def fail_next_read(self, exc: BaseException) -> None:
        self.chunks.append(exc)

    # --- serial surface -------------------------------------------------
    def open(self) -> None:
        self.dtr_before_open = self.dtr
        self.rts_before_open = self.rts
        if self.open_error is not None:
            raise self.open_error
        self.is_open = True

    def close(self) -> None:
        self.is_open = False
        self.closed = True

    def flush(self) -> None:
        return None

    def write(self, data: bytes) -> int:  # pragma: no cover - must never happen
        self.write_calls += 1
        raise AssertionError("console port is read-only")

    def read(self, size: int = 1) -> bytes:
        if not self.is_open:
            raise OSError("port is closed")
        if self.chunks:
            item = self.chunks.pop(0)
            if isinstance(item, BaseException):
                raise item
        with self._lock:
            if self._queue:
                data = self._queue.pop(0)
            else:
                data = b""
        time.sleep(0.002)
        return data


class DecoderTests(unittest.TestCase):
    def test_partial_line_across_chunks(self):
        d = cr.ConsoleLineDecoder()
        self.assertEqual(d.feed(b"I (12) tag: hel"), [])
        self.assertEqual(d.feed(b"lo\n"), [("I (12) tag: hello", "LOG")])

    def test_crlf_and_cr_line_endings(self):
        d = cr.ConsoleLineDecoder()
        self.assertEqual(
            d.feed(b"one\r\ntwo\rthree\n"),
            [("one", "LOG"), ("two", "LOG"), ("three", "LOG")],
        )

    def test_ansi_is_stripped(self):
        d = cr.ConsoleLineDecoder()
        out = d.feed(b"\x1b[31mE (7) x: boom\x1b[0m\n")
        self.assertEqual(out, [("E (7) x: boom", "ERROR")])

    def test_idf_prefix_maps_level(self):
        d = cr.ConsoleLineDecoder()
        out = d.feed(b"W (9) wifi: weak\nI (10) app: ok\nV (11) v: v\n")
        self.assertEqual(
            out,
            [("W (9) wifi: weak", "WARN"), ("I (10) app: ok", "LOG"), ("V (11) v: v", "LOG")],
        )

    def test_utf8_split_across_chunks_with_replacement(self):
        d = cr.ConsoleLineDecoder()
        text = "привет".encode("utf-8")
        self.assertEqual(d.feed(b"x " + text[:3]), [])
        out = d.feed(text[3:] + b"\n")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0][0].startswith("x "))
        # Invalid bytes survive as U+FFFD instead of raising.
        out2 = d.feed(b"bad:\xff\xfe ok\n")
        self.assertIn("\ufffd", out2[0][0])

    def test_binary_garbage_becomes_marker(self):
        d = cr.ConsoleLineDecoder()
        out = d.feed(bytes(range(0, 32)) + b"\xff\xfe\xfd" * 8 + b"\n")
        self.assertEqual(len(out), 1)
        self.assertIn(cr.GARBAGE_MARK, out[0][0])
        self.assertEqual(out[0][1], "WARN")

    def test_very_long_line_is_capped(self):
        d = cr.ConsoleLineDecoder(max_line=64)
        out = d.feed(b"A" * 500 + b"\n" + b"tail\n")
        self.assertEqual(len(out), 2)
        self.assertLessEqual(len(out[0][0]), 64 + len(cr.TRUNCATED_MARK))
        self.assertIn(cr.TRUNCATED_MARK, out[0][0])
        self.assertEqual(out[1][0], "tail")

    def test_empty_and_whitespace_lines_skipped(self):
        d = cr.ConsoleLineDecoder()
        self.assertEqual(d.feed(b"\r\n\n   \r\n"), [])

    def test_flush_emits_unterminated_tail(self):
        d = cr.ConsoleLineDecoder()
        self.assertEqual(d.feed(b"no newline"), [])
        self.assertEqual(d.flush(), [("no newline", "LOG")])


class PortListTests(unittest.TestCase):
    """Console candidates never include the native module port or its port."""

    PORTS = [
        {"device": "COM6", "description": "USB-Enhanced-SERIAL CH343", "vid": 0x1A86, "pid": 0x55D3, "is_esp32s3": False},
        {"device": "COM9", "description": "USB serial device", "vid": 0x303A, "pid": 0x1001, "is_esp32s3": True},
        {"device": "COM5", "description": "Bluetooth", "vid": None, "pid": None, "is_esp32s3": False},
    ]

    def test_native_port_and_protocol_port_excluded(self):
        info = cr.console_port_list(self.PORTS, exclude_devices=["COM9"])
        devices = [p["device"] for p in info["ports"]]
        self.assertEqual(devices, ["COM6", "COM5"])
        self.assertEqual(info["auto_port"], "COM6")
        self.assertEqual(info["auto_reason"], "")
        self.assertTrue(info["ports"][0]["is_bridge"])
        self.assertFalse(info["ports"][0]["is_bridge"] and False)
        self.assertEqual(info["ports"][0]["bridge"], "WCH CH343")
        self.assertEqual(info["ports"][0]["vid_pid"], "1A86:55D3")

    def test_auto_disabled_when_no_bridge(self):
        info = cr.console_port_list(
            [{"device": "COM5", "description": "BT", "vid": None, "pid": None}]
        )
        self.assertEqual(info["auto_port"], "")
        self.assertIn("не найден", info["auto_reason"])

    def test_auto_disabled_with_several_bridges(self):
        ports = [
            {"device": "COM6", "vid": 0x1A86, "pid": 0x55D3},
            {"device": "COM7", "vid": 0x10C4, "pid": 0xEA60},
        ]
        info = cr.console_port_list(ports)
        self.assertEqual(info["auto_port"], "")
        self.assertIn("несколько", info["auto_reason"])
        self.assertEqual(len(info["ports"]), 2)

    def test_protocol_port_excluded_even_if_bridge(self):
        info = cr.console_port_list(self.PORTS, exclude_devices=["COM6"])
        self.assertEqual([p["device"] for p in info["ports"]], ["COM5"])
        self.assertEqual(info["auto_port"], "")


class ReaderConnectTests(unittest.TestCase):
    def setUp(self):
        FakeSerial.instances = []

    def _reader(self, **kw):
        self.lines: list = []
        self.statuses: list = []
        reader = cr.ConsoleReader(
            lambda batch: self.lines.extend(batch),
            port="COM_FAKE",
            serial_factory=lambda **a: FakeSerial(**a),
            on_status=lambda s: self.statuses.append(s),
            **kw,
        )
        return reader

    def test_dtr_rts_false_before_open(self):
        r = self._reader()
        try:
            r.start()
            deadline = time.time() + 2.0
            while time.time() < deadline and not FakeSerial.instances:
                time.sleep(0.01)
            self.assertTrue(FakeSerial.instances)
            ser = FakeSerial.instances[0]
            self.assertEqual(ser.dtr_before_open, False)
            self.assertEqual(ser.rts_before_open, False)
        finally:
            r.stop()

    def test_never_writes(self):
        r = self._reader()
        try:
            r.start()
            deadline = time.time() + 2.0
            while time.time() < deadline and not FakeSerial.instances:
                time.sleep(0.01)
            ser = FakeSerial.instances[0]
            ser.push(b"hello\n")
            deadline = time.time() + 2.0
            while time.time() < deadline and not self.lines:
                time.sleep(0.01)
            self.assertEqual(ser.write_calls, 0)
            self.assertTrue(self.lines)
        finally:
            r.stop()

    def test_stop_interrupts_reconnect(self):
        r = self._reader()
        FakeSerial.instances = []
        r.start()
        deadline = time.time() + 2.0
        while time.time() < deadline and not FakeSerial.instances:
            time.sleep(0.01)
        t0 = time.time()
        r.stop()
        self.assertLess(time.time() - t0, 1.5)
        self.assertFalse(r.is_alive())

    def test_lines_arrive_in_one_batch(self):
        r = self._reader()
        try:
            r.start()
            deadline = time.time() + 2.0
            while time.time() < deadline and not FakeSerial.instances:
                time.sleep(0.01)
            ser = FakeSerial.instances[0]
            ser.push(b"first\nsecond\nthird\n")
            deadline = time.time() + 2.0
            while time.time() < deadline and len(self.lines) < 3:
                time.sleep(0.01)
            self.assertEqual([t for t, _ in self.lines], ["first", "second", "third"])
        finally:
            r.stop()


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ReconnectTests(unittest.TestCase):
    """Auto-reconnect to the SAME port with 1 s → 5 s backoff, stopped by stop()."""

    def setUp(self):
        FakeSerial.instances = []
        self.sleeps: list = []
        self.release = threading.Event()

    def _waiter(self, seconds: float) -> bool:
        self.sleeps.append(round(seconds, 3))
        # Never block the test thread: the reader gives up on this "sleep".
        return False

    def test_backoff_grows_and_stays_on_same_port(self):
        attempts: list = []

        def factory(**a):
            attempts.append(a["port"])
            ser = FakeSerial(**a)
            ser.open_error = OSError("could not open port: access denied")
            return ser

        def waiter(seconds: float) -> bool:
            self.sleeps.append(round(seconds, 3))
            return len(self.sleeps) < 3

        lines: list = []
        r = cr.ConsoleReader(
            lambda batch: lines.extend(batch),
            port="COM_FAKE6",
            serial_factory=factory,
            waiter=waiter,
        )
        r.start()
        r._thread.join(timeout=3.0)
        self.assertEqual(attempts, ["COM_FAKE6", "COM_FAKE6", "COM_FAKE6"])
        self.assertEqual(self.sleeps, [1.0, 2.0, 3.0])
        self.assertFalse(r.is_alive())

    def test_same_port_retry_after_read_error(self):
        attempts: list = []
        reads: list = []

        def factory(**a):
            attempts.append(a["port"])
            ser = FakeSerial(**a)
            reads.append(ser)
            return ser

        lines: list = []
        r = cr.ConsoleReader(
            lambda batch: lines.extend(batch),
            port="COM_FAKE6",
            serial_factory=factory,
            waiter=lambda s: self.sleeps.append(round(s, 3)) or True,
        )
        r.start()
        # Let the first session open, then fail its read.
        deadline = time.time() + 2.0
        while time.time() < deadline and not reads:
            time.sleep(0.01)
        reads[0].fail_next_read(OSError("device disconnected"))
        deadline = time.time() + 2.0
        while time.time() < deadline and len(attempts) < 2:
            time.sleep(0.01)
        r.stop()
        self.assertGreaterEqual(len(attempts), 2)
        self.assertTrue(all(p == "COM_FAKE6" for p in attempts))
        self.assertEqual(self.sleeps[0], 1.0)

    def test_backoff_caps_at_five_seconds(self):
        sleeps: list = []

        def waiter(seconds: float) -> bool:
            sleeps.append(round(seconds, 3))
            return len(sleeps) < 9

        def factory(**a):
            ser = FakeSerial(**a)
            ser.open_error = OSError("nope")
            return ser

        r = cr.ConsoleReader(
            lambda batch: None,
            port="COM_FAKE6",
            serial_factory=factory,
            waiter=waiter,
        )
        r.start()
        r._thread.join(timeout=5.0)
        self.assertEqual(sleeps[:8], [1.0, 2.0, 3.0, 4.0, 5.0, 5.0, 5.0, 5.0])

    def test_busy_port_reports_message(self):
        statuses: list = []

        def factory(**a):
            ser = FakeSerial(**a)
            ser.open_error = PermissionError("Access is denied")
            return ser

        r = cr.ConsoleReader(
            lambda batch: None,
            port="COM_FAKE6",
            serial_factory=factory,
            waiter=lambda s: False,
            on_status=lambda s: statuses.append(s),
        )
        r.start()
        r._thread.join(timeout=3.0)
        busy = [s for s in statuses if s["state"] == "busy"]
        self.assertTrue(busy, statuses)
        self.assertIn("занят", busy[-1]["message"])
        self.assertEqual(busy[-1]["retry_in"], 1.0)


class BridgeConsoleTests(unittest.TestCase):
    """Bridge-level gating: nothing opens on startup, no writes, UART into logs."""

    def setUp(self):
        FakeSerial.instances = []

    def _bridge(self, *, demo=True, probe=None):
        """Demo protocol transport (no real COM) + real-shaped console probe."""
        return PultBridge(
            demo=demo,
            settings_path=temp_settings_path("console"),
            console_factory=self._factory,
            console_probe=probe,
        )

    def _factory(self, **kwargs):
        on_lines = kwargs.pop("on_lines")
        return cr.ConsoleReader(
            on_lines, **kwargs, serial_factory=lambda **a: FakeSerial(**a)
        )

    def test_nothing_opened_on_startup(self):
        b = self._bridge(probe=lambda: PortListTests.PORTS)
        try:
            b.start()
            time.sleep(0.2)
            self.assertEqual(FakeSerial.instances, [])
            cons = b.get_state()["console"]
            self.assertEqual(cons["mode"], "off")
            self.assertEqual(cons["state"], "off")
        finally:
            b.close()

    def test_preselect_from_settings_does_not_open(self):
        path = temp_settings_path("console_preset")
        from ui_settings import save_settings

        save_settings({"console_mode": "manual", "console_port": "COM6"}, path)
        b = PultBridge(
            demo=True,
            settings_path=path,
            console_factory=self._factory,
            console_probe=lambda: PortListTests.PORTS,
        )
        try:
            b.start()
            time.sleep(0.2)
            cons = b.get_state()["console"]
            self.assertEqual(cons["mode"], "manual")
            self.assertEqual(cons["port"], "COM6")
            self.assertEqual(FakeSerial.instances, [])
        finally:
            b.close()

    def test_connect_opens_readonly_and_feeds_logs(self):
        b = self._bridge(probe=lambda: PortListTests.PORTS)
        try:
            b.start()
            b.set_console_choice("manual", "COM6")
            out = b.connect_console()
            self.assertTrue(out["ok"])
            deadline = time.time() + 2.0
            while time.time() < deadline and not FakeSerial.instances:
                time.sleep(0.01)
            self.assertTrue(FakeSerial.instances)
            ser = FakeSerial.instances[0]
            self.assertEqual(ser.dtr_before_open, False)
            self.assertEqual(ser.rts_before_open, False)
            ser.push(b"E (5) app: boom\n")
            deadline = time.time() + 2.0
            entry = None
            while time.time() < deadline and entry is None:
                for e in b.get_logs(0)["lines"]:
                    if e.get("src") == "UART":
                        entry = e
                        break
                time.sleep(0.02)
            self.assertIsNotNone(entry, "console line did not reach the log buffer")
            self.assertEqual(entry["level"], "ERROR")
            self.assertEqual(entry["text"], "E (5) app: boom")
            self.assertEqual(ser.write_calls, 0)
        finally:
            b.close()

    def test_disconnect_stops_reader(self):
        b = self._bridge(probe=lambda: PortListTests.PORTS)
        try:
            b.start()
            b.set_console_choice("manual", "COM6")
            b.connect_console()
            deadline = time.time() + 2.0
            while time.time() < deadline and not FakeSerial.instances:
                time.sleep(0.01)
            out = b.disconnect_console()
            self.assertTrue(out["ok"])
            self.assertEqual(b.get_state()["console"]["state"], "off")
            if FakeSerial.instances:
                self.assertTrue(FakeSerial.instances[0].closed)
        finally:
            b.close()

    def test_connect_without_choice_is_refused(self):
        b = self._bridge(probe=lambda: PortListTests.PORTS)
        try:
            b.start()
            out = b.connect_console()
            self.assertFalse(out["ok"])
            self.assertEqual(out["error"], "no_port")
            self.assertEqual(FakeSerial.instances, [])
        finally:
            b.close()

    def test_auto_option_requires_unique_bridge(self):
        ports = [
            {"device": "COM6", "vid": 0x1A86, "pid": 0x55D3, "description": "", "is_esp32s3": False},
            {"device": "COM7", "vid": 0x10C4, "pid": 0xEA60, "description": "", "is_esp32s3": False},
        ]
        b = self._bridge(probe=lambda: ports)
        try:
            b.start()
            cons = b.get_state()["console"]
            self.assertEqual(cons["auto_port"], "")
            self.assertIn("несколько", cons["auto_reason"])
            b.set_console_choice("auto", "")
            self.assertEqual(b.get_state()["console"]["mode"], "off")
            self.assertEqual(FakeSerial.instances, [])
        finally:
            b.close()

    def test_demo_console_never_opens_real_port(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("console_demo"))
        try:
            b.start()
            cons = b.get_state()["console"]
            self.assertEqual(cons["auto_port"], "DEMO-CONSOLE")
            b.set_console_choice("auto", "")
            out = b.connect_console()
            self.assertTrue(out["ok"])
            time.sleep(1.4)
            lines = [e for e in b.get_logs(0)["lines"] if e.get("src") == "UART"]
            self.assertTrue(lines)
            reader = b._console
            self.assertIsInstance(reader, DemoConsoleReader)
            b.disconnect_console()
        finally:
            b.close()

    def test_console_failure_does_not_touch_transport(self):
        """A console that cannot open leaves the module link state untouched."""
        b = self._bridge(probe=lambda: PortListTests.PORTS)

        def bad_factory(**kwargs):
            kwargs.pop("on_lines", None)
            kwargs.pop("on_status", None)
            return cr.ConsoleReader(
                lambda batch: None,
                port=kwargs["port"],
                serial_factory=lambda **a: (_ for _ in ()).throw(OSError("boom")),
            )

        b._console_factory = bad_factory
        try:
            b.start()
            b.set_console_choice("manual", "COM6")
            b.connect_console()
            time.sleep(0.3)
            st = b.get_state()
            self.assertTrue(st["port_open"])
            self.assertEqual(st["link_status"], "online")
            self.assertIn(st["console"]["state"], ("reconnect", "busy", "connecting"))
        finally:
            b.close()


class DisconnectDuringReconnectTests(unittest.TestCase):
    """«Отключить» stops the auto-reconnect loop of the SAME port."""

    def test_disconnect_stops_reconnect(self):
        attempts: list = []

        def factory(**a):
            attempts.append(a["port"])
            ser = FakeSerial(**a)
            ser.open_error = OSError("device gone")
            return ser

        b = PultBridge(
            demo=True,
            settings_path=temp_settings_path("cons_reconnect"),
            console_probe=lambda: PortListTests.PORTS,
            console_factory=lambda **kw: cr.ConsoleReader(
                kw.pop("on_lines"), **kw, serial_factory=factory
            ),
        )
        try:
            b.start()
            b.set_console_choice("manual", "COM6")
            b.connect_console()
            deadline = time.time() + 2.0
            while time.time() < deadline and not attempts:
                time.sleep(0.02)
            self.assertTrue(attempts)
            self.assertEqual(attempts[0], "COM6")
            b.disconnect_console()
            time.sleep(0.2)
            n = len(attempts)
            time.sleep(1.6)
            self.assertEqual(len(attempts), n, "reader kept retrying after disconnect")
            self.assertIsNone(b._console)
            self.assertEqual(b.get_state()["console"]["state"], "off")
        finally:
            b.close()


class EvictionAccountingTests(unittest.TestCase):
    def test_unfetched_lines_counted_as_missed(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("evict"))
        try:
            with b._lock:
                for i in range(1500):
                    b._append_log("LOG", f"a{i}")
            first = b.get_logs(0)
            self.assertEqual(first["missed"], 0)
            with b._lock:
                for i in range(2500):
                    b._append_log("LOG", f"b{i}")
            second = b.get_logs(first["last_seq"])
            # 2000 lines were evicted; the 1500 already served are in the UI,
            # so exactly the never-fetched 500 must be counted as missed.
            self.assertEqual(second["missed"], 500)
            self.assertEqual(second["dropped"], 2000)
            self.assertEqual(b.get_state()["log_meta"]["missed"], 500)
        finally:
            b.close()

    def test_fetched_lines_are_not_counted_as_missed(self):
        b = PultBridge(demo=True, settings_path=temp_settings_path("evict2"))
        try:
            with b._lock:
                for i in range(2100):
                    b._append_log("LOG", f"x{i}")
            batch = b.get_logs(0)
            self.assertEqual(len(batch["lines"]), 2000)
            # The 100 dropped lines were never served → all missed.
            self.assertEqual(batch["missed"], 100)
            with b._lock:
                for i in range(10):
                    b._append_log("LOG", f"y{i}")
            again = b.get_logs(batch["last_seq"])
            self.assertEqual(again["missed"], 100)
        finally:
            b.close()


class ConsoleThroughputTests(unittest.TestCase):
    """200 console lines per second must reach the log buffer without loss."""

    def _reader(self, received):
        FakeSerial.instances = []
        reader = cr.ConsoleReader(
            lambda batch: received.extend(batch),
            port="COM_FAKE",
            serial_factory=lambda **a: FakeSerial(**a),
        )
        return reader

    def test_burst_200_lines_per_second(self):
        received: list = []
        reader = self._reader(received)
        lines = [f"I ({i}) app: line {i}" for i in range(400)]
        payload = ("\r\n".join(lines) + "\r\n").encode("utf-8")
        try:
            reader.start()
            deadline = time.time() + 2.0
            while time.time() < deadline and not FakeSerial.instances:
                time.sleep(0.01)
            ser = FakeSerial.instances[0]
            t0 = time.perf_counter()
            ser.push(payload)
            deadline = time.time() + 5.0
            while time.time() < deadline and len(received) < 400:
                time.sleep(0.005)
            elapsed = time.perf_counter() - t0
            self.assertEqual(len(received), 400, f"only {len(received)} lines")
            rate = 400 / elapsed if elapsed > 0 else float("inf")
            print(f"\n[console] 400 lines in {elapsed:.3f}s ({rate:.0f} lines/s)")
            self.assertGreaterEqual(rate, 200.0)
        finally:
            reader.stop()

    def test_paced_200_lines_per_second_no_loss(self):
        """20 chunks × 10 lines at 20 Hz — exactly 200 lines/s for one second."""
        received: list = []
        reader = self._reader(received)
        lines = [f"I ({i}) app: line {i}" for i in range(200)]
        chunks = [
            ("\r\n".join(lines[i : i + 10]) + "\r\n").encode("utf-8")
            for i in range(0, 200, 10)
        ]
        try:
            reader.start()
            deadline = time.time() + 2.0
            while time.time() < deadline and not FakeSerial.instances:
                time.sleep(0.01)
            ser = FakeSerial.instances[0]
            for chunk in chunks:
                ser.push(chunk)
                time.sleep(0.05)
            deadline = time.time() + 3.0
            while time.time() < deadline and len(received) < 200:
                time.sleep(0.01)
            self.assertEqual(len(received), 200, f"lost lines: {len(received)}")
            self.assertEqual([t for t, _ in received], lines)
            self.assertTrue(all(lvl == "LOG" for _, lvl in received))
        finally:
            reader.stop()


if __name__ == "__main__":
    unittest.main()
