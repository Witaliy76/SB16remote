"""§21 DSP CPU LOAD polling on the serial owner thread.

One outstanding ``GET_LOAD`` at ~2 Hz; no catch-up after a late answer; snapshot
and counters clear when the gate closes or the transport resets the poller.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import proto_v1

LOAD_POLL_INTERVAL_S = 0.5  # 2 Hz
LOAD_RESPONSE_TIMEOUT_S = 1.0
LOAD_STALE_AFTER_S = 2.0


def load_frame_to_dict(frame: proto_v1.LoadFrame) -> dict:
    """JSON-safe LOAD snapshot for the bridge."""
    measured = int(frame.window_ms) != 0
    out = {
        "flags": int(frame.flags),
        "mean_cdeg": int(frame.mean_cdeg),
        "peak_cdeg": int(frame.peak_cdeg),
        "mean_pct": (int(frame.mean_cdeg) / 100.0) if measured else None,
        "peak_pct": (int(frame.peak_cdeg) / 100.0) if measured else None,
        "overload_count": int(frame.overload_count),
        "window_ms": int(frame.window_ms),
        "measured": measured,
        "has_slots": bool(frame.has_slots),
    }
    if frame.has_slots:
        out["layout_fp"] = int(frame.layout_fp or 0)
        out["slots"] = [
            {
                "slot": int(s.slot),
                "mean_cdeg": int(s.mean_cdeg),
                "peak_cdeg": int(s.peak_cdeg),
                "mean_pct": int(s.mean_cdeg) / 100.0,
                "peak_pct": int(s.peak_cdeg) / 100.0,
            }
            for s in frame.slots
        ]
    return out


@dataclass
class LoadDiagnostics:
    available: bool = False
    gate_reason: str = ""
    polls_sent: int = 0
    polls_ok: int = 0
    polls_timeout: int = 0
    outstanding: bool = False

    def as_dict(self) -> dict:
        return {
            "available": bool(self.available),
            "gate_reason": str(self.gate_reason),
            "polls_sent": int(self.polls_sent),
            "polls_ok": int(self.polls_ok),
            "polls_timeout": int(self.polls_timeout),
            "outstanding": bool(self.outstanding),
        }


class LoadPoller:
    """Rate-limited GET_LOAD with a single outstanding request."""

    def __init__(
        self,
        send_get_load: Callable[[], Optional[int]],
        on_snapshot: Callable[[Optional[dict]], None],
        on_diagnostics: Callable[[LoadDiagnostics], None],
    ) -> None:
        self._send = send_get_load
        self._on_snapshot = on_snapshot
        self._on_diagnostics = on_diagnostics
        self._diag = LoadDiagnostics()
        self._outstanding = False
        self._outstanding_since = 0.0
        self._next_poll_at = 0.0
        self._gate_ok = False
        self._snapshot_live = False
        self._last_diag_key: Optional[tuple] = None

    def reset(self, *, clear_counters: bool = True) -> None:
        self._outstanding = False
        self._outstanding_since = 0.0
        self._next_poll_at = 0.0
        self._gate_ok = False
        if self._snapshot_live:
            self._snapshot_live = False
            self._on_snapshot(None)
        if clear_counters:
            self._diag = LoadDiagnostics()
            self._last_diag_key = None
        else:
            self._diag.outstanding = False
        self._emit_diag(available=False, gate_reason=self._diag.gate_reason)

    def tick(self, now: float, *, gate_ok: bool, gate_reason: str = "") -> None:
        if not gate_ok:
            if self._outstanding:
                self._outstanding = False
            if self._gate_ok or self._snapshot_live:
                self._invalidate_snapshot()
            self._gate_ok = False
            self._emit_diag(available=False, gate_reason=gate_reason)
            return

        self._gate_ok = True
        self._emit_diag(available=True, gate_reason="")

        if self._outstanding:
            if now - self._outstanding_since < LOAD_RESPONSE_TIMEOUT_S:
                return
            self._outstanding = False
            self._diag.polls_timeout += 1
            self._next_poll_at = now + LOAD_POLL_INTERVAL_S
            self._emit_diag(available=True, gate_reason="")

        if now < self._next_poll_at:
            return

        seq = self._send()
        if seq is None:
            return
        self._outstanding = True
        self._outstanding_since = now
        self._diag.polls_sent += 1
        self._next_poll_at = now + LOAD_POLL_INTERVAL_S
        self._emit_diag(available=True, gate_reason="")

    def on_load(
        self,
        payload: bytes,
        now: float,
        *,
        gate_ok: Optional[bool] = None,
        gate_reason: str = "",
    ) -> bool:
        """Accept one LOAD frame. Return True when it was the outstanding reply.

        The gate is the one at receive time when the caller passes ``gate_ok``.
        LOAD is not an ACK: this method does not look at the GET_LOAD sequence.
        """
        if gate_ok is not None:
            if not gate_ok:
                return False
            self._gate_ok = True
            if gate_reason:
                self._diag.gate_reason = gate_reason
        if not self._gate_ok or not self._outstanding:
            return False
        try:
            frame = proto_v1.decode_load(payload)
        except proto_v1.ProtoDecodeError:
            self._outstanding = False
            self._emit_diag(available=self._diag.available, gate_reason=self._diag.gate_reason)
            return True
        self._outstanding = False
        self._diag.polls_ok += 1
        snap = load_frame_to_dict(frame)
        snap["at"] = float(now)
        self._snapshot_live = True
        self._on_snapshot(snap)
        self._emit_diag(available=self._diag.available, gate_reason=self._diag.gate_reason)
        return True

    def _invalidate_snapshot(self) -> None:
        if not self._snapshot_live:
            return
        self._snapshot_live = False
        self._on_snapshot(None)

    @property
    def outstanding(self) -> bool:
        return self._outstanding

    def diagnostics(self) -> LoadDiagnostics:
        return self._diag

    def _emit_diag(self, *, available: bool, gate_reason: str) -> None:
        self._diag.available = bool(available)
        self._diag.gate_reason = str(gate_reason)
        self._diag.outstanding = bool(self._outstanding)
        key = tuple(self._diag.as_dict().items())
        if key == self._last_diag_key:
            return
        self._last_diag_key = key
        self._on_diagnostics(self._diag)