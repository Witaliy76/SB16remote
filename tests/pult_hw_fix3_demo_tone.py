"""Shared demo bridge helpers for HW-FIX-3 (authorized v1 handshake)."""

from __future__ import annotations

import json
import time
from typing import Any

from bridge import PultBridge


def wait_can_write(bridge: PultBridge, timeout_s: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if (bridge.get_state().get("link") or {}).get("can_write"):
            return True
        time.sleep(0.05)
    return False


def wait_demo_eq_curve(bridge: PultBridge, timeout_s: float = 10.0) -> dict | None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        eq = bridge.get_state().get("eq_curve")
        if eq and eq.get("points"):
            dbs = [float(p.get("db", 0)) for p in eq["points"]]
            if len(dbs) >= 2 and max(dbs) - min(dbs) > 0.5:
                return eq
        time.sleep(0.08)
    return None


def wait_param_live(
    bridge: PultBridge,
    pid: str,
    value: float,
    timeout_s: float = 8.0,
    tol: float = 0.15,
) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        live = (bridge.get_state().get("param_live") or {}).get("by_id", {}).get(pid)
        if live and live.get("value") is not None:
            if abs(float(live["value"]) - float(value)) <= tol:
                if str(live.get("status") or "") in ("live", "confirmed", "unchanged"):
                    return live
        time.sleep(0.08)
    return None


def sync_ui_from_bridge(bridge: PultBridge, webview_window: Any) -> None:
    st = bridge.get_state()
    payload = json.dumps(st, ensure_ascii=False)
    webview_window.evaluate_js(
        f"(function(){{var s={payload};"
        "if(window.__pultUi)window.__pultUi.applyState(s);return true;})()"
    )
    time.sleep(0.12)


def prime_tone_demo(bridge: PultBridge) -> list[tuple[str, object]]:
    """Drive non-flat demo EQ_CURVE via SET_PARAM (DSP fixture in FakeModule)."""
    steps: list[tuple[str, object]] = []
    for pid, val in [
        ("tone.ls_gain", 6.0),
        ("tone.p3_gain", -5.0),
        ("tone.hs_gain", 3.0),
        ("tone.hpf_on", 1.0),
        ("tone.lpf_on", 1.0),
        ("tone.hpf_freq", 80.0),
        ("tone.lpf_freq", 12000.0),
    ]:
        res = bridge.set_param(pid, val)
        steps.append((pid, res))
        wait_param_live(bridge, pid, val, timeout_s=6.0)
        time.sleep(0.08)
    eq = wait_demo_eq_curve(bridge)
    steps.append(("eq_curve", {"ok": eq is not None, "n": len((eq or {}).get("points") or [])}))
    return steps