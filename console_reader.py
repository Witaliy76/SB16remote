"""Read-only UART console reader for the pult log drawer (step 4b).

The console is a *second* serial port (USB-UART bridge, COM6 on the owner's
machine). It is opened read-only: this module never writes a byte, and DTR/RTS
are forced low *before* ``open()`` so the module cannot be reset by the line
control signals (same rule as the protocol port, D-094).

The reader owns its own thread so a broken console can never stall meters or
volume: the protocol transport is completely independent.

Baud: 115200 — ``CONFIG_ESP_CONSOLE_UART_BAUDRATE=115200`` in the firmware
``sdkconfig`` (ESP-IDF project, not part of this repository).
"""

from __future__ import annotations

import codecs
import logging
import re
import threading
import time
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import serial

log = logging.getLogger(__name__)

# CONFIG_ESP_CONSOLE_UART_BAUDRATE=115200 (firmware sdkconfig)
CONSOLE_BAUD = 115200

BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 5.0
READ_CHUNK = 512
READ_TIMEOUT_S = 0.2
# A session shorter than this does not reset the backoff (open/error spin guard).
STABLE_SESSION_S = 1.0
MAX_LINE_CHARS = 4096

# Native USB-Serial/JTAG of the ESP32-S3 module: never a console port.
NATIVE_VID = 0x303A
NATIVE_PID = 0x1001

# USB-UART bridge chips that may carry the module's engineering console.
# 1A86:55D3 verified on the owner's machine (CH343, COM6, pyserial list_ports).
# Other entries are the documented VID:PID pairs of those chips (not verified here).
USB_UART_BRIDGES: Dict[Tuple[int, int], str] = {
    (0x1A86, 0x55D3): "WCH CH343",
    (0x1A86, 0x55D4): "WCH CH9102",
    (0x1A86, 0x7523): "WCH CH340/CH341",
    (0x1A86, 0x5523): "WCH CH341",
    (0x10C4, 0xEA60): "CP210x",
    (0x10C4, 0xEA70): "CP2105",
    (0x0403, 0x6001): "FTDI FT232R",
    (0x0403, 0x6015): "FTDI FT231X",
    (0x067B, 0x2303): "Prolific PL2303",
}

GARBAGE_MARK = "⟨двоичные данные"
TRUNCATED_MARK = " … ⟨обрезано⟩"

# CSI / OSC / single-char escapes.
_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]"
)
# ESP-IDF log prefix: "E (1234) TAG: text", "W (12) TAG: .."
_IDF_LEVEL_RE = re.compile(r"^([EWIDV]) \(\d+\)")
_IDF_TO_LEVEL = {"E": "ERROR", "W": "WARN"}


def strip_ansi(text: str) -> str:
    """Drop ANSI colour/cursor sequences."""
    if "\x1b" not in text:
        return text
    return _ANSI_RE.sub("", text)


def classify_line(text: str) -> str:
    """Map an ESP-IDF prefix to the drawer level (E→ERROR, W→WARN, rest→LOG)."""
    m = _IDF_LEVEL_RE.match(text)
    if m:
        return _IDF_TO_LEVEL.get(m.group(1), "LOG")
    return "LOG"


def _sanitize(text: str) -> str:
    """Printable text only: no ANSI, no control chars except TAB."""
    text = strip_ansi(text)
    if not text:
        return ""
    out = []
    for ch in text:
        if ch == "\t":
            out.append(ch)
        elif ch >= " " and ch != "\x7f":
            out.append(ch)
    return "".join(out)


def _looks_binary(text: str) -> bool:
    """True for replacement-char soup produced by non-text serial garbage."""
    if len(text) < 6:
        return False
    bad = text.count("\ufffd")
    return bad >= 4 and bad * 10 >= len(text) * 3


