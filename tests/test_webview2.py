"""WebView2 Runtime detection (Microsoft registry keys)."""

from __future__ import annotations

import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import webview2_check as wv  # noqa: E402


class TestWebView2Detect(unittest.TestCase):
    def test_detect_present_via_hkcu(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")

        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def open_key(root, path):
            import winreg
            if root == winreg.HKEY_CURRENT_USER and "F3017226" in path:
                return FakeKey()
            raise OSError("missing")

        def query(_key, name):
            if name == "pv":
                return ("123.0.0.1", 1)
            raise OSError("no")

        with mock.patch("winreg.OpenKey", side_effect=open_key), \
             mock.patch("winreg.QueryValueEx", side_effect=query):
            ok, ver = wv.detect_webview2_runtime()
        self.assertTrue(ok)
        self.assertEqual(ver, "123.0.0.1")

    def test_detect_absent(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")

        with mock.patch("winreg.OpenKey", side_effect=OSError("missing")):
            ok, ver = wv.detect_webview2_runtime()
        self.assertFalse(ok)
        self.assertIsNone(ver)

    def test_zero_version_is_absent(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")

        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch("winreg.OpenKey", return_value=FakeKey()), \
             mock.patch("winreg.QueryValueEx", return_value=("0.0.0.0", 1)):
            ok, ver = wv.detect_webview2_runtime()
        self.assertFalse(ok)

    def test_message_contains_download_url(self):
        msg = wv.missing_runtime_message()
        self.assertIn(wv.WEBVIEW2_DOWNLOAD_URL, msg)


if __name__ == "__main__":
    unittest.main()
