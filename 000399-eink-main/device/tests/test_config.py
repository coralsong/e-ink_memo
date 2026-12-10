import unittest
from pathlib import Path

from einkd.config import load_config

ROOT = Path(__file__).resolve().parent.parent


class ConfigTest(unittest.TestCase):
    def test_shipped_configs_load(self):
        example = load_config(str(ROOT / "config.example.toml"))
        self.assertEqual(example.display.driver, "inky")
        self.assertFalse(example.display.show_idle_screen)
        dev = load_config(str(ROOT / "config.dev.toml"))
        self.assertEqual(dev.wifi.backend, "fake")

    def test_unknown_keys_rejected(self):
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write("[display]\nsite_label = 'x'\n")
        with self.assertRaises(ValueError):
            load_config(f.name)


if __name__ == "__main__":
    unittest.main()
