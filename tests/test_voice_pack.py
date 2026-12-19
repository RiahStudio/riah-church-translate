"""The natural-voice download, with no network: a fake server hands out the bytes."""
import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from riah_translate import voice_pack  # noqa: E402


class FakeResp(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def server(blobs, honour_range=True, seen=None):
    def opener(req, timeout=None):
        name = req.full_url.rsplit("/", 1)[-1]
        data = blobs[name]
        rng = req.get_header("Range")
        if seen is not None:
            seen.append((name, rng))
        if rng and honour_range:
            start = int(rng.split("=")[1].rstrip("-"))
            return FakeResp(data[start:], 206)
        return FakeResp(data, 200)
    return opener


class VoicePackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["RIAH_NEURAL_DIR"] = self.tmp.name
        os.environ["RIAH_PIPER_DIR"] = os.path.join(self.tmp.name, "piper")
        os.environ["RIAH_MMS_DIR"] = os.path.join(self.tmp.name, "mms")
        self.blobs = {}
        self.saved = voice_pack.PACKS
        packs = {}
        for pack, files in self.saved.items():
            packs[pack] = []
            for name, url, _size, _sha in files:
                data = (name * 50).encode()
                self.blobs[url.rsplit("/", 1)[-1]] = data
                packs[pack].append((name, url, len(data), hashlib.sha256(data).hexdigest()))
        voice_pack.PACKS = packs
        voice_pack.CHUNK = 7

    def tearDown(self):
        voice_pack.PACKS = self.saved
        voice_pack.CHUNK = 1 << 20
        self.tmp.cleanup()
        os.environ.pop("RIAH_NEURAL_DIR", None)
        os.environ.pop("RIAH_PIPER_DIR", None)
        os.environ.pop("RIAH_MMS_DIR", None)

    def test_real_addresses_are_pinned(self):
        for pack, files in self.saved.items():
            for name, url, size, sha in files:
                self.assertTrue(url.startswith("https://"), url)
                # MMS files share one release, so each carries its pack's name in front.
                self.assertTrue(url.endswith("/" + (pack + "-" if pack.startswith("mms-") else "") + name), url)
                self.assertGreater(size, 0)
                self.assertEqual(len(sha), 64)
        piper = [u for _n, u, _s, _h in self.saved["piper-th"]]
        self.assertTrue(all("/resolve/main/" not in u for u in piper), "Piper must be pinned to a commit")

    def test_downloads_into_the_folders_the_voices_read(self):
        voice_pack.download(opener=server(self.blobs))
        self.assertTrue(voice_pack._has("kokoro"))
        self.assertTrue(voice_pack._has("piper-th"))
        self.assertTrue((Path(self.tmp.name) / "mms" / "mms-lug" / "model.onnx").is_file())
        self.assertTrue((Path(self.tmp.name) / "kokoro-v1.0.onnx").is_file())
        self.assertTrue((Path(self.tmp.name) / "piper" / "th_TH-tsync2-medium.onnx.json").is_file())
        self.assertEqual(voice_pack.missing_bytes(), 0)
        self.assertFalse(list(Path(self.tmp.name).rglob("*.part")))

    def test_carries_on_from_a_cut_off_download(self):
        name = "voices-v1.0.bin"
        data = self.blobs[name]
        Path(self.tmp.name, name + ".part").write_bytes(data[:30])
        seen = []
        voice_pack.download(["kokoro"], opener=server(self.blobs, seen=seen))
        self.assertIn((name, "bytes=30-"), seen)
        self.assertEqual(Path(self.tmp.name, name).read_bytes(), data)

    def test_server_that_ignores_resume_starts_over_cleanly(self):
        name = "voices-v1.0.bin"
        data = self.blobs[name]
        Path(self.tmp.name, name + ".part").write_bytes(data[:30])
        voice_pack.download(["kokoro"], opener=server(self.blobs, honour_range=False))
        self.assertEqual(Path(self.tmp.name, name).read_bytes(), data)

    def test_a_bad_file_is_never_put_in_place(self):
        bad = dict(self.blobs)
        bad["kokoro-v1.0.onnx"] = b"x" * len(bad["kokoro-v1.0.onnx"])
        with self.assertRaises(voice_pack.PackError):
            voice_pack.download(["kokoro"], opener=server(bad))
        self.assertFalse((Path(self.tmp.name) / "kokoro-v1.0.onnx").exists())
        self.assertFalse((Path(self.tmp.name) / "kokoro-v1.0.onnx.part").exists())

    def test_network_failure_says_how_to_carry_on(self):
        def broken(req, timeout=None):
            raise OSError("offline")
        with self.assertRaises(voice_pack.PackError) as cm:
            voice_pack.download(["kokoro"], opener=broken)
        self.assertIn("carries on", str(cm.exception))

    def test_status_shape(self):
        st = voice_pack.status()
        self.assertEqual(set(st["packs"]), {"kokoro", "piper-th", "mms-ach", "mms-lug"})
        self.assertIn("offer", st)
        self.assertIn("progress", st)
        if not any(p["engine"] for p in st["packs"].values()):
            self.assertFalse(st["offer"])      # a build without the engines never offers the download
            self.assertEqual(voice_pack.start(), {"ok": True, "nothing": True})


if __name__ == "__main__":
    unittest.main()
