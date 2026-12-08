"""Connection session for DFE protocol v1.0: PING -> PROTOCOL_INFO -> DEVICE_INFO -> SESSION_OPEN.

§1.1 of ``DFE_proto`` ``docs/PROTOCOL.md`` (tag ``v1.0.0-rc1``) puts the steps in
a fixed order: PING, GET_PROTOCOL_INFO, GET_DEVICE_INFO, then SESSION_OPEN "only
if it is announced", and only after that the DSP capability/model read that
:mod:`model_session` already does.

This module is that prefix and nothing else. Like :mod:`model_session` it is a
pure state machine: it never opens a port, never starts a thread and never reads
a clock of its own. The serial owner feeds it frames, calls ``tick`` with the
time and passes a ``send`` callable, so "only the serial thread writes to the
port" stays true.

What the session guarantees:

* **Nothing here can kill the reader thread.** Every decode goes through the
  bounds-checked parsers of :mod:`proto_v1`; every failure becomes a counted
  error, a retry or a bounded restart, never an exception out of ``on_frame``.
* **One PONG does not prove DFE** (§1.2). The link is only "DFE v1.0" after a
  PROTOCOL_INFO with ``major == 1``; a PONG with another protocol version ends
  the probe politely instead of continuing to ask.
* **The session feature is announced, not assumed** (§2.2, bit 0). Without it the
  implicit session of §2.1 is the whole story and the link is ready right after
  DEVICE_INFO.
* **A refused SESSION_OPEN is not fatal.** §2.1 always provides the implicit
  session, so ``UNSUPPORTED``/``FAILED`` degrades to it and is reported, while a
  lost answer is retried like any other request.
* **BOOTED does not have to arrive first** (§2.1). The host starts at once and
  treats BOOTED as "the module restarted, forget the numbers".
* **The heartbeat is honoured** (§2.2): with ``heartbeat_s > 0`` a PING goes out
  every interval, because three missed intervals close the session on the module.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Callable, Optional

import proto_v1

log = logging.getLogger(__name__)

#: §4.2: the host waits 500 ms for an answer and makes at most two retries, with
#: the same ``seq`` and the same content — the module dedupes a repeat by that
#: triple, so a retry with a fresh ``seq`` would be a *new* command to it.
REQUEST_TIMEOUT_S = 0.50
#: One send plus two retries (§4.2).
MAX_ATTEMPTS = 3
#: ACK BUSY is "not ready yet" (§15), not "unsupported": wait, then retry.
BUSY_WAIT_S = 0.15
BUSY_RETRIES = 6
#: Bounded restarts of the whole handshake.
MAX_RESTARTS = 3

#: Phases. ``DONE`` and ``FAILED`` are terminal until the next connect/BOOTED.
IDLE = "idle"
PING = "ping"
PROTOCOL_INFO = "protocol_info"
DEVICE_INFO = "device_info"
SESSION_OPEN = "session_open"
DONE = "done"
FAILED = "failed"

_PHASE_REPLY = {
    PING: proto_v1.MSG_PONG,
    PROTOCOL_INFO: proto_v1.MSG_PROTOCOL_INFO,
    DEVICE_INFO: proto_v1.MSG_DEVICE_INFO,
    SESSION_OPEN: proto_v1.MSG_SESSION_INFO,
}

_PHASE_REQUEST = {
    PING: (proto_v1.MSG_PING, "PING", proto_v1.encode_ping),
    PROTOCOL_INFO: (
        proto_v1.MSG_GET_PROTOCOL_INFO,
        "GET_PROTOCOL_INFO",
        proto_v1.encode_get_protocol_info,
    ),
    DEVICE_INFO: (
        proto_v1.MSG_GET_DEVICE_INFO,
        "GET_DEVICE_INFO",
        proto_v1.encode_get_device_info,
    ),
}


@dataclass(frozen=True)
class Link:
    """What the handshake established about one connection."""

    pong: proto_v1.Pong
    info: proto_v1.ProtocolInfo
    device: proto_v1.DeviceInfo
    session: Optional[proto_v1.SessionInfo] = None

    @property
    def implicit_session(self) -> bool:
        """§2.1: true when the module has no explicit session (§2.2 bit 0)."""
        return self.session is None

    @property
    def session_id(self) -> int:
        """The session this channel works in: explicit if granted, else implicit."""
        if self.session is not None:
            return self.session.session_id
        return self.info.session_id

    @property
    def granted_role(self) -> int:
        """§2.1: the implicit session has control rights; an explicit one says so."""
        if self.session is not None:
            return self.session.granted_role
        return proto_v1.ROLE_CONTROLLER

    @property
    def can_write(self) -> bool:
        """§2.2: Observer may read and receive meters, nothing else."""
        return self.granted_role >= proto_v1.ROLE_CONTROLLER

    @property
    def heartbeat_s(self) -> int:
        return 0 if self.session is None else self.session.heartbeat_s


@dataclass
class Stats:
    """Counters a test (and a support log) can read without touching internals."""

    passes_started: int = 0
    passes_ok: int = 0
    restarts: int = 0
    timeouts: int = 0
    busy: int = 0
    bad_frames: int = 0
    unsupported: int = 0
    heartbeats: int = 0


class ConnectionSession:
    """PING -> PROTOCOL_INFO -> DEVICE_INFO -> SESSION_OPEN, with retries and a heartbeat."""

    def __init__(
        self,
        send: Callable[[int, bytes, bool, Optional[int]], Optional[int]],
        *,
        clock: Callable[[], float],
        client_id: bytes,
        name: str = "SB16remote",
        version: str = "0.1",
        requested_role: int = proto_v1.ROLE_CONTROLLER,
        on_link: Optional[Callable[[Link], None]] = None,
        request_timeout_s: float = REQUEST_TIMEOUT_S,
    ) -> None:
        self._send = send
        self._clock = clock
        self._on_link = on_link
        self._timeout = float(request_timeout_s)

        # A bad client_id/name/version is a programming mistake, not a wire event:
        # build the payload once, here, so the encoder's ValueError surfaces at
        # construction time instead of from the serial thread.
        self._open_payload = proto_v1.encode_session_open(
            client_id, requested_role, name, version
        )

        self.phase = IDLE
        self.link: Optional[Link] = None
        self.stats = Stats()

        self._pong: Optional[proto_v1.Pong] = None
        self._info: Optional[proto_v1.ProtocolInfo] = None
        self._device: Optional[proto_v1.DeviceInfo] = None
        self._session: Optional[proto_v1.SessionInfo] = None

        self._restarts = 0
        self._attempts = 0
        self._busy_left = 0
        self._waiting_seq: Optional[int] = None
        self._deadline = 0.0
        self._pending_send = False
        self._send_at = 0.0
        self._payload = b""

        # Keepalive (§2.2). Armed only for an explicit session with heartbeat_s > 0.
        self._heartbeat_at = 0.0
        self._heartbeat_seq: Optional[int] = None

    # ---- lifecycle -------------------------------------------------------

    def start(self, now: float) -> None:
        """Begin a handshake (port opened). The first request goes out from ``tick``."""
        self._restarts = 0
        self.stats.passes_started += 1
        self._reset_state()
        self._enter(PING, now)

    def reset(self, now: float, reason: str = "") -> None:
        """The module restarted (BOOTED) or the port reconnected: start over."""
        if reason:
            log.debug("connection session reset: %s", reason)
        self.start(now)

    def stop(self) -> None:
        """Port closed: forget everything, send nothing."""
        self._waiting_seq = None
        self._deadline = 0.0
        self._pending_send = False
        self._send_at = 0.0
        self._heartbeat_seq = None
        self.phase = IDLE
        self.link = None
        self._reset_state()

    @property
    def done(self) -> bool:
        return self.phase == DONE

    def _reset_state(self) -> None:
        self._pong = None
        self._info = None
        self._device = None
        self._session = None
        self._busy_left = 0
        self._heartbeat_at = 0.0

    # ---- tick ------------------------------------------------------------

    def tick(self, now: float) -> None:
        """Timers: send a queued request, retry a lost one, keep the session alive."""
        if self.phase == DONE:
            # The handshake is over; the only timer left is the keepalive (§2.2).
            self._tick_heartbeat(now)
            return
        if self.phase in (IDLE, FAILED):
            return
        if now < self._send_at:
            # A BUSY answer queued the retry for later; nothing before that.
            return
        if self._pending_send:
            self._do_send(now)
            return
        if now < self._deadline:
            self._tick_heartbeat(now)
            return

        self.stats.timeouts += 1
        self._attempts += 1
        if self._attempts >= MAX_ATTEMPTS:
            self._phase_failed(f"{self.phase} unanswered after {self._attempts} tries")
            return
        log.debug(
            "connection session: %s timed out, retry %d/%d",
            self.phase,
            self._attempts,
            MAX_ATTEMPTS - 1,
        )
        self._do_send(now, retry=True)

    def _tick_heartbeat(self, now: float) -> None:
        """§2.2: any frame counts as activity; PING is the cheapest one."""
        if self._heartbeat_at <= 0.0 or now < self._heartbeat_at:
            return
        seq = self._send(
            proto_v1.MSG_PING, proto_v1.encode_ping(), False, None
        )
        self._heartbeat_seq = seq
        self._heartbeat_at = now + float(self.link.heartbeat_s) if self.link else 0.0
        self.stats.heartbeats += 1

    # ---- frames ----------------------------------------------------------

    def on_frame(self, f: proto_v1.Frame, now: float) -> bool:
        """Handle one frame. Returns True when the session consumed it.

        Never raises: a malformed or unexpected frame is counted and dropped.
        """
        if self.phase in (IDLE, DONE, FAILED):
            return False

        if f.flags & proto_v1.FLAG_IS_ACK:
            return self._on_ack(f, now)

        expected = _PHASE_REPLY.get(self.phase)
        if f.type != expected:
            if f.type in (proto_v1.MSG_PONG, proto_v1.MSG_PROTOCOL_INFO,
                          proto_v1.MSG_DEVICE_INFO, proto_v1.MSG_SESSION_INFO):
                # A late reply from an earlier request of this same handshake.
                log.debug("connection session: late %s in phase %s",
                          hex(f.type), self.phase)
            return False

        try:
            if self.phase == PING:
                self._on_pong(proto_v1.decode_pong(f.payload), now)
            elif self.phase == PROTOCOL_INFO:
                self._on_protocol_info(proto_v1.decode_protocol_info(f.payload), now)
            elif self.phase == DEVICE_INFO:
                self._on_device_info(proto_v1.decode_device_info(f.payload), now)
            else:
                self._on_session_info(proto_v1.decode_session_info(f.payload), now)
        except proto_v1.ProtoDecodeError as exc:
            self.stats.bad_frames += 1
            self._restart(f"malformed {self.phase} reply: {exc}", now)
        except Exception:  # pragma: no cover - belt and braces for the reader thread
            self.stats.bad_frames += 1
            log.exception("connection session: unexpected error, restarting")
            self._restart("unexpected error", now)
        return True

    def _on_ack(self, f: proto_v1.Frame, now: float) -> bool:
        try:
            ack = proto_v1.decode_ack(f.payload)
        except proto_v1.ProtoDecodeError:
            self.stats.bad_frames += 1
            return True

        if self._waiting_seq is None or ack.seq != self._waiting_seq:
            return False

        if ack.result == proto_v1.AckResult.OK:
            # SESSION_OPEN: the answer itself is SESSION_INFO; keep waiting.
            return True
        if ack.result == proto_v1.AckResult.BUSY:
            self.stats.busy += 1
            if self._busy_left <= 0:
                self._busy_left = BUSY_RETRIES
            self._busy_left -= 1
            if self._busy_left <= 0:
                self._phase_failed("still BUSY after the wait budget")
                return True
            self._waiting_seq = None
            self._pending_send = True
            self._send_at = now + BUSY_WAIT_S
            self._deadline = now + BUSY_WAIT_S + self._timeout
            return True
        if self.phase == SESSION_OPEN and ack.result in (
            proto_v1.AckResult.UNSUPPORTED,
            proto_v1.AckResult.FAILED,
        ):
            # The module announced bit 0 but refuses the session: §2.1 still gives
            # this channel an implicit one, so the link works, just narrower.
            self.stats.unsupported += 1
            log.info(
                "connection session: SESSION_OPEN answered %s, falling back to the "
                "implicit session",
                ack.result,
            )
            self._finish()
            return True
        self._restart(f"SESSION_OPEN answered {ack.result}", now)
        return True

    def _on_pong(self, pong: proto_v1.Pong, now: float) -> None:
        self._pong = pong
        if not pong.is_v1:
            # §1.2: another protocol answers the same PING. Not an error, but this
            # host has nothing to say to it beyond v0 — stop asking.
            log.info(
                "connection session: PONG says protocol %d, not %d; this is not a "
                "DFE v1.0 module",
                pong.protocol,
                proto_v1.DSP_PROTO_VERSION_V1,
            )
            self._phase_failed("no DFE v1.0 (PONG protocol mismatch)")
            return
        self._enter(PROTOCOL_INFO, now)

    def _on_protocol_info(self, info: proto_v1.ProtocolInfo, now: float) -> None:
        if not info.is_v1:
            self._phase_failed(f"PROTOCOL_INFO major {info.major}, expected 1")
            return
        self._info = info
        self._enter(DEVICE_INFO, now)

    def _on_device_info(self, device: proto_v1.DeviceInfo, now: float) -> None:
        self._device = device
        if self._info is not None and self._info.has(proto_v1.PROTO_FEAT_SESSION):
            self._enter(SESSION_OPEN, now)
            return
        # §2.2: no bit 0 — the implicit session of §2.1 is the whole story.
        self._finish()

    def _on_session_info(self, session: proto_v1.SessionInfo, now: float) -> None:
        self._session = session
        self._finish()

    # ---- pass plumbing ---------------------------------------------------

    def _enter(self, phase: str, now: float) -> None:
        """Switch phase and queue the request; ``tick`` sends it."""
        self.phase = phase
        self._attempts = 0
        self._busy_left = 0
        self._waiting_seq = None
        if phase == SESSION_OPEN:
            self._payload = self._open_payload
        else:
            self._payload = _PHASE_REQUEST[phase][2]()
        self._pending_send = True
        self._send_at = now
        self._deadline = now + self._timeout

    def _do_send(self, now: float, *, retry: bool = False) -> None:
        if self.phase == SESSION_OPEN:
            msg_type = proto_v1.MSG_SESSION_OPEN
        else:
            msg_type = _PHASE_REQUEST[self.phase][0]
        self._pending_send = False
        self._send_at = 0.0
        # §4.2: a retry repeats the same ``seq`` and content, because that triple
        # is how the module recognises a repeat instead of a new command.
        seq = self._waiting_seq if retry else None
        sent = self._send(msg_type, self._payload, True, seq)
        if sent is not None:
            self._waiting_seq = sent
        self._deadline = now + self._timeout
        if sent is None:
            # The port refused the write; the retry timer will try again.
            self._deadline = now

    def _finish(self) -> None:
        if self._pong is None or self._info is None or self._device is None:
            self._phase_failed("handshake finished with a gap in its answers")
            return
        self.phase = DONE
        self._waiting_seq = None
        self.link = Link(
            pong=self._pong,
            info=self._info,
            device=self._device,
            session=self._session,
        )
        self.stats.passes_ok += 1
        log.info(
            "protocol v1.0 link: %s %s fw %s, session %d (%s), heartbeat %d s",
            self._device.name,
            self._device.model or "-",
            self._device.fw_version,
            self.link.session_id,
            "explicit" if self._session is not None else "implicit",
            self.link.heartbeat_s,
        )
        self._arm_heartbeat(self._clock())
        if self._on_link is not None:
            try:
                self._on_link(self.link)
            except Exception:
                log.exception("connection session: on_link callback failed")

    def _arm_heartbeat(self, now: float) -> None:
        link = self.link
        if link is None or link.heartbeat_s <= 0:
            self._heartbeat_at = 0.0
            return
        self._heartbeat_at = now + float(link.heartbeat_s)

    def _phase_failed(self, reason: str) -> None:
        self.phase = FAILED
        self._waiting_seq = None
        self._heartbeat_at = 0.0
        log.info("connection session: %s", reason)

    def _restart(self, reason: str, now: float) -> None:
        """Drop the partial handshake and start over, bounded."""
        self._restarts += 1
        self.stats.restarts += 1
        log.warning(
            "connection session restart %d/%d: %s", self._restarts, MAX_RESTARTS, reason
        )
        if self._restarts > MAX_RESTARTS:
            self._phase_failed(f"gave up after {self._restarts} restarts")
            return
        self._reset_state()
        self._enter(PING, now)


# ---- §27 volume owner ------------------------------------------------------


@dataclass(frozen=True)
class VolumeOwner:
    """The owner triple of §27 as the pult needs it."""

    owner: int
    state_revision: int
    origin_session_id: int

    @property
    def name(self) -> str:
        return {
            proto_v1.OWNER_SHARED: "shared",
            proto_v1.OWNER_MODULE: "module",
            proto_v1.OWNER_HOST: "host",
        }.get(self.owner, f"owner {self.owner}")

    @property
    def host_may_write(self) -> bool:
        """§27: with ``owner = 1`` a volume write from the host is UNAUTHORIZED."""
        return self.owner != proto_v1.OWNER_MODULE


def volume_owner_from_state(state: proto_v1.VolumeState) -> VolumeOwner:
    """The owner as DSP_VOLUME reports it; every volume frame carries it (§17)."""
    return VolumeOwner(
        owner=state.owner,
        state_revision=state.state_revision,
        origin_session_id=state.origin_session_id,
    )


def decode_volume_owner_reply(payload: bytes) -> VolumeOwner:
    """``VOLUME_OWNER`` is answered with DSP_VOLUME (§27), not a separate message."""
    return volume_owner_from_state(proto_v1.decode_volume_state(payload))
