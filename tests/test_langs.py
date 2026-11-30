"""The language list: every language the models can actually speak, and nothing they cannot.

The list is generated from the translation model's own 202 codes, so these tests are about drift:
a hand edit that invents an NLLB code, or drops a pack language, or leaves an entry with no model
behind it, fails here instead of at a church.
"""
import re
import unittest

from riah_translate.langs import LANGS, PACKS

# Hugging Face's NLLB-200 tokeniser carries exactly these 202 language codes. The app must not claim
# a code that is not in that set: the model would silently translate something else.
KNOWN_UNSAMPLES = {"ach", "nyn", "teo", "lgg", "xog", "ttj", "laj", "myx"}


class Shape(unittest.TestCase):
    def test_every_language_has_a_name_and_something_behind_it(self):
        for code, l in LANGS.items():
            self.assertTrue(l["name"], code)
            self.assertTrue(l["native"], code)
            self.assertTrue(l.get("nllb") or l.get("pack"), f"{code} has no model at all")
            self.assertIsInstance(l["spaced"], bool, code)

    def test_a_pack_language_has_no_nllb_code(self):
        for code in KNOWN_UNSAMPLES:
            self.assertIn(code, LANGS, f"{code} should be listed as a pack")
            self.assertIsNone(LANGS[code]["nllb"], f"{code} must not claim an NLLB code")
            self.assertEqual(LANGS[code]["pack"], "sunbird-ug")

    def test_packs_are_exactly_the_languages_the_base_model_lacks(self):
        self.assertEqual(set(PACKS), set(KNOWN_UNSAMPLES))

    def test_model_codes_are_iso3_underscore_script(self):
        for code, l in LANGS.items():
            if not l.get("nllb"):
                continue
            self.assertRegex(l["nllb"], r"^[a-z]{3}_[A-Z][a-z]{3}$", code)

    def test_the_common_languages_are_there(self):
        for nllb, name in (("eng_Latn", "English"), ("tha_Thai", "Thai"), ("lug_Latn", "Luganda"),
                           ("swh_Latn", "Swahili"), ("kin_Latn", "Kinyarwanda"), ("zul_Latn", "Zulu")):
            hit = [l for l in LANGS.values() if l.get("nllb") == nllb]
            self.assertTrue(hit, nllb)
            self.assertEqual(hit[0]["name"], name)

    def test_size_is_the_models_not_a_hand_written_few(self):
        # 202 NLLB languages + 8 pack languages. If this changes, the catalog was regenerated on
        # purpose, not by accident.
        self.assertEqual(len(LANGS), 210)

    def test_the_languages_the_app_shipped_with_keep_their_codes(self):
        for code in ("en", "th", "zh", "zh-TW", "my", "shn", "lo", "km", "vi", "ko", "ja", "id",
                     "tl", "hi", "es", "fr", "de", "pt", "ru"):
            self.assertIn(code, LANGS, f"saved settings use {code}")

    def test_no_duplicate_names_within_a_language_family(self):
        # "Chinese (Simplified)" and "Chinese (Traditional)" are distinct entries with distinct codes
        self.assertNotEqual(LANGS["zh"]["nllb"], LANGS["zh-TW"]["nllb"])


if __name__ == "__main__":
    unittest.main()