class ConsoleLineDecoder:
    """Bytes → console lines: ANSI stripped, UTF-8 with replacement, CR/LF aware.

    Handles partial lines across chunks, CR-only line ends, over-long lines
    (capped, rest of the line dropped) and binary garbage (sanitised or
    replaced by a marker line).
    """

    def __init__(self, max_line: int = MAX_LINE_CHARS) -> None:
        self.max_line = int(max_line)
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._buf: List[str] = []
        self._len = 0
        self._dropping = False

    def reset(self) -> None:
        self._dec.reset()
        self._buf = []
        self._len = 0
        self._dropping = False

    def feed(self, chunk: bytes) -> List[Tuple[str, str]]:
        """Return [(text, level), ...] for every complete line in ``chunk``."""
        if not chunk:
            return []
        text = self._dec.decode(bytes(chunk))
        out: List[Tuple[str, str]] = []
        for ch in text:
            if ch == "\n" or ch == "\r":
                self._flush(out)
                continue
            if self._dropping:
                continue
            if ch == "\x08":  # backspace from a progress renderer
                if self._buf:
                    last = self._buf.pop()
                    self._len -= len(last)
                continue
            self._buf.append(ch)
            self._len += len(ch)
            if self._len >= self.max_line:
                # Cap the line and swallow the rest until the next line end.
                self._flush(out, truncated=True)
                self._dropping = True
        return out

    def flush(self) -> List[Tuple[str, str]]:
        """Emit a final unterminated line (called on close)."""
        out: List[Tuple[str, str]] = []
        self._flush(out)
        return out

    def _flush(self, out: List[Tuple[str, str]], truncated: bool = False) -> None:
        raw = "".join(self._buf)
        self._buf = []
        self._len = 0
        was_dropping = self._dropping
        self._dropping = False
        if not raw and not truncated:
            return
        if was_dropping and not raw:
            return
        if _looks_binary(raw):
            out.append((f"{GARBAGE_MARK} {len(raw)} симв.⟩", "WARN"))
            return
        text = _sanitize(raw)
        if truncated:
            text += TRUNCATED_MARK
        if not text.strip():
            return
        out.append((text, classify_line(text)))


def console_port_list(
    ports: Iterable[dict], exclude_devices: Iterable[str] = ()
) -> dict:
    """Split real ports into console candidates and an "Авто" verdict.

    Never offers the ESP32-S3 native port (303A:1001) nor the port the
    protocol currently uses. Listing only — nothing is opened here.
    """
    exclude = {str(d) for d in exclude_devices if d}
    items: List[dict] = []
    for p in ports or []:
        device = str(p.get("device") or "")
        if not device or device in exclude:
            continue
        vid = p.get("vid")
        pid = p.get("pid")
        if vid == NATIVE_VID and pid == NATIVE_PID:
            continue
        if p.get("is_esp32s3"):
            continue
        bridge = USB_UART_BRIDGES.get((vid, pid)) if vid is not None and pid is not None else None
        vid_pid = (
            f"{int(vid):04X}:{int(pid):04X}" if vid is not None and pid is not None else ""
        )
        items.append(
            {
                "device": device,
                "description": str(p.get("description") or ""),
                "vid": vid,
                "pid": pid,
                "vid_pid": vid_pid,
                "bridge": bridge or "",
                "is_bridge": bool(bridge),
            }
        )
    bridges = [i for i in items if i["is_bridge"]]
    auto_port = ""
    reason = ""
    if len(bridges) == 1:
        auto_port = bridges[0]["device"]
    elif not bridges:
        reason = "USB-UART мост не найден"
    else:
        reason = "несколько USB-UART мостов: " + ", ".join(b["device"] for b in bridges)
    return {"ports": items, "auto_port": auto_port, "auto_reason": reason}


