"""Acholi and Luganda voices (Meta MMS on ONNX Runtime). Logic runs everywhere; the speaking test runs
only where the model files are present (RIAH_MMS_DIR or the app's own folder)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from riah_translate import mms_voice, voice, voice_pack  # noqa: E402


class Tokenizer(unittest.TestCase):
    VOCAB = {"|": 0, "a": 1, "b": 2, " ": 3, "ŋ": 4}

    def test_blanks_between_and_around(self):
        self.assertEqual(mms_voice.tokenize("ab", self.VOCAB), [0, 1, 0, 2, 0])

    def test_lowercases_and_drops_unknown(self):
        # 'B' lower-cases to a known letter; '!' and 'z' are not in the model, so they vanish.
        self.assertEqual(mms_voice.tokenize("B!z ŋ", self.VOCAB), [0, 2, 0, 3, 0, 4, 0])

    def test_nothing_sayable(self):
        self.assertEqual(mms_voice.tokenize("?!", self.VOCAB), [0])


class Missing(unittest.TestCase):
    def test_absent_files_offer_nothing(self):
        old = os.environ.get("RIAH_MMS_DIR")
        with tempfile.TemporaryDirectory() as d:
            os.environ["RIAH_MMS_DIR"] = d
            try:
                self.assertFalse(mms_voice.installed("ach"))
                self.assertEqual(mms_voice.voices_for("lug_Latn"), [])
                self.assertEqual(mms_voice.voices_for("th"), [])
                with self.assertRaises(RuntimeError):
                    mms_voice.synthesize("apwoyo", None, "en")
            finally:
                if old is None:
                    del os.environ["RIAH_MMS_DIR"]
                else:
                    os.environ["RIAH_MMS_DIR"] = old

    def test_languages_reach_the_voice_list(self):
        self.assertIn("ach", voice.LOCALES)
        self.assertIn("lug_Latn", voice.LOCALES)

    def test_is_mms(self):
        self.assertTrue(mms_voice.is_mms("Natural: Acholi"))
        self.assertFalse(mms_voice.is_mms("Neural: Michael"))
        self.assertFalse(mms_voice.is_mms(None))


class OnlyWhereNeeded(unittest.TestCase):
    def test_uganda_voices_only_for_their_language(self):
        self.assertFalse(voice_pack._wanted_here("mms-ach", ["th"]))
        self.assertFalse(voice_pack._wanted_here("mms-ach", None))
        self.assertTrue(voice_pack._wanted_here("mms-ach", ["th", "ach"]))
        self.assertTrue(voice_pack._wanted_here("mms-lug", ["lug_Latn"]))
        self.assertTrue(voice_pack._wanted_here("kokoro", None))     # the general packs go to everyone

    def test_pack_files_land_in_their_own_folder(self):
        self.assertEqual(voice_pack._dir("mms-ach"), mms_voice.model_dir() / "mms-ach")
        for p in ("mms-ach", "mms-lug"):
            self.assertEqual({n for n, *_ in voice_pack.PACKS[p]}, set(mms_voice.FILES))


@unittest.skipUnless(mms_voice.installed("ach") and mms_voice.installed("lug_Latn"), "MMS models not here")
class Speaks(unittest.TestCase):
    def test_both_languages_speak(self):
        import numpy as np
        for lang, line in (("ach", "Wun ducu ma wuol, wubin bota."), ("lug_Latn", "Mujje gye ndi mwenna.")):
            data, rate = mms_voice.synthesize(line, mms_voice.voices_for(lang)[0], lang)
            self.assertEqual(rate, 16000)
            self.assertEqual(data.dtype, np.int16)
            self.assertGreater(len(data) / rate, 1.0)
            self.assertGreater(float(np.abs(data.astype(float)).mean()), 100)   # sound, not silence


if __name__ == "__main__":
    unittest.main()
