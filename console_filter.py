"""Pure UART line classification and status parsing for the pult journal (no I/O)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---- kind classification --------------------------------------------------

_BOOT_MARKERS = (
    "esp-idf",
    "ESP-IDF",
    "rst:0x",
    "boot:",
    "partition",
    "cpu_start",
    "load:0x",
    "entry 0x",
    "I (0) cpu",
    "FLASH",
    "chip revision",
    "Multicore bootloader",
)
_CRASH_MARKERS = (
    "Guru Meditation",
    "Backtrace:",
    "abort()",
    "rst:0x",
    "assert failed",
    "Brownout detector",
    "stack overflow",
)

_LEVEL_PROBLEM_RE = re.compile(r"^\s*[EW] \(\d+\)")


def classify_uart_kind(text: str) -> str:
    """Return kind for one UART line; never raises."""
    try:
        line = str(text or "")
    except Exception:
        return "other"
    if not line.strip():
        return "other"
    lower = line.lower()
    for m in _CRASH_MARKERS:
        if m in line or m.lower() in lower:
            if m != "rst:0x" or "rst:0x" in lower:
                return "problem"
    if "save ok:" in lower or "save failed:" in lower or "restored vol=" in lower:
        return "settings"
    if ": event " in lower or " event " in lower and "dsp_module:" in lower:
        return "event"
    # Level before any keyword: an E/W line about a partition or flash is a
    # problem, never a routine boot line.
    if _LEVEL_PROBLEM_RE.search(line):
        return "problem"
    if "dsp_module:" in lower or "dsp_module " in lower:
        if "fps=" in line:
            return "status"
        if "dsp vol=" in lower or "chain preset=" in lower or "hist zero-runs" in lower:
            return "periodic"
        if " event " in lower:
            return "event"
    if "fps=" in line and "rate=" in line:
        return "status"
    if "dsp vol=" in lower or "chain preset=" in lower or "hist zero-runs" in lower:
        return "periodic"
    for m in _BOOT_MARKERS:
        if m in line or m.lower() in lower:
            return "boot"
    # ESP log prefix: single letter level after bracket
    if re.search(r"^[IWED] \(", line) or re.search(r"\s[IWE] \(", line):
        if line.lstrip().startswith("E ") or ") E " in line:
            return "problem"
        if line.lstrip().startswith("W ") or ") W " in line:
            return "problem"
        if "task_wdt" in lower:
            return "problem"
    if line.lstrip().startswith("E "):
        return "problem"
    if line.lstrip().startswith("W "):
        return "problem"
    return "other"


# ---- status field parsing -------------------------------------------------

_PAIR_RE = re.compile(r"(\w+)=(-?\d+(?:\.\d+)?|\S*?)(?=\s+\w+=|$)")


def _parse_pairs(fragment: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        for m in _PAIR_RE.finditer(fragment):
            key, val = m.group(1), m.group(2)
            if val.endswith("us") and key in ("chunk_avg", "chunk_max"):
                out[key] = val
            else:
                out[key] = val.rstrip("usdBFS")
    except Exception:
        pass
    return out


def parse_status_fields(text: str) -> Dict[str, Any]:
    """Extract telemetry from an fps= status line; tolerant of silence/non-numeric L/R."""
    try:
        line = str(text or "")
    except Exception:
        return {}
    idx = line.find("fps=")
    if idx < 0:
        return {}
    pairs = _parse_pairs(line[idx:])
    out: Dict[str, Any] = {}
    for key in (
        "rate",
        "slot",
        "L",
        "R",
        "chunk_avg",
        "chunk_max",
        "ovl",
        "lost",
        "gap",
        "rxovf",
        "txovf",
        "glitchL",
        "glitchR",
    ):
        if key not in pairs:
            continue
        raw = pairs[key]
        if key in ("L", "R"):
            try:
                out[key] = float(raw)
            except (TypeError, ValueError):
                out[key] = raw or None
            continue
        if key in ("chunk_avg", "chunk_max"):
            s = str(raw).replace("us", "").strip()
            try:
                out[key] = float(s)
            except (TypeError, ValueError):
                pass
            continue
        try:
            out[key] = int(raw)
        except (TypeError, ValueError):
            pass  # a torn UART line: no value is better than a broken one
    return out


def format_rate(rate: int) -> str:
    """48000 -> "48 кГц", 44100 -> "44,1 кГц"."""
    if rate < 1000:
        return f"{rate} Гц"
    return f"{rate / 1000:.3f}".rstrip("0").rstrip(".").replace(".", ",") + " кГц"


def format_now_line(fields: Dict[str, Any], stale: bool) -> str:
    if stale or not fields:
        return "нет свежих данных"
    rate = fields.get("rate_hz")
    bits = fields.get("slot_bits")
    parts: List[str] = []
    if rate is not None:
        parts.append(format_rate(int(rate)))
    if bits is not None:
        parts.append(f"{int(bits)} бит")
    for ch, label in (("L", "L"), ("R", "R")):
        v = fields.get(ch)
        if v is None:
            continue
        if isinstance(v, (int, float)):
            if math.isfinite(v):
                parts.append(f"{label} {v:.1f}".replace(".", ",") + " дБ")
            else:
                parts.append(f"{label} тишина")
        else:
            parts.append(f"{label} {v}")
    ca = fields.get("chunk_avg_us")
    cm = fields.get("chunk_max_us")
    if ca is not None:
        parts.append(f"блок {ca / 1000:.1f} мс".replace(".", ","))
    if cm is not None:
        parts.append(f"макс {cm / 1000:.1f} мс".replace(".", ","))
    ovl = fields.get("ovl")
    if ovl is not None:
        parts.append(f"перегрузок {int(ovl)}")
    return " · ".join(parts) if parts else "нет свежих данных"


# ---- derived event accumulation -------------------------------------------

DERIVE_MIN_INTERVAL_S = 2.0

_CUMULATIVE_KEYS = ("ovl", "lost", "gap")
_PER_SECOND_KEYS = ("rxovf", "txovf", "glitchL", "glitchR")


@dataclass
class ConsoleDeriveState:
    """Mutable counters for UART-derived journal lines."""

    last_cumulative: Dict[str, Optional[int]] = field(
        default_factory=lambda: {k: None for k in _CUMULATIVE_KEYS}
    )
    pending_delta: Dict[str, int] = field(default_factory=lambda: {k: 0 for k in _CUMULATIVE_KEYS})
    last_derive_at: float = 0.0
    second_counts: Dict[str, int] = field(default_factory=lambda: {k: 0 for k in _PER_SECOND_KEYS})
    last_status: Dict[str, Any] = field(default_factory=dict)
    last_status_at: float = 0.0
    skip_uart_overload: bool = True

    def reset(self) -> None:
        self.last_cumulative = {k: None for k in _CUMULATIVE_KEYS}
        self.pending_delta = {k: 0 for k in _CUMULATIVE_KEYS}
        self.last_derive_at = 0.0
        self.second_counts = {k: 0 for k in _PER_SECOND_KEYS}
        self.last_status = {}
        self.last_status_at = 0.0


def _note_cumulative(state: ConsoleDeriveState, fields: Dict[str, Any]) -> None:
    for key in _CUMULATIVE_KEYS:
        if key not in fields:
            continue
        try:
            cur = int(fields[key])
        except (TypeError, ValueError):
            continue
        prev = state.last_cumulative.get(key)
        if prev is None:
            state.last_cumulative[key] = cur
            continue
        if cur < prev:
            state.last_cumulative[key] = cur
            continue
        delta = cur - int(prev)
        if delta > 0:
            state.pending_delta[key] = int(state.pending_delta.get(key, 0)) + delta
            state.last_cumulative[key] = cur


def _note_per_second(state: ConsoleDeriveState, fields: Dict[str, Any]) -> None:
    """Sum the per-second counters until the next journal line reports them."""
    for key in _PER_SECOND_KEYS:
        v = int(fields.get(key) or 0)
        if v > 0:
            state.second_counts[key] = int(state.second_counts.get(key, 0)) + v


def absorb_status_line(
    state: ConsoleDeriveState,
    text: str,
    *,
    now: float,
    protocol_overload: bool,
) -> Tuple[Dict[str, Any], List[str]]:
    """Update last_status snapshot; return (snapshot_fields, derived_messages)."""
    fields = parse_status_fields(text)
    derived: List[str] = []
    if fields:
        state.last_status = {
            "rate_hz": fields.get("rate"),
            "slot_bits": fields.get("slot"),
            "L": fields.get("L"),
            "R": fields.get("R"),
            "chunk_avg_us": fields.get("chunk_avg"),
            "chunk_max_us": fields.get("chunk_max"),
            "ovl": fields.get("ovl"),
        }
        state.last_status_at = now
        state.skip_uart_overload = bool(protocol_overload)
        _note_cumulative(state, fields)
        _note_per_second(state, fields)
        if (now - state.last_derive_at) >= DERIVE_MIN_INTERVAL_S:
            msgs = _flush_derived(state, now)
            derived.extend(msgs)
    return dict(state.last_status), derived


def _flush_derived(state: ConsoleDeriveState, now: float) -> List[str]:
    msgs: List[str] = []
    labels = {
        "ovl": "перегрузки UART",
        "lost": "потери кадров UART",
        "gap": "пропуски UART",
        "rxovf": "переполнение приёма I2S (rxovf)",
        "txovf": "переполнение передачи I2S (txovf)",
        "glitchL": "выбросы L (glitchL)",
        "glitchR": "выбросы R (glitchR)",
    }
    for key in _CUMULATIVE_KEYS:
        if key == "ovl" and state.skip_uart_overload:
            state.pending_delta[key] = 0
            continue
        delta = int(state.pending_delta.get(key, 0))
        if delta > 0:
            total = state.last_cumulative.get(key)
            total_s = f" (всего {total})" if total is not None else ""
            msgs.append(f"{labels[key]}: +{delta}{total_s}")
            state.pending_delta[key] = 0
    for key in _PER_SECOND_KEYS:
        c = int(state.second_counts.get(key, 0))
        if c > 0:
            msgs.append(f"{labels[key]}: +{c}")
    if msgs:
        state.last_derive_at = now
        state.second_counts = {k: 0 for k in _PER_SECOND_KEYS}
    return msgs


def status_stale(now: float, last_at: float, *, max_age_s: float = 3.0) -> bool:
    if last_at <= 0.0:
        return True
    return (now - last_at) > max_age_s