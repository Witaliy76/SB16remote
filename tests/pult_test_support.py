"""Shared test helpers.

Tests must never read or write the real ``%APPDATA%\\SB16Pult\\ui_settings.json``:
every bridge built in a test gets an explicit path from this module.
"""

from __future__ import annotations

import atexit
import itertools
import shutil
import tempfile
from pathlib import Path
from typing import Optional

_ROOT: Optional[Path] = None
_COUNTER = itertools.count(1)


def _root() -> Path:
    global _ROOT
    if _ROOT is None:
        _ROOT = Path(tempfile.mkdtemp(prefix="pult_test_settings_"))
        atexit.register(shutil.rmtree, str(_ROOT), True)
    return _ROOT


def temp_settings_path(tag: str = "") -> Path:
    """Fresh settings file path inside a temp dir (unique per call)."""
    n = next(_COUNTER)
    name = f"ui_settings_{n}{('_' + tag) if tag else ''}.json"
    return _root() / name
