"""PULT-6: §16 BYPASS write lifecycle on the host.

ACK alone is not truth: ``BYPASS_STATE`` is authoritative. One write in flight,
20 Hz cap, bounded BUSY, fail-closed readback — no replay after reset.
"""

from __future__ import annotations

from typing import Callable, Optional

import proto_v1

MIN_INTERVAL_S = 0.050
ACK_TIMEOUT_S = 0.500
MAX_RETRANSMISSIONS = 2
MAX_BUSY = 2
BYPASS_CONFIRM_S = 0.050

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


def rejection(*, role: int, can_write: bool) -> Optional[str]:
    if int(role) < proto_v1.ROLE_CONTROLLER or not can_write:
        return "unauthorized"
    return None


def strict_on(value: object) -> Optional[int]:
    """0 or 1 only. Booleans and any other number are not a bypass bit."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value not in (0, 1):
        return None
    return int(value)


def intent_on(intent: dict) -> Optional[int]:
    if "on" not in intent:
        return None
    return strict_on(intent["on"])


def _status(**fields) -> dict:
    out = {
        "ok": bool(fields.get("ok")),
        "kind": fields.get("kind", ""),
        "status": fields.get("status", ""),
        "on": fields.get("on"),
        "pending": fields.get("pending"),
        "transitioning": fields.get("transitioning"),
        "reason": fields.get("reason") or "",
        "result": fields.get("result"),
    }
    if fields.get("state_revision") is not None:
        out["state_revision"] = int(fields["state_revision"])
    if fields.get("session_id") is not None:
        out["session_id"] = int(fields["session_id"])
    if fields.get("boot_id") is not None:
        out["boot_id"] = int(fields["boot_id"])
    return out


class BypassCoalescer:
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
        self._desired: Optional[dict] = None
        self._inflight: Optional[dict] = None
        self._awaiting: Optional[dict] = None
        self._hold = False
        self._hold_on: Optional[int] = None
        self._settling: Optional[dict] = None
        self._busy = 0
        self._last_send: Optional[float] = None

    def reset(self) -> None:
        self._desired = None
        self._inflight = None
        self._awaiting = None
        self._hold = False
        self._hold_on = None
        self._settling = None
        self._busy = 0
        self._last_send = None

    def offer(self, intent: dict) -> None:
        on = intent_on(intent)
        if on is None:
            return
        stored = {
            "on": on,
            "layout_fp": int(intent["layout_fp"]) & 0xFFFFFFFF,
            "epoch": int(intent.get("epoch") or 0),
            "session_id": int(intent.get("session_id") or 0),
            "boot_id": int(intent.get("boot_id") or 0),
            "state_revision": intent.get("state_revision"),
            "known": intent.get("known"),
        }
        if self._desired is None or int(self._desired["on"]) != on:
            self._busy = 0
        self._desired = stored

    @property
    def pending(self) -> int:
        n = 0
        if self._desired is not None:
            n += 1
        if self._inflight is not None:
            n += 1
        if self._awaiting is not None:
            n += 1
        return n

    @property
    def has_inflight(self) -> bool:
        return self._inflight is not None

    @property
    def holding_readback(self) -> bool:
        return self._hold

    def inflight_intent(self) -> Optional[dict]:
        if self._inflight is None:
            return None
        return dict(self._inflight)

    def note_ack(self, seq: int, result: int, now: float) -> bool:
        inf = self._inflight
        if inf is None or int(inf["seq"]) != (int(seq) & 0xFF):
            return False
        self._inflight = None
        code = int(result)
        if code == int(proto_v1.AckResult.OK):
            # ACK is not BYPASS_STATE. Same-value included: wait for the state
            # or a bounded readback. Never invent transitioning=0.
            self._busy = 0
            waiting = dict(inf)
            waiting["until"] = float(now) + BYPASS_CONFIRM_S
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

    def note_bypass_state(
        self, on: int, transitioning: int, now: float, *,
        state_revision: int = 0, local: bool = True,
    ) -> bool:
        del state_revision, now
        got = strict_on(on)
        trans = strict_on(transitioning)
        if got is None or trans is None or not local:
            return False
        waiting = self._awaiting
        if waiting is not None and got == int(waiting["on"]):
            self._awaiting = None
            if trans == 1:
                self._settling = dict(waiting)
                self._on_status(_status(
                    ok=True, kind="transitioning", status="transitioning",
                    on=got, pending=got, transitioning=1, reason="", result=None,
                ))
                return True
            self._settling = None
            self._confirm(waiting, got, 0, "confirmed")
            return True
        settling = self._settling
        if settling is not None and got == int(settling["on"]) and trans == 0:
            self._settling = None
            self._confirm(settling, got, 0, "confirmed")
            return True
        return False

    def note_readback(self, on: int, transitioning: int, now: float) -> None:
        del now
        if not self._hold:
            return
        got = strict_on(on)
        trans = strict_on(transitioning)
        self._hold = False
        want = self._hold_on
        self._hold_on = None
        if got is None or trans is None or want is None or got != int(want):
            self.fail_readback("unconfirmed")
            return
        if trans == 1:
            self._settling = {"on": got}
            self._on_status(_status(
                ok=True, kind="transitioning", status="transitioning",
                on=got, pending=got, transitioning=1, reason="", result=None,
            ))
            return
        self._settling = None
        self._on_status(_status(
            ok=True, kind="confirmed", status="readback", on=got,
            transitioning=0, pending=None, result=None,
        ))

    def fail_readback(self, reason: str) -> None:
        self._hold = False
        self._on_status(_status(
            ok=False, kind="unconfirmed", status="unconfirmed",
            on=None, transitioning=None,
            reason=reason or "unconfirmed", result=None, pending=None,
        ))
        self._desired = None
        self._inflight = None
        self._awaiting = None
        self._settling = None
        self._hold_on = None
        self._busy = 0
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
        if self._settling is not None:
            # A confirmed crossfade is not retried. A new target may still be sent.
            if self._desired is None or int(self._desired["on"]) == int(self._settling["on"]):
                return
            self._settling = None
        if self._awaiting is not None:
            if float(now) >= float(self._awaiting["until"]):
                waiting = self._awaiting
                self._awaiting = None
                self._begin_readback(waiting)
            return
        if self._inflight is not None:
            self._tick_inflight(self._inflight, float(now))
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
                self._fail_one(self._inflight, reason, None)
                return True
        if self._desired is not None:
            reason = self._context_reason(self._desired, context)
            if reason:
                self._desired = None
        return False

    def _send_next(self, now: float) -> None:
        if self._desired is None:
            return
        if self._last_send is not None and (now - self._last_send) < MIN_INTERVAL_S:
            return
        intent = self._desired
        gate = self._admit(intent)
        if gate:
            if gate != "defer":
                self._fail_one(intent, gate, None)
            return
        seq = self._send(intent)
        if seq is None:
            return
        self._desired = None
        sent = dict(intent)
        sent["seq"] = int(seq) & 0xFF
        sent["sent_at"] = now
        sent["tries"] = 0
        self._inflight = sent
        self._last_send = now
        self._on_status(_status(
            ok=True, kind="pending", status="pending",
            on=int(intent["on"]), pending=int(intent["on"]),
            transitioning=None, reason="", result=None,
            state_revision=intent.get("state_revision"),
            session_id=intent.get("session_id"),
            boot_id=intent.get("boot_id"),
        ))

    def _tick_inflight(self, inf: dict, now: float) -> None:
        # 0 is a real send time. ``or now`` would postpone the timeout forever.
        if "sent_at" not in inf or inf.get("sent_at") is None:
            started = float(now)
        else:
            started = float(inf["sent_at"])
        tries = int(inf.get("tries") or 0)
        if now - started < ACK_TIMEOUT_S:
            return
        if tries >= MAX_RETRANSMISSIONS:
            self._begin_readback(inf)
            return
        reason = self._retransmit()
        if reason == "defer":
            return
        if reason in (
            "unauthorized", "unsupported", "offline",
            "stale_session", "stale_boot", "stale_layout", "stale_epoch",
        ):
            self._fail_one(inf, reason, None)
            return
        if reason:
            self._begin_readback(inf)
            return
        inf["tries"] = tries + 1
        inf["sent_at"] = now

    def _begin_readback(self, inf: dict) -> None:
        self._inflight = None
        self._awaiting = None
        self._hold = True
        self._hold_on = strict_on(inf.get("on"))
        self._on_status(_status(
            ok=True, kind="readback", status="readback",
            on=int(inf["on"]), pending=int(inf["on"]),
            transitioning=None, reason="ambiguous", result=None,
        ))

    def _confirm(self, inf: dict, on: int, transitioning: int, status: str) -> None:
        self._on_status(_status(
            ok=True, kind="confirmed", status=status,
            on=int(on), pending=None,
            transitioning=int(transitioning), reason="", result=None,
            state_revision=inf.get("state_revision"),
            session_id=inf.get("session_id"),
            boot_id=inf.get("boot_id"),
        ))

    def _fail_one(self, inf: dict, reason: str, code: Optional[int]) -> None:
        if self._inflight is inf:
            self._inflight = None
        if self._desired is inf:
            self._desired = None
        self._on_status(_status(
            ok=False, kind="rejected", status="rejected",
            on=inf.get("on"), pending=None, transitioning=None,
            reason=reason, result=code,
        ))

    def _fail_layout(self, inf: dict) -> None:
        self._fail_one(inf, "stale_layout", int(proto_v1.AckResult.STALE_LAYOUT))

    def _on_busy(self, inf: dict) -> None:
        self._inflight = None
        self._busy += 1
        if self._busy >= MAX_BUSY:
            self._fail_one(inf, "busy", int(proto_v1.AckResult.BUSY))
            self._desired = None
            return
        self._desired = dict(inf)