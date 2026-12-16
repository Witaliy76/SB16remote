"""§22 EQ_CURVE fetch on the serial owner thread.

One outstanding ``GET_EQ_CURVE`` at ≤5 Hz; dirty while outstanding schedules one
final pull after the current reply; no idle polling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, List, Optional

import proto_v1

EQ_MIN_INTERVAL_S = 0.2  # 5 Hz coalesce ceiling
EQ_RESPONSE_TIMEOUT_S = 1.0
EQ_POINTS_DEFAULT = proto_v1.EQ_POINTS_MAX


def _log_freq_x(hz: float, f_min: float, f_max: float) -> float:
    if hz <= 0 or f_min <= 0 or f_max <= f_min:
        return 0.0
    lo = math.log10(float(f_min))
    hi = math.log10(float(f_max))
    if hi <= lo:
        return 0.0
    return (math.log10(float(hz)) - lo) / (hi - lo)


def eq_curve_to_dict(frame: proto_v1.EqCurve) -> dict:
    """JSON-safe EQ_CURVE for the bridge (cdeg → dB, log-spaced x metadata)."""
    f_min = int(frame.f_min_hz)
    f_max = int(frame.f_max_hz)
    count = len(frame.points)
    pts: List[dict] = []
    for i, cdeg in enumerate(frame.points):
        if count <= 1:
            x = 0.5
        else:
            # Device points are log-spaced between f_min and f_max (§22).
            frac = float(i) / float(count - 1)
            hz = float(f_min) * ((float(f_max) / float(f_min)) ** frac)
            x = _log_freq_x(hz, float(f_min), float(f_max))
        pts.append({
            "x": x,
            "db": int(cdeg) / 100.0,
            "cdeg": int(cdeg),
        })
    return {
        "slot": int(frame.slot),
        "f_min_hz": f_min,
        "f_max_hz": f_max,
        "count": count,
        "points": pts,
    }


# One request plus two retries, then the curve is unavailable until a new reason.
EQ_MAX_ATTEMPTS = 3


def curve_bounds_ok(frame: proto_v1.EqCurve, requested: int) -> bool:
    """Freq and count must be a real sweep. Zero points is a separate empty curve."""
    if int(frame.f_min_hz) <= 0 or int(frame.f_max_hz) <= int(frame.f_min_hz):
        return False
    count = len(frame.points)
    if count > proto_v1.EQ_POINTS_MAX:
        return False
    if requested > 0 and count > int(requested):
        return False
    return True


@dataclass
class EqCurveDiagnostics:
    available: bool = False
    gate_reason: str = ""
    requests_sent: int = 0
    requests_ok: int = 0
    requests_timeout: int = 0
    outstanding: bool = False
    pending_final: bool = False
    exhausted: bool = False

    def as_dict(self) -> dict:
        return {
            "available": bool(self.available),
            "gate_reason": str(self.gate_reason),
            "requests_sent": int(self.requests_sent),
            "requests_ok": int(self.requests_ok),
            "requests_timeout": int(self.requests_timeout),
            "outstanding": bool(self.outstanding),
            "pending_final": bool(self.pending_final),
            "exhausted": bool(self.exhausted),
        }


SendEqFn = Callable[[int, int], Optional[int]]
ConfigRevisionFn = Callable[[], int]


class EqCurveFetcher:
    """Event-driven GET_EQ_CURVE with coalescing and a single outstanding request."""

    def __init__(
        self,
        send_get: SendEqFn,
        on_snapshot: Callable[[Optional[dict]], None],
        on_diagnostics: Callable[[EqCurveDiagnostics], None],
        config_revision: Optional[ConfigRevisionFn] = None,
    ) -> None:
        self._send = send_get
        self._on_snapshot = on_snapshot
        self._on_diagnostics = on_diagnostics
        self._config_revision = config_revision
        self._diag = EqCurveDiagnostics()
        self._outstanding = False
        self._outstanding_since = 0.0
        self._next_at = 0.0
        self._gate_ok = False
        self._snapshot_live = False
        self._dirty = False
        self._pending_final = False
        self._slot = -1
        self._n_points = EQ_POINTS_DEFAULT
        self._attempts = 0
        self._exhausted = False
        self._outstanding_revision = 0
        self._last_diag_key: Optional[tuple] = None

    def _revision_at_send(self) -> int:
        if self._config_revision is None:
            return 0
        try:
            return int(self._config_revision())
        except (TypeError, ValueError):
            return 0

    def configure(self, *, slot: int, n_points: int = EQ_POINTS_DEFAULT) -> None:
        # Slot 0 is a real chain position. Only a missing slot is negative.
        if isinstance(slot, bool) or not isinstance(slot, int) or int(slot) < 0:
            return
        n = int(n_points)
        if not 1 <= n <= proto_v1.EQ_POINTS_MAX:
            n = EQ_POINTS_DEFAULT
        if self._slot != int(slot) or self._n_points != n:
            self._slot = int(slot)
            self._n_points = n
            self.mark_dirty()

    def mark_dirty(self) -> None:
        self._exhausted = False
        if self._outstanding:
            self._pending_final = True
        else:
            self._dirty = True
            self._attempts = 0

    def reset(self, *, clear_counters: bool = True) -> None:
        self._outstanding = False
        self._outstanding_since = 0.0
        self._next_at = 0.0
        self._gate_ok = False
        self._dirty = False
        self._pending_final = False
        self._slot = -1
        self._attempts = 0
        self._exhausted = False
        if self._snapshot_live:
            self._snapshot_live = False
            self._on_snapshot(None)
        if clear_counters:
            self._diag = EqCurveDiagnostics()
            self._last_diag_key = None
        else:
            self._diag.outstanding = False
            self._diag.pending_final = False
            self._diag.exhausted = False
        self._emit_diag(available=False, gate_reason=self._diag.gate_reason)

    def tick(
        self,
        now: float,
        *,
        gate_ok: bool,
        gate_reason: str = "",
        slot: int = -1,
        n_points: int = EQ_POINTS_DEFAULT,
    ) -> None:
        if isinstance(slot, int) and not isinstance(slot, bool) and slot >= 0:
            self.configure(slot=slot, n_points=n_points)
        if not gate_ok:
            if self._outstanding:
                self._outstanding = False
            if self._gate_ok or self._snapshot_live or self._dirty:
                self._invalidate_snapshot()
            self._dirty = False
            self._pending_final = False
            self._attempts = 0
            self._exhausted = False
            self._gate_ok = False
            self._emit_diag(available=False, gate_reason=gate_reason)
            return

        rising = not self._gate_ok
        self._gate_ok = True
        if rising:
            self._exhausted = False
            self._attempts = 0
            if not self._outstanding:
                self._dirty = True
        if self._exhausted:
            self._emit_diag(available=False, gate_reason=self._diag.gate_reason or gate_reason)
            return
        self._emit_diag(available=True, gate_reason="")

        if self._outstanding:
            if now - self._outstanding_since < EQ_RESPONSE_TIMEOUT_S:
                return
            self._outstanding = False
            self._diag.requests_timeout += 1
            self._next_at = now + EQ_MIN_INTERVAL_S
            if self._attempts >= EQ_MAX_ATTEMPTS:
                need_final = bool(self._pending_final)
                self._pending_final = False
                self._invalidate_snapshot()
                if need_final:
                    self._dirty = True
                    self._attempts = 0
                    self._exhausted = False
                    self._next_at = now
                    self._emit_diag(available=True, gate_reason="")
                    return
                self._dirty = False
                self._exhausted = True
                self._emit_diag(available=False, gate_reason="нет ответа EQ_CURVE")
                return
            self._dirty = True
            self._emit_diag(available=True, gate_reason="")
            return

        if not self._dirty and not self._pending_final:
            return
        if now < self._next_at:
            return
        if self._slot < 0:
            return

        seq = self._send(self._slot, self._n_points)
        if seq is None:
            return
        self._outstanding_revision = self._revision_at_send()
        self._outstanding = True
        self._outstanding_since = now
        self._dirty = False
        self._attempts += 1
        self._diag.requests_sent += 1
        self._next_at = now + EQ_MIN_INTERVAL_S
        self._emit_diag(available=True, gate_reason="")

    def on_eq_curve(
        self,
        payload: bytes,
        now: float,
        *,
        gate_ok: Optional[bool] = None,
        gate_reason: str = "",
        expected_slot: int = -1,
    ) -> bool:
        if gate_ok is not None:
            if not gate_ok:
                return False
            self._gate_ok = True
            if gate_reason:
                self._diag.gate_reason = gate_reason
        if not self._gate_ok or not self._outstanding:
            return False
        if self._slot < 0:
            return False
        try:
            frame = proto_v1.decode_eq_curve(payload)
        except proto_v1.ProtoDecodeError:
            return False
        if int(frame.slot) != int(self._slot):
            return False
        if expected_slot >= 0 and int(frame.slot) != int(expected_slot):
            return False
        if not curve_bounds_ok(frame, self._n_points):
            return False
        self._outstanding = False
        self._diag.requests_ok += 1
        self._attempts = 0
        self._exhausted = False
        if not frame.points:
            # A zero-point reply is "no curve", not an empty graph to draw.
            if self._snapshot_live:
                self._invalidate_snapshot()
            else:
                self._on_snapshot(None)
            if self._pending_final:
                self._pending_final = False
                self._dirty = True
                self._next_at = now + EQ_MIN_INTERVAL_S
            self._emit_diag(available=True, gate_reason="")
            return True
        snap = eq_curve_to_dict(frame)
        snap["at"] = float(now)
        snap["config_revision"] = int(self._outstanding_revision)
        self._snapshot_live = True
        self._on_snapshot(snap)
        if self._pending_final:
            self._pending_final = False
            self._dirty = True
            self._next_at = now + EQ_MIN_INTERVAL_S
        self._emit_diag(available=True, gate_reason="")
        return True

    def _invalidate_snapshot(self) -> None:
        if not self._snapshot_live:
            return
        self._snapshot_live = False
        self._on_snapshot(None)

    @property
    def outstanding(self) -> bool:
        return self._outstanding

    def diagnostics(self) -> EqCurveDiagnostics:
        return self._diag

    def _emit_diag(self, *, available: bool, gate_reason: str) -> None:
        self._diag.available = bool(available)
        self._diag.gate_reason = str(gate_reason)
        self._diag.outstanding = bool(self._outstanding)
        self._diag.pending_final = bool(self._pending_final)
        self._diag.exhausted = bool(self._exhausted)
        key = tuple(self._diag.as_dict().items())
        if key == self._last_diag_key:
            return
        self._last_diag_key = key
        self._on_diagnostics(self._diag)