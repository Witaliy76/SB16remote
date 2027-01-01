"""Close the window only after the answers already on their way have arrived.

pywebview hands every js_api result back with window.evaluate_js, queued on the
window thread. A result still queued when the window dies raises
ObjectDisposedException. Polling makes that likely: closing also stops the
transport on the same thread, and results pile up meanwhile.

No exception is caught here: a failure before closing stays visible.
"""
import threading

DRAIN_S = 1.0


class CloseGate:
    def __init__(self, window, close):
        self._window = window
        self._close = close             # the last thing before the window goes
        self._evaluate = window.evaluate_js
        self._cond = threading.Condition()
        self._flying = 0
        self._closing = self._drained = False
        window.evaluate_js = self._deliver

    def _deliver(self, *args, **kwargs):
        with self._cond:
            if self._closing:
                return None             # the page that asked is going away
            self._flying += 1
        try:
            return self._evaluate(*args, **kwargs)
        finally:
            with self._cond:
                self._flying -= 1
                self._cond.notify_all()

    def on_closing(self):
        """Window thread. False postpones closing: waiting here would block the
        very answers we wait for."""
        with self._cond:
            first, self._closing = not self._closing, True
            ready = self._drained or not self._flying
        if ready:
            self._close()
            return True
        if first:
            threading.Thread(target=self._drain, name="window-close", daemon=True).start()
        return False

    def _drain(self):
        with self._cond:
            self._cond.wait_for(lambda: not self._flying, DRAIN_S)
            self._drained = True        # late or not, the next attempt closes
        self._window.destroy()
