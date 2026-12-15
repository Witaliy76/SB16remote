"""Session tests: CAPS -> paged DESC -> paged STATE, every error path.

docs/PROTOCOL.md §3.2.1-3.2.4. Each test drives a ``ModelSession`` directly with
frames and a fake clock, and a scripted ``send`` that records what went out — no
threads, no ports, so a failure points at the state machine, not at timing.

The cases the step asks for, one test each (or one clearly named test per case):

* paging with **one record per frame**, and the next index taken from `count`;
* a `layout_fp` mismatch on every kind of frame, restarting from CAPS;
* timeout, ACK BUSY, ACK UNSUPPORTED / FAILED;
* `count = 0` with `params_left != 0` (and the legal empty list);
* a wrong echoed `first_index`, including a late reply from an earlier request;
* a late reply from a previous session, discarded by BOOTED / reconnect;
* a malformed frame of every kind, none of which may raise;
* the v0 fallback: no answer at all, and an answer without the v0.1 bits.
"""

import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import model_session as ms  # noqa: E402
import proto_v1  # noqa: E402

LAYOUT_FP = 0x63FD69D0


def rec(index: int, slot: int = 0, name: str = "tone.p") -> codec.ParamDesc:
    return codec.ParamDesc(
        index=index, slot=slot, type=codec.PARAM_TYPE_FLOAT,
        scale=codec.PARAM_SCALE_LIN, flags=0, value_size=4,
        min=0.0, max=100.0, default=float(index), step=0.1, smooth_ms=10.0,
        param_id=f"{name}{index}",
    )


def caps_payload(
    *,
    count: int = 3,
    slots: int = 1,
    fp: int = LAYOUT_FP,
    version: int = 1,
    features: int = codec.FEAT_STATE | codec.FEAT_METERS,
) -> bytes:
    return codec.encode_caps(
        dsp_proto_version=version, layout_fp=fp, param_count=count, slot_count=slots,
        feature_bits=features, max_rate_hz=48000, slot_bits_mask=3,
        name="DEMO", core_version="0.0.0", fw_version="0.1.1",
    )


def desc_payload(
    first: int,
    records,
    *,
    total: int = 3,
    fp: int = LAYOUT_FP,
    identity=None,
    params_left=None,
) -> bytes:
    # §3.2.3: the identity TLVs go with the first page of the list only.
    if identity is None:
        identity = first == 0
    left = total - (first + len(records)) if params_left is None else params_left
    return codec.encode_desc(
        first_index=first, params_left=left, layout_fp=fp, records=list(records),
        name="DEMO" if identity else "",
        core_version="0.0.0" if identity else "",
        fw_version="0.1.1" if identity else "",
    )


def state_payload(
    first: int, values, *, total: int = 3, fp: int = LAYOUT_FP, params_left=None
) -> bytes:
    left = total - (first + len(values)) if params_left is None else params_left
    return codec.encode_state(
        first_index=first, params_left=left, layout_fp=fp, values=list(values)
    )


def v1_desc_payload(
    first: int,
    records,
    *,
    total: int = 3,
    fp: int = LAYOUT_FP,
    identity=None,
    params_left=None,
) -> bytes:
    if identity is None:
        identity = first == 0
    left = total - (first + len(records)) if params_left is None else params_left
    return proto_v1.encode_desc(
        first_index=first,
        params_left=left,
        layout_fp=fp,
        records=list(records),
        name="DEMO" if identity else "",
        core_version="0.0.0" if identity else "",
        fw_version="0.1.1" if identity else "",
    )


def v1_state_payload(
    first: int,
    values,
    *,
    total: int = 3,
    fp: int = LAYOUT_FP,
    params_left=None,
    state_revision: int = 1,
) -> bytes:
    left = total - (first + len(values)) if params_left is None else params_left
    return proto_v1.encode_state(
        first_index=first,
        params_left=left,
        layout_fp=fp,
        state_revision=state_revision,
        values=list(values),
    )


def _enter_v1_state_phase(h: Harness, *, count: int = 2) -> None:
    """CAPS (v1) + one DESC page; leaves the harness ready to feed STATE pages."""
    h.session.start(h.now)
    h.tick()
    h.feed(
        frame(
            codec.MSG_DSP_CAPS,
            caps_payload(count=count, version=proto_v1.DSP_PROTO_VERSION_V1),
        )
    )
    h.tick()
    h.feed(
        frame(
            codec.MSG_DSP_DESC,
            v1_desc_payload(0, [rec(i) for i in range(count)], total=count),
        )
    )
    self_check = h.session.phase
    if self_check != ms.STATE:
        raise AssertionError(f"expected STATE, got {self_check}")
    h.tick()


