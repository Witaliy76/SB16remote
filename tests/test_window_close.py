"""Closing with answers still queued on the window thread. WinForms is faked:
Invoke queues a call and waits; destroying the window fails whatever is queued."""
import queue
import threading
import time
import unittest

import window_close
from window_close import CloseGate


class Disposed(Exception):
    pass


class FakeWindow:
    def __init__(self):
        self.calls = queue.Queue()
        self.alive = True
        self.errors = []
        self.on_closing = None
        self.ui = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while self.alive:
            fn, done, out = self.calls.get()
            fn()
            done.set()
        while not self.calls.empty():
            _fn, done, out = self.calls.get()
            out.append(Disposed())
            done.set()

    def invoke(self, fn, wait=True):
        if not self.alive:
            raise Disposed()
        done, out = threading.Event(), []
        self.calls.put((fn, done, out))
        if wait:
            if not done.wait(5):
                raise AssertionError("window thread is stuck")
            if out:
                raise out[0]

    def evaluate_js(self, script):
        self.invoke(lambda: None)
        return script

    def try_close(self):
        if self.on_closing() is not False:
            self.alive = False

    def destroy(self):
        self.invoke(self.try_close)

    def answer(self):
        try:
            self.evaluate_js("x")
        except Disposed as e:
            self.errors.append(e)


def close_with_two_answers(gate):
    """The owner's case: two polls answer while the window thread is busy."""
    w = FakeWindow()
    closed = []
    on_closing = CloseGate(w, lambda: closed.append(1)).on_closing if gate \
        else (lambda: closed.append(1))
    polls = [threading.Thread(target=w.answer) for _ in range(2)]

    def busy_then_close():
        for p in polls:
            p.start()
        until = time.monotonic() + 2
        while w.calls.qsize() < 2 and time.monotonic() < until:
            time.sleep(.001)
        w.try_close()

    w.on_closing = on_closing
    w.calls.put((busy_then_close, threading.Event(), []))
    w.ui.start()
    w.ui.join(4)
    for p in polls:
        p.join(2)
    return w, closed


class WindowClose(unittest.TestCase):
    def test_without_the_gate_both_answers_fail(self):
        w, _ = close_with_two_answers(False)
        self.assertEqual(len(w.errors), 2)

    def test_queued_answers_arrive_before_the_window_goes(self):
        for _ in range(20):
            w, closed = close_with_two_answers(True)
            self.assertFalse(w.ui.is_alive())
            self.assertEqual((w.errors, closed), ([], [1]))

    def test_idle_window_closes_at_once_and_late_answers_are_dropped(self):
        w = FakeWindow()
        closed = []
        gate = CloseGate(w, lambda: closed.append(1))
        self.assertTrue(gate.on_closing())
        self.assertEqual(closed, [1])
        self.assertIsNone(w.evaluate_js("late"))

    def test_stuck_answer_does_not_hold_the_window(self):
        w = FakeWindow()
        hold, entered, destroyed = threading.Event(), threading.Event(), threading.Event()
        w.evaluate_js = lambda s: (entered.set(), hold.wait(5))
        w.destroy = destroyed.set
        old, window_close.DRAIN_S = window_close.DRAIN_S, .05
        try:
            gate = CloseGate(w, lambda: None)
            t = threading.Thread(target=w.evaluate_js, args=("x",))
            t.start()
            self.assertTrue(entered.wait(2))
            self.assertFalse(gate.on_closing())
            self.assertFalse(gate.on_closing())     # a second click changes nothing
            self.assertTrue(destroyed.wait(2))
            self.assertTrue(gate.on_closing())
        finally:
            window_close.DRAIN_S = old
            hold.set()
        t.join(2)

    def test_errors_before_closing_stay_visible(self):
        w = FakeWindow()
        w.evaluate_js = lambda s: 1 / 0
        gate = CloseGate(w, lambda: None)
        with self.assertRaises(ZeroDivisionError):
            w.evaluate_js("x")
        self.assertTrue(gate.on_closing())


if __name__ == "__main__":
    unittest.main()
