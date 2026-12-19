"""§10 SET_PARAM: who may write, and how a write may leave the host.

The module owns the value. This module only decides whether a gesture may be
sent, and it keeps at most one SET_PARAM outstanding.

Wire rules (RC3 §4.1, §4.2):

* one SET_PARAM in flight;
* at most one new transmission every 50 ms (20 Hz), for every parameter together;
* the queue is bounded and coalesced by parameter id: the last slider value wins;
* an ACK is given 500 ms; the same ``seq`` and the same payload are repeated at
  most twice;
* BUSY is not retried forever;
* a newer target is a new command, never a retry of the previous one;
* an ambiguous ending asks for a readback before another write is sent;
* ``reset`` drops every pending write. Nothing here is sent again after
  disconnect, boot, layout invalidation or STATE_RESYNC.
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional

import proto_v1

# Global cap on SET_PARAM transmissions, not the module's 20 ms event merge.
MIN_INTERVAL_S = 0.050
# §4.2: wait 500 ms, then at most two repeats of the identical request.
ACK_TIMEOUT_S = 0.500
MAX_RETRANSMISSIONS = 2
# A BUSY answer completes the command. The same intent may be offered again
# this many times; the next BUSY is terminal.
MAX_BUSY = 2
# Distinct parameter ids remembered at once. Coalescing keeps one value each.
MAX_IDENTITIES = 16
# §10.1 sends PARAM immediately after ACK. This is how long the host waits
# before treating a missing event as an uncertain result.
PARAM_CONFIRM_S = 0.050

# Slots whose level the host must not invent. The write still goes out when
# the contract allows it; the screen keeps the module's PARAM, not the gesture.
PROTECTED_SLOTS = frozenset({"limiter", "out"})

# send(intent) -> seq, or None when the frame was not written.
SendFn = Callable[[dict], Optional[int]]
# retransmit() -> None when the identical frame was written, else a reason.
RetransmitFn = Callable[[], Optional[str]]
# admit(intent) -> None to send, "defer" to wait, or a terminal reason.
AdmitFn = Callable[[dict], Optional[str]]
StatusFn = Callable[[dict], None]

_ACK_REASON = {
    int(proto_v1.AckResult.BAD_ARG): "bad_arg",
    int(proto_v1.AckResult.BUSY): "busy",
    int(proto_v1.AckResult.UNSUPPORTED): "unsupported",
    int(proto_v1.AckResult.FAILED): "failed",
    int(proto_v1.AckResult.UNAUTHORIZED): "unauthorized",
    int(proto_v1.AckResult.CONFLICT): "conflict",
    int(proto_v1.AckResult.NOT_FOUND): "not_found",
    int(proto_v1.AckResult.RATE_LIMITED): "rate_limited",
    int(proto_v1.AckResult.STALE_LAYOUT): "stale_layout",
    int(proto_v1.AckResult.TOO_LARGE): "too_large",
    int(proto_v1.AckResult.INTERNAL): "failed",
}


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


def normalize_value(
    value: float, *, type_code: int, low: float, high: float
) -> Optional[float]:
    """Clamp a finite value and fold BOOL / INT / ENUM onto a legal step.

    ``None`` means the number is not finite and must not be sent.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    number = clamp_value(number, low, high)
    kind = int(type_code)
    if kind == proto_v1.PARAM_TYPE_BOOL:
        return 1.0 if number >= 0.5 else 0.0
    if kind in (proto_v1.PARAM_TYPE_INT, proto_v1.PARAM_TYPE_ENUM):
        return float(int(round(number)))
    return number


def _same(left: float, right: float) -> bool:
    return abs(float(left) - float(right)) <= 1e-4


def _status(
    *,
    ok: bool,
    kind: str,
    status: str,
    intent: Optional[dict],
    value: Optional[float],
    reason: str,
    result: Optional[int],
    pending: Optional[float] = None,
) -> dict:
    index = None if intent is None else int(intent["index"])
    param_id = None if intent is None else str(intent.get("param_id") or "")
    gen = None if intent is None else int(intent.get("generation") or 0)
    return {
        "ok": bool(ok),
        "kind": kind,
        "status": status,
        "index": index,
        "param_id": param_id,
        "value": value,
        "pending": pending,
        "reason": reason,
        "result": result,
        "generation": gen,
        "intent": intent,
    }


