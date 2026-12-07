"""Pure helpers to fit the pult window into the screen work area."""

from __future__ import annotations

from typing import Dict, Tuple

PREFERRED_SIZE = (1440, 900)
PREFERRED_MIN_SIZE = (1100, 700)


def fit_window_to_work_area(
    preferred_size: Tuple[int, int] = PREFERRED_SIZE,
    preferred_min_size: Tuple[int, int] = PREFERRED_MIN_SIZE,
    work_size: Tuple[int, int] = (1920, 1080),
    work_origin: Tuple[int, int] = (0, 0),
) -> Dict[str, object]:
    """Clamp preferred window size to the work area and center it.

    All sizes are in the same logical pixel units that pywebview uses for
    ``width`` / ``height`` / ``min_size`` / ``x`` / ``y``.

    Returns dict with keys: width, height, min_size (w, h), x, y.
    """
    pref_w, pref_h = preferred_size
    min_pref_w, min_pref_h = preferred_min_size
    work_w, work_h = work_size
    origin_x, origin_y = work_origin

    if pref_w < 1 or pref_h < 1:
        raise ValueError("preferred_size must be positive")
    if work_w < 1 or work_h < 1:
        raise ValueError("work_size must be positive")
    if min_pref_w < 1 or min_pref_h < 1:
        raise ValueError("preferred_min_size must be positive")

    width = min(pref_w, work_w)
    height = min(pref_h, work_h)
    # Keep a usable floor if the work area is tiny, but never exceed work area.
    width = max(1, width)
    height = max(1, height)

    min_w = min(min_pref_w, width, work_w)
    min_h = min(min_pref_h, height, work_h)
    min_w = max(1, min_w)
    min_h = max(1, min_h)

    x = origin_x + max(0, (work_w - width) // 2)
    y = origin_y + max(0, (work_h - height) // 2)

    return {
        "width": int(width),
        "height": int(height),
        "min_size": (int(min_w), int(min_h)),
        "x": int(x),
        "y": int(y),
    }


def work_area_from_webview_screen(screen) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """Extract ((width, height), (x, y)) from a pywebview Screen object.

    ``screen.frame`` is the platform work-area object (on WinForms:
    ``System.Drawing.Rectangle`` WorkingArea). Falls back to Bounds-sized
    ``screen.width`` / ``screen.height`` when frame is missing.
    """
    origin = (int(getattr(screen, "x", 0) or 0), int(getattr(screen, "y", 0) or 0))
    size = (int(screen.width), int(screen.height))
    frame = getattr(screen, "frame", None)
    if frame is not None:
        try:
            fw = int(frame.Width)
            fh = int(frame.Height)
            fx = int(frame.X)
            fy = int(frame.Y)
            if fw > 0 and fh > 0:
                return (fw, fh), (fx, fy)
        except Exception:
            pass
    return size, origin
