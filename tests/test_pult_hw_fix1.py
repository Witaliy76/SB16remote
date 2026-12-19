"""HW-FIX-1: host regressions for authoritative live state after confirms."""

from __future__ import annotations

import pathlib
import subprocess
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import proto_v1  # noqa: E402


def _bridge():
    from bridge import PultBridge

    clock = lambda: 10.0
    br = PultBridge(clock=clock)
    br._state["port_open"] = True
    br._state["last_frame_at"] = 10.0
    br._state["link"] = {
        "session_id": 4,
        "boot_id": 1,
        "role": proto_v1.ROLE_CONTROLLER,
        "can_write": True,
    }
    return br


class TestHwFix1Bridge(unittest.TestCase):
    def test_block_ack_confirmed_patches_enabled_before_block_desc(self) -> None:
        br = _bridge()
        flags = proto_v1.SLOT_FLAG_PRESENT | proto_v1.SLOT_FLAG_IS_BLOCK | proto_v1.SLOT_FLAG_CAN_DISABLE
        br._blocks_catalog = {
            "layout_fp": 1,
            "state_revision": 420,
            "records": [{
                "slot": 0,
                "name": "tone",
                "enabled": False,
                "flags": flags,
                "present": True,
                "can_disable": True,
                "auto_off": False,
                "is_block": True,
            }],
        }
        br._on_block_ack({
            "ok": True,
            "kind": "confirmed",
            "status": "confirmed",
            "slot_name": "tone",
            "enabled": 1,
            "pending": None,
        })
        tone = br.get_state()["block_live"]["by_name"]["tone"]
        self.assertTrue(tone["enabled"], tone)
        self.assertTrue(tone["effective"], tone)
        self.assertEqual(tone["status"], "confirmed")

    def test_bypass_ack_confirmed_updates_authoritative_on(self) -> None:
        br = _bridge()
        br._state["bypass"] = {
            "available": True,
            "on": 0,
            "transitioning": 0,
            "state_revision": 440,
        }
        br._on_bypass_ack({
            "kind": "confirmed",
            "status": "confirmed",
            "on": 1,
            "transitioning": 0,
            "pending": None,
        })
        st = br.get_state()
        self.assertEqual(st["bypass"]["on"], 1)
        self.assertEqual(st["bypass_write"]["on"], 1)

    def test_tone_param_ack_marks_eq_curve_dirty(self) -> None:
        br = _bridge()
        dirty = {"n": 0}

        class _Eq:
            def mark_dirty(self) -> None:
                dirty["n"] += 1

        br._transport = SimpleNamespace(_eq_curve=_Eq())
        br._on_param_ack({
            "param_id": "tone.ls_on",
            "kind": "confirmed",
            "status": "confirmed",
            "ok": True,
            "value": 1.0,
            "generation": 3,
        })
        self.assertEqual(dirty["n"], 1)

    def _run_js(self, name: str) -> None:
        import shutil

        node = shutil.which("node")
        if not node:
            self.skipTest("node not on PATH")
        script = pathlib.Path(__file__).with_name(name)
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            cwd=str(script.parent),
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_param_unchanged_clears_stale_confirmed_text(self) -> None:
        self._run_js("pult_hw_fix1_param_unchanged.js")


if __name__ == "__main__":
    unittest.main()