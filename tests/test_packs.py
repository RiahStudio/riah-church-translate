"""Downloadable language packs: choosable everywhere, downloaded only by the churches that need them.

The promise these tests hold: every language the app lists is choosable; a language the base model
was never taught says exactly what it needs instead of failing silently; a pack that is installed
routes its languages to its own engine, with the pack's own spelling of English.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from riah_translate import packs
from riah_translate.langs import LANGS


class Registry(unittest.TestCase):
    def test_every_pack_language_exists_in_the_app(self):
        for pid, p in packs.REGISTRY.items():
            for code in p["languages"]:
                self.assertIn(code, LANGS, f"{pid} lists {code}, the app does not")

    def test_pack_languages_have_no_base_model(self):
        """A language must never be silently served by the wrong engine: if it is in a pack, the
        base model must not claim it."""
        for pid, p in packs.REGISTRY.items():
            for code in p["languages"]:
                self.assertIsNone(LANGS[code].get("nllb"), f"{code} is claimed by both the base model and {pid}")

    def test_every_pack_declares_its_cost_and_licence(self):
        for pid, p in packs.REGISTRY.items():
            self.assertGreater(p["size_mb"], 0)
            self.assertIn("http", p["url"])
            self.assertGreater(len(p["license"]), 10)


class Status(unittest.TestCase):
    def test_base_languages_are_ready_with_no_pack(self):
        self.assertEqual(packs.status_for("th")["state"], "ready")

    def test_a_pack_language_without_the_download_says_what_it_needs(self):
        st = packs.status_for("ach")
        self.assertEqual(st["state"], "download")
        self.assertEqual(st["pack"], "sunbird-ug")
        self.assertGreater(st["size_mb"], 0)
        self.assertIn("Acholi", st["what"])

    def test_all_eight_uganda_languages_are_in_the_pack(self):
        """The registry promised Acholi through Lugbara; each must be choosable and downloadable."""
        for code in ("ach", "teo", "xog", "nyn", "ttj", "myx", "laj", "lgg"):
            st = packs.status_for(code)
            self.assertEqual(st["state"], "download", code)
            self.assertEqual(st["pack"], "sunbird-ug", code)

    def test_an_installed_pack_makes_its_languages_ready(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(packs, "pack_dir", return_value=Path(d)):
                (Path(d) / "sunbird-ug").mkdir(parents=True)
                (Path(d) / "sunbird-ug" / "model.bin").write_bytes(b"x")
                self.assertEqual(packs.status_for("ach")["state"], "ready")
                self.assertTrue(packs.installed("sunbird-ug"))
                self.assertEqual(packs.pack_for("ach"), "sunbird-ug")
                self.assertEqual(packs.code_for("ach"), "ach")
                packs.remove_pack("sunbird-ug")
                self.assertFalse(packs.installed("sunbird-ug"))

    def test_remove_leaves_a_language_back_at_download(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(packs, "pack_dir", return_value=Path(d)):
                (Path(d) / "sunbird-ug").mkdir(parents=True)
                (Path(d) / "sunbird-ug" / "model.bin").write_bytes(b"x")
                packs.remove_pack("sunbird-ug")
                self.assertEqual(packs.status_for("ach")["state"], "download")


class Routing(unittest.TestCase):
    """The engine choice, without loading any model: the base model for the languages it covers,
    the pack's own engine for the ones a church downloaded it for."""

    def _translator(self):
        """A NllbTranslator shape without a model: only _engine and its inputs matter here."""
        from riah_translate.mt import NllbTranslator
        t = object.__new__(NllbTranslator)
        t.translator, t.tok, t._threads, t._packs = mock.Mock(), mock.Mock(), 2, {}
        return t

    def test_base_languages_go_to_the_base_model(self):
        from riah_translate.langs import lang
        t = self._translator()
        eng, code = t._engine("th", "en")
        self.assertIs(eng[0], t.translator)
        self.assertEqual(code, lang("th")["nllb"])
        self.assertEqual(eng[2], lang("en")["nllb"])

    def test_pack_languages_go_to_the_pack_with_its_own_codes(self):
        t = self._translator()
        fake_engine = (mock.Mock(), mock.Mock(), "eng")
        with mock.patch.object(packs, "pack_for", return_value="sunbird-ug"), \
             mock.patch.object(packs, "code_for", return_value="ach"), \
             mock.patch.object(packs, "source_code", return_value="eng"), \
             mock.patch.object(packs, "pack_dir", return_value=Path(tempfile.mkdtemp())), \
             mock.patch.object(t, "_packs", {"sunbird-ug": fake_engine}):
            eng, code = t._engine("ach", "en")
        self.assertIs(eng[0], fake_engine[0])
        self.assertEqual(code, "ach")
        self.assertEqual(eng[2], "eng")       # the pack spells English 'eng', not 'eng_Latn'

    def test_a_pack_engine_is_loaded_once_and_kept(self):
        t = self._translator()
        fake = (mock.Mock(), mock.Mock(), "eng")
        with mock.patch.object(packs, "pack_for", return_value="sunbird-ug"), \
             mock.patch.object(packs, "code_for", return_value="ach"), \
             mock.patch.object(packs, "source_code", return_value="eng"), \
             mock.patch.object(packs, "pack_dir", return_value=Path(tempfile.mkdtemp())), \
             mock.patch.object(t, "_packs", {}) as cache:
            cache["sunbird-ug"] = fake
            t._engine("ach", "en")
            t._engine("ach", "en")
        self.assertEqual(len(cache), 1)
