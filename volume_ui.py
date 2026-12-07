"""Pure helpers for pult volume / mute / balance UI mapping (protocol v0)."""

from __future__ import annotations

from typing import Dict, Optional, Tuple

# Fader travel shown in the UI (step 0.5 dB).
FADER_MIN_DB = -60.0
FADER_MAX_DB = 0.0
FADER_STEP_DB = 0.5

# Absolute limits for +1/−1 intent accumulation (core D-048 / PROTOCOL).
VOLUME_MIN_DB = -120.0
VOLUME_MAX_DB = 0.0

# Balance slider travel vs core clamp (demo / firmware).
BALANCE_UI_MIN = -12
BALANCE_UI_MAX = 12
BALANCE_CORE_MIN = -60
BALANCE_CORE_MAX = 60

VOLUME_HINT_LOCKED = "Модуль ещё не сообщил громкость"


def db_to_cdb(db: float) -> int:
    return int(round(float(db) * 100.0))


def cdb_to_db(cdb: int) -> float:
    return float(cdb) / 100.0


def clamp_volume_db_core(db: float) -> float:
    return max(VOLUME_MIN_DB, min(VOLUME_MAX_DB, float(db)))


def clamp_volume_cdb_core(cdb: int) -> int:
    return db_to_cdb(clamp_volume_db_core(cdb_to_db(cdb)))


def clamp_balance_core(balance_db: int) -> int:
    return max(BALANCE_CORE_MIN, min(BALANCE_CORE_MAX, int(balance_db)))


def snap_fader_cdb(cdb: int) -> int:
    """Snap to the 0.5 dB fader grid (does not clamp to fader ends)."""
    step = db_to_cdb(FADER_STEP_DB)
    return int(round(int(cdb) / step) * step)


def fader_thumb_cdb(cdb: int) -> int:
    """Map any volume to the fader thumb position (end-stop outside range)."""
    lo = db_to_cdb(FADER_MIN_DB)
    hi = db_to_cdb(FADER_MAX_DB)
    return max(lo, min(hi, int(cdb)))


def balance_thumb(balance_db: int) -> int:
    return max(BALANCE_UI_MIN, min(BALANCE_UI_MAX, int(balance_db)))


def format_volume_readout(cdb: Optional[int], *, locked: bool) -> str:
    if locked or cdb is None:
        return "—"
    return f"{cdb_to_db(cdb):.1f} dB"


def merge_volume_fields(
    base: Dict[str, int],
    *,
    volume_cdb: Optional[int] = None,
    mute: Optional[int] = None,
    balance_db: Optional[int] = None,
) -> Tuple[int, int, int]:
    """Build a full SET_VOLUME triple; omitted fields keep ``base`` unmodified."""
    v = int(base["volume_cdb"] if volume_cdb is None else volume_cdb)
    m = 1 if (base["mute"] if mute is None else mute) else 0
    b = int(base["balance_db"] if balance_db is None else balance_db)
    return v, m, b


def volume_dict(volume_cdb: int, mute: int, balance_db: int) -> Dict[str, int]:
    return {
        "volume_cdb": int(volume_cdb),
        "mute": 1 if mute else 0,
        "balance_db": int(balance_db),
    }
