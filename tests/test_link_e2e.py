"""End-to-end: the v1.0 handshake of §1.1 through the real transport.

The unit tests drive :class:`connection_session.ConnectionSession` with frames
and a fake clock. This file checks the other half: that
:class:`transport.PultTransport` runs the handshake before the model read, that
a module which does not answer it still gets the v0.1 read, and that the link is
reported exactly once per connection.

No COM port is opened: the demo module and its ``DemoSerial`` stand in for the
board, which is the same wiring ``app.py --demo`` uses.
"""

import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import demo_module as dm  # noqa: E402
import proto_v1  # noqa: E402
import transport as tr  # noqa: E402


def wait_until(pred, timeout_s: float = 3.0, step_s: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step_s)
    return pred()


class Recorder:
    """Callbacks that keep everything the transport reported."""

    def __init__(self) -> None:
        self.links = []
        self.models = []
        self.meters = []
        self.events = []
        self.pongs = []

    def as_callbacks(self) -> tr.TransportCallbacks:
        return tr.TransportCallbacks(
            on_connection=lambda ok, port: None,
            on_pong=self.pongs.append,
            on_volume=lambda v: None,
            on_meters=self.meters.append,
            on_event=self.events.append,
            on_log=lambda lg: None,
            on_stats=lambda s: None,
            on_error=lambda e: None,
            on_link=self.links.append,
            on_model=self.models.append,
        )


class LinkHarness:
    """A transport over the demo module, with the handshake switched on or off."""

    def __init__(self, *, v1_handshake: bool = True, model_version: int = 1) -> None:
        self.rec = Recorder()
        self.module = dm.FakeModule(
            model_version=model_version, v1_handshake=v1_handshake
        )
        mod, factory, find_port, _ = dm.make_demo_transport_hooks(self.module)
        self.transport = tr.PultTransport(
            self.rec.as_callbacks(), serial_factory=factory, find_port=find_port
        )

    def __enter__(self) -> "LinkHarness":
        self.transport.start()
        return self

    def __exit__(self, *exc) -> None:
        self.transport.stop()

    def session(self):
        return self.transport._conn


class TestHandshakeThroughTransport(unittest.TestCase):
    def test_link_is_reported_and_the_model_read_follows(self):
        with LinkHarness() as h:
            self.assertTrue(
                wait_until(lambda: bool(h.rec.links)), "the handshake must finish"
            )
            link = h.rec.links[0]
            self.assertFalse(link.implicit_session, "the demo announces bit 0")
            self.assertEqual(link.info.major, 1)
            self.assertEqual(link.device.name, "SB16 (demo)")
            self.assertEqual(link.granted_role, proto_v1.ROLE_CONTROLLER)
            self.assertTrue(link.can_write)

            # §1.1: CAPS/DESC/STATE come after the session is agreed.
            self.assertTrue(
                wait_until(lambda: bool(h.rec.models)),
                "the model read must follow the handshake",
            )
            self.assertEqual(h.session().phase, "done")

    def test_link_reported_once_per_connection(self):
        with LinkHarness() as h:
            self.assertTrue(wait_until(lambda: bool(h.rec.links)))
            self.assertTrue(wait_until(lambda: bool(h.rec.models)))
            time.sleep(0.2)
            self.assertEqual(len(h.rec.links), 1)

    def test_pong_still_reaches_the_old_callback(self):
        """The handshake consumes the PONG; ``on_pong`` must not go dark."""
        with LinkHarness() as h:
            self.assertTrue(wait_until(lambda: bool(h.rec.pongs)))
            self.assertEqual(h.rec.pongs[0]["proto"], proto_v1.DSP_PROTO_VERSION_V1)

    def test_meters_keep_flowing_after_the_handshake(self):
        with LinkHarness() as h:
            self.assertTrue(wait_until(lambda: bool(h.rec.links)))
            self.assertTrue(wait_until(lambda: bool(h.rec.meters)))

    def test_booted_repeats_the_handshake(self):
        with LinkHarness() as h:
            self.assertTrue(wait_until(lambda: len(h.rec.links) >= 1))
            h.module.reboot()
            self.assertTrue(
                wait_until(lambda: len(h.rec.links) >= 2),
                "BOOTED discards the session; §1 must run again",
            )


class TestFallbacks(unittest.TestCase):
    def test_module_without_protocol_info_still_gets_the_model_read(self):
        """§1.2: this module is not DFE v1.0, but CAPS/DESC/STATE still work."""
        rec = Recorder()
        # v1_handshake off on the module: PROTOCOL_INFO stays unanswered, so the
        # handshake gives up and the transport falls back to the v0.1 read.
        mod, factory, find_port, _ = dm.make_demo_transport_hooks(
            dm.FakeModule(model_version=1, v1_handshake=False)
        )
        t = tr.PultTransport(rec.as_callbacks(), serial_factory=factory, find_port=find_port)
        try:
            t.start()
            self.assertTrue(
                wait_until(lambda: bool(rec.models), timeout_s=6.0),
                "the fallback must still read the model",
            )
            self.assertEqual(rec.links, [], "no link was agreed, so none is reported")
        finally:
            t.stop()

    def test_handshake_off_sends_no_v1_requests(self):
        """Default behaviour must stay byte-for-byte the old path."""
        rec = Recorder()
        mod, factory, find_port, _ = dm.make_demo_transport_hooks(
            dm.FakeModule(model_version=1, v1_handshake=True)
        )
        t = tr.PultTransport(
            tr.TransportCallbacks(
                on_connection=lambda ok, port: None,
                on_pong=lambda v: None,
                on_volume=lambda v: None,
                on_meters=lambda m: None,
                on_event=lambda e: None,
                on_log=lambda lg: None,
                on_stats=lambda s: None,
                on_error=lambda e: None,
                on_model=rec.models.append,
            ),
            serial_factory=factory, find_port=find_port,
        )
        try:
            t.start()
            self.assertTrue(wait_until(lambda: bool(rec.models)))
            self.assertIsNone(t._conn, "without on_link the handshake is not created")
        finally:
            t.stop()


if __name__ == "__main__":
    unittest.main()
