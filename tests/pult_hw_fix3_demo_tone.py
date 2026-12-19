"""Shared demo bridge helpers for HW-FIX-3 (authorized v1 handshake)."""

from __future__ import annotations

import time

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


def prime_tone_demo(bridge: PultBridge) -> list[tuple[str, object]]:
    """Drive non-flat demo EQ_CURVE via SET_PARAM (DSP fixture in FakeModule)."""
    steps: list[tuple[str, object]] = []
    for pid, val in [
        ("tone.ls_gain", 6.0),
        ("tone.p3_gain", -5.0),
        ("tone.hs_gain", 3.0),
        ("tone.hpf_on", 1.0),
        ("tone.lpf_on", 1.0),
    ]:
        steps.append((pid, bridge.set_param(pid, val)))
        time.sleep(0.12)
    eq = wait_demo_eq_curve(bridge)
    steps.append(("eq_curve", {"ok": eq is not None, "n": len((eq or {}).get("points") or [])}))
    return steps