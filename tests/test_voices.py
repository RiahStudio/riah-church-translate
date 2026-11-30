"""Voice picking: the difference between a church hearing a person and hearing a machine.

The bug this pins down: `say -v ?` lists "Ava (Premium)" as one name, and the old parser took the
single word before the locale — so every Enhanced and Premium voice on the Mac was recorded as
"(Enhanced)" and lost, and the first line of the list (a compact voice, or a joke voice) became the
default reader. Captain, 2026-11-29: "the voice mode is a little bit robotic".
"""
import unittest

from riah_translate import voice

# A realistic dump, in the order macOS prints it (alphabetical, compact first).
SAY_LIST = """\
Albert              en_US    # Hello, my name is Albert.
Alex                en_US    # Most people recognize me by my voice.
Ava (Premium)       en_US    # Hello, my name is Ava. I am an American-English voice.
Bad News            en_US    # Hello, my name is Bad News.
Bubbles             en_US    # Hello, my name is Bubbles.
Daniel              en_GB    # Hello, my name is Daniel.
Flo (Enhanced)      en_US    # Hello, my name is Flo.
Kanya               th_TH    # สวัสดีค่ะ ฉันชื่อกันยา
Samantha            en_US    # Hello, my name is Samantha.
Tom (Enhanced)      en_US    # Hello, my name is Tom.
Trinoids            en_US    # Hello, my name is Trinoids.
Zarvox              en_US    # Hello, my name is Zarvox.
Tingting            zh_CN    # 你好，我叫Tingting。
"""


class Parsing(unittest.TestCase):
    def test_quality_suffix_is_part_of_the_name(self):
        found = dict((name, loc) for loc, name in voice._parse_say_voices(SAY_LIST))
        self.assertIn("Ava (Premium)", found)
        self.assertEqual(found["Ava (Premium)"], "en_US")
        self.assertIn("Flo (Enhanced)", found)
        self.assertNotIn("(Premium)", found)          # the old parser's mistake
        self.assertNotIn("(Enhanced)", found)

    def test_the_comment_after_the_hash_is_not_a_voice(self):
        names = [n for _, n in voice._parse_say_voices(SAY_LIST)]
        self.assertFalse(any("#" in n for n in names))

    def test_thai_is_found(self):
        found = voice._parse_say_voices(SAY_LIST)
        self.assertIn(("th_TH", "Kanya"), found)


class _FakeRun:
    """`say -v ?` as this Mac would print it, without needing a Mac."""
    @staticmethod
    def run(*a, **k):
        class R:
            stdout = SAY_LIST
        return R()


def patched():
    """list_voices() with a Mac's voice list behind it, on any machine."""
    import contextlib
    import subprocess

    @contextlib.contextmanager
    def cm():
        # The neural voices are the app's own and answer first when installed; this context is about
        # how the Mac's own voice list is ranked, so they are switched off for the duration.
        saved = (voice._parse_say_voices, voice.available, subprocess.run,
                 voice.neural_voice.voices_for)
        voice._parse_say_voices = lambda raw: saved[0](SAY_LIST)
        voice.available = lambda: True
        subprocess.run = _FakeRun.run
        voice.neural_voice.voices_for = lambda lang: []
        try:
            yield
        finally:
            (voice._parse_say_voices, voice.available, subprocess.run,
             voice.neural_voice.voices_for) = saved
    return cm()


class Ranking(unittest.TestCase):
    def test_premium_beats_enhanced_beats_compact(self):
        self.assertGreater(voice.voice_rank("Ava (Premium)"), voice.voice_rank("Flo (Enhanced)"))
        self.assertGreater(voice.voice_rank("Flo (Enhanced)"), voice.voice_rank("Samantha"))

    def test_joke_voices_rank_last(self):
        for name in ("Zarvox", "Trinoids", "Bubbles", "Bad News", "Albert"):
            self.assertEqual(voice.voice_rank(name), 0, name)

    def test_best_voice_comes_first(self):
        ordered = voice._sorted_for(["Zarvox", "Samantha", "Flo (Enhanced)", "Ava (Premium)",
                                     "Trinoids", "Alex"])
        self.assertEqual(ordered[:2], ["Ava (Premium)", "Flo (Enhanced)"])
        self.assertEqual(ordered[-2:], ["Trinoids", "Zarvox"])

    def test_the_default_pick_is_a_person_not_a_machine(self):
        with patched():
            got = voice.list_voices()["en"]
        self.assertEqual(got[0], "Ava (Premium)")
        self.assertEqual(got[-1], "Zarvox")

    def test_a_neural_voice_outranks_every_mac_voice(self):
        # once the app carries its own voice, that is the default: it is the least robotic thing on
        # the machine, and the Mac's list only matters when no neural voice exists.
        # inside the context, because patched() switches the neural voices off on the way in
        with patched():
            saved = voice.neural_voice.voices_for
            voice.neural_voice.voices_for = lambda lang: ["Neural: Heart"] if lang == "en" else []
            try:
                got = voice.list_voices()["en"]
            finally:
                voice.neural_voice.voices_for = saved
        self.assertEqual(got[0], "Neural: Heart")
        self.assertIn("Ava (Premium)", got, "the Mac's voices are still listed, just after it")

    def test_every_language_still_has_its_own_list(self):
        with patched():
            got = voice.list_voices()
        self.assertIn("Kanya", got["th"])
        self.assertIn("Tingting", got["zh"])
        self.assertEqual(got["ko"], [])          # nothing installed: the panel says so


class Suggestions(unittest.TestCase):
    def test_suggestions_skip_what_is_installed(self):
        got = voice.suggestions("en", ["Ava (Premium)", "Samantha"])
        self.assertNotIn("Ava", got)
        self.assertNotIn("Samantha", got)
        self.assertIn("Allison", got)

    def test_suggestion_list_is_long_enough_to_be_a_choice(self):
        self.assertGreaterEqual(len(voice.suggestions("en", [])), 10)


if __name__ == "__main__":
    unittest.main()
