import tempfile
import unittest
from pathlib import Path

from ui_settings import language_catalogs, load_settings, save_settings


class LanguageSettings(unittest.TestCase):
    def test_bundled_languages(self):
        catalogs = language_catalogs()
        self.assertEqual(set(catalogs["ru"]), set(catalogs["en"]))
        for code in ("ru", "en"):
            self.assertTrue(all(catalogs[code].values()))

    def test_settings_merge(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            self.assertEqual(load_settings(path)["language"], "auto")
            self.assertTrue(save_settings({"log_drawer_open": True}, path))
            self.assertTrue(save_settings({"language": "en"}, path))
            self.assertTrue(save_settings({"log_drawer_height_px": 300}, path))
            data = load_settings(path)
            self.assertEqual(data["language"], "en")
            self.assertTrue(data["log_drawer_open"])
            self.assertEqual(data["log_drawer_height_px"], 300)
