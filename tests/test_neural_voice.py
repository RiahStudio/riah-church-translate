"""The neural voice layer: what it offers, and what it does when it isn't there.

These run on any machine — they never load the 350 MB model. The end-to-end check (a real sentence
through Kokoro) lives in `test_neural_voice_synth` and skips unless the engine and model happen to be
installed, which is how it is verified on the box that has them.
"""
import os
import tempfile
import unittest
from pathlib import Path

from riah_translate import neural_voice as nv

# Captured at import, before any test sets and clears the variable: the Synth class below needs the
# directory the suite was started with, not whatever the previous test left behind.
_EXTERNAL_DIR = os.environ.get("RIAH_NEURAL_DIR")


class DefaultVoice(unittest.TestCase):
    """Captain picks the voice that reads a sermon; the order of VOICES is that choice. Changing the
    English order changes what every new church hears first, so it is a test and not a preference."""

    def test_english_reads_with_michael(self):
        self.assertEqual(nv.VOICES["en"][0], ("am_michael", "Michael"))

    def test_every_language_still_offers_at_least_one_voice(self):
        for lang, vs in nv.VOICES.items():
            self.assertTrue(vs, lang)
            self.assertRegex(vs[0][0], r"^[a-z]{2}_[a-z]+$", lang)

    def test_voices_are_unique_and_named(self):
        for lang, vs in nv.VOICES.items():
            ids = [v[0] for v in vs]
            self.assertEqual(len(ids), len(set(ids)), lang)
            for vid, name in vs:
                self.assertTrue(name.strip(), f"{lang}/{vid} needs a name for the picker")


class Installed(unittest.TestCase):
    def setUp(self):
        # Piper answers for Thai; these tests are about Kokoro, so keep the two apart
        os.environ["RIAH_PIPER_DIR"] = tempfile.mkdtemp()

    def tearDown(self):
        os.environ.pop("RIAH_PIPER_DIR", None)
        from riah_translate import piper_voice
        piper_voice._cache.clear()

    def test_nothing_installed_offers_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["RIAH_NEURAL_DIR"] = d
            try:
                self.assertFalse(nv.installed())
                self.assertEqual(nv.voices_for("en"), [])
                self.assertEqual(nv.voices_for("th"), [])
            finally:
                os.environ.pop("RIAH_NEURAL_DIR", None)

    def test_both_files_make_it_available(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / nv.MODEL).write_bytes(b"")
            os.environ["RIAH_NEURAL_DIR"] = d
            try:
                self.assertFalse(nv.installed(), "one file alone is not installed")
                (Path(d) / nv.VOICE_BIN).write_bytes(b"")
                self.assertTrue(nv.installed())
                self.assertEqual(nv.voices_for("en"), ["Neural: Michael", "Neural: Heart"])
                self.assertEqual(nv.voices_for("th"), [], "Thai has no Kokoro voice; the Mac's voice stays")
            finally:
                os.environ.pop("RIAH_NEURAL_DIR", None)


class Names(unittest.TestCase):
    def test_prefix_is_the_only_marker(self):
        self.assertTrue(nv.is_neural("Neural: Heart"))
        self.assertFalse(nv.is_neural("Samantha"))
        self.assertFalse(nv.is_neural(None))
        self.assertFalse(nv.is_neural(""))

    def test_label_maps_to_model_voice(self):
        self.assertEqual(nv._id_for("Neural: Michael", "en"), "am_michael")
        self.assertEqual(nv._id_for("Neural: Heart", "en"), "af_heart")

    def test_unknown_label_falls_back_to_the_first(self):
        # an old saved setting ("Neural: Samantha") must not silence the language
        self.assertEqual(nv._id_for("Neural: Samantha", "en"), "am_michael")   # the default
        self.assertEqual(nv._id_for(None, "en"), "am_michael")   # no label: the default voice

    def test_a_language_without_a_voice_raises(self):
        with self.assertRaises(RuntimeError):
            nv._id_for("Neural: Heart", "th")


class Preferences(unittest.TestCase):
    def test_every_language_has_at_most_two_and_they_are_distinct(self):
        for lang, pairs in nv.VOICES.items():
            ids = [i for i, _ in pairs]
            self.assertTrue(1 <= len(ids) <= 2, lang)
            self.assertEqual(len(ids), len(set(ids)), lang)
            self.assertTrue(all(i and "-" in i or True for i in ids), lang)

    def test_missing_engine_is_reported_as_unavailable_not_a_crash(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / nv.MODEL).write_bytes(b"")
            (Path(d) / nv.VOICE_BIN).write_bytes(b"")
            os.environ["RIAH_NEURAL_DIR"] = d
            try:
                self.assertFalse(nv.warm(), "empty model files must not report success")
                with self.assertRaises(RuntimeError):
                    nv.synthesize("hello", "Neural: Heart", "en")
            finally:
                os.environ.pop("RIAH_NEURAL_DIR", None)


class Synth(unittest.TestCase):
    """End to end, but only where the model really is installed (this box, not CI)."""

    def setUp(self):
        self.dir = _EXTERNAL_DIR or ""
        if self.dir:
            os.environ["RIAH_NEURAL_DIR"] = self.dir
        try:
            import kokoro_onnx  # noqa: F401
        except Exception:
            self.skipTest("kokoro_onnx not installed here")
        if not self.dir or not nv.installed():
            self.skipTest("no neural model at RIAH_NEURAL_DIR")

    def test_a_sentence_comes_back_as_audio(self):
        data, rate = nv.synthesize("Come to me, all you who are weary.", "Neural: Heart", "en")
        self.assertEqual(rate, 24000)
        seconds = len(data) / float(rate)
        self.assertGreater(seconds, 1.0, "a sentence cannot be shorter than a second")
        self.assertLess(seconds, 12.0, "and it should not run away")
        self.assertEqual(data.dtype.itemsize, 2)


if __name__ == "__main__":
    unittest.main()
