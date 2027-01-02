"""Device-side presets: the transfer state machine of §26.

``DFE_proto`` ``docs/PROTOCOL.md`` (tag ``v1.0.0-rc1``) §26 lets a module store
presets itself (``DSP_CAPS`` feature bit 15, ``PRESET_STORAGE``). Storing one is a
three-step transfer — ``PRESET_BEGIN``, one or more ``PRESET_CHUNK``, then
``PRESET_COMMIT`` — and reading one back is a paged ``GET_PRESET``.

This module is that state machine and nothing else. Like :mod:`model_session` and
:mod:`connection_session` it never opens a port, never starts a thread and never
reads a clock of its own: the serial owner feeds it frames, ticks it and passes a
``send`` callable, so "only the serial thread writes to the port" stays true.

What the rules of §26 come to here:

* **One transfer per session.** A new ``BEGIN`` or a broken channel cancels the
  previous one; a second concurrent transfer is not something the module allows.
* **Chunks go in order, and no bigger than the module said.** ``max_chunk`` from
  the ``BEGIN`` reply bounds every piece; a host that sends more is sending a
  frame the module will reject as ``BAD_ARG``.
* **The preset is replaced only after a successful ``COMMIT``.** A failed CRC or
  a broken transfer leaves the stored preset untouched, which is why ``COMMIT``
  carries the CRC again and the module re-checks it.
* **Content validity is the host's job.** §26 lists what makes content damaged
  (a record past the end, a wrong length for a known type, a slot name outside
  1..31, an id outside 1..63, a flag that is not 0/1, a NaN/Inf value). The codec
  rejects those, so this module never starts a transfer the module would refuse.

Reading a preset back is paged by ``offset``: the reply carries ``total_size`` and
the piece's own offset, so the client asks for the next offset until it has the
whole content, then decodes it with :func:`proto_v1.decode_preset_content`.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Callable, List, Optional

import proto_v1

log = logging.getLogger(__name__)

#: §4.2: the host waits 500 ms for an answer and makes at most two retries.
REQUEST_TIMEOUT_S = 0.50
MAX_ATTEMPTS = 3
#: ACK BUSY means "not ready yet", not "unsupported" (§15).
BUSY_WAIT_S = 0.15
BUSY_RETRIES = 6
#: Hard cap on chunk requests in one transfer: a runaway loop must not fill the
#: port. 510 bytes per chunk and a 64 KiB preset is 129 chunks; 2000 is generous.
MAX_CHUNKS = 2000

#: Phases of a store operation. ``DONE`` and ``FAILED`` are terminal.
IDLE = "idle"
BEGIN = "begin"
CHUNK = "chunk"
COMMIT = "commit"
DONE = "done"
FAILED = "failed"


@dataclass(frozen=True)
class StoredPreset:
    """A preset as the store operation left it."""

    preset_id: bytes
    name: str
    size: int
    crc32: int


class PresetTransfer:
    """Store one preset in the module: BEGIN -> CHUNK* -> COMMIT (§26).

    The caller hands over the content bytes and a name; everything else — the
    CRC, the chunk size taken from the module's reply, the offsets — is decided
    here. ``on_done`` fires once with a :class:`StoredPreset`, ``on_error`` once
    with a short reason when the transfer is abandoned.
    """

    def __init__(
        self,
        send: Callable[[int, bytes, bool, Optional[int]], Optional[int]],
        *,
        clock: Callable[[], float],
        on_done: Optional[Callable[[StoredPreset], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        request_timeout_s: float = REQUEST_TIMEOUT_S,
    ) -> None:
        self._send = send
        self._clock = clock
        self._on_done = on_done
        self._on_error = on_error
        self._timeout = float(request_timeout_s)

        self.phase = IDLE
        self.stored: Optional[StoredPreset] = None

        self._preset_id: bytes = b""
        self._name = ""
        self._content = b""
        self._crc32 = 0
        self._transfer_id = 0
        self._max_chunk = 0
        self._offset = 0
        self._chunks = 0

        self._attempts = 0
        self._busy_left = 0
        self._waiting_seq: Optional[int] = None
        self._deadline = 0.0
        self._pending_send = False
        self._send_at = 0.0
        self._payload = b""

    # ---- lifecycle -------------------------------------------------------

    def start(
        self, now: float, preset_id: bytes, name: str, content: bytes
    ) -> None:
        """Begin storing ``content`` under ``preset_id`` (§26).

        The content is validated by the codec before anything goes on the wire:
        a body the module would refuse is a programming mistake here, so it
        raises instead of starting a transfer that must fail.
        """
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError(f"content must be bytes, got {type(content).__name__}")
        # Round-trip through the codec: this rejects every damaged-content case
        # §26 lists, so a transfer that starts can only fail for wire reasons.
        decoded = proto_v1.decode_preset_content(bytes(content))
        canonical = proto_v1.encode_preset_content(decoded)

        self._preset_id = self._check_id(preset_id)
        self._name = name
        self._content = canonical
        self._crc32 = proto_v1.preset_crc32(canonical)
        self._transfer_id = 0
        self._max_chunk = 0
        self._offset = 0
        self._chunks = 0
        self.stored = None

        self._payload = proto_v1.encode_preset_begin(
            self._preset_id, len(canonical), self._crc32, name
        )
        self._enter(BEGIN, now)

    @property
    def waiting(self):
        return self._waiting_seq is not None

    def cancel(self) -> None:
        """Abandon the transfer; the stored preset keeps its previous content."""
        if self.phase in (IDLE, DONE, FAILED):
            return
        self._fail("cancelled")

    def stop(self) -> None:
        """Port closed: forget everything, send nothing."""
        self.phase = IDLE
        self.stored = None
        self._waiting_seq = None
        self._deadline = 0.0
        self._pending_send = False
        self._send_at = 0.0

    @property
    def active(self) -> bool:
        return self.phase in (BEGIN, CHUNK, COMMIT)

    @staticmethod
    def _check_id(preset_id: bytes) -> bytes:
        if not isinstance(preset_id, (bytes, bytearray)):
            raise ValueError(f"preset_id must be bytes, got {type(preset_id).__name__}")
        if len(preset_id) != proto_v1.PRESET_ID_SIZE:
            raise ValueError(
                f"preset_id is {len(preset_id)} bytes, must be "
                f"{proto_v1.PRESET_ID_SIZE}"
            )
        return bytes(preset_id)

    # ---- tick ------------------------------------------------------------

    def tick(self, now: float) -> None:
        """Timers: send a queued request, retry a lost one, give up a phase."""
        if self.phase in (IDLE, DONE, FAILED):
            return
        if now < self._send_at:
            return
        if self._pending_send:
            self._do_send(now)
            return
        if now < self._deadline:
            return

        self._attempts += 1
        if self._attempts >= MAX_ATTEMPTS:
            self._fail(f"{self.phase} unanswered after {self._attempts} tries")
            return
        log.debug(
            "preset transfer: %s timed out, retry %d/%d",
            self.phase, self._attempts, MAX_ATTEMPTS - 1,
        )
        self._do_send(now, retry=True)

    # ---- frames ----------------------------------------------------------

    def on_frame(self, f: proto_v1.Frame, now: float) -> bool:
        """Handle one frame. Returns True when this transfer consumed it.

        Never raises: a malformed or unexpected frame is counted and dropped.
        """
        if self.phase in (IDLE, DONE, FAILED):
            return False

        if f.flags & proto_v1.FLAG_IS_ACK:
            return self._on_ack(f, now)

        if self.phase == BEGIN and f.type == proto_v1.MSG_PRESET_TRANSFER:
            try:
                reply = proto_v1.decode_preset_transfer(f.payload)
            except proto_v1.ProtoDecodeError as exc:
                self._fail(f"malformed PRESET_TRANSFER: {exc}")
                return True
            self._transfer_id = reply.transfer_id
            self._max_chunk = reply.max_chunk
            self._offset = 0
            # Build the first piece (or go straight to COMMIT for empty content):
            # _enter() only queues what _payload already holds.
            self._next_chunk(now)
            return True

        return False

    def _on_ack(self, f: proto_v1.Frame, now: float) -> bool:
        try:
            ack = proto_v1.decode_ack(f.payload)
        except proto_v1.ProtoDecodeError:
            return True
        if self._waiting_seq is None or ack.seq != self._waiting_seq:
            return False

        if ack.result == proto_v1.AckResult.OK:
            if self.phase == CHUNK:
                self._next_chunk(now)
                return True
            if self.phase == COMMIT:
                self._finish()
                return True
            # BEGIN: the transfer reply carries the answer; keep waiting for it.
            return True

        if ack.result == proto_v1.AckResult.BUSY:
            if self._busy_left <= 0:
                self._busy_left = 6 if self.phase == COMMIT else BUSY_RETRIES
            self._busy_left -= 1
            if self._busy_left <= 0:
                self._fail("Останови музыку или включи Mute и повтори" if self.phase == COMMIT else "still BUSY after the wait budget")
                return True
            self._waiting_seq = None
            self._pending_send = True
            self._send_at = now + (1.0 if self.phase == COMMIT else BUSY_WAIT_S)
            self._deadline = self._send_at + (5.0 if self.phase == COMMIT else self._timeout)
            return True

        # §26: TOO_LARGE, BAD_ARG, FAILED and NOT_FOUND all abort the transfer and
        # leave the stored preset as it was.
        self._fail(f"{self.phase} answered {ack.result.name}")
        return True

    def _next_chunk(self, now: float) -> None:
        """Send the next piece, or move on to COMMIT when the content is done."""
        if self._offset >= len(self._content):
            self._payload = proto_v1.encode_preset_commit(self._transfer_id, self._crc32)
            self._enter(COMMIT, now)
            return
        if self._chunks >= MAX_CHUNKS:
            self._fail(f"gave up after {MAX_CHUNKS} chunks")
            return
        piece = self._content[self._offset : self._offset + self._max_chunk]
        self._payload = proto_v1.encode_preset_chunk(self._transfer_id, self._offset, piece)
        self._offset += len(piece)
        self._chunks += 1
        self._enter(CHUNK, now)

    # ---- transfer plumbing ----------------------------------------------

    def _enter(self, phase: str, now: float) -> None:
        self.phase = phase
        self._attempts = 0
        self._busy_left = 0
        self._waiting_seq = None
        self._pending_send = True
        self._send_at = now
        self._deadline = now + self._timeout

    def _msg_type(self) -> int:
        if self.phase == BEGIN:
            return proto_v1.MSG_PRESET_BEGIN
        if self.phase == CHUNK:
            return proto_v1.MSG_PRESET_CHUNK
        return proto_v1.MSG_PRESET_COMMIT

    def _do_send(self, now: float, *, retry: bool = False) -> None:
        self._pending_send = False
        self._send_at = 0.0
        # §4.2: a retry repeats the same seq and content.
        seq = self._waiting_seq if retry else None
        sent = self._send(self._msg_type(), self._payload, True, seq)
        if sent is not None:
            self._waiting_seq = sent
        self._deadline = now + (5.0 if self.phase == COMMIT else self._timeout)
        if sent is None:
            self._deadline = now

    def _finish(self) -> None:
        self.phase = DONE
        self._waiting_seq = None
        self.stored = StoredPreset(
            preset_id=self._preset_id,
            name=self._name,
            size=len(self._content),
            crc32=self._crc32,
        )
        log.info(
            "preset stored: %r, %d bytes in %d chunk(s), crc32 0x%08X",
            self._name, len(self._content), self._chunks, self._crc32,
        )
        if self._on_done is not None:
            try:
                self._on_done(self.stored)
            except Exception:
                log.exception("preset transfer: on_done callback failed")

    def _fail(self, reason: str) -> None:
        self.phase = FAILED
        self._waiting_seq = None
        self.stored = None
        log.info("preset transfer failed: %s", reason)
        if self._on_error is not None:
            try:
                self._on_error(reason)
            except Exception:
                log.exception("preset transfer: on_error callback failed")


# ---- reading the list and the content (§26) --------------------------------


@dataclass(frozen=True)
class PresetListPage:
    """One page of ``PRESET_LIST`` (§26), with the counters the caller needs."""

    first_index: int
    items_left: int
    max_size: int
    max_presets: int
    presets: tuple


def collect_list_pages(pages: List[proto_v1.PresetListFrame]) -> PresetListPage:
    """Merge the pages of a paged list read into one view.

    §26 pages by ``first_index`` and reports ``left``, so the caller asks for
    ``first_index + count`` until ``left`` is 0. This is the merge step; it does
    not re-sort, because the module decides the order.
    """
    if not pages:
        return PresetListPage(0, 0, 0, 0, ())
    presets = []
    for page in pages:
        presets.extend(page.presets)
    last = pages[-1]
    return PresetListPage(
        first_index=pages[0].first_index,
        items_left=last.left,
        max_size=last.max_size,
        max_presets=last.max_presets,
        presets=tuple(presets),
    )


def next_list_request(page: proto_v1.PresetListFrame) -> Optional[bytes]:
    """The next ``GET_PRESET_LIST`` payload, or None when the list is complete."""
    if page.left <= 0:
        return None
    return proto_v1.encode_get_preset_list(page.first_index + page.count, 0)


def next_read_request(
    piece: proto_v1.PresetDataFrame, max_chunk: int = proto_v1.PRESET_MAX_CHUNK
) -> Optional[bytes]:
    """The next ``GET_PRESET`` payload for the same preset, or None when whole.

    §26: a reply carries its own ``offset`` and ``total_size``, so the next
    request starts where this piece ended. Asking for more than ``max_chunk``
    would only produce a frame the module has to split again.
    """
    end = piece.end_offset
    if end >= piece.total_size:
        return None
    remaining = min(max_chunk, piece.total_size - end)
    if remaining <= 0:
        return None
    return proto_v1.encode_get_preset(piece.preset_id, end)


def assemble_content(pieces: List[proto_v1.PresetDataFrame]) -> bytes:
    """Join the pieces of one preset, checking they tile ``[0, total_size)``.

    §26 does not promise the pieces arrive in order or without overlap, so this
    places each at its own offset and fails rather than silently returning a
    body with a hole in it.
    """
    if not pieces:
        return b""
    total = pieces[0].total_size
    for piece in pieces:
        if piece.preset_id != pieces[0].preset_id:
            raise ValueError("pieces belong to different presets")
        if piece.total_size != total:
            raise ValueError(
                f"pieces disagree on total_size: {total} vs {piece.total_size}"
            )
    body = bytearray(total)
    filled = bytearray(total)
    for piece in pieces:
        end = piece.end_offset
        if end > total:
            raise ValueError(f"piece at {piece.offset}+{len(piece.data)} runs past {total}")
        body[piece.offset:end] = piece.data
        filled[piece.offset:end] = b"\x01" * len(piece.data)
    missing = filled.count(0)
    if missing:
        raise ValueError(f"preset content is missing {missing} of {total} bytes")
    return bytes(body)


def preset_id_hex(preset_id: bytes) -> str:
    """§26: 16-byte id as lowercase hex for JSON-safe bridge state."""
    if len(preset_id) != proto_v1.PRESET_ID_SIZE:
        raise ValueError(f"preset_id is {len(preset_id)} bytes, must be 16")
    return bytes(preset_id).hex()


def preset_id_from_hex(text: str) -> bytes:
    """Parse a hex preset id from the UI; raises ``ValueError`` on bad input."""
    if not isinstance(text, str):
        raise ValueError("preset id must be a hex string")
    cleaned = text.strip().lower()
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError(f"invalid preset id hex: {text!r}") from exc
    if len(raw) != proto_v1.PRESET_ID_SIZE:
        raise ValueError(f"preset id is {len(raw)} bytes, must be 16")
    return raw


def entry_to_dict(entry: proto_v1.PresetEntry) -> dict:
    """One list row for js_api (no raw bytes)."""
    return {"id": preset_id_hex(entry.preset_id), "name": entry.name}


def summarize_content(content: proto_v1.PresetContentFrame) -> dict:
    """Readable preview of decoded preset content (JSON-safe)."""
    return {
        "record_count": len(content.records),
        "blocks": [
            {"name": rec.name, "on": bool(rec.on)} for rec in content.blocks()
        ],
        "params": [
            {"id": rec.name, "value": rec.value} for rec in content.params()
        ],
        "checks": [rec.name for rec in content.checks()],
        "coordinator_on": content.coord_switch(),
    }


class PresetListReader:
    """Collect the paged ``PRESET_LIST`` of one read (§26).

    Same ownership model as :class:`meters.MeterListReader`: the serial owner
    feeds frames and passes ``send``; this object only decides the next page.
    """

    IDLE = "idle"
    READING = "reading"
    DONE = "done"
    FAILED = "failed"

    def __init__(self, on_done, *, max_pages: int = 64) -> None:
        self._on_done = on_done
        self._max_pages = int(max_pages)
        self.phase = self.IDLE
        self._pages: List[proto_v1.PresetListFrame] = []
        self._next = 0
        self._page_count = 0

    def start(self) -> bytes:
        self.phase = self.READING
        self._pages = []
        self._next = 0
        self._page_count = 0
        return proto_v1.encode_get_preset_list(0, 0)

    @property
    def page_count(self) -> int:
        return self._page_count

    def stop(self) -> None:
        self.phase = self.IDLE
        self._pages = []
        self._next = 0
        self._page_count = 0

    def wants_page(self) -> Optional[bytes]:
        if self.phase != self.READING:
            return None
        if not self._pages:
            return proto_v1.encode_get_preset_list(self._next, 0)
        req = next_list_request(self._pages[-1])
        return req

    def on_frame(self, frame: proto_v1.Frame) -> bool:
        if self.phase != self.READING:
            return False
        if frame.type != proto_v1.MSG_PRESET_LIST:
            return False
        try:
            page = proto_v1.decode_preset_list(frame.payload)
        except proto_v1.ProtoDecodeError:
            self.phase = self.FAILED
            return True
        if page.first_index != self._next:
            return True
        self._pages.append(page)
        self._next = page.first_index + page.count
        self._page_count += 1
        if page.count == 0 and page.left > 0:
            self.phase = self.FAILED
            return True
        if page.left == 0:
            self._finish()
            return True
        if self._page_count >= self._max_pages:
            self.phase = self.FAILED
            return True
        return True

    def _finish(self) -> None:
        self.phase = self.DONE
        merged = collect_list_pages(self._pages)
        if self._on_done is not None:
            self._on_done(merged)


class PresetContentReader:
    """Collect the paged ``GET_PRESET`` body of one stored preset (§26)."""

    IDLE = "idle"
    READING = "reading"
    DONE = "done"
    FAILED = "failed"

    def __init__(self, preset_id: bytes, on_done) -> None:
        self._preset_id = PresetTransfer._check_id(preset_id)
        self._on_done = on_done
        self.phase = self.IDLE
        self._pieces: List[proto_v1.PresetDataFrame] = []

    @property
    def page_count(self) -> int:
        return len(self._pieces)

    def start(self) -> bytes:
        self.phase = self.READING
        self._pieces = []
        return proto_v1.encode_get_preset(self._preset_id, 0)

    def wants_page(self) -> Optional[bytes]:
        if self.phase != self.READING:
            return None
        if not self._pieces:
            return proto_v1.encode_get_preset(self._preset_id, 0)
        return next_read_request(self._pieces[-1])

    def on_frame(self, frame: proto_v1.Frame) -> bool:
        if self.phase != self.READING:
            return False
        if frame.type != proto_v1.MSG_PRESET_DATA:
            return False
        try:
            piece = proto_v1.decode_preset_data(frame.payload)
        except proto_v1.ProtoDecodeError:
            self.phase = self.FAILED
            return True
        if piece.preset_id != self._preset_id:
            return True
        if self._pieces and piece.total_size != self._pieces[0].total_size:
            self.phase = self.FAILED
            return True
        # Ignore duplicate offsets; accept new data.
        for prev in self._pieces:
            if prev.offset == piece.offset:
                return True
        self._pieces.append(piece)
        end = piece.end_offset
        if end >= piece.total_size:
            self._finish()
            return True
        return True

    def _finish(self) -> None:
        self.phase = self.DONE
        try:
            body = assemble_content(self._pieces)
            content = proto_v1.decode_preset_content(body)
        except (ValueError, proto_v1.ProtoDecodeError):
            self.phase = self.FAILED
            return
        if self._on_done is not None:
            self._on_done(content, len(body))
