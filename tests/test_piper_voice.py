"""The Thai neural voice: what it offers, and what happens when it isn't installed.

The end-to-end synthesis test runs only where Piper, TLTK and the model are actually present (this
box uses a Python 3.11 venv for that, because TLTK needs numpy 1.x). Everything else runs anywhere.
"""
import os
import tempfile
import unittest
from pathlib import Path

from riah_translate import piper_voice as pv

_EXTERNAL_DIR = os.environ.get("RIAH_PIPER_DIR")


class Installed(unittest.TestCase):
    def test_without_the_model_nothing_is_offered(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["RIAH_PIPER_DIR"] = d
            try:
                self.assertFalse(pv.installed("th"))
                self.assertEqual(pv.voices_for("th"), [])
            finally:
                os.environ.pop("RIAH_PIPER_DIR", None)

    def test_model_and_config_together_make_it_installed(self):
        if not pv._engine_available():
            self.skipTest("piper is not installed here")
        with tempfile.TemporaryDirectory() as d:
            name = pv.MODELS["th"][0]
            (Path(d) / name).write_bytes(b"")
            os.environ["RIAH_PIPER_DIR"] = d
            try:
                self.assertFalse(pv.installed("th"), "a model without its config is not installed")
                (Path(d) / (name + ".json")).write_text("{}")
                self.assertTrue(pv.installed("th"))
                self.assertEqual(pv.voices_for("th"), ["Piper: Thai"])
            finally:
                os.environ.pop("RIAH_PIPER_DIR", None)

    def test_a_language_with_no_piper_model_stays_on_the_mac_voice(self):
        self.assertEqual(pv.voices_for("en"), [], "English is Kokoro's job")
        self.assertEqual(pv.voices_for("km"), [])

    def test_names(self):
        self.assertTrue(pv.is_piper("Piper: Thai"))
        self.assertFalse(pv.is_piper("Neural: Heart"))
        self.assertFalse(pv.is_piper(None))


class Synth(unittest.TestCase):
    def setUp(self):
        if not pv._engine_available():
            self.skipTest("piper is not installed here")
        d = _EXTERNAL_DIR
        if d:
            os.environ["RIAH_PIPER_DIR"] = d
        if not pv.installed("th"):
            self.skipTest("no Thai Piper model at RIAH_PIPER_DIR")

    def test_thai_comes_back_as_audio_at_the_models_rate(self):
        data, rate = pv.synthesize("สวัสดีครับ", "Piper: Thai", "th")
        self.assertEqual(rate, 22050)
        seconds = len(data) / float(rate)
        self.assertGreater(seconds, 0.4, "even a short greeting is not silent")
        self.assertLess(seconds, 6.0)

    def test_a_missing_model_raises_rather_than_silence(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["RIAH_PIPER_DIR"] = d
            try:
                pv._cache.clear()
                with self.assertRaises(RuntimeError):
                    pv.synthesize("สวัสดี", "Piper: Thai", "th")
            finally:
                os.environ.pop("RIAH_PIPER_DIR", None)
                pv._cache.clear()


if __name__ == "__main__":
    unittest.main()
