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
        br._block_write["tone"] = {"status": "pending", "pending": 1}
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
            "state_revision": 440,
            "session_id": 4,
            "boot_id": 1,
        })
        st = br.get_state()
        self.assertEqual(st["bypass"]["on"], 1)
        self.assertEqual(st["bypass_write"]["on"], 1)

    def test_bypass_stale_ack_does_not_override_newer_state(self) -> None:
        br = _bridge()
        br._state["bypass"] = {
            "available": True,
            "on": 0,
            "transitioning": 0,
            "state_revision": 450,
        }
        br._on_bypass_ack({
            "kind": "confirmed",
            "status": "confirmed",
            "on": 1,
            "transitioning": 0,
            "state_revision": 445,
            "session_id": 4,
            "boot_id": 1,
        })
        self.assertEqual(br.get_state()["bypass"]["on"], 0)

    def test_block_event_overrides_stale_ack_patch(self) -> None:
        br = _bridge()
        flags = (
            proto_v1.SLOT_FLAG_PRESENT
            | proto_v1.SLOT_FLAG_IS_BLOCK
            | proto_v1.SLOT_FLAG_CAN_DISABLE
        )
        br._block_write["tone"] = {"status": "pending", "pending": 1}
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
        })
        self.assertTrue(br.get_state()["block_live"]["by_name"]["tone"]["enabled"])
        off_flags = flags & ~proto_v1.SLOT_FLAG_ENABLED
        br._on_block({
            "slot": 0,
            "flags": off_flags,
            "layout_fp": 1,
            "state_revision": 421,
            "origin_session_id": 4,
        })
        tone = br.get_state()["block_live"]["by_name"]["tone"]
        self.assertFalse(tone["enabled"])
        self.assertFalse(tone["effective"])

    def test_eq_series_confirmed_yields_fresh_curve(self) -> None:
        import eq_curve_poll as eqp
        import pathlib
        import sys

        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        from test_transport import FakeClock  # noqa: E402

        clock = FakeClock(10.0)
        sent = []
        snaps = []

        def send(slot, n):
            sent.append((int(slot), int(n)))
            return len(sent)

        fetcher = eqp.EqCurveFetcher(send, snaps.append, lambda _d: None)
        fetcher.configure(slot=0)
        flat = proto_v1.encode_eq_curve(0, 20, 20000, (0, 0, 0))
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        self.assertTrue(fetcher.on_eq_curve(flat, clock(), expected_slot=0))
        self.assertEqual(len(snaps), 1)

        for _ in range(3):
            fetcher.mark_dirty()
            clock.advance(eqp.EQ_MIN_INTERVAL_S + 0.01)
            fetcher.tick(clock(), gate_ok=True, slot=0)
            shaped = proto_v1.encode_eq_curve(0, 20, 20000, (300, 0, 0))
            fetcher.on_eq_curve(shaped, clock(), expected_slot=0)

        self.assertGreaterEqual(len(sent), 3)
        self.assertGreaterEqual(len(snaps), 3)
        self.assertEqual(snaps[-1]["points"][0]["cdeg"], 300)

    def test_tone_param_ack_marks_eq_curve_dirty(self) -> None:
        br = _bridge()
        dirty = {"n": 0}

        class _Tr:
            def __init__(self) -> None:
                self._eq_curve = SimpleNamespace(mark_dirty=lambda: dirty.__setitem__("n", dirty["n"] + 1))

            def request_eq_curve_refresh(self) -> None:
                dirty["n"] += 1

        br._transport = _Tr()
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