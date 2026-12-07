"""Output meter dB ↔ bar height mapping (mockup piecewise-linear scale).

Labels and bar heights share the same marks so a reading of -12 dB sits
exactly on the -12 label, etc.
"""

from __future__ import annotations

from typing import List, Optional, Sequence

# Mockup scale (top → bottom), equal visual spacing between consecutive marks.
METER_MARKS_DB: List[float] = [0, -3, -6, -9, -12, -15, -18, -24, -30, -36, -42, -48]


def db_to_meter_pct(db: Optional[float], marks: Sequence[float] = None) -> float:
    """Map dB to bar height percent (0 = bottom/-48, 100 = top/0)."""
    if db is None:
        return 0.0
    marks = list(METER_MARKS_DB if marks is None else marks)
    if not marks:
        return 0.0
    if db >= marks[0]:
        return 100.0
    if db <= marks[-1]:
        return 0.0
    n = len(marks) - 1
    for i in range(n):
        hi = marks[i]
        lo = marks[i + 1]
        if lo <= db <= hi:
            # Equal label spacing: mark i at top fraction i/n from the top.
            t = (hi - db) / (hi - lo) if hi != lo else 0.0
            top_frac = (i + t) / n
            return (1.0 - top_frac) * 100.0
    return 0.0


def meter_label_positions(marks: Sequence[float] = None) -> List[dict]:
    """Self-check helper: each mark's expected CSS top% (0 = top of scale)."""
    marks = list(METER_MARKS_DB if marks is None else marks)
    n = len(marks) - 1
    out = []
    for i, db in enumerate(marks):
        top_pct = (i / n) * 100.0 if n else 0.0
        height_pct = db_to_meter_pct(db, marks)
        out.append({"db": db, "top_pct": top_pct, "height_pct": height_pct})
    return out