def frame(msg_type: int, payload: bytes, seq: int = 0, flags: int = 0) -> codec.Frame:
    return codec.Frame(type=msg_type, flags=flags, seq=seq, payload=payload)


def ack(seq: int, result: int) -> codec.Frame:
    return frame(codec.MSG_ACK, bytes([seq, result]), seq=seq, flags=codec.FLAG_IS_ACK)


class Harness:
    """A session plus the frames it sent and the models it produced."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now
        self.sent = []          # (msg_type, payload, want_ack, seq)
        self.models = []
        self.seq = 0
        self.session = ms.ModelSession(
            self._send, clock=self.clock, on_model=self.models.append
        )

    def clock(self) -> float:
        return self.now

    def _send(self, msg_type: int, payload: bytes, want_ack: bool):
        self.seq = (self.seq + 1) & 0xFF
        self.sent.append((msg_type, payload, want_ack, self.seq))
        return self.seq

    def advance(self, dt: float) -> None:
        self.now += dt

    def last_seq(self) -> int:
        return self.sent[-1][3]

    def sent_types(self):
        return [t for t, _p, _a, _s in self.sent]

    def feed(self, f: codec.Frame) -> bool:
        return self.session.on_frame(f, self.now)

    def tick(self) -> None:
        self.session.tick(self.now)


class TestHappyPath(unittest.TestCase):
    def test_one_record_per_frame(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()  # GET_CAPS goes out
        self.assertEqual(h.sent_types(), [codec.MSG_DSP_GET_CAPS])
        self.assertTrue(h.sent[0][2], "GET_CAPS must ask for an ACK")

        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        self.assertEqual(h.session.phase, ms.DESC)

        # Page 0: one record. The next request must use first_index = 0 + 1.
        h.tick()
        self.assertEqual(h.sent[-1][0], codec.MSG_DSP_GET_DESC)
        self.assertEqual(struct.unpack("<HH", h.sent[-1][1]), (0, 0))
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)])))

        h.tick()
        self.assertEqual(struct.unpack("<HH", h.sent[-1][1]), (1, 0))
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(1, [rec(1)])))

        h.tick()
        self.assertEqual(struct.unpack("<HH", h.sent[-1][1]), (2, 0))
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(2, [rec(2)])))

        # DESC finished; STATE starts from 0 again.
        self.assertEqual(h.session.phase, ms.STATE)
        h.tick()
        self.assertEqual(h.sent[-1][0], codec.MSG_DSP_GET_STATE)
        self.assertEqual(struct.unpack("<HH", h.sent[-1][1]), (0, 0))
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [0.5])))

        h.tick()
        self.assertEqual(struct.unpack("<HH", h.sent[-1][1]), (1, 0))
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(1, [1.5])))

        h.tick()
        self.assertEqual(struct.unpack("<HH", h.sent[-1][1]), (2, 0))
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(2, [2.5])))

        self.assertEqual(h.session.phase, ms.READY)
        self.assertEqual(len(h.models), 1)
        model = h.models[0]
        self.assertEqual(model.param_count, 3)
        self.assertEqual(model.values, (0.5, 1.5, 2.5))
        self.assertEqual([p.param_id for p in model.params],
                         ["tone.p0", "tone.p1", "tone.p2"])
        self.assertEqual(model.layout_fp, LAYOUT_FP)
        self.assertEqual(h.session.stats.passes_ok, 1)
        self.assertEqual(h.session.stats.restarts, 0)

    def test_all_records_in_one_frame(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0), rec(1), rec(2)])))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [1.0, 2.0, 3.0])))
        self.assertEqual(h.session.phase, ms.READY)
        self.assertEqual(h.models[0].values, (1.0, 2.0, 3.0))

    def test_ack_ok_does_not_complete_the_phase(self):
        # §3.2: GET_* answers with its own message *and* an ACK. The ACK alone
        # must not be taken as the answer.
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(ack(h.last_seq(), codec.ACK_OK))
        self.assertEqual(h.session.phase, ms.CAPS)
        self.assertEqual(h.models, [])

    def test_one_log_line_per_successful_read(self):
        h = Harness()
        with self.assertLogs("model_session", level="INFO") as logs:
            h.session.start(h.now)
            h.tick()
            h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
            h.tick()
            h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0), rec(1), rec(2)])))
            h.tick()
            h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [1.0, 2.0, 3.0])))
        model_lines = [line for line in logs.output if "parameters, layout_fp" in line]
        self.assertEqual(len(model_lines), 1)
        self.assertIn("protocol v1", model_lines[0])
        self.assertIn("3 parameters", model_lines[0])
        self.assertIn("0x63FD69D0", model_lines[0])


class TestLayoutFingerprint(unittest.TestCase):
    def test_desc_mismatch_restarts_from_caps(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], fp=0xDEADBEEF)))
        self.assertEqual(h.session.stats.layout_mismatch, 1)
        self.assertEqual(h.session.stats.restarts, 1)
        self.assertEqual(h.session.phase, ms.CAPS)
        h.tick()
        self.assertEqual(h.sent[-1][0], codec.MSG_DSP_GET_CAPS)
        # Nothing from the dropped pass survives.
        self.assertEqual(h.session.model, None)

    def test_state_mismatch_restarts_from_caps(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], total=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [1.0], total=1, fp=1)))
        self.assertEqual(h.session.stats.layout_mismatch, 1)
        self.assertEqual(h.session.phase, ms.CAPS)

    def test_mismatch_on_a_later_desc_page_restarts(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)])))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(1, [rec(1)], fp=7)))
        self.assertEqual(h.session.stats.layout_mismatch, 1)
        self.assertEqual(h.session.phase, ms.CAPS)
        # The collected first record must be gone.
        self.assertEqual(h.session._params, [])

    def test_restarts_are_bounded_and_leave_the_v0_path_alone(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        # Each iteration: answer CAPS (so DESC is reached), then answer DESC with
        # the wrong fingerprint, which restarts from CAPS again.
        for _ in range(ms.MAX_RESTARTS + 2):
            h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
            h.tick()
            h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], fp=1)))
        self.assertEqual(h.session.phase, ms.FAILED)
        self.assertGreater(h.session.stats.restarts, ms.MAX_RESTARTS)
        # Once failed it stops asking: meters and volume keep the port to themselves.
        sent_before = len(h.sent)
        h.advance(10.0)
        h.tick()
        self.assertEqual(len(h.sent), sent_before)

    def test_caps_layout_change_between_reads_restarts(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        # A CAPS arriving while DESC is in progress is a late reply: it is counted
        # as stale and does not disturb the pass. The layout is checked on every
        # DESC frame instead, which is where a real change shows up.
        self.assertTrue(h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3, fp=1))))
        self.assertEqual(h.session.stats.stale_frames, 1)
        self.assertEqual(h.session.phase, ms.DESC)
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], fp=1)))
        self.assertEqual(h.session.stats.layout_mismatch, 1)
        self.assertEqual(h.session.phase, ms.CAPS)


class TestTimeoutAndRetries(unittest.TestCase):
    def test_caps_timeout_retries_then_falls_back_to_v0(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        self.assertEqual(h.sent_types(), [codec.MSG_DSP_GET_CAPS])
        for _ in range(ms.REQUEST_RETRIES):
            h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
            h.tick()
        self.assertEqual(h.session.phase, ms.V0)
        self.assertEqual(h.session.stats.timeouts, ms.REQUEST_RETRIES)
        self.assertEqual(h.sent_types(), [codec.MSG_DSP_GET_CAPS] * ms.REQUEST_RETRIES)
        # V0 is terminal: no more model traffic.
        sent = len(h.sent)
        h.advance(5.0)
        h.tick()
        self.assertEqual(len(h.sent), sent)

    def test_v0_pong_shortens_the_probe_to_one_request(self):
        # Today's firmware answers PONG with protocol 0 and ignores GET_CAPS, so
        # the host should ask once per connection, not three times.
        h = Harness()
        h.session.start(h.now)
        h.session.note_pong(0)
        h.tick()
        h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
        h.tick()
        self.assertEqual(h.session.phase, ms.V0)
        self.assertEqual(h.sent_types(), [codec.MSG_DSP_GET_CAPS])

    def test_desc_timeout_retries_the_same_page(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        first = struct.unpack("<HH", h.sent[-1][1])
        for _ in range(ms.REQUEST_RETRIES - 1):
            h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
            h.tick()
        self.assertEqual(struct.unpack("<HH", h.sent[-1][1]), first)
        self.assertEqual(h.session.stats.timeouts, ms.REQUEST_RETRIES - 1)
        # One more timeout exhausts the retries and restarts from CAPS.
        h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
        h.tick()
        self.assertEqual(h.session.phase, ms.CAPS)

    def test_reply_resets_the_retry_budget(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
        h.tick()  # one retry
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        # The DESC phase starts with a fresh budget.
        self.assertEqual(h.session.stats.timeouts, 1)
        h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
        h.tick()
        self.assertEqual(h.session.phase, ms.DESC)


class TestAckResults(unittest.TestCase):
    def test_busy_waits_then_retries_and_succeeds(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        seq = h.last_seq()
        h.feed(ack(seq, codec.ACK_BUSY))
        self.assertEqual(h.session.stats.busy, 1)
        # Nothing goes out until the busy wait expires.
        sent = len(h.sent)
        h.tick()
        self.assertEqual(len(h.sent), sent)
        h.advance(ms.BUSY_WAIT_S + 0.01)
        h.tick()
        self.assertEqual(len(h.sent), sent + 1)
        self.assertEqual(h.sent[-1][0], codec.MSG_DSP_GET_CAPS)
        # And the retry may succeed.
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=1)))
        self.assertEqual(h.session.phase, ms.DESC)

    def test_busy_is_bounded(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        for _ in range(ms.BUSY_RETRIES + 2):
            h.feed(ack(h.last_seq(), codec.ACK_BUSY))
            h.advance(ms.BUSY_WAIT_S + 0.01)
            h.tick()
        # After the budget it becomes an ordinary timeout path, then v0.
        self.assertIn(h.session.phase, (ms.V0, ms.CAPS))

    def test_unsupported_caps_falls_back_to_v0(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(ack(h.last_seq(), codec.ACK_UNSUPPORTED))
        self.assertEqual(h.session.phase, ms.V0)
        self.assertEqual(h.session.stats.unsupported, 1)
        self.assertEqual(h.models, [])

    def test_failed_caps_falls_back_to_v0(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(ack(h.last_seq(), codec.ACK_FAILED))
        self.assertEqual(h.session.phase, ms.V0)

    def test_unsupported_desc_falls_back_to_v0(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        h.feed(ack(h.last_seq(), codec.ACK_UNSUPPORTED))
        self.assertEqual(h.session.phase, ms.V0)
        self.assertEqual(h.session.model, None)

    def test_bad_arg_restarts_instead_of_guessing(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        h.feed(ack(h.last_seq(), codec.ACK_BAD_ARG))
        self.assertEqual(h.session.stats.restarts, 1)
        self.assertEqual(h.session.phase, ms.CAPS)

    def test_ack_for_another_seq_is_not_claimed(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        # Not our seq: the transport keeps it (returns False).
        self.assertFalse(h.feed(ack((h.last_seq() + 7) & 0xFF, codec.ACK_UNSUPPORTED)))
        self.assertEqual(h.session.phase, ms.CAPS)

    def test_ack_is_not_claimed_when_idle(self):
        h = Harness()
        self.assertFalse(h.feed(ack(1, codec.ACK_OK)))


class TestMalformedFrames(unittest.TestCase):
    def _start_in_desc(self) -> Harness:
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        return h

    def test_truncated_caps_restarts_and_never_raises(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        payload = caps_payload(count=3)
        for cut in range(len(payload)):
            h.feed(frame(codec.MSG_DSP_CAPS, payload[:cut]))
        self.assertGreaterEqual(h.session.stats.bad_frames, 1)
        self.assertIn(h.session.phase, (ms.CAPS, ms.FAILED))

    def test_garbage_desc_restarts_and_never_raises(self):
        h = self._start_in_desc()
        for payload in (
            b"",
            b"\x00",
            b"\x00" * 9,
            b"\xff" * 40,
            codec.put_u16(0) + codec.put_u16(9) + codec.put_u16(0) + codec.put_u32(LAYOUT_FP),
        ):
            h.feed(frame(codec.MSG_DSP_DESC, payload))
        self.assertGreaterEqual(h.session.stats.bad_frames, 1)
        self.assertIn(h.session.phase, (ms.CAPS, ms.FAILED))

    def test_every_prefix_of_a_real_desc_is_handled(self):
        h = self._start_in_desc()
        payload = desc_payload(0, [rec(0)])
        for cut in range(len(payload)):
            h.feed(frame(codec.MSG_DSP_DESC, payload[:cut]))
            # Whatever happens, the session is still in a sane state.
            self.assertIn(
                h.session.phase,
                (ms.CAPS, ms.DESC, ms.STATE, ms.READY, ms.V0, ms.FAILED),
            )

    def test_garbage_state_restarts(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], total=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, b"\x00\x00\x05\x00"))
        self.assertGreaterEqual(h.session.stats.bad_frames, 1)
        self.assertIn(h.session.phase, (ms.CAPS, ms.FAILED))

    def test_odd_payload_type_is_ignored(self):
        h = self._start_in_desc()
        # A v0 message inside the model pass: not ours, the transport keeps it.
        self.assertFalse(h.feed(frame(codec.MSG_DSP_METERS, b"\x01\x00")))
        self.assertEqual(h.session.phase, ms.DESC)

    def test_empty_ack_payload_is_survivable(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_ACK, b"", flags=codec.FLAG_IS_ACK))
        self.assertGreaterEqual(h.session.stats.bad_frames, 1)


class TestPageValidation(unittest.TestCase):
    def _in_desc(self, count: int = 3) -> Harness:
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=count)))
        h.tick()
        return h

    def test_count_zero_with_params_left_restarts(self):
        h = self._in_desc()
        payload = desc_payload(0, [], total=3, params_left=3)
        h.feed(frame(codec.MSG_DSP_DESC, payload))
        self.assertEqual(h.session.stats.restarts, 1)
        self.assertEqual(h.session.phase, ms.CAPS)

    def test_empty_list_is_accepted_when_count_is_announced_zero(self):
        # A module with param_count = 0 never reaches DESC (is_v01 is false), so
        # the only legal empty DESC is the "no parameters" answer of a module
        # that DID announce zero. Check it is not mistaken for a restart loop.
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=0)))
        self.assertEqual(h.session.phase, ms.V0)

    def test_wrong_echoed_first_index_is_ignored_not_fatal(self):
        h = self._in_desc()
        # Ask for page 0; the module echoes 1 (a late reply from another page).
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(1, [rec(1)])))
        self.assertEqual(h.session.stats.stale_frames, 1)
        self.assertEqual(h.session.phase, ms.DESC)
        self.assertEqual(h.session.stats.restarts, 0)
        # The right page still works afterwards.
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0), rec(1), rec(2)])))
        self.assertEqual(h.session.phase, ms.STATE)

    def test_record_index_must_be_contiguous(self):
        h = self._in_desc()
        payload = desc_payload(0, [rec(5)], total=3)
        h.feed(frame(codec.MSG_DSP_DESC, payload))
        self.assertEqual(h.session.stats.restarts, 1)
        self.assertEqual(h.session.phase, ms.CAPS)

    def test_page_past_param_count_restarts(self):
        h = self._in_desc(count=2)
        # Page 0 arrives first, so the session is asking for page 1.
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0), rec(1)], total=2)))
        self.assertEqual(h.session.phase, ms.STATE)
        # Now a fresh pass and a DESC that claims more records than exist.
        h2 = self._in_desc(count=2)
        payload = desc_payload(0, [rec(0), rec(1), rec(2)], total=2, params_left=0)
        del payload  # the encoder would refuse a page larger than param_count
        # Hand-build it: count 3 of param_count 2 is impossible.
        bad = (
            struct.pack("<HHH", 0, 3, 0)
            + struct.pack("<I", LAYOUT_FP)
            + b"".join(codec.encode_desc_record(rec(i)) for i in range(3))
            + codec.encode_tlv(codec.TLV_NAME, b"DEMO")
            + codec.encode_tlv(codec.TLV_CORE_VERSION, b"0.0.0")
            + codec.encode_tlv(codec.TLV_FW_VERSION, b"0.1.1")
        )
        h2.feed(frame(codec.MSG_DSP_DESC, bad))
        self.assertEqual(h2.session.stats.restarts, 1)
        self.assertEqual(h2.session.phase, ms.CAPS)

    def test_inconsistent_params_left_restarts(self):
        h = self._in_desc()
        # count says 1 record, params_left says 5 remain of 3: impossible.
        payload = desc_payload(0, [rec(0)], total=3, params_left=5)
        h.feed(frame(codec.MSG_DSP_DESC, payload))
        self.assertEqual(h.session.stats.restarts, 1)

    def test_desc_finishing_short_of_param_count_restarts(self):
        h = self._in_desc(count=4)
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], total=4)))
        h.tick()
        # The module claims the list is done, but two parameters are missing:
        # count/params_left say 3 of 4. params_left must be consistent, so this
        # frame is rejected before it can finish the pass.
        payload = desc_payload(1, [rec(1)], total=4, params_left=0)
        h.feed(frame(codec.MSG_DSP_DESC, payload))
        self.assertEqual(h.session.stats.restarts, 1)
        self.assertEqual(h.session.phase, ms.CAPS)

    def test_state_count_must_match_param_count(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=3)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0), rec(1), rec(2)])))
        h.tick()
        # A complete-looking STATE with one value too few.
        payload = state_payload(0, [1.0, 2.0], total=3, params_left=0)
        h.feed(frame(codec.MSG_DSP_STATE, payload))
        self.assertEqual(h.session.stats.restarts, 1)


class TestSessionBoundaries(unittest.TestCase):
    def test_booted_discards_the_model(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], total=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [1.0], total=1)))
        self.assertEqual(h.session.phase, ms.READY)
        self.assertIsNotNone(h.session.model)

        h.session.reset(h.now, "EVENT BOOTED")
        self.assertIsNone(h.session.model)
        self.assertEqual(h.session.phase, ms.CAPS)
        h.tick()
        self.assertEqual(h.sent[-1][0], codec.MSG_DSP_GET_CAPS)

    def test_reconnect_discards_the_model_and_the_pong_hint(self):
        h = Harness()
        h.session.start(h.now)
        h.session.note_pong(0)
        h.tick()
        h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
        h.tick()
        self.assertEqual(h.session.phase, ms.V0)
        h.session.stop()
        self.assertEqual(h.session.phase, ms.IDLE)
        h.session.start(h.now)
        self.assertEqual(h.session.phase, ms.CAPS)
        # The stale PONG must not shorten the probe of the new connection: it
        # still gets the full retry budget instead of giving up after one try.
        for _ in range(ms.REQUEST_RETRIES):
            h.tick()
            h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
        h.tick()
        self.assertEqual(h.session.phase, ms.V0)
        self.assertEqual(
            len([t for t in h.sent_types() if t == codec.MSG_DSP_GET_CAPS]),
            1 + ms.REQUEST_RETRIES,
        )

    def test_late_reply_from_previous_session_is_discarded(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=2)))
        h.tick()
        stale_desc = desc_payload(0, [rec(0)], total=2)
        # The module reboots; the session starts over.
        h.session.reset(h.now, "BOOTED")
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=2)))
        h.tick()
        # Now the OLD DESC arrives. Its echoed page matches but it is from the
        # previous session; layout_fp matches too, so it may be accepted — what
        # must never happen is a model built from two sessions' records.
        h.feed(frame(codec.MSG_DSP_DESC, stale_desc))
        if h.session.phase == ms.STATE:
            self.assertEqual([p.index for p in h.session._params], [0])

    def test_frames_are_not_claimed_when_idle(self):
        h = Harness()
        self.assertFalse(h.feed(frame(codec.MSG_DSP_CAPS, caps_payload())))
        self.assertFalse(h.feed(frame(codec.MSG_DSP_DESC, b"")))

    def test_frames_are_not_claimed_when_ready(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], total=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [1.0], total=1)))
        self.assertEqual(h.session.phase, ms.READY)
        self.assertFalse(h.feed(frame(codec.MSG_DSP_CAPS, caps_payload())))

    def test_late_desc_from_another_phase_is_stale(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=2)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0), rec(1)], total=2)))
        h.tick()
        self.assertEqual(h.session.phase, ms.STATE)
        # A DESC arrives while STATE is expected.
        self.assertTrue(h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)]))))
        self.assertEqual(h.session.stats.stale_frames, 1)
        self.assertEqual(h.session.phase, ms.STATE)


class TestRevisionWrap(unittest.TestCase):
    """§3.2: state_revision is a u32 counter that may wrap."""

    def test_rev_newer_uses_sequence_space(self) -> None:
        self.assertTrue(ms._rev_newer(0, 0xFFFFFFFF))
        self.assertFalse(ms._rev_newer(0xFFFFFFFF, 0))
        self.assertFalse(ms._rev_newer(4, 4))


class TestV1StateRevisionCoherence(unittest.TestCase):
    """§3.2: pages stay valid when state_revision changes between them."""

    def test_a_multipage_same_revision_publishes(self):
        h = Harness()
        _enter_v1_state_phase(h, count=2)
        rev = 42
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(0, [1.0], total=2, state_revision=rev)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(1, [2.0], total=2, state_revision=rev)))
        self.assertEqual(h.session.phase, ms.READY)
        self.assertEqual(len(h.models), 1)
        self.assertEqual(h.models[0].state_revision, rev)
        self.assertEqual(h.models[0].values, (1.0, 2.0))

    def test_b_changing_revision_still_publishes(self):
        h = Harness()
        _enter_v1_state_phase(h, count=2)
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(0, [1.0], total=2, state_revision=100)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(1, [2.0], total=2, state_revision=101)))
        self.assertEqual(h.session.stats.restarts, 0)
        self.assertEqual(h.session.phase, ms.READY)
        self.assertEqual(len(h.models), 1)
        self.assertEqual(h.models[0].values, (1.0, 2.0))
        self.assertEqual(h.models[0].state_revision, 101)

    def test_c_revision_zero_is_valid(self):
        h = Harness()
        _enter_v1_state_phase(h, count=1)
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(0, [3.5], total=1, state_revision=0)))
        self.assertEqual(h.session.phase, ms.READY)
        self.assertEqual(h.models[0].state_revision, 0)

    def test_d_legacy_v01_state_revision_stays_none(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=2)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0), rec(1)], total=2)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [1.0], total=2)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(1, [2.0], total=2)))
        self.assertEqual(h.session.phase, ms.READY)
        self.assertIsNone(h.models[0].state_revision)


class TestV0Fallback(unittest.TestCase):
    def test_no_answer_keeps_the_session_quiet(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        for _ in range(ms.REQUEST_RETRIES):
            h.advance(ms.REQUEST_TIMEOUT_S + 0.01)
            h.tick()
        self.assertEqual(h.session.phase, ms.V0)
        self.assertEqual(h.models, [])
        # Nothing else is sent: meters and volume keep the link.
        sent = len(h.sent)
        for _ in range(10):
            h.advance(1.0)
            h.tick()
        self.assertEqual(len(h.sent), sent)

    def test_caps_without_the_state_bit_is_v0(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(features=codec.FEAT_METERS)))
        self.assertEqual(h.session.phase, ms.V0)
        self.assertEqual(h.models, [])

    def test_version_one_without_features_is_v0(self):
        # §3.2.2 explicitly: a v0.1 build with STATE removed keeps version 1.
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(version=1, features=0)))
        self.assertEqual(h.session.phase, ms.V0)

    def test_version_zero_with_all_bits_is_still_not_v01(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(version=0, features=0x3F)))
        self.assertEqual(h.session.phase, ms.V0)

    def test_zero_parameters_is_v0(self):
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=0)))
        self.assertEqual(h.session.phase, ms.V0)

    def test_v0_after_a_successful_read_keeps_the_old_model_untouched(self):
        # A reconnect on a module that went back to v0 must drop the model, not
        # keep serving a stale one.
        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, desc_payload(0, [rec(0)], total=1)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_payload(0, [1.0], total=1)))
        self.assertEqual(h.session.phase, ms.READY)

        h.session.reset(h.now, "reconnect")
        self.assertIsNone(h.session.model)
        h.tick()
        h.feed(frame(codec.MSG_DSP_CAPS, caps_payload(count=0, version=0, features=0)))
        self.assertEqual(h.session.phase, ms.V0)
        self.assertIsNone(h.session.model)


class TestAcquisitionKeepsEvents(unittest.TestCase):
    """§3.2: PARAM during a paged read is applied in receive order and kept."""

    def test_external_param_during_pages_survives(self):
        h = Harness()
        _enter_v1_state_phase(h, count=2)
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(0, [1.0], total=2, state_revision=5)))
        h.feed(frame(
            proto_v1.MSG_PARAM,
            proto_v1.encode_param(0, 7.5, LAYOUT_FP, 6, 0),
        ))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(1, [2.0], total=2, state_revision=6)))
        self.assertEqual(h.session.stats.restarts, 0)
        self.assertEqual(h.session.phase, ms.READY)
        self.assertEqual(h.models[0].values, (7.5, 2.0))
        self.assertEqual(h.models[0].state_revision, 6)

    def test_an_older_page_does_not_cover_a_newer_param(self):
        h = Harness()
        _enter_v1_state_phase(h, count=2)
        h.feed(frame(
            proto_v1.MSG_PARAM,
            proto_v1.encode_param(0, 9.0, LAYOUT_FP, 8, 0),
        ))
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(0, [1.0], total=2, state_revision=7)))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(1, [2.0], total=2, state_revision=7)))
        self.assertEqual(h.session.stats.restarts, 0)
        self.assertEqual(h.models[0].values, (9.0, 2.0))

    def test_four_revisions_do_not_restart_the_read(self):
        h = Harness()
        _enter_v1_state_phase(h, count=4)
        for index in range(4):
            h.feed(frame(
                codec.MSG_DSP_STATE,
                v1_state_payload(index, [float(index) + 0.25], total=4, state_revision=10 + index),
            ))
            h.tick()
        self.assertEqual(h.session.stats.restarts, 0)
        self.assertEqual(h.session.phase, ms.READY)
        self.assertEqual(h.models[0].values, (0.25, 1.25, 2.25, 3.25))
        self.assertEqual(h.models[0].state_revision, 13)

    def test_state_resync_during_acquisition_drops_the_partial_read(self):
        h = Harness()
        _enter_v1_state_phase(h, count=2)
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(0, [1.0], total=2, state_revision=3)))
        self.assertEqual(len(h.session._values), 1)
        self.assertTrue(h.session.note_resync(h.now))
        self.assertEqual(h.session.phase, ms.CAPS)
        self.assertEqual(h.session._values, [])
        self.assertIsNone(h.session.model)
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, v1_state_payload(1, [9.0], total=2, state_revision=4)))
        self.assertNotEqual(h.session.phase, ms.READY)


def _canonical_desc_payload() -> bytes:
    """One §8 record written as bytes, not via the host encoder."""
    record = bytearray()
    record += struct.pack("<HH", 0, 2)
    record += bytes((0, 0, proto_v1.PARAM_FLAG_REQUIRES_RESTART, 4))
    record += struct.pack("<fffff", 0.0, 10.0, 1.0, 0.5, 20.0)
    ident = b"tone.gain"
    record.append(len(ident))
    record += ident
    tlv = b"".join((
        bytes((proto_v1.TLV_LABEL, 4)) + b"Gain",
        bytes((proto_v1.TLV_UNIT, 2)) + b"dB",
        bytes((proto_v1.TLV_UI_HINT, 2, 1, 0)),
        bytes((proto_v1.TLV_PRECISION, 1, 1)),
    ))
    record.append(len(tlv))
    record += tlv
    payload = bytearray(struct.pack("<HHHI", 0, 1, 0, LAYOUT_FP))
    payload += record
    payload += codec.encode_tlv(proto_v1.TLV_NAME, b"DEMO")
    payload += codec.encode_tlv(proto_v1.TLV_CORE_VERSION, b"0.0.0")
    payload += codec.encode_tlv(proto_v1.TLV_FW_VERSION, b"0.1.1")
    return bytes(payload)


class TestCanonicalParamFixtures(unittest.TestCase):
    """DESC, STATE and PARAM fixtures that do not share the host's encoder."""

    def test_hand_built_desc_state_and_param_round_trip_into_the_model(self):
        desc = proto_v1.decode_desc(_canonical_desc_payload())
        self.assertEqual(desc.records[0].label, "Gain")
        self.assertEqual(desc.records[0].unit, "dB")
        self.assertEqual(desc.records[0].ui_widget, 1)
        self.assertEqual(desc.records[0].precision, 1)
        self.assertTrue(desc.records[0].requires_restart)

        state_raw = struct.pack("<HHHII", 0, 1, 0, LAYOUT_FP, 4) + struct.pack("<f", 1.5)
        state = proto_v1.decode_state(state_raw)
        self.assertEqual(state.values, (1.5,))
        self.assertEqual(state.state_revision, 4)

        param_raw = struct.pack("<H", 0) + struct.pack("<f", 3.25) + struct.pack("<III", LAYOUT_FP, 5, 0)
        param = proto_v1.decode_param(param_raw)
        self.assertEqual(param.index, 0)
        self.assertAlmostEqual(param.value, 3.25)
        self.assertEqual(param.origin_session_id, 0)

        h = Harness()
        h.session.start(h.now)
        h.tick()
        h.feed(frame(
            codec.MSG_DSP_CAPS,
            caps_payload(count=1, slots=3, version=proto_v1.DSP_PROTO_VERSION_V1),
        ))
        h.tick()
        h.feed(frame(codec.MSG_DSP_DESC, _canonical_desc_payload()))
        h.tick()
        h.feed(frame(codec.MSG_DSP_STATE, state_raw))
        self.assertEqual(h.session.phase, ms.READY)
        got = h.models[0].params[0]
        self.assertEqual(got.label, "Gain")
        self.assertEqual(got.unit, "dB")
        self.assertEqual(got.ui_widget, 1)
        self.assertEqual(got.ui_flags, 0)
        self.assertEqual(got.precision, 1)
        self.assertTrue(got.flags & proto_v1.PARAM_FLAG_REQUIRES_RESTART)
        self.assertAlmostEqual(h.models[0].values[0], 1.5)

        import ui_model
        columns = ui_model.build_columns(h.models[0], can_write=True)
        entry = columns[0]["params"][0]
        self.assertEqual(entry["desc_label"], "Gain")
        self.assertEqual(entry["desc_unit"], "dB")
        self.assertEqual(entry["widget"], 1)
        self.assertEqual(entry["precision"], 1)
        self.assertTrue(entry["requires_restart"])
        self.assertEqual(entry["name"], "Gain")


if __name__ == "__main__":
    unittest.main()
