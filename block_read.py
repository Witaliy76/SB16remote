"""Paged GET_BLOCK_DESC reader (§7). Pure state; the serial thread drives it."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Optional, Tuple

import proto_v1

SendFn = Callable[[bytes], Optional[int]]
PAGE_MAX = 0


def _rev_newer(revision: int, than: int) -> bool:
    """True when ``revision`` is strictly newer than ``than`` (u32, §3.2)."""
    rev = int(revision) & 0xFFFFFFFF
    base = int(than) & 0xFFFFFFFF
    if rev == base:
        return False
    return ((rev - base) & 0xFFFFFFFF) < 0x80000000


@dataclass
class BlockCatalog:
    layout_fp: int
    state_revision: int
    records: Tuple[proto_v1.SlotRecord, ...]


class BlockDescSession:
    def __init__(self, send: SendFn) -> None:
        self._send = send
        self._records: List[proto_v1.SlotRecord] = []
        self._next_index = 0
        self._waiting_seq: Optional[int] = None
        self._active = False
        self._layout_fp = 0
        self._slot_count = 0
        self.catalog: Optional[BlockCatalog] = None
        # slot -> (flags, revision, source). source is "page" or "event".
        self._live: Dict[int, Tuple[int, int, str]] = {}
        self._seen_revision: Optional[int] = None

    @property
    def active(self) -> bool:
        return self._active

    def start(self, *, layout_fp: int, slot_count: int) -> None:
        self._records = []
        self._next_index = 0
        self._waiting_seq = None
        self._active = True
        self._layout_fp = int(layout_fp) & 0xFFFFFFFF
        self._slot_count = max(0, int(slot_count))
        self.catalog = None
        self._live = {}
        self._seen_revision = None

    def stop(self) -> None:
        self._active = False
        self._waiting_seq = None

    def request(self) -> Optional[int]:
        if not self._active:
            return None
        payload = proto_v1.encode_get_block_desc(self._next_index, PAGE_MAX)
        seq = self._send(payload)
        if seq is not None:
            self._waiting_seq = int(seq) & 0xFF
        return seq

    def on_ack(self, seq: int, result: int) -> bool:
        if self._waiting_seq is None or int(seq) & 0xFF != int(self._waiting_seq):
            return False
        if int(result) != int(proto_v1.AckResult.OK):
            self.stop()
            return True
        return True

    def _check_frame(
        self,
        first_index: int,
        count: int,
        slots_left: int,
        layout_fp: int,
    ) -> str:
        """Return "" when the page is usable, else a stop reason."""
        if layout_fp != self._layout_fp:
            return f"layout_fp 0x{layout_fp:08X} != expected 0x{self._layout_fp:08X}"
        if first_index != self._next_index:
            return "stale"
        if count == 0:
            if slots_left != 0:
                return f"count 0 with slots_left {slots_left}"
            if self._next_index < self._slot_count:
                return f"empty page but slot_count is {self._slot_count}"
            return "complete"
        if count + first_index > self._slot_count:
            return f"page {first_index}+{count} exceeds slot_count {self._slot_count}"
        implied_left = self._slot_count - (first_index + count)
        if slots_left != implied_left:
            return f"slots_left {slots_left}, page implies {implied_left}"
        if slots_left == 0:
            return "complete"
        return ""

    def on_frame(self, payload: bytes) -> bool:
        """Return True when the catalog is complete or the read failed."""
        if not self._active:
            return False
        try:
            frame = proto_v1.decode_block_desc(payload)
        except proto_v1.ProtoDecodeError:
            self.stop()
            return True
        verdict = self._check_frame(
            int(frame.first_index),
            int(frame.count),
            int(frame.slots_left),
            int(frame.layout_fp),
        )
        if verdict == "stale":
            return False
        if verdict and verdict != "complete":
            self.stop()
            return True
        self._waiting_seq = None
        page_rev = int(frame.state_revision) & 0xFFFFFFFF
        self._note_revision(page_rev)
        if int(frame.count) > 0:
            for rec in frame.records:
                kept = self._remember(int(rec.slot), int(rec.flags), page_rev, "page")
                if kept != (int(rec.flags) & 0xFF):
                    rec = replace(rec, flags=kept)
                self._records.append(rec)
        if verdict == "complete" or int(frame.slots_left) == 0:
            rev = self._seen_revision
            if rev is None:
                rev = page_rev
            self.catalog = BlockCatalog(
                layout_fp=int(frame.layout_fp),
                state_revision=int(rev) & 0xFFFFFFFF,
                records=tuple(self._records),
            )
            self._active = False
            return True
        self._next_index = int(frame.first_index) + int(frame.count)
        return False

    def note_block_event(self, slot: int, flags: int, state_revision: int) -> None:
        """Keep a BLOCK_EVENT that arrives before the paged read has finished.

        §3.2: pages and events are applied in receive order. A later page does
        not bury an event whose revision is already at least as new.
        """
        if not self._active:
            return
        kept = self._remember(int(slot), int(flags), int(state_revision), "event")
        for index, rec in enumerate(self._records):
            if int(rec.slot) == int(slot):
                self._records[index] = replace(rec, flags=kept)
                return

    def _remember(self, slot: int, flags: int, revision: int, source: str) -> int:
        slot = int(slot)
        rev = int(revision) & 0xFFFFFFFF
        fl = int(flags) & 0xFF
        prev = self._live.get(slot)
        if prev is not None:
            prev_flags, prev_rev, prev_source = prev
            if source == "page" and prev_source == "event" and not _rev_newer(rev, int(prev_rev)):
                return int(prev_flags)
            if source == "event" and not _rev_newer(rev, int(prev_rev)):
                return int(prev_flags)
        self._live[slot] = (fl, rev, source)
        self._note_revision(rev)
        return fl

    def _note_revision(self, revision: int) -> None:
        rev = int(revision) & 0xFFFFFFFF
        if self._seen_revision is None or _rev_newer(rev, int(self._seen_revision)):
            self._seen_revision = rev