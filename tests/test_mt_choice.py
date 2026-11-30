"""Which translation model this computer gets.

The rule exists because a church in Uganda may be running the app on a 2012 laptop: the full 1.3B
model is roughly twice the time per line of the 600M one, and on an old dual-core that is the
difference between captions that keep up and a queue that grows all service. Memory decides, and an
operator can override it with RIAH_NLLB.
"""
import unittest

from riah_translate import mt


class Choice(unittest.TestCase):
    def test_a_small_machine_gets_the_lite_model(self):
        self.assertEqual(mt.choose_nllb_repo(ram_gb=2.0), mt.NLLB_REPO_LITE)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=4.0), mt.NLLB_REPO_LITE)

    def test_a_normal_machine_gets_the_full_model(self):
        self.assertEqual(mt.choose_nllb_repo(ram_gb=8.0), mt.NLLB_REPO)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=16.0), mt.NLLB_REPO)

    def test_unknown_memory_keeps_the_full_model(self):
        # 0 is what total_ram_gb() returns when it cannot read the machine: never guess "small"
        self.assertEqual(mt.choose_nllb_repo(ram_gb=0), mt.NLLB_REPO)

    def test_an_operator_can_force_either(self):
        self.assertEqual(mt.choose_nllb_repo(ram_gb=32.0, override="lite"), mt.NLLB_REPO_LITE)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=2.0, override="full"), mt.NLLB_REPO)

    def test_a_nonsense_override_falls_through_to_the_machine(self):
        self.assertEqual(mt.choose_nllb_repo(ram_gb=2.0, override="turbo"), mt.NLLB_REPO_LITE)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=32.0, override=""), mt.NLLB_REPO)

    def test_the_two_models_are_different_and_pinned(self):
        self.assertNotEqual(mt.NLLB_REPO, mt.NLLB_REPO_LITE)
        from riah_translate.models import REVISIONS, SIZES
        for repo in (mt.NLLB_REPO, mt.NLLB_REPO_LITE):
            rev = REVISIONS.get(repo, "")
            self.assertRegex(rev, r"^[0-9a-f]{40}$", f"{repo} must be pinned to a commit")
            self.assertIn(repo.split("/")[-1], SIZES, f"{repo} must have a download size")

    def test_this_machine_reads_its_own_memory(self):
        # not a fixed number: the test machine changes. It must be a plausible figure or 0.
        gb = mt.total_ram_gb()
        self.assertTrue(gb == 0 or 0.5 < gb < 4096, gb)


class ScriptLeak(unittest.TestCase):
    """A projector must never show another language's alphabet inside a line."""

    def test_devanagari_inside_thai_is_dropped(self):
        from riah_translate.mt import tidy
        dirty = "โชคดีแก่บรรดาผู้หิวและหวานหาความเที่ยงธรรม เพราะพวกเขาจะ तृप्त"
        clean = tidy(dirty, "th")
        self.assertNotIn("तृप्त", clean)
        self.assertTrue(clean.startswith("โชคดี"), clean)

    def test_thai_words_are_kept(self):
        from riah_translate.mt import tidy
        line = "จงมาหาข้าพเจ้า ทุกคนที่เหนื่อยและแบกภาระ"
        self.assertIn("จงมาหาข้าพเจ้า", tidy(line, "th"))

    def test_latin_names_and_numbers_survive(self):
        from riah_translate.mt import tidy
        line = "ยอห์น 3:16 และ John กล่าวว่า 2026"
        out = tidy(line, "th")
        for bit in ("John", "3:16", "2026"):
            self.assertIn(bit, out)

    def test_a_clean_line_is_never_emptied(self):
        from riah_translate.mt import clean_script
        only_devanagari = "तृप्त"
        self.assertEqual(clean_script(only_devanagari, "th"), only_devanagari)

    def test_other_scripts_are_unaffected(self):
        from riah_translate.mt import tidy
        jp = "神は愛なり"
        self.assertEqual(tidy(jp, "ja"), jp)
        ru = "Бог есть любовь"
        self.assertEqual(tidy(ru, "ru"), ru)


class Vocabulary(unittest.TestCase):
    """The 1.3B build ships without its vocabulary file; without a repair every word fails."""

    def test_the_app_carries_the_vocabulary(self):
        from pathlib import Path
        import riah_translate
        have = Path(riah_translate.__file__).parent / "data" / "nllb_shared_vocabulary.txt"
        self.assertTrue(have.exists(), "the bundled NLLB vocabulary is missing")
        self.assertGreater(have.stat().st_size, 1_000_000)

    def test_a_model_folder_without_it_is_repaired(self):
        import tempfile
        from pathlib import Path
        from riah_translate.models import ensure_vocabulary
        with tempfile.TemporaryDirectory() as d:
            got = Path(ensure_vocabulary(d))
            self.assertTrue(got.exists())
            self.assertGreater(got.stat().st_size, 1_000_000)
            # idempotent: a second call must not rewrite or fail
            self.assertEqual(str(got), ensure_vocabulary(d))

    def test_an_existing_file_is_left_alone(self):
        import tempfile
        from pathlib import Path
        from riah_translate.models import ensure_vocabulary
        with tempfile.TemporaryDirectory() as d:
            mine = Path(d) / "shared_vocabulary.txt"
            mine.write_text("a\nb\n")
            ensure_vocabulary(d)
            self.assertEqual(mine.read_text(), "a\nb\n")


if __name__ == "__main__":
    unittest.main()
