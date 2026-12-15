"""§10 SET_PARAM: who may write, and how fast a write may leave the host.

The module is the owner of the value. This module only decides whether a
gesture may be sent and coalesces the ones that may: one SET_PARAM in flight,
at most one frame per parameter per 20 ms, last value wins. ``reset`` drops
every pending write. Nothing here replays a gesture after disconnect, boot,
or STATE_RESYNC.
"""

from __future__ import annotations

from typing import Callable, Dict, Optional, Tuple

import proto_v1

# §3.2 / §10.1: a parameter's event is not repeated more often than this.
COALESCE_S = 0.020
ACK_TIMEOUT_S = 0.20
ACK_MAX_ATTEMPTS = 3

# Slots whose level the host must not invent. The write still goes out when
# the contract allows it; the screen keeps the module's PARAM, not the gesture.
PROTECTED_SLOTS = frozenset({"limiter", "out"})


def rejection(param_id: str, flags: int, *, role: int, can_write: bool) -> Optional[str]:
    """Why this parameter must not be written, or None when the contract allows it.

    Observer cannot change sound (§2.2). A service id and READ_ONLY / HIDDEN
    are not user controls (§8, §10, §13). Limiter and out are not refused here:
    they are clamped and applied only from PARAM.
    """
    if int(role) < proto_v1.ROLE_CONTROLLER or not can_write:
        return "unauthorized"
    if proto_v1.is_service_param(str(param_id)):
        return "service"
    bits = int(flags)
    if bits & proto_v1.PARAM_FLAG_READ_ONLY:
        return "read_only"
    if bits & proto_v1.PARAM_FLAG_HIDDEN:
        return "hidden"
    return None


def clamp_value(value: float, low: float, high: float) -> float:
    """Fold a finite number into the declared range. The module does this too."""
    lo = float(low)
    hi = float(high)
    if lo > hi:
        lo, hi = hi, lo
    number = float(value)
    if number < lo:
        return lo
    if number > hi:
        return hi
    return number


class ParamCoalescer:
    """One outstanding SET_PARAM. Per-index 20 ms. No replay after ``reset``."""

    def __init__(
        self,
        send: Callable[[int, float, int], Optional[int]],
        on_reject: Callable[[int, Optional[int], str], None],
    ) -> None:
        self._send = send
        self._on_reject = on_reject
        self._desired: Dict[int, Tuple[float, int]] = {}
        self._inflight: Optional[dict] = None
        self._last_tx: Dict[int, float] = {}

    def reset(self) -> None:
        """Drop the queue and the in-flight write. The values are not sent later."""
        self._desired.clear()
        self._inflight = None
        self._last_tx.clear()

    def offer(self, index: int, value: float, layout_fp: int) -> None:
        self._desired[int(index)] = (float(value), int(layout_fp) & 0xFFFFFFFF)

    @property
    def pending(self) -> int:
        return len(self._desired) + (1 if self._inflight is not None else 0)

    def note_ack(self, seq: int, result: int, now: float) -> bool:
        """Return True when ``seq`` is the SET_PARAM we are waiting on."""
        inf = self._inflight
        if inf is None or int(inf["seq"]) != (int(seq) & 0xFF):
            return False
        self._inflight = None
        idx = int(inf["index"])
        if int(result) == proto_v1.AckResult.OK:
            return True
        if int(result) == proto_v1.AckResult.BUSY:
            self._desired.setdefault(idx, (float(inf["value"]), int(inf["layout_fp"])))
            return True
        self._on_reject(idx, int(result), "ack")
        cur = self._desired.get(idx)
        if cur is not None and cur[0] == inf["value"] and cur[1] == inf["layout_fp"]:
            self._desired.pop(idx, None)
        return True

    def tick(self, now: float, *, allow: bool) -> None:
        if not allow:
            if self._desired or self._inflight is not None:
                self.reset()
            return
        inf = self._inflight
        if inf is not None:
            if now - float(inf["sent_at"]) < ACK_TIMEOUT_S:
                return
            if int(inf["attempts"]) >= ACK_MAX_ATTEMPTS:
                self._inflight = None
                self._on_reject(int(inf["index"]), None, "timeout")
                cur = self._desired.get(int(inf["index"]))
                if cur is not None and cur[0] == inf["value"]:
                    self._desired.pop(int(inf["index"]), None)
                return
            newer = self._desired.pop(int(inf["index"]), None)
            value, layout = newer if newer is not None else (inf["value"], inf["layout_fp"])
            self._transmit(int(inf["index"]), float(value), int(layout), now, int(inf["attempts"]) + 1)
            return
        due = None
        for idx, (value, layout) in self._desired.items():
            last = self._last_tx.get(idx)
            if last is not None and (now - last) < COALESCE_S:
                continue
            due = (idx, value, layout)
            break
        if due is None:
            return
        idx, value, layout = due
        self._desired.pop(idx, None)
        self._transmit(idx, value, layout, now, 1)

    def _transmit(self, index: int, value: float, layout_fp: int, now: float, attempts: int) -> None:
        seq = self._send(index, value, layout_fp)
        if seq is None:
            self._on_reject(index, None, "not_sent")
            return
        self._last_tx[index] = float(now)
        self._inflight = {
            "index": int(index),
            "value": float(value),
            "layout_fp": int(layout_fp) & 0xFFFFFFFF,
            "seq": int(seq) & 0xFF,
            "sent_at": float(now),
            "attempts": int(attempts),
        }
