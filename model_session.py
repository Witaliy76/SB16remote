"""Read-only model session for protocol v0.1: CAPS -> paged DESC -> paged STATE.

docs/PROTOCOL.md §3.2.1-3.2.4. The session is a pure state machine: it never
touches a port, a thread or a clock of its own. The serial owner feeds it
frames, ticks its timers and passes a ``send`` callable, so the rule "only the
serial thread writes to the port" stays intact.

What the session guarantees:

* **Nothing here can kill the reader thread.** Every parse goes through
  ``codec``'s bounds-checked parsers, and every ``ProtoDecodeError`` is caught
  and turned into a restart, a retry or a v0 fallback.
* **No assumed record count.** The next request uses
  ``next first_index = first_index + count``; 1 record per frame and 6 per frame
  are both legal (§3.2.3).
* **Every frame is checked against CAPS.** A ``layout_fp`` that does not match
  the one from ``DSP_CAPS`` drops the whole model and restarts from CAPS, with a
  bounded number of restarts.
* **A v0 module is left alone.** No v0.1 features, or no answer at all, and the
  session goes to ``V0`` and stays quiet until the next connection or BOOTED, so
  meters and volume behave exactly as before. The decision is made from
  ``feature_bits``, never from ``dsp_proto_version`` alone (§3.2.2).
* **A reconnect or BOOTED discards the whole model** — the numbering is only
  valid for one session (D-103, §3.2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Callable, Dict, List, Optional, Tuple

import codec
import proto_v1

log = logging.getLogger(__name__)


def _rev_newer(revision: int, than: int) -> bool:
    """True when ``revision`` is strictly newer than ``than`` (u32, §3.2)."""
    rev = int(revision) & 0xFFFFFFFF
    base = int(than) & 0xFFFFFFFF
    if rev == base:
        return False
    return ((rev - base) & 0xFFFFFFFF) < 0x80000000


def _caps_from_v1(caps: proto_v1.Caps) -> codec.Caps:
    return codec.Caps(
        dsp_proto_version=caps.dsp_proto_version,
        layout_fp=caps.layout_fp,
        param_count=caps.param_count,
        slot_count=caps.slot_count,
        feature_bits=caps.feature_bits,
        max_rate_hz=caps.max_rate_hz,
        slot_bits_mask=caps.slot_bits_mask,
        name=caps.name,
        core_version=caps.core_version,
        fw_version=caps.fw_version,
    )


def _param_from_v1(rec: proto_v1.ParamDesc) -> codec.ParamDesc:
    return codec.ParamDesc(
        index=rec.index,
        slot=rec.slot,
        type=rec.type,
        scale=rec.scale,
        flags=rec.flags,
        value_size=rec.value_size,
        min=rec.min,
        max=rec.max,
        default=rec.default,
        step=rec.step,
        smooth_ms=rec.smooth_ms,
        param_id=rec.param_id,
        group=rec.group,
        enum_items=rec.enum_items,
        label=rec.label,
        unit=rec.unit,
        ui_widget=rec.ui_widget,
        ui_flags=int(rec.ui_flags),
        precision=rec.precision,
    )


def _desc_from_v1(frame: proto_v1.DescFrame) -> codec.DescFrame:
    return codec.DescFrame(
        first_index=frame.first_index,
        count=frame.count,
        params_left=frame.params_left,
        layout_fp=frame.layout_fp,
        records=tuple(_param_from_v1(r) for r in frame.records),
        name=frame.name,
        core_version=frame.core_version,
        fw_version=frame.fw_version,
    )


def _state_from_v1(frame: proto_v1.StateFrame) -> codec.StateFrame:
    return codec.StateFrame(
        first_index=frame.first_index,
        count=frame.count,
        params_left=frame.params_left,
        layout_fp=frame.layout_fp,
        values=frame.values,
    )

# One request may take this long before it is retried. Generous: the module
# answers inside its serial task, and a DESC page is one frame.
REQUEST_TIMEOUT_S = 0.30
# How many times one request is retried before the phase is declared failed.
REQUEST_RETRIES = 3
# ACK BUSY means "not ready yet" (§3.2.5), not "unsupported": wait and retry.
BUSY_WAIT_S = 0.15
BUSY_RETRIES = 6
# Bounded restarts of the whole CAPS -> DESC -> STATE pass.
MAX_RESTARTS = 3
# Hard cap on frames in one pass. A frame carries at least one parameter, so
# param_count + a small margin is always enough; the cap only stops a runaway
# module from looping forever.
MAX_FRAMES_PER_PASS = 600
# DESC/STATE pages asked with max_count = 0: "as many as fit" (§3.2.3 decision 3).
PAGE_MAX_COUNT = 0

# Phases of the pass. ``V0`` and ``FAILED`` are terminal until the next
# connection / BOOTED.
IDLE = "idle"
CAPS = "caps"
DESC = "desc"
STATE = "state"
READY = "ready"
V0 = "v0"
FAILED = "failed"

_PHASE_REPLY = {
    CAPS: codec.MSG_DSP_CAPS,
    DESC: codec.MSG_DSP_DESC,
    STATE: codec.MSG_DSP_STATE,
}
_PHASE_REQUEST = {
    CAPS: (codec.MSG_DSP_GET_CAPS, "DSP_GET_CAPS"),
    DESC: (codec.MSG_DSP_GET_DESC, "DSP_GET_DESC"),
    STATE: (codec.MSG_DSP_GET_STATE, "DSP_GET_STATE"),
}


@dataclass(frozen=True)
class Model:
    """A complete, internally consistent v0.1 model of one session."""

    caps: codec.Caps
    params: Tuple[codec.ParamDesc, ...]
    values: Tuple[float, ...]
    epoch: int
    state_revision: Optional[int] = None

    def by_id(self) -> Dict[str, codec.ParamDesc]:
        return {p.param_id: p for p in self.params}

    def value(self, index: int) -> Optional[float]:
        if 0 <= index < len(self.values):
            return self.values[index]
        return None

    @property
    def param_count(self) -> int:
        return len(self.params)

    @property
    def layout_fp(self) -> int:
        return self.caps.layout_fp


@dataclass
class Stats:
    """Counters a test (and a support log) can read without touching internals."""

    passes_started: int = 0
    passes_ok: int = 0
    restarts: int = 0
    timeouts: int = 0
    busy: int = 0
    bad_frames: int = 0
    stale_frames: int = 0
    layout_mismatch: int = 0
    unsupported: int = 0


class ModelSession:
    """CAPS -> paged DESC -> paged STATE, with retries, restarts and v0 fallback."""

    def __init__(
        self,
        send: Callable[[int, bytes, bool], Optional[int]],
        *,
        clock: Callable[[], float],
        on_model: Optional[Callable[[Model], None]] = None,
        request_timeout_s: float = REQUEST_TIMEOUT_S,
    ) -> None:
        self._send = send
        self._clock = clock
        self._on_model = on_model
        self._timeout = float(request_timeout_s)

        self.phase = IDLE
        self.model: Optional[Model] = None
        self.stats = Stats()

        # Everything below is per pass; _reset_pass() clears it.
        self._epoch = 0
        self._caps: Optional[codec.Caps] = None
        #: Last ``DSP_CAPS`` of the current pass, even when the module stays on v0.
        self._advertised_caps: Optional[codec.Caps] = None
        self._params: List[codec.ParamDesc] = []
        self._values: List[float] = []
        self._next_index = 0
        self._frames = 0
        self._restarts = 0
        self._attempts = 0
        self._busy_left = 0
        self._waiting_seq: Optional[int] = None
        self._deadline = 0.0
        self._pending_send = False
        self._send_at = 0.0
        self._payload = b""
        self._pong_proto: Optional[int] = None
        self._logged = False
        self._wire_v1 = False
        self._state_revision: Optional[int] = None
        # index -> (value, revision, source) seen while this pass is open.
        # ``source`` is "page" or "param". A later page must not wipe a PARAM
        # whose revision is already at least as new (§3.2).
        self._live: Dict[int, Tuple[float, int, str]] = {}

    # ---- lifecycle -------------------------------------------------------

    def start(self, now: float) -> None:
        """Begin a pass (port opened, or the user asked for a fresh read).

        Safe to call from any thread: the first request goes out from ``tick``,
        which the serial owner calls, so only the serial thread ever writes.
        """
        self._restarts = 0
        self._logged = False
        self._begin_pass(now)

    def reset(self, now: float, reason: str = "") -> None:
        """Discard everything and start over from CAPS.

        Called on BOOTED and on reconnect: parameter numbers are only valid for
        one session (D-103), so nothing from the old one may survive. Like
        ``start``, this only arms the pass; the request is sent from ``tick``.
        """
        self._epoch += 1
        self._pong_proto = None
        self._logged = False
        if reason:
            log.debug("model session reset: %s", reason)
        self._begin_pass(now)

    def stop(self) -> None:
        """Port closed: forget the model, do not send anything."""
        self._epoch += 1
        self._caps = None
        self._advertised_caps = None
        self._params = []
        self._values = []
        self._waiting_seq = None
        self._deadline = 0.0
        self._pending_send = False
        self._send_at = 0.0
        # The PONG version belonged to the connection that just closed.
        self._pong_proto = None
        self._wire_v1 = False
        self._state_revision = None
        self._live = {}
        self.phase = IDLE
        self.model = None

    def note_pong(self, proto: int) -> None:
        """Remember the PONG protocol version.

        Only used to shorten the probe on a module that already says v0: the
        decision itself is still taken from ``DSP_CAPS.feature_bits`` (§3.2.2),
        because a v0.1 build may legitimately report version 1 with bits cleared.
        """
        self._pong_proto = int(proto)

    # ---- tick ------------------------------------------------------------

    def tick(self, now: float) -> None:
        """Timers: send a queued request, retry a lost one, give up a phase."""
        if self.phase in (IDLE, READY, V0, FAILED):
            return
        if now < self._send_at:
            # A BUSY answer queued a request for later; nothing before that.
            return
        if self._pending_send:
            # Requests are queued by start/reset/on_frame and always go out from
            # here, so the session itself never writes from a caller's thread.
            self._do_send(now)
            return
        if now < self._deadline:
            return

        self.stats.timeouts += 1
        self._attempts += 1
        limit = self._attempt_limit()
        if self._attempts >= limit:
            self._phase_failed(now, f"{self.phase} unanswered after {self._attempts} tries")
            return
        log.debug("model session: %s timed out, retry %d/%d", self.phase,
                  self._attempts, limit)
        self._do_send(now)

    def _attempt_limit(self) -> int:
        # A module that already answered PONG with v0 is very likely v0 for the
        # model messages too: probe once instead of three times, so today's
        # firmware sees one unanswered GET_CAPS per connection, not three.
        if self.phase == CAPS and self._pong_proto is not None and self._pong_proto < 1:
            return 1
        return REQUEST_RETRIES

    # ---- frames ----------------------------------------------------------

    def on_frame(self, f: codec.Frame, now: float) -> bool:
        """Handle one frame. Returns True when the session consumed it.

        Never raises: a malformed frame becomes a counted error and a restart.
        """
        if self.phase in (IDLE, READY, V0, FAILED):
            return False

        if f.flags & codec.FLAG_IS_ACK:
            return self._on_ack(f, now)

        if f.type == proto_v1.MSG_PARAM and self.phase in (DESC, STATE):
            self._on_param_during_read(f, now)
            return True

        expected = _PHASE_REPLY.get(self.phase)
        if f.type != expected:
            # A model message for another phase is a late reply from an earlier
            # request of THIS session; anything else is not ours at all.
            if f.type in (codec.MSG_DSP_CAPS, codec.MSG_DSP_DESC, codec.MSG_DSP_STATE):
                self.stats.stale_frames += 1
                log.debug("model session: stale %s frame in phase %s",
                          hex(f.type), self.phase)
                return True
            return False

        try:
            if self.phase == CAPS:
                version = f.payload[0] if f.payload else 0
                if version == proto_v1.DSP_PROTO_VERSION_V1:
                    self._wire_v1 = True
                    caps = _caps_from_v1(proto_v1.decode_caps(f.payload))
                else:
                    self._wire_v1 = False
                    caps = codec.parse_caps(f.payload)
                self._on_caps(caps, now)
            elif self.phase == DESC:
                if self._wire_v1:
                    desc = _desc_from_v1(proto_v1.decode_desc(f.payload))
                else:
                    desc = codec.parse_desc(f.payload)
                self._on_desc(desc, now)
            else:
                if self._wire_v1:
                    raw = proto_v1.decode_state(f.payload)
                    state = _state_from_v1(raw)
                    self._on_state(state, now, state_revision=raw.state_revision)
                else:
                    state = codec.parse_state(f.payload)
                    self._on_state(state, now)
        except codec.ProtoDecodeError as exc:
            self.stats.bad_frames += 1
            self._restart(now, f"malformed {self.phase} reply: {exc}")
        except Exception:  # pragma: no cover - belt and braces for the reader thread
            self.stats.bad_frames += 1
            log.exception("model session: unexpected error, restarting")
            self._restart(now, "unexpected error")
        return True

    def _on_ack(self, f: codec.Frame, now: float) -> bool:
        ack = codec.unpack_ack(f.payload)
        if ack is None:
            self.stats.bad_frames += 1
            return True
        for_seq, result = ack
        # An ACK for a request of another phase (or another session) is not ours:
        # return False so the transport keeps handling its own ACKs.
        if self._waiting_seq is None or for_seq != self._waiting_seq:
            return False

        if result == codec.ACK_OK:
            # The message itself carries the answer; keep waiting for it.
            return True
        if result == codec.ACK_BUSY:
            # §3.2.5: "модуль ещё не прочитал описание; повторить позже".
            # Wait, then retry the same request; BUSY is not "unsupported".
            self.stats.busy += 1
            if self._busy_left <= 0:
                self._busy_left = BUSY_RETRIES
            self._busy_left -= 1
            if self._busy_left <= 0:
                # Budget of waits exhausted: treat it like any other failure.
                self._phase_failed(now, "still BUSY after the wait budget")
                return True
            self._waiting_seq = None
            self._pending_send = True
            self._send_at = now + BUSY_WAIT_S
            self._deadline = now + BUSY_WAIT_S + self._timeout
            return True
        if result in (codec.ACK_UNSUPPORTED, codec.ACK_FAILED):
            self.stats.unsupported += 1
            self.phase = V0
            self._waiting_seq = None
            self.model = None
            log.info(
                "model session: %s answered %s, staying on the v0 layout",
                self.phase, codec.ACK_NAMES.get(result, str(result)),
            )
            return True
        # BAD_ARG on a request we built ourselves: a firmware/host disagreement.
        self._restart(now, f"{self.phase} answered {codec.ACK_NAMES.get(result, result)}")
        return True

    @property
    def advertised_caps(self) -> Optional[codec.Caps]:
        """``DSP_CAPS`` seen this pass (§6.1), including a v0-layout decision."""
        return self._advertised_caps

    def _on_caps(self, caps: codec.Caps, now: float) -> None:
        self._advertised_caps = caps
        if not caps.is_v01:
            # §3.2.2: the gate is feature_bits, not dsp_proto_version. A module
            # without them keeps working exactly as in v0.
            self.phase = V0
            self._caps = None
            log.info(
                "model session: module has no v0.1 model (proto=%d, features=0x%08X), "
                "v0 layout stays",
                caps.dsp_proto_version,
                caps.feature_bits,
            )
            return

        # No "did the fingerprint move?" check is needed here: any CAPS that
        # arrives while a list is being read is a late reply, and on_frame
        # ignores it as stale. The layout is therefore compared where it can
        # actually disagree — on every DESC/STATE frame, in _check_frame.
        self._caps = caps
        self._params = []
        self._values = []
        self._live = {}
        self._next_index = 0
        self._frames = 0
        self._enter(DESC, now, first_index=0)

    def _on_desc(self, frame: codec.DescFrame, now: float) -> None:
        if not self._check_frame(now, frame.first_index, frame.count, frame.params_left,
                                 frame.layout_fp, "DESC"):
            return

        expected_index = self._next_index
        for offset, rec in enumerate(frame.records):
            want = (expected_index + offset) & 0xFFFF
            if rec.index != want:
                self._restart(
                    now,
                    f"DESC record {offset} has index {rec.index}, expected {want}",
                )
                return
            self._params.append(rec)

        # §3.2.3: the next request is first_index + count, never an assumption
        # about how many records a frame holds.
        self._next_index = expected_index + frame.count
        self._frames += 1

        if frame.params_left == 0:
            if len(self._params) != self._caps.param_count:
                self._restart(
                    now,
                    f"DESC finished with {len(self._params)} of "
                    f"{self._caps.param_count} parameters",
                )
                return
            self._next_index = 0
            self._frames = 0
            self._enter(STATE, now, first_index=0)
            return

        if self._frames >= MAX_FRAMES_PER_PASS:
            self._restart(now, "DESC did not finish within the frame budget")
            return
        self._enter(DESC, now, first_index=self._next_index)

    def _on_state(
        self,
        frame: codec.StateFrame,
        now: float,
        *,
        state_revision: Optional[int] = None,
    ) -> None:
        if not self._check_frame(now, frame.first_index, frame.count, frame.params_left,
                                 frame.layout_fp, "STATE"):
            return

        # §3.2: a host must not throw the read away because the revision moved
        # between pages. Pages and PARAM events are applied in receive order.
        # A page does not overwrite a PARAM that is already at least as new.
        rev = int(state_revision) if state_revision is not None else None
        if self._wire_v1 and rev is not None:
            self._note_revision(rev)
        for offset, raw in enumerate(frame.values):
            index = (self._next_index + offset) & 0xFFFF
            if self._wire_v1 and rev is not None:
                stored = self._remember(index, float(raw), rev, "page")
            else:
                stored = float(raw)
            self._values.append(stored)
        self._next_index = (self._next_index + frame.count) & 0xFFFF
        self._frames += 1

        if frame.params_left == 0:
            if len(self._values) != self._caps.param_count:
                self._restart(
                    now,
                    f"STATE finished with {len(self._values)} of "
                    f"{self._caps.param_count} values",
                )
                return
            self._finish(now)
            return

        if self._frames >= MAX_FRAMES_PER_PASS:
            self._restart(now, "STATE did not finish within the frame budget")
            return
        self._enter(STATE, now, first_index=self._next_index)

    def _check_frame(
        self,
        now: float,
        first_index: int,
        count: int,
        params_left: int,
        layout_fp: int,
        what: str,
    ) -> bool:
        """Common checks for one DESC/STATE page. False means "not usable"."""
        assert self._caps is not None
        if layout_fp != self._caps.layout_fp:
            self.stats.layout_mismatch += 1
            self._restart(
                now,
                f"{what} layout_fp 0x{layout_fp:08X} != CAPS 0x{self._caps.layout_fp:08X}",
            )
            return False
        if first_index != self._next_index:
            # Not the page we asked for: a late reply from an earlier request of
            # this session. Ignore it and keep waiting for the right page.
            self.stats.stale_frames += 1
            self._deadline = now + self._timeout
            return False
        if count == 0:
            if params_left != 0:
                self._restart(now, f"{what} sent count 0 with params_left {params_left}")
            else:
                self._restart(
                    now,
                    f"{what} sent an empty page but {self._caps.param_count} "
                    "parameters are announced",
                )
            return False
        if count + first_index > self._caps.param_count:
            self._restart(
                now,
                f"{what} page {first_index}+{count} exceeds param_count "
                f"{self._caps.param_count}",
            )
            return False
        implied_left = self._caps.param_count - (first_index + count)
        if params_left != implied_left:
            # params_left is redundant with first_index + count; a disagreement
            # means the module is confused and its numbering cannot be trusted.
            self._restart(
                now,
                f"{what} says params_left {params_left}, page implies {implied_left}",
            )
            return False
        return True

    # ---- pass plumbing ---------------------------------------------------

    def _begin_pass(self, now: float) -> None:
        self.stats.passes_started += 1
        self._caps = None
        self._advertised_caps = None
        self._params = []
        self._values = []
        self._next_index = 0
        self._frames = 0
        self._busy_left = 0
        self.model = None
        self._wire_v1 = False
        self._state_revision = None
        self._live = {}
        self._enter(CAPS, now)

    def _enter(self, phase: str, now: float, *, first_index: Optional[int] = None) -> None:
        """Switch phase and queue the request; ``tick`` sends it."""
        self.phase = phase
        self._attempts = 0
        self._busy_left = 0
        self._waiting_seq = None
        if phase == CAPS:
            self._payload = codec.encode_get_caps()
        elif phase == DESC:
            self._payload = codec.encode_get_desc(first_index or 0, PAGE_MAX_COUNT)
        else:
            self._payload = codec.encode_get_state(first_index or 0, PAGE_MAX_COUNT)
        self._pending_send = True
        self._send_at = now
        self._deadline = now + self._timeout

    def _do_send(self, now: float) -> None:
        msg_type, _name = _PHASE_REQUEST[self.phase]
        self._pending_send = False
        self._send_at = 0.0
        seq = self._send(msg_type, self._payload, True)
        self._waiting_seq = seq
        self._deadline = now + self._timeout
        if seq is None:
            # The port refused the write; the retry timer will try again.
            self._deadline = now

    def _phase_failed(self, now: float, reason: str) -> None:
        if self.phase == CAPS:
            # No answer at all: this is a v0 module on today's firmware, and the
            # v0 path must keep working untouched (§3.0: unknown type = silence).
            self.phase = V0
            self._caps = None
            self.model = None
            log.info("model session: %s, no v0.1 model; v0 layout stays", reason)
            return
        self._restart(now, reason)

    def _restart(self, now: float, reason: str) -> None:
        """Drop the partial model and start over from CAPS, bounded."""
        self._restarts += 1
        self.stats.restarts += 1
        log.warning("model session restart %d/%d: %s", self._restarts, MAX_RESTARTS, reason)
        if self._restarts > MAX_RESTARTS:
            self.phase = FAILED
            self._caps = None
            self._params = []
            self._values = []
            self.model = None
            self._waiting_seq = None
            log.warning("model session: giving up after %d restarts; v0 path keeps "
                        "meters and volume working", MAX_RESTARTS)
            return
        self._epoch += 1
        self._caps = None
        self._advertised_caps = None
        self._params = []
        self._values = []
        self._next_index = 0
        self._frames = 0
        self._state_revision = None
        self._live = {}
        self._enter(CAPS, now)

    def _finish(self, now: float) -> None:
        assert self._caps is not None
        self.model = Model(
            caps=self._caps,
            params=tuple(self._params),
            values=tuple(self._values),
            epoch=self._epoch,
            state_revision=self._state_revision,
        )
        self.phase = READY
        self._waiting_seq = None
        self.stats.passes_ok += 1
        if not self._logged:
            self._logged = True
            # The one line the step asks for.
            log.info(
                "protocol v%d model: %d parameters, layout_fp 0x%08X",
                self._caps.dsp_proto_version,
                len(self._params),
                self._caps.layout_fp,
            )
        if self._on_model is not None:
            try:
                self._on_model(self.model)
            except Exception:
                log.exception("model session: on_model callback failed")

    @property
    def request_outstanding(self) -> bool:
        """True while this pass is waiting on a CAPS, DESC or STATE reply."""
        return (
            self._waiting_seq is not None
            and self.phase not in (IDLE, READY, V0, FAILED)
        )

    def note_resync(self, now: float) -> bool:
        """STATE_RESYNC during CAPS/DESC/STATE restarts the pass and drops partial values.

        Returns True when a pass was in progress. A finished model is left for
        the transport, which re-reads on its own.
        """
        self._live = {}
        if self.phase in (CAPS, DESC, STATE):
            self._restart(now, "STATE_RESYNC during acquisition")
            return True
        return False

    def _on_param_during_read(self, f: codec.Frame, now: float) -> None:
        """Keep a PARAM that arrives before the paged read has finished."""
        try:
            ev = proto_v1.decode_param(f.payload)
        except proto_v1.ProtoDecodeError:
            self.stats.bad_frames += 1
            return
        if self._caps is None or int(ev.layout_fp) != int(self._caps.layout_fp):
            self.stats.layout_mismatch += 1
            self._restart(now, "PARAM layout_fp does not match CAPS")
            return
        kept = self._remember(int(ev.index), float(ev.value), int(ev.state_revision), "param")
        if 0 <= int(ev.index) < len(self._values):
            self._values[int(ev.index)] = kept

    def _remember(self, index: int, value: float, revision: int, source: str) -> float:
        """Apply one value in receive order without burying a newer PARAM."""
        prev = self._live.get(int(index))
        rev = int(revision) & 0xFFFFFFFF
        if prev is not None:
            prev_value, prev_rev, prev_source = prev
            if source == "page" and prev_source == "param" and not _rev_newer(rev, int(prev_rev)):
                return float(prev_value)
            if source == "param" and not _rev_newer(rev, int(prev_rev)):
                return float(prev_value)
        self._live[int(index)] = (float(value), rev, source)
        self._note_revision(rev)
        return float(value)

    def _note_revision(self, revision: int) -> None:
        """The device owns the counter. The host keeps the newest one it has seen."""
        rev = int(revision) & 0xFFFFFFFF
        if self._state_revision is None or _rev_newer(rev, int(self._state_revision)):
            self._state_revision = rev