class ConsoleReader:
    """Read-only console port owner thread with same-port auto-reconnect.

    * one thread, one port: it never switches to another device by itself;
    * DTR/RTS are set False *before* ``open()``;
    * no ``write()`` call exists in this class;
    * backoff 1 s → 5 s, ``stop()`` interrupts it.
    """

    def __init__(
        self,
        on_lines: Callable[[List[Tuple[str, str]]], None],
        *,
        port: str,
        baud: int = CONSOLE_BAUD,
        on_status: Optional[Callable[[dict], None]] = None,
        serial_factory: Optional[Callable[..., object]] = None,
        clock: Optional[Callable[[], float]] = None,
        waiter: Optional[Callable[[float], bool]] = None,
    ) -> None:
        self.port = str(port)
        self.baud = int(baud)
        self._on_lines = on_lines
        self._on_status = on_status
        self._factory = serial_factory or self._default_factory
        self._clock = clock or time.monotonic
        self._waiter = waiter
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._status: dict = {
            "state": "off",
            "port": self.port,
            "message": "",
            "attempt": 0,
            "retry_in": 0.0,
            "lines": 0,
        }

    # ---- public API -------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="pult-console", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        self._thread = None
        if t is not None:
            t.join(timeout=2.0)
        self._set_status("stopped", message="")

    def is_alive(self) -> bool:
        t = self._thread
        return bool(t is not None and t.is_alive())

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._status)

    # ---- internals --------------------------------------------------------

    @staticmethod
    def _default_factory(port: str, baud: int) -> serial.Serial:
        """Unopened serial object: DTR/RTS are applied by ``_open``."""
        ser = serial.Serial()
        ser.port = port
        ser.baudrate = baud
        ser.timeout = READ_TIMEOUT_S
        # Read-only console: flow control off, no resets from line signals.
        ser.rtscts = False
        ser.dsrdtr = False
        return ser

    def _set_status(self, state: str, **extra) -> None:
        with self._lock:
            self._status["state"] = state
            self._status["port"] = self.port
            self._status.update({k: v for k, v in extra.items() if k != "state"})
            snap = dict(self._status)
        cb = self._on_status
        if cb is not None:
            try:
                cb(snap)
            except Exception:
                log.exception("ConsoleReader status callback failed")

    def _wait(self, seconds: float) -> bool:
        """Sleep ``seconds``; False means stop was requested."""
        if self._waiter is not None:
            return bool(self._waiter(seconds))
        return not self._stop.wait(seconds)

    def _open(self):
        ser = self._factory(port=self.port, baud=self.baud)
        # Before open() — the ESP32-S3 resets on DTR/RTS edges (D-094).
        ser.dtr = False
        ser.rts = False
        ser.open()
        return ser

    @staticmethod
    def _is_busy(exc: BaseException) -> bool:
        if isinstance(exc, PermissionError):
            return True
        msg = str(exc).lower()
        return any(
            k in msg
            for k in ("access is denied", "отказано в доступе", "busy", "занят", "permission")
        )

    def _run(self) -> None:
        backoff = BACKOFF_MIN_S
        attempt = 0
        dec = ConsoleLineDecoder()
        while not self._stop.is_set():
            attempt += 1
            self._set_status("connecting", attempt=attempt, retry_in=0.0, message="")
            ser = None
            opened_at = 0.0
            got_data = False
            try:
                ser = self._open()
                opened_at = self._clock()
                dec.reset()
                self._set_status(
                    "open", attempt=attempt, retry_in=0.0, message="",
                    baud=self.baud, port=self.port,
                )
                while not self._stop.is_set():
                    chunk = ser.read(READ_CHUNK)
                    if chunk:
                        got_data = True
                        self._emit(dec.feed(chunk))
                self._emit(dec.flush())
            except (serial.SerialException, OSError) as exc:
                busy = self._is_busy(exc)
                stable = got_data or (opened_at and (self._clock() - opened_at) >= STABLE_SESSION_S)
                if stable:
                    backoff = BACKOFF_MIN_S
                delay = backoff
                if busy:
                    msg = f"порт занят: {self.port}"
                    self._set_status(
                        "busy", attempt=attempt, retry_in=delay, message=msg, port=self.port
                    )
                else:
                    msg = f"консоль {self.port}: ошибка ({type(exc).__name__})"
                    self._set_status(
                        "reconnect", attempt=attempt, retry_in=delay, message=msg,
                        port=self.port,
                    )
                self._close(ser)
                ser = None
                if not self._wait(delay):
                    break
                backoff = min(BACKOFF_MAX_S, backoff + 1.0)
                continue
            self._close(ser)
            if not self._stop.is_set():
                # Port stopped producing data without an error: retry the same port.
                delay = backoff
                self._set_status(
                    "reconnect", attempt=attempt, retry_in=delay,
                    message=f"консоль {self.port}: переподключение…", port=self.port,
                )
                if not self._wait(delay):
                    break
                backoff = min(BACKOFF_MAX_S, backoff + 1.0)
        self._set_status("stopped", message="", retry_in=0.0)

    def _note_lines(self, n: int) -> None:
        with self._lock:
            self._status["lines"] = int(self._status.get("lines") or 0) + n

    def _emit(self, lines: List[Tuple[str, str]]) -> None:
        """Hand a decoded batch to the bridge in one call (batched log feed)."""
        if not lines:
            return
        self._note_lines(len(lines))
        try:
            self._on_lines(lines)
        except Exception:
            log.exception("ConsoleReader line callback failed")

    @staticmethod
    def _close(ser) -> None:
        if ser is None:
            return
        try:
            ser.close()
        except Exception:
            pass