class ParamCoalescer:
    """One outstanding SET_PARAM, a 20 Hz cap, and no replay after ``reset``."""

    def __init__(
        self,
        send: SendFn,
        retransmit: RetransmitFn,
        on_status: StatusFn,
        admit: Optional[AdmitFn] = None,
    ) -> None:
        self._send = send
        self._retransmit = retransmit
        self._on_status = on_status
        self._admit = admit or (lambda _intent: None)
        self._desired: Dict[str, dict] = {}
        self._order: List[str] = []
        self._inflight: Optional[dict] = None
        self._awaiting: Optional[dict] = None
        self._hold = False
        self._hold_index: Optional[int] = None
        self._hold_id = ""
        self._busy: Dict[str, int] = {}
        self._by_index: Dict[int, str] = {}
        self._last_send: Optional[float] = None
        self._generation = 0

    def reset(self) -> None:
        """Drop the queue and the in-flight write. The values are not sent later."""
        self._desired.clear()
        self._order.clear()
        self._inflight = None
        self._awaiting = None
        self._hold = False
        self._hold_index = None
        self._hold_id = ""
        self._busy.clear()
        self._last_send = None

    def offer(self, intent: dict) -> None:
        pid = str(intent.get("param_id") or f"#{int(intent['index'])}")
        value = float(intent["value"])
        prev = self._desired.get(pid)
        fresh = prev is None and (
            self._inflight is None or self._inflight.get("param_id") != pid
        )
        if fresh and pid not in self._desired and len(self._desired) >= MAX_IDENTITIES:
            while self._order and self._order[0] not in self._desired:
                self._order.pop(0)
            if self._order:
                dropped = self._order.pop(0)
                self._desired.pop(dropped, None)
        if pid in self._order:
            self._order.remove(pid)
        self._order.append(pid)
        preset = intent.get("generation")
        if preset is not None:
            gen = int(preset)
            if gen > self._generation:
                self._generation = gen
        else:
            self._generation += 1
            gen = self._generation
        known = intent.get("known")
        stored = {
            "param_id": pid,
            "index": int(intent["index"]),
            "value": value,
            "layout_fp": int(intent["layout_fp"]) & 0xFFFFFFFF,
            "epoch": int(intent.get("epoch") or 0),
            "session_id": int(intent.get("session_id") or 0),
            "boot_id": int(intent.get("boot_id") or 0),
            "known": None if known is None else float(known),
            "generation": gen,
        }
        if prev is None or not _same(prev["value"], value):
            self._busy[pid] = 0
        self._desired[pid] = stored
        self._by_index[stored["index"]] = pid

    @property
    def pending(self) -> int:
        return (
            len(self._desired)
            + (1 if self._inflight is not None else 0)
            + (1 if self._awaiting is not None else 0)
            + (1 if self._hold else 0)
        )

    @property
    def has_inflight(self) -> bool:
        return self._inflight is not None

    @property
    def holding(self) -> bool:
        return self._hold

    def note_ack(self, seq: int, result: int, now: float) -> bool:
        """Return True when ``seq`` is the SET_PARAM we are waiting on."""
        inf = self._inflight
        if inf is None or int(inf["seq"]) != (int(seq) & 0xFF):
            return False
        self._inflight = None
        code = int(result)
        if code == int(proto_v1.AckResult.OK):
            self._busy.pop(str(inf["param_id"]), None)
            known = inf.get("known")
            if known is not None and _same(float(known), float(inf["value"])):
                self._confirm(inf, float(inf["value"]), "unchanged")
            else:
                waiting = dict(inf)
                waiting["until"] = float(now) + PARAM_CONFIRM_S
                self._awaiting = waiting
            return True
        if code == int(proto_v1.AckResult.BUSY):
            self._on_busy(inf)
            return True
        if code == int(proto_v1.AckResult.STALE_LAYOUT):
            self._fail_layout(inf)
            return True
        self._fail_one(inf, _ACK_REASON.get(code, "failed"), code)
        return True

    def note_param(self, index: int, value: float, now: float) -> bool:
        """Authoritative DSP_PARAM. True when it closed the write we are confirming."""
        del now
        number = float(value)
        self._touch_known(int(index), number)
        waiting = self._awaiting
        if waiting is None or int(waiting["index"]) != int(index):
            return False
        self._awaiting = None
        status = "confirmed" if _same(number, float(waiting["value"])) else "clamped"
        self._confirm(waiting, number, status)
        return True

    def note_readback(self, index: int, value: float, now: float) -> None:
        """A GET_STATE answer closed an uncertain write."""
        del now
        number = float(value)
        if not self._hold:
            self._touch_known(int(index), number)
            return
        if self._hold_index is not None and int(index) != int(self._hold_index):
            return
        intent = {
            "index": int(index),
            "param_id": self._hold_id or self._by_index.get(int(index), ""),
        }
        self._hold = False
        self._hold_index = None
        self._hold_id = ""
        self._touch_known(int(index), number)
        self._on_status(_status(
            ok=True, kind="confirmed", status="readback", intent=intent,
            value=number, reason="", result=None, pending=None,
        ))

    def fail_readback(self, reason: str) -> None:
        intent = None
        if self._hold_index is not None:
            intent = {
                "index": int(self._hold_index),
                "param_id": self._hold_id or self._by_index.get(int(self._hold_index), ""),
            }
        self._hold = False
        self._hold_index = None
        self._hold_id = ""
        self._on_status(_status(
            ok=False, kind="unconfirmed", status="unconfirmed", intent=intent,
            value=None, reason=reason or "unconfirmed", result=None, pending=None,
        ))
        self._desired.clear()
        self._order.clear()
        self._inflight = None
        self._awaiting = None
        self._busy.clear()
        self._last_send = None

    def tick(self, now: float, *, allow: bool, context: Optional[dict] = None) -> None:
        if not allow:
            return
        if context is None:
            self.reset()
            return
        if self._drop_stale(context):
            return
        if self._hold:
            return
        if self._awaiting is not None:
            if float(now) >= float(self._awaiting["until"]):
                waiting = self._awaiting
                self._awaiting = None
                self._begin_readback(waiting)
            return
        inf = self._inflight
        if inf is not None:
            self._tick_inflight(inf, float(now))
            return
        self._send_next(float(now))

    # ---- internals -------------------------------------------------------

    def _context_reason(self, intent: dict, context: dict) -> Optional[str]:
        if int(intent.get("layout_fp") or 0) != int(context.get("layout_fp") or 0):
            return "stale_layout"
        if int(intent.get("epoch") or 0) != int(context.get("epoch") or 0):
            return "stale_epoch"
        if int(intent.get("session_id") or 0) != int(context.get("session_id") or 0):
            return "stale_session"
        if int(intent.get("boot_id") or 0) != int(context.get("boot_id") or 0):
            return "stale_boot"
        return None

    def _drop_stale(self, context: dict) -> bool:
        """Drop intents the current session must not send. True when the queue was cleared."""
        if self._inflight is not None:
            reason = self._context_reason(self._inflight, context)
            if reason == "stale_layout":
                self._fail_layout(self._inflight)
                return True
            if reason:
                inf = self._inflight
                self._inflight = None
                self._fail_one(inf, reason, None)
        if self._awaiting is not None:
            reason = self._context_reason(self._awaiting, context)
            if reason == "stale_layout":
                self._fail_layout(self._awaiting)
                return True
            if reason:
                self._awaiting = None
        doomed = []
        for pid, intent in list(self._desired.items()):
            reason = self._context_reason(intent, context)
            if reason == "stale_layout":
                self._fail_layout(intent)
                return True
            if reason:
                doomed.append((pid, intent, reason))
        for pid, intent, reason in doomed:
            self._desired.pop(pid, None)
            self._drop_order(pid)
            self._emit_reject(intent, reason, None)
        return False

    def _tick_inflight(self, inf: dict, now: float) -> None:
        if now - float(inf["sent_at"]) < ACK_TIMEOUT_S:
            return
        if int(inf["retransmissions"]) >= MAX_RETRANSMISSIONS:
            self._inflight = None
            self._begin_readback(inf)
            return
        if self._last_send is not None and (now - self._last_send) < MIN_INTERVAL_S:
            return
        gate = self._admit(inf)
        if gate == "defer":
            return
        if gate:
            self._inflight = None
            if gate == "stale_layout":
                self._fail_layout(inf)
            else:
                self._fail_one(inf, gate, None)
            return
        result = self._retransmit()
        if result == "defer":
            return
        if result:
            self._inflight = None
            self._fail_one(inf, str(result), None)
            return
        inf["retransmissions"] = int(inf["retransmissions"]) + 1
        inf["sent_at"] = now
        self._last_send = now

    def _send_next(self, now: float) -> None:
        if not self._desired:
            return
        if self._last_send is not None and (now - self._last_send) < MIN_INTERVAL_S:
            return
        pid = self._next_id()
        if pid is None:
            return
        intent = self._desired[pid]
        gate = self._admit(intent)
        if gate == "defer":
            return
        if gate:
            self._desired.pop(pid, None)
            self._drop_order(pid)
            if gate == "stale_layout":
                self._fail_layout(intent)
            else:
                self._emit_reject(intent, gate, None)
            return
        seq = self._send(intent)
        if seq is None:
            self._desired.pop(pid, None)
            self._drop_order(pid)
            self._emit_reject(intent, "not_sent", None)
            return
        self._desired.pop(pid, None)
        self._drop_order(pid)
        self._last_send = now
        flying = dict(intent)
        flying["seq"] = int(seq) & 0xFF
        flying["sent_at"] = now
        flying["retransmissions"] = 0
        self._inflight = flying
        self._on_status(_status(
            ok=True, kind="pending", status="pending", intent=flying,
            value=float(flying["value"]), reason="", result=None,
            pending=float(flying["value"]),
        ))

    def _next_id(self) -> Optional[str]:
        while self._order and self._order[0] not in self._desired:
            self._order.pop(0)
        if not self._order:
            return None
        return self._order[0]

    def _on_busy(self, inf: dict) -> None:
        pid = str(inf["param_id"])
        newer = self._desired.get(pid)
        if newer is not None and int(newer["generation"]) != int(inf["generation"]):
            self._busy[pid] = 0
            return
        count = int(self._busy.get(pid, 0)) + 1
        if count > MAX_BUSY:
            self._busy.pop(pid, None)
            self._desired.pop(pid, None)
            self._drop_order(pid)
            self._emit_reject(inf, "busy", int(proto_v1.AckResult.BUSY))
            return
        self._busy[pid] = count
        if newer is None:
            again = dict(inf)
            self._desired[pid] = again
            if pid not in self._order:
                self._order.append(pid)

    def _confirm(self, inf: dict, value: float, status: str) -> None:
        self._touch_known(int(inf["index"]), float(value))
        self._on_status(_status(
            ok=True, kind="confirmed", status=status, intent=inf,
            value=float(value), reason="", result=int(proto_v1.AckResult.OK),
            pending=None,
        ))

    def _begin_readback(self, inf: dict) -> None:
        self._hold = True
        self._hold_index = int(inf["index"])
        self._hold_id = str(inf.get("param_id") or "")
        self._on_status(_status(
            ok=False, kind="readback", status="unconfirmed", intent=inf,
            value=float(inf["value"]), reason="ambiguous", result=None,
            pending=float(inf["value"]),
        ))

    def _fail_one(self, inf: dict, reason: str, result: Optional[int]) -> None:
        pid = str(inf.get("param_id") or "")
        cur = self._desired.get(pid)
        if cur is not None and int(cur.get("generation") or -1) == int(inf.get("generation") or -2):
            self._desired.pop(pid, None)
            self._drop_order(pid)
        self._busy.pop(pid, None)
        self._emit_reject(inf, reason, result)

    def _fail_layout(self, inf: dict) -> None:
        self.reset()
        self._on_status(_status(
            ok=False, kind="stale_layout", status="stale_layout", intent=inf,
            value=float(inf["value"]) if inf.get("value") is not None else None,
            reason="stale_layout", result=int(proto_v1.AckResult.STALE_LAYOUT),
            pending=None,
        ))

    def _emit_reject(self, inf: dict, reason: str, result: Optional[int]) -> None:
        self._on_status(_status(
            ok=False, kind="rejected", status="rejected", intent=inf,
            value=None if inf.get("value") is None else float(inf["value"]),
            reason=reason, result=result, pending=None,
        ))

    def _touch_known(self, index: int, value: float) -> None:
        for intent in self._desired.values():
            if int(intent["index"]) == int(index):
                intent["known"] = float(value)
        if self._inflight is not None and int(self._inflight["index"]) == int(index):
            self._inflight["known"] = float(value)

    def _drop_order(self, pid: str) -> None:
        if pid in self._order:
            self._order.remove(pid)
