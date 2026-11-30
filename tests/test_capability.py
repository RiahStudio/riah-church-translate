"""Every machine gets the best lane it can hold.

The thresholds come from measurements on this machine and on a core throttled to stand in for a
2012 laptop, so these tests pin the ladder rather than the hardware: a change to a threshold that
would put a slow church machine into a lane it cannot sustain fails here.
"""
import unittest

from riah_translate import capability as cap


class Ladder(unittest.TestCase):
    def test_a_fast_machine_is_full(self):
        self.assertEqual(cap.lane_for(0.5, 16), "full")
        self.assertEqual(cap.lane_for(0.8, 8), "full")

    def test_a_2012_laptop_is_light(self):
        # 60% of one modern core measured 1.6 s for a six-second pass: this is that machine
        self.assertEqual(cap.lane_for(1.6, 4), "light")
        self.assertEqual(cap.lane_for(2.5, 2), "light")

    def test_a_very_weak_machine_shows_blocks(self):
        self.assertEqual(cap.lane_for(3.0, 4), "block")
        self.assertEqual(cap.lane_for(5.0, 2), "block")

    def test_a_machine_that_cannot_listen_still_translates_text(self):
        self.assertEqual(cap.lane_for(9.0, 2), "text")
        self.assertIsNone(cap.settings("text")["whisper"])
        self.assertEqual(cap.settings("text")["nllb"], "lite")

    def test_unmeasured_machines_are_not_guessed_as_hopeless(self):
        self.assertEqual(cap.lane_for(0, 4), "light", "a small machine we could not measure")
        self.assertEqual(cap.lane_for(None, 16), "full")

    def test_every_lane_has_a_plain_sentence_for_the_operator(self):
        for lane in cap.LANES:
            s = cap.settings(lane)
            self.assertTrue(s["note"].endswith("."), lane)
            self.assertIn(s["nllb"], ("full", "lite"), lane)
            self.assertGreaterEqual(s["beam"], 1, lane)

    def test_a_slower_lane_never_asks_for_more_work(self):
        # beam and model size must fall, never rise, as the machine gets weaker
        order = ["full", "light", "block", "text"]
        beams = [cap.settings(l)["beam"] for l in order]
        self.assertEqual(beams, sorted(beams, reverse=True))
        self.assertEqual(cap.settings("full")["nllb"], "full")
        for lane in ("light", "block", "text"):
            self.assertEqual(cap.settings(lane)["nllb"], "lite", lane)

    def test_block_mode_actually_blocks(self):
        self.assertGreater(cap.settings("block")["block_seconds"], 5)
        self.assertEqual(cap.settings("light")["block_seconds"], 0)

    def test_bad_lane_names_fail_loudly(self):
        with self.assertRaises(ValueError):
            cap.settings("turbo")


class Wiring(unittest.TestCase):
    def test_a_slow_lane_gets_the_small_translation_model_even_with_plenty_of_memory(self):
        from riah_translate import mt
        self.assertEqual(mt.choose_nllb_repo(ram_gb=32, lane="block"), mt.NLLB_REPO_LITE)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=32, lane="text"), mt.NLLB_REPO_LITE)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=32, lane="full"), mt.NLLB_REPO)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=32, lane="light"), mt.NLLB_REPO_LITE)
        self.assertEqual(mt.choose_nllb_repo(ram_gb=4, lane="full"), mt.NLLB_REPO_LITE, "RAM still decides")

    def _pick_with(self, src, lane):
        """Runs capability.pick with the speed check replaced, recording which language it measured."""
        seen = {}

        def fake_measure(s="en", threads=0, on_status=None, log=None):
            seen["src"] = s
            return dict(cap.settings(lane), chosen_whisper="large-v3-turbo" if s != "en" else "tiny.en")

        real, cap.measure = cap.measure, fake_measure
        try:
            return cap.pick({}, src), seen
        finally:
            cap.measure = real

    def test_a_non_english_preacher_is_measured_in_their_own_language(self):
        (model, _), seen = self._pick_with("es", "light")
        self.assertEqual(seen["src"], "es")
        self.assertFalse(model.endswith(".en"), "an English-only model would not hear a Spanish sermon")

    def test_the_lane_beam_goes_to_the_translator_not_the_speech_model(self):
        (_, cfg), _ = self._pick_with("en", "full")
        self.assertNotIn("beam", cfg, "speech beam stays as the operator set it")
        self.assertEqual(cfg["mtBeam"], cap.settings("full")["beam"])
        self.assertEqual(cfg["lane"], "full")


class UnreasonableTargets(unittest.TestCase):
    """Every target that sounds impossible must name the command that measures it. A target without
    an instrument is a slogan, and the file is the only place that is allowed to store one."""

    def setUp(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        self.rows = json.loads((root / "targets.json").read_text(encoding="utf-8"))["targets"]

    def test_every_target_has_an_instrument_and_a_number(self):
        for t in self.rows:
            self.assertTrue(t.get("instrument"), t["id"])
            self.assertIn(t.get("direction"), ("below", "above"), t["id"])
            self.assertIsInstance(t["target"], (int, float), t["id"])

    def test_each_target_says_why_it_is_reasonable(self):
        for t in self.rows:
            self.assertGreater(len(t.get("why_reasonable", "")), 40, f"{t['id']} needs a reason, not a slogan")

    def test_ids_are_unique_and_lowercase(self):
        ids = [t["id"] for t in self.rows]
        self.assertEqual(len(ids), len(set(ids)))
        for i in ids:
            self.assertRegex(i, r"^[a-z][a-z_]+$")

    def test_the_ones_measured_here_are_wired(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import targets
        for t in self.rows:
            if t.get("measured_where") == "a real old laptop":
                continue
            self.assertIn(t["id"], targets.MEASURERS, f"{t['id']} claims an instrument that does not exist")


if __name__ == "__main__":
    unittest.main()
