"""§11 SET_BLOCK: who may toggle a block, and how the host confirms it.

Wire rules mirror §10 where they apply: one SET_BLOCK in flight, a 20 Hz cap,
bounded BUSY, and confirmation through BLOCK_EVENT — not the checkbox alone.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

import param_write
import proto_v1

MIN_INTERVAL_S = 0.050
ACK_TIMEOUT_S = 0.500
MAX_RETRANSMISSIONS = 2
MAX_BUSY = 2
BLOCK_CONFIRM_S = 0.050
MAX_IDENTITIES = 16

SendFn = Callable[[dict], Optional[int]]
RetransmitFn = Callable[[], Optional[str]]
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


def intent_slot(intent: dict) -> int:
    """Resolve slot index; slot 0 must not be treated as missing."""
    if "slot" not in intent:
        return -1
    try:
        return int(intent["slot"])
    except (TypeError, ValueError):
        return -1


def intent_enabled(intent: dict) -> Optional[int]:
    """Return 0/1 when enabled is valid; reject bool and other coercions."""
    if "enabled" not in intent:
        return None
    en = intent["enabled"]
    if en in (0, 1) and not isinstance(en, bool):
        return int(en)
    return None


def rejection(
    *,
    can_disable: bool,
    role: int,
    can_write: bool,
    slot_name: str = "",
) -> Optional[str]:
    if int(role) < proto_v1.ROLE_CONTROLLER or not can_write:
        return "unauthorized"
    if not can_disable or slot_name in param_write.PROTECTED_SLOTS:
        return "protected"
    return None


def rejection_for_record(
    rec: object,
    *,
    role: int,
    can_write: bool,
    intent_name: str = "",
) -> Optional[str]:
    """§11: admission from the catalog record, not queued intent fields."""
    name = str(getattr(rec, "name", "") or "")
    if intent_name and intent_name != name:
        return "stale_epoch"
    if not bool(getattr(rec, "is_block", False)):
        return "not_block"
    if not bool(getattr(rec, "is_present", False)):
        return "not_present"
    return rejection(
        can_disable=bool(getattr(rec, "can_disable", False)),
        role=role,
        can_write=can_write,
        slot_name=name,
    )


def _status(**fields) -> dict:
    return {
        "ok": bool(fields.get("ok")),
        "kind": fields.get("kind", ""),
        "status": fields.get("status", ""),
        "slot": fields.get("slot"),
        "slot_name": fields.get("slot_name") or "",
        "enabled": fields.get("enabled"),
        "pending": fields.get("pending"),
        "reason": fields.get("reason") or "",
        "result": fields.get("result"),
    }


class BlockCoalescer:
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
        self._desired: Dict[int, dict] = {}
        self._order: List[int] = []
        self._inflight: Optional[dict] = None
        self._awaiting: Optional[dict] = None
        self._hold = False
        self._hold_slot: Optional[int] = None
        self._hold_name = ""
        self._busy: Dict[int, int] = {}
        self._last_send: Optional[float] = None
        self._generation = 0

    def reset(self) -> None:
        self._desired.clear()
        self._order.clear()
        self._inflight = None
        self._awaiting = None
        self._hold = False
        self._hold_slot = None
        self._hold_name = ""
        self._busy.clear()
        self._last_send = None

    def offer(self, intent: dict) -> None:
        slot = intent_slot(intent)
        if slot < 0:
            return
        enabled = intent_enabled(intent)
        if enabled is None:
            return
        prev = self._desired.get(slot)
        fresh = prev is None and (
            self._inflight is None or int(self._inflight.get("slot") or -1) != slot
        )
        if fresh and slot not in self._desired and len(self._desired) >= MAX_IDENTITIES:
            while self._order and self._order[0] not in self._desired:
                self._order.pop(0)
            if self._order:
                dropped = self._order.pop(0)
                self._desired.pop(dropped, None)
        if slot in self._order:
            self._order.remove(slot)
        self._order.append(slot)
        self._generation += 1
        known = intent.get("known")
        stored = {
            "slot": slot,
            "slot_name": str(intent.get("slot_name") or ""),
            "enabled": enabled,
            "layout_fp": int(intent["layout_fp"]) & 0xFFFFFFFF,
            "epoch": int(intent.get("epoch") or 0),
            "session_id": int(intent.get("session_id") or 0),
            "boot_id": int(intent.get("boot_id") or 0),
            "state_revision": intent.get("state_revision"),
            "can_disable": bool(intent.get("can_disable", True)),
            "known": None if known is None else int(known) & 1,
            "generation": self._generation,
        }
        if prev is None or int(prev["enabled"]) != enabled:
            self._busy[slot] = 0
        self._desired[slot] = stored

    @property
    def pending(self) -> int:
        return len(self._desired) + (1 if self._inflight is not None else 0) + (
            1 if self._awaiting is not None else 0
        )

    @property
    def has_inflight(self) -> bool:
        return self._inflight is not None

    @property
    def holding_readback(self) -> bool:
        return self._hold

    def note_ack(self, seq: int, result: int, now: float) -> bool:
        inf = self._inflight
        if inf is None or int(inf["seq"]) != (int(seq) & 0xFF):
            return False
        self._inflight = None
        code = int(result)
        if code == int(proto_v1.AckResult.OK):
            self._busy.pop(int(inf["slot"]), None)
            known = inf.get("known")
            if known is not None and int(known) == int(inf["enabled"]):
                self._confirm(inf, int(inf["enabled"]), "unchanged")
            else:
                waiting = dict(inf)
                waiting["until"] = float(now) + BLOCK_CONFIRM_S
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

    def note_block_event(self, slot: int, enabled: int, now: float) -> bool:
        del now
        on = 1 if int(enabled) else 0
        waiting = self._awaiting
        if waiting is None or int(waiting["slot"]) != int(slot):
            return False
        self._awaiting = None
        status = "confirmed" if on == int(waiting["enabled"]) else "clamped"
        self._confirm(waiting, on, status)
        return True

    def note_readback(self, slot: int, enabled: int, now: float) -> None:
        del now
        on = 1 if int(enabled) else 0
        if not self._hold:
            return
        if self._hold_slot is not None and int(slot) != int(self._hold_slot):
            return
        name = self._hold_name
        self._hold = False
        self._hold_slot = None
        self._hold_name = ""
        self._on_status(_status(
            ok=True, kind="confirmed", status="readback", slot=int(slot),
            slot_name=name, enabled=int(on), pending=None, result=None,
        ))

    def fail_readback(self, reason: str) -> None:
        slot = self._hold_slot
        name = self._hold_name
        self._hold = False
        self._hold_slot = None
        self._hold_name = ""
        self._on_status(_status(
            ok=False, kind="unconfirmed", status="unconfirmed",
            slot=slot, slot_name=name, enabled=None,
            reason=reason or "unconfirmed", result=None, pending=None,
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
        for slot, intent in list(self._desired.items()):
            reason = self._context_reason(intent, context)
            if reason == "stale_layout":
                self._fail_layout(intent)
                return True
            if reason:
                doomed.append((slot, intent, reason))
        for slot, intent, reason in doomed:
            self._desired.pop(slot, None)
            self._drop_order(slot)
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
        slot = self._next_slot()
        if slot is None:
            return
        intent = self._desired[slot]
        gate = self._admit(intent)
        if gate == "defer":
            return
        if gate:
            self._desired.pop(slot, None)
            self._drop_order(slot)
            if gate == "stale_layout":
                self._fail_layout(intent)
            else:
                self._emit_reject(intent, gate, None)
            return
        seq = self._send(intent)
        if seq is None:
            self._desired.pop(slot, None)
            self._drop_order(slot)
            self._emit_reject(intent, "not_sent", None)
            return
        self._desired.pop(slot, None)
        self._drop_order(slot)
        self._last_send = now
        flying = dict(intent)
        flying["seq"] = int(seq) & 0xFF
        flying["sent_at"] = now
        flying["retransmissions"] = 0
        self._inflight = flying
        self._on_status(_status(
            ok=True, kind="pending", status="pending", slot=slot,
            slot_name=str(flying.get("slot_name") or ""), enabled=int(flying["enabled"]),
            pending=int(flying["enabled"]),
        ))

    def _next_slot(self) -> Optional[int]:
        while self._order and self._order[0] not in self._desired:
            self._order.pop(0)
        if not self._order:
            return None
        return self._order[0]

    def _on_busy(self, inf: dict) -> None:
        slot = int(inf["slot"])
        newer = self._desired.get(slot)
        if newer is not None and int(newer["generation"]) != int(inf["generation"]):
            self._busy[slot] = 0
            return
        count = int(self._busy.get(slot, 0)) + 1
        if count > MAX_BUSY:
            self._busy.pop(slot, None)
            self._desired.pop(slot, None)
            self._drop_order(slot)
            self._emit_reject(inf, "busy", int(proto_v1.AckResult.BUSY))
            return
        self._busy[slot] = count
        if newer is None:
            again = dict(inf)
            self._desired[slot] = again
            if slot not in self._order:
                self._order.append(slot)

    def _confirm(self, inf: dict, enabled: int, status: str) -> None:
        self._on_status(_status(
            ok=True, kind="confirmed", status=status, slot=int(inf["slot"]),
            slot_name=str(inf.get("slot_name") or ""), enabled=int(enabled),
            pending=None, result=int(proto_v1.AckResult.OK),
        ))

    def _begin_readback(self, inf: dict) -> None:
        self._hold = True
        self._hold_slot = int(inf["slot"])
        self._hold_name = str(inf.get("slot_name") or "")
        self._on_status(_status(
            ok=False, kind="readback", status="unconfirmed", slot=int(inf["slot"]),
            slot_name=self._hold_name, enabled=int(inf["enabled"]),
            pending=int(inf["enabled"]), reason="ambiguous", result=None,
        ))

    def _fail_one(self, inf: dict, reason: str, result: Optional[int]) -> None:
        slot = int(inf.get("slot") or -1)
        cur = self._desired.get(slot)
        if cur is not None and int(cur.get("generation") or -1) == int(inf.get("generation") or -2):
            self._desired.pop(slot, None)
            self._drop_order(slot)
        self._busy.pop(slot, None)
        self._emit_reject(inf, reason, result)

    def _fail_layout(self, inf: dict) -> None:
        self.reset()
        self._on_status(_status(
            ok=False, kind="stale_layout", status="stale_layout", slot=int(inf["slot"]),
            slot_name=str(inf.get("slot_name") or ""), enabled=int(inf["enabled"]),
            reason="stale_layout", result=int(proto_v1.AckResult.STALE_LAYOUT),
        ))

    def _emit_reject(self, inf: dict, reason: str, result: Optional[int]) -> None:
        self._on_status(_status(
            ok=False, kind="rejected", status="rejected", slot=int(inf["slot"]),
            slot_name=str(inf.get("slot_name") or ""), enabled=int(inf.get("enabled") or 0),
            reason=reason, result=result,
        ))

    def _drop_order(self, slot: int) -> None:
        if slot in self._order:
            self._order.remove(slot)