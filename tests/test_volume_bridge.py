"""Volume lock / intent rules on PultBridge (protocol v0)."""

from __future__ import annotations

import pathlib
import sys
import threading
import time
import unittest
from typing import List, Optional, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import transport as tr  # noqa: E402
from bridge import NO_REPLY_S, PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from test_transport import FakeClock, FakeSerial, RecordingCallbacks, decode_tx, wait_until  # noqa: E402


class CountingTransport(tr.PultTransport):
    """Transport that records set_volume triples for lock tests."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sent: List[Tuple[int, int, int]] = []
        self._orig_set = super().set_volume

    def set_volume(
        self, volume_cdb: int, mute: int, balance_db: int, gen: int = 0
    ) -> None:
        self.sent.append((int(volume_cdb), 1 if mute else 0, int(balance_db)))
        self._orig_set(volume_cdb, mute, balance_db, gen=gen)


class TestVolumeBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()

    def tearDown(self) -> None:
        if getattr(self, "bridge", None) is not None:
            self.bridge.close()

    def _start_demo(self, *, volume_on_subscribe: bool = False) -> PultBridge:
        self.bridge = PultBridge(
            demo=True,
            volume_on_subscribe=volume_on_subscribe,
            clock=self.clock,
            settings_path=temp_settings_path("vol_bridge"),
        )
        self.bridge.start()
        self.assertTrue(wait_until(
            lambda: self.bridge.get_state()["link_status"] == "online", timeout_s=2.0
        ))
        return self.bridge

    def test_locked_until_first_volume_no_frame_sent(self):
        b = self._start_demo(volume_on_subscribe=False)
        st = b.get_state()
        self.assertTrue(st["volume_ui"]["locked"])
        self.assertEqual(st["volume_ui"]["readout"], "—")
        self.assertTrue(st["volume_ui"]["hint"])
        # Spy transport.set_volume
        sent = []
        orig = b._transport.set_volume

        def spy(cdb, mute, bal, gen=0):
            sent.append((cdb, mute, bal))
            return orig(cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        res = b.apply_volume(volume_cdb=-1000)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "locked")
        self.assertEqual(sent, [])
        res2 = b.nudge_volume(1.0)
        self.assertFalse(res2["ok"])
        self.assertEqual(sent, [])

    def test_unlock_via_volume_on_subscribe(self):
        b = self._start_demo(volume_on_subscribe=True)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0
        ))
        ui = b.get_state()["volume_ui"]
        self.assertEqual(ui["volume_cdb"], -1400)
        self.assertFalse(ui["hint"])

    def test_unlock_via_console_volume_key(self):
        b = self._start_demo(volume_on_subscribe=False)
        self.assertTrue(b.get_state()["volume_ui"]["locked"])
        b.demo_action("volume_key", 1.0)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0
        ))
        self.assertEqual(b.get_state()["volume_ui"]["volume_cdb"], -1300)

    def test_set_volume_merges_out_of_range_fields(self):
        b = self._start_demo(volume_on_subscribe=False)
        # Inject an out-of-range module report directly.
        b._on_volume({"volume_cdb": -8000, "mute": 0, "balance_db": 30, "owner": 0})
        self.assertFalse(b.get_state()["volume_ui"]["locked"])
        self.assertEqual(b.get_state()["volume_ui"]["volume_cdb"], -8000)
        self.assertEqual(b.get_state()["volume_ui"]["fader_cdb"], -6000)
        self.assertEqual(b.get_state()["volume_ui"]["balance_thumb"], 12)

        sent = []
        orig = b._transport.set_volume

        def spy(cdb, mute, bal, gen=0):
            sent.append((cdb, mute, bal))
            return orig(cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        res = b.apply_volume(mute=1)
        self.assertTrue(res["ok"])
        self.assertEqual(sent[-1], (-8000, 1, 30))

    def test_nudge_accumulates_and_clamps(self):
        b = self._start_demo(volume_on_subscribe=False)
        b._on_volume({"volume_cdb": -50, "mute": 0, "balance_db": 0, "owner": 0})
        sent = []
        orig = b._transport.set_volume

        def spy(cdb, mute, bal, gen=0):
            sent.append((cdb, mute, bal))
            return orig(cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        b.nudge_volume(1.0)
        b.nudge_volume(1.0)
        self.assertEqual(sent[-1][0], 0)  # cannot exceed 0
        b.nudge_volume(-1.0)
        self.assertEqual(sent[-1][0], -100)
        # Deep nudge toward floor
        for _ in range(130):
            b.nudge_volume(-1.0)
        self.assertEqual(sent[-1][0], -12000)

    def test_no_snap_back_until_ack_then_echo(self):
        b = self._start_demo(volume_on_subscribe=False)
        b._on_volume({"volume_cdb": -1400, "mute": 0, "balance_db": 0, "owner": 0})
        # User intent
        b.apply_volume(volume_cdb=-2000, gesture="move")
        self.assertEqual(b.get_state()["volume_ui"]["volume_cdb"], -2000)
        # Stale/older echo must not move controls
        b._on_volume({"volume_cdb": -1400, "mute": 0, "balance_db": 0, "owner": 0})
        self.assertEqual(b.get_state()["volume_ui"]["volume_cdb"], -2000)
        self.assertTrue(b.get_state()["volume_ui"]["has_intent"])
        # ACK OK for newest → wait for next DSP_VOLUME
        gen = b._vol_intent_gen
        b._on_volume_ack({"ok": True, "volume": (-2000, 0, 0), "gen": gen, "result": 0})
        self.assertTrue(b.get_state()["volume_ui"]["has_intent"])
        # Echo (values need not match exactly)
        b._on_volume({"volume_cdb": -1999, "mute": 0, "balance_db": 0, "owner": 0})
        self.assertFalse(b.get_state()["volume_ui"]["has_intent"])
        self.assertEqual(b.get_state()["volume_ui"]["volume_cdb"], -1999)

    def test_failed_ack_drops_intent_shows_reported(self):
        b = self._start_demo(volume_on_subscribe=False)
        b._on_volume({"volume_cdb": -1400, "mute": 0, "balance_db": 2, "owner": 0})
        b.apply_volume(volume_cdb=-3000)
        self.assertEqual(b.get_state()["volume_ui"]["volume_cdb"], -3000)
        gen = b._vol_intent_gen
        b._on_volume_ack({
            "ok": False, "volume": (-3000, 0, 2), "gen": gen, "result": codec.ACK_FAILED
        })
        ui = b.get_state()["volume_ui"]
        self.assertFalse(ui["has_intent"])
        self.assertEqual(ui["volume_cdb"], -1400)
        self.assertEqual(ui["balance_db"], 2)

    def test_lock_on_disconnect_and_no_replay(self):
        b = self._start_demo(volume_on_subscribe=False)
        b.demo_action("volume_key", 1.0)
        self.assertTrue(wait_until(lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0))
        b.apply_volume(volume_cdb=-500)
        b.demo_action("unplug")
        self.assertTrue(wait_until(lambda: not b.get_state()["port_open"], timeout_s=3.0))
        st = b.get_state()
        self.assertTrue(st["volume_ui"]["locked"])
        self.assertIsNone(st["volume"])
        # Replug: must stay locked until a new DSP_VOLUME (no replay of -500).
        b.demo_action("replug")
        self.assertTrue(wait_until(lambda: b.get_state()["link_status"] == "online", timeout_s=4.0))
        self.assertTrue(b.get_state()["volume_ui"]["locked"])
        sent = []
        orig = b._transport.set_volume

        def spy(cdb, mute, bal, gen=0):
            sent.append((cdb, mute, bal))
            return orig(cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        time.sleep(0.3)
        self.assertEqual(sent, [])

    def _spy_set_volume(self, b: PultBridge):
        sent = []
        orig = b._transport.set_volume

        def spy(cdb, mute, bal, gen=0):
            sent.append((int(cdb), 1 if mute else 0, int(bal)))
            return orig(cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        return sent

    def _assert_ui_matches_module(self, b: PultBridge) -> None:
        snap = b._demo_module.snapshot()
        ui = b.get_state()["volume_ui"]
        self.assertFalse(ui["locked"])
        self.assertFalse(ui["has_intent"])
        self.assertEqual(ui["volume_cdb"], snap["vol_cdb"])
        self.assertEqual(ui["mute"], snap["mute"])
        self.assertEqual(ui["balance_db"], snap["balance"])

    def _wait_booted_logged(self, b: PultBridge) -> int:
        """Return log seq of the latest boot line once the host has processed it."""
        before = int(b.get_state().get("log_meta", {}).get("last_seq") or 0)
        boot_text = "Модуль перезагрузился"

        def seen():
            for e in b.get_logs(before).get("lines") or []:
                if e.get("text") == boot_text:
                    return True
            return False

        self.assertTrue(wait_until(seen, timeout_s=2.0))
        for e in reversed(b.get_logs(before).get("lines") or []):
            if e.get("text") == boot_text:
                return int(e.get("seq") or 0)
        self.fail("boot log missing")

    def test_booted_no_set_volume_until_user_action(self):
        """After host processes BOOTED: no SET_VOLUME until a new user action."""
        b = self._start_demo(volume_on_subscribe=True)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0
        ))
        sent = self._spy_set_volume(b)
        b.apply_volume(volume_cdb=-900)
        b.demo_action("reboot")
        self._wait_booted_logged(b)
        n_after_booted = len(sent)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=3.0
        ))
        self._assert_ui_matches_module(b)
        self.assertEqual(
            sent[n_after_booted:], [],
            f"host resent SET_VOLUME after BOOTED without user action: {sent[n_after_booted:]}",
        )

    def test_booted_unlock_matches_module_after_volume_on_wire(self):
        """In-flight SET_VOLUME applied by demo before/with reboot → unlock to that truth."""
        b = self._start_demo(volume_on_subscribe=True)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0
        ))
        b.apply_volume(volume_cdb=-4000)
        # Allow the demo module to apply the command on the open port.
        self.assertTrue(wait_until(
            lambda: b._demo_module.snapshot()["vol_cdb"] == -4000, timeout_s=2.0
        ))
        b.demo_action("reboot")
        self._wait_booted_logged(b)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=3.0
        ))
        self._assert_ui_matches_module(b)

    def _lost_command_before_tx(self, mutate) -> None:
        """User intent never reaches the wire; after reboot unlock = module, nothing resent."""
        b = self._start_demo(volume_on_subscribe=True)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0
        ))
        # Known module baseline.
        mod = b._demo_module
        with mod._lock:
            mod._vol_cdb = -4000
            mod._mute = 0
            mod._balance = 0
        b._on_volume({"volume_cdb": -4000, "mute": 0, "balance_db": 0, "owner": 0})

        blocked = []
        def no_tx(cdb, mute, bal, gen=0):
            blocked.append((int(cdb), 1 if mute else 0, int(bal)))
            # Intentionally do not forward — command "lost" (never on the wire).

        b._transport.set_volume = no_tx  # type: ignore
        mutate(b)
        self.assertTrue(blocked)
        self.assertTrue(b.get_state()["volume_ui"]["has_intent"])

        after = []
        orig = tr.PultTransport.set_volume

        def spy(cdb, mute, bal, gen=0):
            after.append((int(cdb), 1 if mute else 0, int(bal)))
            return orig(b._transport, cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        b.demo_action("reboot")
        self._wait_booted_logged(b)
        n_after = len(after)
        self.assertTrue(wait_until(
            lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=3.0
        ))
        self._assert_ui_matches_module(b)
        snap = mod.snapshot()
        self.assertEqual(snap["vol_cdb"], -4000)
        self.assertEqual(snap["mute"], 0)
        self.assertEqual(snap["balance"], 0)
        self.assertEqual(
            after[n_after:], [], f"discarded intent was resent: {after[n_after:]}"
        )

    def test_booted_lost_mute_unlocks_to_module(self):
        self._lost_command_before_tx(lambda b: b.toggle_mute())

    def test_booted_lost_balance_unlocks_to_module(self):
        self._lost_command_before_tx(lambda b: b.apply_volume(balance_db=6))

    def test_booted_lost_volume_unlocks_to_module(self):
        self._lost_command_before_tx(lambda b: b.apply_volume(volume_cdb=-500))

    def test_toggle_mute_from_intent_not_stale_ui(self):
        b = self._start_demo(volume_on_subscribe=False)
        b._on_volume({"volume_cdb": -1400, "mute": 0, "balance_db": 0, "owner": 0})
        sent = []
        orig = b._transport.set_volume

        def spy(cdb, mute, bal, gen=0):
            sent.append((cdb, mute, bal))
            return orig(cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        r1 = b.toggle_mute()
        r2 = b.toggle_mute()
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertEqual(sent[-2][1], 1)
        self.assertEqual(sent[-1][1], 0)
        self.assertEqual(b.get_state()["volume_ui"]["mute"], 0)

    def test_lock_on_no_reply(self):
        b = self._start_demo(volume_on_subscribe=False)
        b.demo_action("volume_key", 1.0)
        self.assertTrue(wait_until(lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0))
        b.apply_volume(volume_cdb=-700)
        b.demo_action("stop_meters", True)
        self.clock.advance(NO_REPLY_S + 0.05)
        st = b.get_state()
        self.assertEqual(st["link_status"], "no_reply")
        self.assertTrue(st["volume_ui"]["locked"])

    def test_console_key_updates_when_idle(self):
        b = self._start_demo(volume_on_subscribe=False)
        b.demo_action("volume_key", 1.0)
        self.assertTrue(wait_until(lambda: not b.get_state()["volume_ui"]["locked"], timeout_s=2.0))
        before = b.get_state()["volume_ui"]["volume_cdb"]
        b.demo_action("volume_key", 1.0)
        self.assertTrue(wait_until(
            lambda: b.get_state()["volume_ui"]["volume_cdb"] == before + 100, timeout_s=2.0
        ))

    def test_gesture_end_always_queues(self):
        b = self._start_demo(volume_on_subscribe=False)
        b._on_volume({"volume_cdb": -1000, "mute": 0, "balance_db": 0, "owner": 0})
        sent = []
        orig = b._transport.set_volume

        def spy(cdb, mute, bal, gen=0):
            sent.append((cdb, mute, bal))
            return orig(cdb, mute, bal, gen=gen)

        b._transport.set_volume = spy  # type: ignore
        b.apply_volume(volume_cdb=-1500, gesture="start")
        self.assertEqual(sent, [])
        b.apply_volume(volume_cdb=-1500, gesture="move")
        n = len(sent)
        self.assertGreaterEqual(n, 1)
        b.apply_volume(volume_cdb=-1500, gesture="end")
        self.assertGreaterEqual(len(sent), n + 1)
        self.assertEqual(sent[-1][0], -1500)


class TestDemoVolumeClamp(unittest.TestCase):
    def test_set_volume_clamps_like_core(self):
        from demo_module import FakeModule

        m = FakeModule()
        m.on_host_connected()
        frame = codec.encode_frame(
            codec.MSG_DSP_SET_VOLUME,
            codec.pack_set_volume(-20000, 0, 90),
            codec.FLAG_WANT_ACK,
            1,
        )
        m.feed_from_host(frame)
        snap = m.snapshot()
        self.assertEqual(snap["vol_cdb"], -12000)
        self.assertEqual(snap["balance"], 60)


if __name__ == "__main__":
    unittest.main()
