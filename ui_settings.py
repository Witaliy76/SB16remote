"""Persist pult UI settings under %APPDATA% (pywebview private_mode drops localStorage).

pywebview 6.2.1 defaults ``private_mode=True`` (``webview/__init__.py`` ~139, 173, 198):
"In private mode, cookies and local storage are not preserved." Edge sets
``IsInPrivateModeEnabled`` from that flag (``platforms/edgechromium.py`` ~81).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

APP_DIR_NAME = "SB16Pult"
SETTINGS_FILE = "ui_settings.json"

DEFAULTS: Dict[str, Any] = {
    "language": "auto",
    "preset_write_mode": "now",
    "stereo_restore": None,
    "demo_stereo_restore": None,
    "log_drawer_open": False,
    "log_drawer_height_px": 220,
    # Read-only UART console choice: "off" | "auto" | "COMx". Remembered only —
    # the pult never opens the console on startup.
    "console_mode": "off",
    "console_port": "",
    "log_cats": {
        "action": True,
        "link": True,
        "sound": True,
        "module": True,
        "console": True,
    },
    "log_console_mode": "important",
}


def default_settings_path() -> Path:
    base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / APP_DIR_NAME / SETTINGS_FILE


def load_settings(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load settings; missing/broken file → defaults (never raises to caller)."""
    out = dict(DEFAULTS)
    p = Path(path) if path is not None else default_settings_path()
    try:
        if not p.is_file():
            return out
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return out
        if raw.get("preset_write_mode") in ("now","pause"):
            out["preset_write_mode"] = raw["preset_write_mode"]
        for key in ("stereo_restore", "demo_stereo_restore"):
            if raw.get(key) in ("mono", "stereo", "both"):
                out[key] = raw[key]
        spec = raw.get("spectrum")
        if (isinstance(spec, dict) and spec.get("mode") in ("64", "32", "fill")
                and all(isinstance(spec.get(k), bool) for k in ("on", "peaks"))):
            out["spectrum"] = {k: spec[k] for k in ("mode", "on", "peaks")}
        if isinstance(raw.get("language"), str):
            out["language"] = raw["language"]
        if "log_drawer_open" in raw:
            out["log_drawer_open"] = bool(raw["log_drawer_open"])
        if "log_drawer_height_px" in raw:
            try:
                h = int(raw["log_drawer_height_px"])
                if h > 0:
                    out["log_drawer_height_px"] = h
            except (TypeError, ValueError):
                pass
        mode = raw.get("console_mode")
        if mode in ("off", "auto", "manual"):
            out["console_mode"] = mode
        if isinstance(raw.get("console_port"), str):
            out["console_port"] = raw["console_port"]
        raw_cats = raw.get("log_cats")
        if isinstance(raw_cats, dict):
            cats = dict(DEFAULTS["log_cats"])
            for key in cats:
                if isinstance(raw_cats.get(key), bool):
                    cats[key] = raw_cats[key]
            out["log_cats"] = cats
        mode = raw.get("log_console_mode")
        if mode in ("important", "all"):
            out["log_console_mode"] = mode
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError):
        return dict(DEFAULTS)
    return out


def save_settings(data: Dict[str, Any], path: Optional[Path] = None) -> bool:
    """Write settings atomically-ish. Returns False on failure (app must continue)."""
    p = Path(path) if path is not None else default_settings_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        merged = load_settings(p)
        if data.get("preset_write_mode") in ("now","pause"):
            merged["preset_write_mode"] = data["preset_write_mode"]
        for key in ("stereo_restore", "demo_stereo_restore"):
            if data.get(key) in ("mono", "stereo", "both"):
                merged[key] = data[key]
        spec = data.get("spectrum")
        if (isinstance(spec, dict) and spec.get("mode") in ("64", "32", "fill")
                and all(isinstance(spec.get(k), bool) for k in ("on", "peaks"))):
            merged["spectrum"] = {k: spec[k] for k in ("mode", "on", "peaks")}
        if isinstance(data.get("language"), str):
            merged["language"] = data["language"]
        if "log_drawer_open" in data:
            merged["log_drawer_open"] = bool(data["log_drawer_open"])
        if "log_drawer_height_px" in data:
            merged["log_drawer_height_px"] = max(80, int(data["log_drawer_height_px"]))
        if data.get("console_mode") in ("off", "auto", "manual"):
            merged["console_mode"] = data["console_mode"]
        if isinstance(data.get("console_port"), str):
            merged["console_port"] = data["console_port"]
        if isinstance(data.get("log_cats"), dict):
            cats = dict(merged.get("log_cats") or DEFAULTS["log_cats"])
            for key in cats:
                if isinstance(data["log_cats"].get(key), bool):
                    cats[key] = data["log_cats"][key]
            merged["log_cats"] = cats
        if data.get("log_console_mode") in ("important", "all"):
            merged["log_console_mode"] = data["log_console_mode"]
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(p)
        return True
    except (OSError, TypeError, ValueError):
        return False


def language_catalogs():
    """Discover bundled translations without using paths supplied by the UI."""
    catalogs = {}
    for file in sorted((Path(__file__).parent / "ui" / "locales").glob("*.json")):
        try:
            catalog = json.loads(file.read_text(encoding="utf-8"))
            if (isinstance(catalog, dict) and catalog.get("name")
                    and all(isinstance(v, str) for v in catalog.values())):
                catalogs[file.stem] = catalog
        except (OSError, ValueError):
            continue
    return catalogs
