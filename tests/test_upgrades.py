"""Tests for Church Translate upgrades: compact slide strip overlay, click-through hook,
startup speed cache, global Christian vocabulary, QR code SVG, live Phone Wi-Fi toggle,
and shared 1x-per-sentence PhoneAudioHub with ElevenLabs + automatic offline fallback.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace


class TestQRCode(unittest.TestCase):
    def test_qr_svg_valid_for_short_and_long_urls(self):
        from riah_translate import qr
        for url in (
            "http://192.168.1.42:8765/listen",
            "http://10.0.0.15:8766/listen?lang=th",
            "https://churchtranslate.example.org/sanctuary/main/listen?lang=swh_Latn&voice=1",
        ):
            m = qr.matrix(url)
            n = len(m)
            self.assertGreaterEqual(n, 21)
            self.assertEqual((n - 17) % 4, 0)
            # Top-left finder outer border and 3x3 center must be dark.
            for i in range(7):
                self.assertEqual(m[0][i], 1)
                self.assertEqual(m[6][i], 1)
                self.assertEqual(m[i][0], 1)
                self.assertEqual(m[i][6], 1)
            for r in range(2, 5):
                for c in range(2, 5):
                    self.assertEqual(m[r][c], 1)
            svg = qr.to_svg(url)
            self.assertTrue(svg.startswith("<svg ") and svg.endswith("</svg>"))
            self.assertIn("viewBox=", svg)
            self.assertIn("<path ", svg)


class TestChristianVocabularyAndScripts(unittest.TestCase):
    def test_exact_phrases_cover_global_languages(self):
        from riah_translate.church_words import EXACT, church_glossary
        from riah_translate.mt import exact_phrase
        g = church_glossary()
        self.assertEqual(exact_phrase("Amen!", "th", g), "อาเมน")
        self.assertEqual(exact_phrase("Amen.", "es", g), "Amén")
        self.assertEqual(exact_phrase("Let us pray.", "swh_Latn", g), "Tuombe")
        self.assertEqual(exact_phrase("Praise the Lord!", "lug_Latn", g), "Mukama yeebazibwe")
        self.assertEqual(exact_phrase("Hallelujah!", "ko", g), "할렐루야")
        self.assertEqual(exact_phrase("God is good.", "th", g), "พระเจ้าทรงดี")
        self.assertGreaterEqual(len(EXACT["amen"]), 20)

    def test_thai_and_global_christian_term_fixes(self):
        from riah_translate.bible_words import bible_words
        bw = bible_words()
        self.assertIsNotNone(bw)
        self.assertEqual(bw.fix("The Holy Spirit leads us.", "จิตวิญญาณบริสุทธิ์นำเรา", "th"),
                         "พระวิญญาณบริสุทธิ์นำเรา")
        self.assertEqual(bw.fix("Saved by grace through faith.", "รอดโดยความสง่างามผ่านความเชื่อ", "th"),
                         "รอดโดยพระคุณผ่านความเชื่อ")
        self.assertEqual(bw.fix("Water baptism today.", "การล้างบาปวันนี้", "th"),
                         "บัพติศมาวันนี้")
        self.assertEqual(bw.fix("Our pastor is speaking.", "บาทหลวงกำลังพูด", "th"),
                         "ศิษยาภิบาลกำลังพูด")
        self.assertEqual(bw.fix("Enjoy fellowship together.", "Disfruten la beca juntos.", "es"),
                         "Disfruten la comunión juntos.")
        self.assertEqual(bw.fix("Our pastor prayed.", "신부님이 기도했습니다.", "ko"),
                         "목사님이 기도했습니다.")

    def test_foreign_script_stripped_for_all_nllb_languages(self):
        from riah_translate.mt import clean_script
        # Latin-script NLLB language (Swahili) strips leaked Devanagari/Thai.
        self.assertEqual(clean_script("Bwana ni mwema तृप्त", "swh_Latn"), "Bwana ni mwema")
        # Arabic-script NLLB language keeps Arabic, drops Cyrillic leak.
        self.assertEqual(clean_script("الرب صالح Привет", "arb_Arab"), "الرب صالح")


class TestCapabilityCache(unittest.TestCase):
    def test_benchmark_result_is_cached_on_repeat_calls(self):
        from riah_translate import capability as cap
        with tempfile.TemporaryDirectory() as td:
            cache_file = Path(td) / "capability.json"
            calls = [0]
            real_path = cap._cache_path
            real_env = os.environ.pop("RIAH_BENCH_FRESH", None)
            cap._cache_path = lambda: cache_file
            try:
                # Patch models functions imported inside measure()
                from riah_translate import models
                real_choose, real_load, real_pass = models.choose_whisper, models.load_whisper, models._pass_seconds
                def fake_choose(src, **kw):
                    calls[0] += 1
                    return "small.en"
                models.choose_whisper = fake_choose
                models.load_whisper = lambda name, **kw: object()
                models._pass_seconds = lambda m: 0.42
                try:
                    r1 = cap.measure("en", threads=4)
                    self.assertFalse(r1.get("cached"))
                    self.assertEqual(r1["lane"], "full")
                    self.assertEqual(calls[0], 1)

                    r2 = cap.measure("en", threads=4)
                    self.assertTrue(r2.get("cached"))
                    self.assertEqual(r2["chosen_whisper"], "small.en")
                    self.assertEqual(calls[0], 1, "second call must reuse cache without re-benchmarking")
                finally:
                    models.choose_whisper, models.load_whisper, models._pass_seconds = real_choose, real_load, real_pass
            finally:
                cap._cache_path = real_path
                if real_env is not None:
                    os.environ["RIAH_BENCH_FRESH"] = real_env


class TestOverlaysLanAndPhoneAudio(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self._old_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self._td.name

    def tearDown(self):
        if self._old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old_appdata
        self._td.cleanup()

    def _make_app(self):
        from riah_translate.app import App, parse
        args = parse(["--ui", "none", "--no-isolate", "--port", "0"])
        return App(args)

    def test_strip_layout_overlay_bg_and_arrange_hook(self):
        app = self._make_app()
        toggled = []
        relayed = []
        app.arrange_hook = toggled.append
        app.relayout_hook = relayed.append
        try:
            app.display({"layout": "strip", "stripSize": 0.10, "overlayBg": "pill", "showQr": True})
            self.assertEqual(app.hub.display["layout"], "strip")
            self.assertAlmostEqual(app.hub.display["stripSize"], 0.10)
            self.assertEqual(app.hub.display["overlayBg"], "pill")
            self.assertTrue(app.hub.display["showQr"])
            self.assertEqual(relayed, ["strip"])

            app.display({"arrange": True})
            app.display({"arrange": False})
            self.assertEqual(toggled, [True, False])
        finally:
            app.phone_audio_hub.close()

    def test_lan_toggle_is_readonly_and_serves_listen_and_qr(self):
        from riah_translate.server import serve
        app = self._make_app()
        local_httpd = serve(app.hub, app, "127.0.0.1", 0)
        app.args.port = local_httpd.server_address[1]
        try:
            res = app.lan({"on": True})
            self.assertTrue(res["lanActive"])
            self.assertTrue(res["listenUrl"].endswith("/listen"))
            lan_port = app.lan_port

            # Read-only LAN server serves /listen and /api/qr.svg.
            with urllib.request.urlopen(f"http://127.0.0.1:{lan_port}/listen", timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertIn("Listen with voice", r.read().decode("utf-8"))
            with urllib.request.urlopen(f"http://127.0.0.1:{lan_port}/api/qr.svg?target=listen", timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertIn("image/svg+xml", r.headers.get("Content-Type", ""))
                self.assertIn("<svg ", r.read().decode("utf-8"))

            # Read-only LAN server blocks POST and hides control.js.
            req = urllib.request.Request(f"http://127.0.0.1:{lan_port}/api/stop",
                                         data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{lan_port}/control.js", timeout=5)
            self.assertEqual(ctx.exception.code, 404)

            app.lan({"on": False})
            self.assertFalse(app.lan_active())
        finally:
            app.stop_lan()
            local_httpd.shutdown()
            local_httpd.server_close()
            app.phone_audio_hub.close()

    def test_phone_voice_key_never_leaks_and_dynamic_phone_langs(self):
        app = self._make_app()
        try:
            app.phone_voice({"provider": "elevenlabs", "elevenLabsKey": "sk_test_secret_12345",
                             "elevenLabsVoice": "voice_abc"})
            st = app.state()
            pv = st["settings"]["phoneVoice"]
            self.assertNotIn("elevenLabsKey", pv)
            self.assertTrue(pv["elevenLabsConfigured"])
            self.assertEqual(pv["elevenLabsVoice"], "voice_abc")

            # Phone subscribing to Spanish dynamically adds "es" to effective targets without cluttering projector.
            q = app.hub.subscribe(lang="es", voice=True)
            try:
                self.assertEqual(app.hub.langs["tgts"], ["th"])
                self.assertIn("es", app._effective_tgts())
                self.assertEqual(app.hub.phone_stats()["voiceLangs"]["es"], 1)
                app.lan({"allowAnyLang": False})
                self.assertNotIn("es", app._effective_tgts())
            finally:
                app.hub.unsubscribe(q)
        finally:
            app.phone_audio_hub.close()

    def test_elevenlabs_voices_and_shared_phone_audio_hub(self):
        from riah_translate import elevenlabs_voice
        from riah_translate.hub import Hub
        from riah_translate.phone_audio import PhoneAudioHub

        hits = {"tts": 0, "fail": False}

        class FakeEL(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/voices":
                    body = json.dumps({"voices": [
                        {"voice_id": "pre1", "name": "Adam", "category": "premade"},
                        {"voice_id": "clone1", "name": "Pastor Zach", "category": "cloned"},
                    ]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)

            def do_POST(self):
                hits["tts"] += 1
                if hits["fail"]:
                    self.send_response(429)
                    self.end_headers()
                    self.wfile.write(b"quota exceeded")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.end_headers()
                self.wfile.write(b"ID3FAKEAUDIO")

        srv = HTTPServer(("127.0.0.1", 0), FakeEL)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        real_base = elevenlabs_voice.BASE_URL
        elevenlabs_voice.BASE_URL = base
        hub = Hub()
        got_events = []
        hub.taps.append(lambda e: got_events.append(e) if e.get("type") == "audio" else None)
        listeners = {"th": 0}
        pah = PhoneAudioHub(
            hub,
            config_fn=lambda: {"provider": "elevenlabs", "elevenLabsKey": "sk_mock", "elevenLabsVoice": "clone1"},
            listeners_fn=lambda: dict(listeners),
        )
        hub.taps.append(pah.on_event)
        try:
            # Cloned/studio voice sorts ahead of premade voice.
            vs = elevenlabs_voice.list_voices("sk_mock", base_url=base, fresh=True)
            self.assertEqual([v["name"] for v in vs], ["Pastor Zach", "Adam"])

            # Zero listeners -> zero synthesis calls!
            hub.publish({"type": "translation", "id": 1, "lang": "th", "dst": "สวัสดี"})
            time.sleep(0.15)
            self.assertEqual(hits["tts"], 0)

            # 50 listeners on Thai -> STILL only 1 synthesis call!
            listeners["th"] = 50
            hub.publish({"type": "translation", "id": 2, "lang": "th", "dst": "พระเจ้าทรงรักคุณ"})
            deadline = time.monotonic() + 3.0
            while not got_events and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(got_events), 1)
            self.assertEqual(hits["tts"], 1)
            self.assertEqual(got_events[0]["url"], "/api/audio/2/th")
            self.assertEqual(got_events[0]["provider"], "elevenlabs")
            self.assertEqual(pah.get(2, "th"), (b"ID3FAKEAUDIO", "audio/mpeg"))

            # Mid-sermon ElevenLabs quota failure -> graceful fallback, no crash!
            hits["fail"] = True
            hub.publish({"type": "translation", "id": 3, "lang": "th", "dst": "อาเมน"})
            deadline = time.monotonic() + 3.0
            while len(got_events) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(got_events), 2)
            self.assertIn(got_events[1]["provider"], ("offline", "speech"))
            self.assertGreaterEqual(pah.status()["fallbacks"], 1)
        finally:
            elevenlabs_voice.BASE_URL = real_base
            pah.close()
            srv.shutdown()
            srv.server_close()


class TestPackaging(unittest.TestCase):
    def test_spec_bundles_nllb_vocabulary(self):
        spec = (Path(__file__).resolve().parent.parent / "packaging" / "riah-translate.spec").read_text(encoding="utf-8")
        self.assertIn("riah_translate/data", spec)


class TestFullAdjustabilityAndFreeVoices(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self._old_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self._td.name

    def tearDown(self):
        if self._old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old_appdata
        self._td.cleanup()

    def test_all_display_knobs_clamp_and_reset(self):
        from riah_translate.app import App, parse
        app = App(parse(["--ui", "none", "--no-isolate", "--port", "0"]))
        try:
            app.display({
                "fontScale": 5.0, "visibleRows": 99, "overlayPos": "top", "sidePos": "left",
                "textAlign": "center", "textColor": "#ffe566", "dstColor": "#43d69b",
                "bgColor": "#0b132b", "bgOpacity": 0.55, "lineHeight": 1.6,
                "padX": 8.0, "padY": 6.0, "srcRatio": 0.35, "textShadow": True,
                "fadeOld": False, "animate": False, "qrPos": "bl", "qrSize": "lg",
                "churchName": "Grace Church", "standbyText": "Welcome!",
            })
            d = app.hub.display
            self.assertEqual(d["fontScale"], 2.4)
            self.assertEqual(d["visibleRows"], 10)
            self.assertEqual(d["overlayPos"], "top")
            self.assertEqual(d["sidePos"], "left")
            self.assertEqual(d["textAlign"], "center")
            self.assertEqual(d["textColor"], "#ffe566")
            self.assertEqual(d["dstColor"], "#43d69b")
            self.assertEqual(d["bgColor"], "#0b132b")
            self.assertAlmostEqual(d["bgOpacity"], 0.55)
            self.assertTrue(d["textShadow"])
            self.assertFalse(d["fadeOld"])
            self.assertFalse(d["animate"])
            self.assertEqual(d["churchName"], "Grace Church")

            app.reset_display()
            self.assertEqual(app.hub.display["fontScale"], 1.0)
            self.assertEqual(app.hub.display["textColor"], "#ededef")
            self.assertEqual(app.hub.display["dstColor"], "")
            self.assertEqual(app.hub.display["overlayPos"], "bottom")
        finally:
            app.phone_audio_hub.close()

    def test_config_export_import_never_exports_secrets_and_public_url_overrides_qr(self):
        from riah_translate.app import App, parse
        app = App(parse(["--ui", "none", "--no-isolate", "--port", "0"]))
        try:
            app.phone_voice({"provider": "elevenlabs", "elevenLabsKey": "sk_secret_never_export",
                             "customTtsKey": "tok_secret_never_export", "speed": 1.15})
            app.lan({"publicUrl": "https://church.example.org", "maxPhoneLangs": 2})
            self.assertEqual(app.listen_url(), "https://church.example.org/listen")
            exported = app.export_config()
            self.assertNotIn("elevenLabsKey", exported["settings"]["phoneVoice"])
            self.assertNotIn("customTtsKey", exported["settings"]["phoneVoice"])
            self.assertEqual(exported["settings"]["publicUrl"], "https://church.example.org")
            self.assertEqual(exported["settings"]["maxPhoneLangs"], 2)

            exported["settings"]["display"]["churchName"] = "Restored Church"
            app.import_config(exported)
            self.assertEqual(app.hub.display["churchName"], "Restored Church")
            # Local API key stays intact after importing a config without keys.
            self.assertEqual(app.settings.data["phoneVoice"]["elevenLabsKey"], "sk_secret_never_export")
        finally:
            app.phone_audio_hub.close()

    def test_free_voices_catalog_and_kokoro_extras(self):
        import hashlib, io
        from riah_translate import free_voices, neural_voice, piper_voice
        cat = free_voices.catalog()
        piper_langs = {c["lang"] for c in cat if c["engine"] == "piper"}
        self.assertGreaterEqual(len(piper_langs), 20)
        for must in ("th", "es", "fr", "pt", "de", "ru", "vi", "id", "ko", "swh_Latn", "arb_Arab"):
            self.assertIn(must, piper_langs)
        self.assertIn("Neural: Bella", neural_voice.all_voices_for("en"))
        self.assertEqual(neural_voice._id_for("Neural: Bella", "en"), "af_bella")
        self.assertEqual(neural_voice._id_for("Neural: Michael", "en"), "am_michael")

        # Verify download_piper checks MD5 and installs cleanly from a fake server.
        with tempfile.TemporaryDirectory() as pd:
            os.environ["RIAH_PIPER_DIR"] = pd
            saved = dict(free_voices.PIPER_CATALOG["th"])
            blobs = {
                "th_TH-tsync2-medium.onnx": b"ONNXDATA" * 8,
                "th_TH-tsync2-medium.onnx.json": b'{"audio":{"sample_rate":22050}}',
            }
            free_voices.PIPER_CATALOG["th"] = {
                "key": "th_TH-tsync2-medium", "label": "Thai", "quality": "medium",
                "files": [(k, f"th/{k}", len(v), hashlib.md5(v).hexdigest()) for k, v in blobs.items()],
            }
            class Resp(io.BytesIO):
                status = 200
                def __enter__(self): return self
                def __exit__(self, *a): self.close()
            try:
                free_voices.download_piper("th", opener=lambda req, timeout=None: Resp(blobs[req.full_url.rsplit("/", 1)[-1]]))
                self.assertTrue((Path(pd) / "th_TH-tsync2-medium.onnx").is_file())
            finally:
                free_voices.PIPER_CATALOG["th"] = saved
                os.environ.pop("RIAH_PIPER_DIR", None)
                piper_voice._cache.clear()


if __name__ == "__main__":
    unittest.main()
