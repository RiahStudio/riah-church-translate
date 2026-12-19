"""Riah Church Translate: live sermon subtitles, original and translation side by side on the church screen.

    python -m riah_translate                      # operator page + church screen
    python -m riah_translate --from en --to th    # pick the language pair
    python -m riah_translate --file sermon.mp3    # rehearse with a recording, played as if live
    python -m riah_translate --offline clip.wav --out events.jsonl   # test run, no screen
    python -m riah_translate --replay events.jsonl                    # show a recorded run on screen
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import webbrowser

from . import __version__, elevenlabs_voice, free_voices, qr, report, update
from .awake import KeepAwake
from .engine import Engine, be_gentle, run_offline
from .church_words import church_glossary
from .hub import Hub
from .isolate import make_engine
from .langs import LANGS
from .models import app_data_dir, use_app_model_dir
from .phone_audio import PhoneAudioHub
from .server import Api, serve
from .transcript import Transcript

SETTINGS_DEFAULTS = dict(src="en", tgts=["th"], input=None, inputName=None, channel=None, mt="nllb", model=None, beam=1, churchWords=True,
                         llmModel="qwen3:8b", llmUrl="http://127.0.0.1:11434", voice={},
                         pauseSec=0.65, maxWords=22, drafts=True, verses=True, mtBeam=None,
                         nllbSize="", autoLevel=True, lan=False, publicUrl="", maxPhoneLangs=4,
                         phoneVoice=dict(provider="offline", elevenLabsKey="", elevenLabsVoice="",
                                         elevenLabsVoices={}, elevenLabsModel=elevenlabs_voice.DEFAULT_MODEL,
                                         elevenLabsStability=0.55, elevenLabsSimilarity=0.78,
                                         offlineVoices={}, customTtsUrl="", customTtsKey="",
                                         customTtsVoice="af_heart", customTtsModel="tts-1",
                                         speed=1.0, allowAnyLang=True),
                         crashReports=False)    # off until someone ticks it on this computer (report.py)
DISPLAY_KEYS = {"fontScale", "swap", "labels", "visibleRows", "wakeLock", "showSrc", "hidden", "layout",
                "stripSize", "barSize", "sideSize", "overlayBg", "showQr", "arrange",
                "overlayPos", "sidePos", "textAlign", "textColor", "dstColor", "bgColor", "bgOpacity",
                "lineHeight", "padX", "padY", "srcRatio", "textShadow", "fadeOld", "animate",
                "qrPos", "qrSize", "churchName", "standbyText"}
# "Arrange" (move and resize the bar or column with the mouse) and "hidden" last for this run only.
RUN_ONLY = {"hidden", "arrange"}
# Where the operator dragged the strip, bar or column, kept as fractions of the church screen.
PLACE_KEYS = {"strip": "stripPlace", "bar": "barPlace", "side": "sidePlace"}
# Where the subtitles go on the church screen: all of it, a compact lower-third strip under the
# slides, a bottom bar over them, or a column on the right beside them.
LAYOUTS = ("full", "strip", "bar", "side")
OVERLAY_BGS = ("", "dark", "scrim", "pill", "clear")
STRIP, BAR, SIDE = 0.13, 0.28, 0.30
# The operator can make the strip, bar or column bigger or smaller within these limits.
AREA_MIN, AREA_MAX = 0.07, 0.6
MAX_PHONE_LANGS = 4          # default cap on extra phone-only languages (adjustable 0-8)


def _clamp(val, lo, hi, default):
    try:
        v = float(val)
    except (TypeError, ValueError):
        return default
    return default if v != v else min(hi, max(lo, v))


def _hex_color(val, allow_empty=False):
    import re
    s = str(val or "").strip()
    if allow_empty and not s:
        return ""
    return s if re.fullmatch(r"#[0-9a-fA-F]{6}", s) else None


def area(value, default):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return default if v != v else min(AREA_MAX, max(AREA_MIN, v))


MIN_PLACE = (160, 72)        # the smallest the strip, bar or column window can be dragged to


def fit_place(x, y, w, h, sw, sh):
    """A window spot (pixels, relative to its screen) kept whole on a sw x sh screen and no smaller
    than MIN_PLACE."""
    w = int(min(max(w, MIN_PLACE[0]), sw))
    h = int(min(max(h, MIN_PLACE[1]), sh))
    x = int(min(max(x, 0), sw - w))
    y = int(min(max(y, 0), sh - h))
    return x, y, w, h


def place_from(saved, sw, sh):
    """A saved spot ({x, y, w, h} as fractions of the screen) in pixels on this screen, or None."""
    try:
        fx, fy, fw, fh = (float(saved[k]) for k in ("x", "y", "w", "h"))
    except (TypeError, KeyError, ValueError):
        return None
    if not all(0 <= v <= 1 for v in (fx, fy, fw, fh)) or sw <= 0 or sh <= 0:
        return None
    return fit_place(round(fx * sw), round(fy * sh), round(fw * sw), round(fh * sh), sw, sh)


MAX_TGTS = 2


def clean_tgts(src, tgts) -> list[str]:
    """Up to two translation languages, known, not the spoken one, no repeats."""
    if isinstance(tgts, str):
        tgts = [tgts]
    out = []
    for t in tgts or []:
        if t not in LANGS:
            raise ValueError("Unknown language")
        if t != src and t not in out:
            out.append(t)
    return out[:MAX_TGTS]


def _channel_number(text):
    """--channel counts from 1, the way the sound board labels them."""
    n = int(text)
    if not 1 <= n <= 64:
        raise argparse.ArgumentTypeError("channels count from 1 (the first) up to 64")
    return n


def clean_channel(c):
    """One input channel (0 = the first), or None for both channels of a stereo feed together."""
    if c is None or isinstance(c, bool):
        return None
    try:
        c = int(c)
    except (TypeError, ValueError):
        return None
    return c if 0 <= c < 64 else None


def _lan_ip() -> str:
    """This computer's address on the church network (no packets are sent)."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Settings:
    _save_lock = threading.Lock()         # two buttons pressed together: one save at a time

    def __init__(self):
        self.path = app_data_dir() / "settings.json"
        self.gpath = app_data_dir() / "glossary.json"
        self.data = dict(SETTINGS_DEFAULTS, display={})
        self.glossary = dict(hints="", fix={})
        for p, target in ((self.path, self.data), (self.gpath, self.glossary)):
            try:
                target.update(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
        # A hand-edited words file: names must be text and fixes find -> replace pairs, or they're left out.
        from .church_words import fix_pairs
        g = self.glossary
        if not isinstance(g.get("hints"), str):
            g["hints"] = ""
        g["fix"] = {str(k): fix_pairs(v) for k, v in g["fix"].items()} if isinstance(g.get("fix"), dict) else {}
        old = self.data.pop("tgt", None)            # settings from 0.1 had one translation language
        if old and self.data["tgts"] == SETTINGS_DEFAULTS["tgts"]:
            self.data["tgts"] = [old]

    def save(self):
        """Remember the settings for next time. Never stops anything: a full or locked disk costs the
        remembering, not the Start. Each file is written whole and then swapped in, so the app being
        closed (or the power going) mid-write can't leave half a file behind."""
        with Settings._save_lock:
            for p, data in ((self.path, self.data), (self.gpath, self.glossary)):
                tmp = p.with_name(p.name + ".new")
                try:
                    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    os.replace(tmp, p)
                except Exception as e:    # a full disk, a locked file, a value changing mid-write
                    print(f"Settings not saved ({p.name}): {e}", flush=True)


class App(Api):
    def __init__(self, args):
        self.args = args
        self.settings = Settings()
        s = self.settings.data
        for k, a in (("src", args.src), ("tgts", args.tgt), ("model", args.model), ("mt", args.mt), ("input", args.input)):
            if a is not None:
                s[k] = a
        if args.input is not None:
            s["inputName"] = None                   # a number given here is that input, whatever its name
        if args.channel is not None:
            s["channel"] = args.channel - 1
        s["channel"] = clean_channel(s.get("channel"))
        s["tgts"] = clean_tgts(s["src"], s["tgts"])
        # On the church computer (Mac or PC) the display stays awake while live unless that's switched off.
        saved = s.get("display")
        display = dict(dict(wakeLock=sys.platform in ("darwin", "win32")), **(saved if isinstance(saved, dict) else {}))
        self.hub = Hub(display=display, langs=dict(src=s["src"], tgts=s["tgts"]))
        self.engine = make_engine(self.hub, isolate=not args.no_isolate,
                                  log=str(app_data_dir() / "riah-engine.log"))
        self.transcript = Transcript(app_data_dir() / "Transcripts")
        self.hub.taps.append(self.transcript.event)
        pv = s.get("phoneVoice")
        if not isinstance(pv, dict):
            s["phoneVoice"] = dict(SETTINGS_DEFAULTS["phoneVoice"])
        else:
            merged_pv = dict(SETTINGS_DEFAULTS["phoneVoice"])
            merged_pv.update(pv)
            s["phoneVoice"] = merged_pv
        self.hub.phone["allowAnyLang"] = bool(s["phoneVoice"].get("allowAnyLang", True))
        self.phone_audio_hub = PhoneAudioHub(
            self.hub,
            config_fn=lambda: dict(self.settings.data.get("phoneVoice") or {}),
            listeners_fn=lambda: self.hub.phone_stats().get("voiceLangs", {}),
        )
        self.hub.taps.append(self.phone_audio_hub.on_event)
        self.hub.on_listeners_change = self._on_phone_listeners
        self.awake = KeepAwake(lambda: self.engine.running and self.hub.display.get("wakeLock")).start()
        self.open_screen_hook = None
        self.update_info = None            # {'version', 'url'} once a newer version is known
        self.relayout_hook = None
        self.arrange_hook = None           # toggles OS click-through off during Move/Resize, on when Done
        self.lan_httpd = None              # optional read-only 0.0.0.0 server toggled from the operator UI
        self.lan_port = args.port if args.lan else None
        self.notes_info = None         # the sermon notes in use: file name and what was found, never the text
        report.switch(s.get("crashReports") is True, app_data_dir())

    # ---------------------------------------------------------------- Phone Wi-Fi & Voice helpers
    def lan_active(self) -> bool:
        return bool(self.args.lan or self.lan_httpd is not None)

    def _public_base(self) -> str | None:
        custom = str(self.settings.data.get("publicUrl") or "").strip().rstrip("/")
        if custom.lower().startswith(("http://", "https://")):
            return custom
        if not self.lan_active():
            return None
        port = self.lan_port or self.args.port
        return f"http://{_lan_ip()}:{port}"

    def lan_url(self) -> str | None:
        base = self._public_base()
        return f"{base}/screen" if base else None

    def listen_url(self) -> str | None:
        base = self._public_base()
        return f"{base}/listen" if base else None

    def start_lan(self) -> bool:
        if self.args.lan or self.lan_httpd is not None:
            return True
        httpd = serve(self.hub, self, "0.0.0.0", self.args.port + 1, read_only=True)
        self.lan_httpd = httpd
        self.lan_port = httpd.server_address[1]
        return True

    def stop_lan(self) -> bool:
        httpd = self.lan_httpd
        self.lan_httpd = None
        if not self.args.lan:
            self.lan_port = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
        return True

    def _effective_tgts(self) -> list[str]:
        """Projector languages plus up to MAX_PHONE_LANGS active phone listener languages."""
        src = self.settings.data["src"]
        tgts = list(self.settings.data["tgts"])
        if not self.hub.phone.get("allowAnyLang", True):
            return tgts
        from . import packs
        cap = int(_clamp(self.settings.data.get("maxPhoneLangs", MAX_PHONE_LANGS), 0, 8, MAX_PHONE_LANGS))
        if cap <= 0:
            return tgts
        extras = []
        for code, count in self.hub.phone_stats().get("langs", {}).items():
            if count <= 0 or code == src or code in tgts or code in extras or code not in LANGS:
                continue
            pid = LANGS[code].get("pack")
            if pid and not packs.installed(pid):
                continue
            extras.append(code)
            if len(extras) >= cap:
                break
        return tgts + extras

    def _on_phone_listeners(self, stats: dict):
        if self.engine.running:
            self.engine.set_targets(self.settings.data["src"], self._effective_tgts())

    def _safe_phone_voice(self) -> dict:
        pv = dict(self.settings.data.get("phoneVoice") or {})
        raw_key = pv.pop("elevenLabsKey", "")
        raw_custom_key = pv.pop("customTtsKey", "")
        has_env = bool(elevenlabs_voice.resolve_key(""))
        pv["elevenLabsConfigured"] = bool(elevenlabs_voice.resolve_key(raw_key))
        pv["elevenLabsFromEnv"] = bool(not raw_key and has_env)
        pv["customTtsKeySet"] = bool(raw_custom_key)
        return pv

    # ---------------------------------------------------------------- Api
    def state(self):
        snap = self.hub.snapshot()
        safe_settings = {k: v for k, v in self.settings.data.items() if k not in ("display", "phoneVoice")}
        safe_settings["phoneVoice"] = self._safe_phone_voice()
        snap.update(settings=safe_settings,
                    glossary=self.settings.glossary, running=self.engine.running, version=__version__,
                    engine=self.engine_mode(), update=self.update_info,
                    canOpenWindow=self.open_screen_hook is not None, notes=self.notes_info,
                    lanActive=self.lan_active(), lanCli=bool(self.args.lan),
                    lanUrl=self.lan_url(), listenUrl=self.listen_url(),
                    phoneListeners=self.hub.phone_stats(),
                    phoneAudio=self.phone_audio_hub.status())
        return snap

    def engine_mode(self):
        """Where the speech engine runs: its own process (the default), or inside the app (the fallback)."""
        e = self.engine
        if not hasattr(e, "inline"):
            return "inline"
        return "inline" if e.inline is not None else ("process" if e.ready else "starting")

    def devices(self):
        from .audio import list_input_devices
        return list_input_devices()

    def outputs(self):
        """The sound outputs a language can be spoken into (the headphone system's channels)."""
        from .voice import list_outputs
        return list_outputs(fresh=True)          # one plugged in just now shows up, with no restart

    def voices(self):
        """Which languages have a voice installed on this computer, and which voices they have.

        `suggest`: for each language, the good voices this Mac does not have yet. The operator panel
        shows them under the picker, because the fastest way off a robotic reader is not a different
        engine — it is the Premium voice that macOS will download for free."""
        from .voice import available, list_voices, suggestions
        installed = list_voices()
        return dict(available=available(), voices=installed,
                    suggest={lang: suggestions(lang, names) for lang, names in installed.items()})

    def voice_pack(self):
        """The natural-voice download: what this build can speak, what is here, how a fetch is going."""
        from . import voice_pack
        return voice_pack.status(self.settings.data.get("tgts"))

    def voice_pack_start(self):
        from . import voice_pack
        return voice_pack.start(self.settings.data.get("tgts"))

    def voice_test(self, body):
        from .voice import pair_of, test_voice
        lang = body.get("lang") or "th"
        dev = body.get("device")
        name = body.get("deviceName")
        name = name if isinstance(name, str) and name.strip() and len(name) <= 300 else None
        return test_voice(lang, body.get("voice"), None if dev in (None, "") else int(dev),
                          body.get("text"), pair=pair_of(body.get("pair")), device_name=name)

    def _glossary(self):
        """The operator's words, plus the built-in church words unless they're switched off."""
        mine = self.settings.glossary
        if not self.settings.data.get("churchWords", True):
            return mine
        return church_glossary(mine)

    def start(self, body):
        # Checked on a copy first: a value that is refused must not stay behind and spoil the next Start.
        s = dict(self.settings.data)
        for k in ("src", "tgts", "input", "inputName", "channel", "mt", "model", "llmModel", "llmUrl", "churchWords",
                  "voice", "pauseSec", "maxWords", "drafts", "verses", "mtBeam", "nllbSize", "autoLevel"):
            if k in body:
                s[k] = body[k]
        s["pauseSec"] = _clamp(s.get("pauseSec", 0.65), 0.3, 2.5, 0.65)
        s["maxWords"] = int(_clamp(s.get("maxWords", 22), 6, 40, 22))
        s["drafts"] = s.get("drafts", True) is not False
        s["verses"] = s.get("verses", True) is not False
        s["autoLevel"] = s.get("autoLevel", True) is not False
        s["mtBeam"] = int(s["mtBeam"]) if s.get("mtBeam") in (1, 2, 4, "1", "2", "4") else None
        s["nllbSize"] = s["nllbSize"] if s.get("nllbSize") in ("", "full", "lite") else ""
        s["channel"] = clean_channel(s.get("channel"))
        # The input is found by its name (its number changes when anything is plugged in or out).
        if not isinstance(s.get("inputName"), str) or not s["inputName"].strip() or len(s["inputName"]) > 300:
            s["inputName"] = None
        if not isinstance(s.get("input"), int) or isinstance(s.get("input"), bool):
            s["input"] = None
        if not isinstance(s.get("voice"), dict):
            s["voice"] = {}
        if not str(s.get("llmUrl") or "http://").lower().startswith(("http://", "https://")):
            raise ValueError("The local AI address must start with http:// or https://")
        if s["src"] not in LANGS:
            raise ValueError("Unknown language")
        s["tgts"] = clean_tgts(s["src"], s["tgts"])
        self.settings.data.update(s)
        s = self.settings.data
        self.settings.save()
        self.hub.publish(dict(type="langs", src=s["src"], tgts=s["tgts"]))
        pah = getattr(self, "phone_audio_hub", None)
        if pah is not None:
            pah.reset_stats()
        eff_tgts = self._effective_tgts() if hasattr(self, "_effective_tgts") else s["tgts"]
        cfg = dict(s, tgts=eff_tgts, glossary=self._glossary(), device=self.args.device,
                   file=self.args.file, first_seg=self.hub.next_seg())
        self.engine.start(cfg)
        try:                              # the record is a bonus: it never stops the subtitles
            self.transcript.begin(s["src"], s["tgts"])
        except OSError as e:
            print(f"Transcript not saved: {e}", flush=True)
        return dict(ok=True)

    def langs(self, body):
        """Change which translations show, also mid-service (the spoken language needs a restart)."""
        s = self.settings.data
        if body.get("src") in LANGS and not self.engine.running:
            s["src"] = body["src"]
        s["tgts"] = clean_tgts(s["src"], body.get("tgts", s["tgts"]))
        self.settings.save()
        self.hub.publish(dict(type="langs", src=s["src"], tgts=s["tgts"]))
        self.engine.set_targets(s["src"], self._effective_tgts())
        return dict(ok=True, tgts=s["tgts"])

    def stop(self):
        threading.Thread(target=self.engine.stop, daemon=True).start()
        return dict(ok=True)

    def pack_status(self):
        """Every downloadable language pack and whether it is already on this computer."""
        from . import packs
        return dict(packs=packs.list_packs())

    def pack_download(self, body):
        """The one click: fetch a language pack, verify it, install it. Progress is published to
        the operator page as it goes, because a gigabyte download with a silent bar is frightening."""
        from . import packs
        pid = body.get("pack")
        if pid not in packs.REGISTRY:
            return dict(ok=False, error="Unknown pack")
        p = packs.REGISTRY[pid]
        self.hub.publish(dict(type="pack", pack=pid, state="downloading", what=p["what"],
                              size_mb=p["size_mb"], done_mb=0))
        try:
            def progress(done, total):
                self.hub.publish(dict(type="pack", pack=pid, state="downloading",
                                      done_mb=round(done / 1_048_576), size_mb=round(total / 1_048_576)))
            packs.download_pack(pid, progress=progress)
        except Exception as e:
            self.hub.publish(dict(type="pack", pack=pid, state="failed", error=str(e)[:120]))
            return dict(ok=False, error=str(e))
        self.hub.publish(dict(type="pack", pack=pid, state="installed", what=p["what"]))
        return dict(ok=True, pack=pid)

    def pack_remove(self, body):
        """A pack a church no longer needs is one press to delete; nothing of the app goes with it."""
        from . import packs
        return dict(ok=packs.remove_pack(body.get("pack", "")))

    def restart(self):
        """The sound person's Restart: a fresh sound input and hearing in about a second. The
        screen keeps its lines."""
        return dict(ok=self.engine.restart())

    def clear(self):
        self.hub.publish(dict(type="clear"))

    def reports(self, body):
        """Crash reports on or off for this computer, at once (not on the next Start)."""
        on = body.get("on") is True
        self.settings.data["crashReports"] = on
        self.settings.save()
        report.switch(on, app_data_dir())
        return dict(ok=True, on=on)

    def problem_report(self):
        """What "Send a problem report" holds, in plain words, for the person to read first."""
        return report.problem_report()

    def send_problem_report(self, body=None):
        """The person's one press: sent to the studio, or saved as a file to email or message."""
        return report.send_problem()

    def show_problem_file(self):
        """Shows the saved problem report in Finder / Explorer, picked out."""
        import os
        import subprocess
        path = report.last_file()
        if path is None or not path.is_file():
            raise ValueError("There's no saved problem report to show yet.")
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(path)])
            elif os.name == "nt":
                subprocess.Popen(f'explorer /select,"{path}"')      # one argument, or Explorer ignores it
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
        except OSError:
            raise ValueError(f"Couldn't open the folder. The report is at {path}") from None
        return dict(ok=True)

    def lan(self, body):
        """Turn Phone Wi-Fi & QR code sharing on or off from the operator page (no --lan flag needed)."""
        want = body.get("on")
        if want is True:
            self.start_lan()
            self.settings.data["lan"] = True
        elif want is False:
            if not self.args.lan:
                self.stop_lan()
            self.settings.data["lan"] = False
        if "allowAnyLang" in body:
            allow = bool(body["allowAnyLang"])
            self.settings.data.setdefault("phoneVoice", {})["allowAnyLang"] = allow
            self.hub.phone["allowAnyLang"] = allow
            if self.engine.running:
                self.engine.set_targets(self.settings.data["src"], self._effective_tgts())
        if "publicUrl" in body and isinstance(body["publicUrl"], str):
            u = body["publicUrl"].strip().rstrip("/")
            if not u or u.lower().startswith(("http://", "https://")):
                self.settings.data["publicUrl"] = u[:200]
        if "maxPhoneLangs" in body:
            self.settings.data["maxPhoneLangs"] = int(_clamp(body["maxPhoneLangs"], 0, 8, MAX_PHONE_LANGS))
            if self.engine.running:
                self.engine.set_targets(self.settings.data["src"], self._effective_tgts())
        self.settings.save()
        return dict(ok=True, lanActive=self.lan_active(), lanUrl=self.lan_url(), listenUrl=self.listen_url(),
                    publicUrl=self.settings.data.get("publicUrl", ""),
                    maxPhoneLangs=self.settings.data.get("maxPhoneLangs", MAX_PHONE_LANGS),
                    allowAnyLang=self.hub.phone.get("allowAnyLang", True))

    def phone_voice(self, body):
        """Configure live phone voice translation (Free offline neural voices, ElevenLabs, or custom TTS)."""
        pv = self.settings.data.setdefault("phoneVoice", dict(SETTINGS_DEFAULTS["phoneVoice"]))
        if body.get("provider") in ("offline", "elevenlabs", "custom"):
            pv["provider"] = body["provider"]
        if "elevenLabsKey" in body and isinstance(body["elevenLabsKey"], str):
            val = body["elevenLabsKey"].strip()
            if val or body.get("clearKey"):
                pv["elevenLabsKey"] = "" if body.get("clearKey") else val
        if "elevenLabsVoice" in body and isinstance(body["elevenLabsVoice"], str):
            pv["elevenLabsVoice"] = body["elevenLabsVoice"].strip()[:120]
        if "elevenLabsVoices" in body and isinstance(body["elevenLabsVoices"], dict):
            pv["elevenLabsVoices"] = {str(k): str(v).strip()[:120] for k, v in body["elevenLabsVoices"].items()
                                      if isinstance(k, str) and isinstance(v, str)}
        if "elevenLabsModel" in body and isinstance(body["elevenLabsModel"], str) and body["elevenLabsModel"].strip():
            pv["elevenLabsModel"] = body["elevenLabsModel"].strip()[:80]
        if "elevenLabsStability" in body:
            pv["elevenLabsStability"] = _clamp(body["elevenLabsStability"], 0.0, 1.0, 0.55)
        if "elevenLabsSimilarity" in body:
            pv["elevenLabsSimilarity"] = _clamp(body["elevenLabsSimilarity"], 0.0, 1.0, 0.78)
        if "offlineVoices" in body and isinstance(body["offlineVoices"], dict):
            pv["offlineVoices"] = {str(k): str(v).strip()[:120] for k, v in body["offlineVoices"].items()
                                   if isinstance(k, str) and isinstance(v, str)}
        if "customTtsUrl" in body and isinstance(body["customTtsUrl"], str):
            u = body["customTtsUrl"].strip()
            if not u or u.lower().startswith(("http://", "https://")):
                pv["customTtsUrl"] = u[:300]
        if "customTtsKey" in body and isinstance(body["customTtsKey"], str):
            v = body["customTtsKey"].strip()
            if v or body.get("clearCustomKey"):
                pv["customTtsKey"] = "" if body.get("clearCustomKey") else v
        if "customTtsVoice" in body and isinstance(body["customTtsVoice"], str):
            pv["customTtsVoice"] = body["customTtsVoice"].strip()[:120]
        if "customTtsModel" in body and isinstance(body["customTtsModel"], str):
            pv["customTtsModel"] = body["customTtsModel"].strip()[:80]
        if "speed" in body:
            pv["speed"] = _clamp(body["speed"], 0.7, 1.35, 1.0)
        if "allowAnyLang" in body:
            allow = bool(body["allowAnyLang"])
            pv["allowAnyLang"] = allow
            self.hub.phone["allowAnyLang"] = allow
            if self.engine.running:
                self.engine.set_targets(self.settings.data["src"], self._effective_tgts())
        self.settings.save()
        return dict(ok=True, phoneVoice=self._safe_phone_voice())

    def free_voices(self) -> dict:
        return dict(catalog=free_voices.catalog(), downloads=free_voices.downloads_state())

    def free_voice_download(self, body) -> dict:
        lang_code = str(body.get("lang") or "").strip()
        return free_voices.start_download(lang_code)

    def reset_display(self) -> dict:
        """Restore all church screen & overlay appearance settings back to clean defaults."""
        defaults = dict(
            fontScale=1.0, swap=False, labels=True, visibleRows=3, showSrc=True,
            layout="full", stripSize=STRIP, barSize=BAR, sideSize=SIDE, overlayBg="",
            overlayPos="bottom", sidePos="right", textAlign="left",
            textColor="#ededef", dstColor="", bgColor="#000000", bgOpacity=0.84,
            lineHeight=1.3, padX=5.0, padY=4.5, srcRatio=0.5,
            textShadow=False, fadeOld=True, animate=True,
            showQr=False, qrPos="tr", qrSize="md", churchName="", standbyText="",
        )
        saved = self.settings.data.setdefault("display", {})
        for pk in PLACE_KEYS.values():
            saved.pop(pk, None)
            self.hub.display.pop(pk, None)
        self.display(defaults)
        return dict(ok=True, display=dict(self.hub.display))

    def export_config(self) -> dict:
        """Church setup snapshot (display, languages, timing, church dictionary) — never includes API keys."""
        safe = {k: v for k, v in self.settings.data.items() if k not in ("phoneVoice",)}
        pv = dict(self.settings.data.get("phoneVoice") or {})
        pv.pop("elevenLabsKey", None)
        pv.pop("customTtsKey", None)
        safe["phoneVoice"] = pv
        return dict(app="Riah Church Translate", version=__version__,
                    settings=safe, glossary=dict(self.settings.glossary))

    def import_config(self, body) -> dict:
        """Load a previously exported church setup JSON (never overwrites local API keys with empty strings)."""
        if not isinstance(body, dict):
            raise ValueError("Invalid church setup file.")
        st = body.get("settings")
        if isinstance(st, dict):
            if isinstance(st.get("display"), dict):
                self.display(st["display"])
            if st.get("src") in LANGS:
                self.langs({"src": st["src"], "tgts": st.get("tgts", self.settings.data["tgts"])})
            for k in ("pauseSec", "maxWords", "drafts", "verses", "mtBeam", "nllbSize",
                      "autoLevel", "churchWords", "mt", "llmModel", "llmUrl", "publicUrl", "maxPhoneLangs"):
                if k in st:
                    self.settings.data[k] = st[k]
            if isinstance(st.get("phoneVoice"), dict):
                pv_in = {k: v for k, v in st["phoneVoice"].items() if k not in ("elevenLabsKey", "customTtsKey")}
                self.phone_voice(pv_in)
        gl = body.get("glossary")
        if isinstance(gl, dict):
            self.glossary(gl)
        self.settings.save()
        return dict(ok=True, state=self.state())

    def phone_audio(self, line_id: int, lang_code: str):
        return self.phone_audio_hub.get(line_id, lang_code)

    def qr_svg(self, target: str = "listen") -> str | None:
        url = self.lan_url() if target == "screen" else self.listen_url()
        if not url:
            # Local preview fallback when LAN is off (e.g. operator testing on this computer)
            url = f"http://127.0.0.1:{self.args.port}/{'screen' if target == 'screen' else 'listen'}"
        return qr.to_svg(url)

    def elevenlabs_voices(self, fresh: bool = False) -> dict:
        pv = self.settings.data.get("phoneVoice") or {}
        key = elevenlabs_voice.resolve_key(pv.get("elevenLabsKey"))
        if not key:
            return dict(ok=False, configured=False, voices=[], error="Add an ElevenLabs API key first.")
        try:
            voices = elevenlabs_voice.list_voices(key, fresh=fresh)
            return dict(ok=True, configured=True, voices=voices)
        except Exception as e:
            return dict(ok=False, configured=True, voices=[], error=str(e)[:140])

    def elevenlabs_test(self, body) -> dict:
        pv = self.settings.data.get("phoneVoice") or {}
        key = elevenlabs_voice.resolve_key(body.get("apiKey") or pv.get("elevenLabsKey"))
        voice_id = (body.get("voiceId") or pv.get("elevenLabsVoice") or "").strip()
        lang_code = (body.get("lang") or (self.settings.data.get("tgts") or ["th"])[0]).strip()
        sample = (body.get("text") or "").strip() or {
            "th": "ยินดีต้อนรับสู่คริสตจักรครับ ขอพระเจ้าอวยพรท่าน",
            "zh": "欢迎来到教会，愿神祝福你。",
            "es": "Bienvenidos a la iglesia, que Dios te bendiga.",
        }.get(lang_code, "Welcome to church. God bless you today.")
        try:
            audio_bytes, mime = elevenlabs_voice.synthesize(
                sample, voice_id, key, lang=lang_code,
                model_id=pv.get("elevenLabsModel") or elevenlabs_voice.DEFAULT_MODEL,
                speed=float(pv.get("speed") or 1.0),
            )
            import base64
            return dict(ok=True, mime=mime, audio=base64.b64encode(audio_bytes).decode("ascii"))
        except Exception as e:
            return dict(ok=False, error=str(e)[:160])

    def display(self, body):
        d = {k: v for k, v in body.items() if k in DISPLAY_KEYS}
        if "layout" in d and d["layout"] not in LAYOUTS:
            del d["layout"]
        if "overlayBg" in d and d["overlayBg"] not in OVERLAY_BGS:
            del d["overlayBg"]
        if "overlayPos" in d and d["overlayPos"] not in ("bottom", "top"):
            del d["overlayPos"]
        if "sidePos" in d and d["sidePos"] not in ("right", "left"):
            del d["sidePos"]
        if "textAlign" in d and d["textAlign"] not in ("left", "center", "right"):
            del d["textAlign"]
        if "qrPos" in d and d["qrPos"] not in ("tr", "tl", "bl", "br"):
            del d["qrPos"]
        if "qrSize" in d and d["qrSize"] not in ("sm", "md", "lg"):
            del d["qrSize"]
        for ck, allow_empty in (("textColor", False), ("dstColor", True), ("bgColor", False)):
            if ck in d:
                c = _hex_color(d[ck], allow_empty=allow_empty)
                if c is None:
                    del d[ck]
                else:
                    d[ck] = c
        if "fontScale" in d:
            d["fontScale"] = round(_clamp(d["fontScale"], 0.4, 2.4, 1.0), 2)
        if "visibleRows" in d:
            d["visibleRows"] = int(_clamp(d["visibleRows"], 1, 10, 3))
        if "bgOpacity" in d:
            d["bgOpacity"] = round(_clamp(d["bgOpacity"], 0.0, 1.0, 0.84), 2)
        if "lineHeight" in d:
            d["lineHeight"] = round(_clamp(d["lineHeight"], 1.05, 2.0, 1.3), 2)
        if "padX" in d:
            d["padX"] = round(_clamp(d["padX"], 0.0, 16.0, 5.0), 1)
        if "padY" in d:
            d["padY"] = round(_clamp(d["padY"], 0.0, 16.0, 4.5), 1)
        if "srcRatio" in d:
            d["srcRatio"] = round(_clamp(d["srcRatio"], 0.25, 0.75, 0.5), 2)
        for tk in ("churchName", "standbyText"):
            if tk in d:
                d[tk] = str(d[tk] or "").strip()[:140]
        for bk in ("arrange", "showQr", "textShadow", "fadeOld", "animate"):
            if bk in d:
                d[bk] = d[bk] is True
        for k, default in (("stripSize", STRIP), ("barSize", BAR), ("sideSize", SIDE)):
            if k in d:
                d[k] = area(d[k], self.hub.display.get(k, default))
        saved = self.settings.data.setdefault("display", {})
        # The slider or edge switch snaps the strip/bar/column back to its edge, clearing a dragged spot.
        for size_key, l in (("stripSize", "strip"), ("barSize", "bar"), ("sideSize", "side")):
            if size_key in d and d[size_key] != self.hub.display.get(size_key):
                saved.pop(PLACE_KEYS[l], None)
                self.hub.display.pop(PLACE_KEYS[l], None)
        if "overlayPos" in d and d["overlayPos"] != self.hub.display.get("overlayPos"):
            for l in ("strip", "bar"):
                saved.pop(PLACE_KEYS[l], None)
                self.hub.display.pop(PLACE_KEYS[l], None)
        if "sidePos" in d and d["sidePos"] != self.hub.display.get("sidePos"):
            saved.pop(PLACE_KEYS["side"], None)
            self.hub.display.pop(PLACE_KEYS["side"], None)
        layout = d.get("layout", self.hub.display.get("layout") or "full")
        moved = ("layout" in d and d["layout"] != (self.hub.display.get("layout") or "full")) or (
            (layout == "strip" and (d.get("stripSize", self.hub.display.get("stripSize")) != self.hub.display.get("stripSize")
                                    or d.get("overlayPos", self.hub.display.get("overlayPos")) != self.hub.display.get("overlayPos")))
            or (layout == "bar" and (d.get("barSize", self.hub.display.get("barSize")) != self.hub.display.get("barSize")
                                     or d.get("overlayPos", self.hub.display.get("overlayPos")) != self.hub.display.get("overlayPos")))
            or (layout == "side" and (d.get("sideSize", self.hub.display.get("sideSize")) != self.hub.display.get("sideSize")
                                      or d.get("sidePos", self.hub.display.get("sidePos")) != self.hub.display.get("sidePos"))))
        # "Hidden" lasts for this run only, so the app never opens with a dark screen.
        saved.update({k: v for k, v in d.items() if k not in RUN_ONLY})
        self.settings.save()
        self.hub.publish(dict(type="display", display=d))
        arrange_hook = getattr(self, "arrange_hook", None)
        if "arrange" in d and arrange_hook:
            arrange_hook(d["arrange"])
        if moved and self.relayout_hook:
            self.relayout_hook(layout)

    def remember_place(self, layout, frac):
        """Keep where the bar or column was dragged, so it opens there next time."""
        key = PLACE_KEYS.get(layout)
        if key is None or place_from(frac, 1000, 1000) is None:
            return
        self.settings.data.setdefault("display", {})[key] = frac
        self.hub.display[key] = frac
        self.settings.save()

    def notes(self, body):
        """Sermon notes, sent as the file itself. Only what helps the listening is kept (the names to
        listen for and the Bible passages to expect), in memory, for this run of the app. The notes'
        text is never shown, saved or logged."""
        if body.get("clear"):
            self.notes_info = None
            self.engine.set_notes(None)
            return dict(ok=True, notes=None)
        import base64
        import binascii
        from .notes import read_notes
        name = str(body.get("name") or "notes.txt").replace("\\", "/").rsplit("/", 1)[-1][:120]
        try:
            data = base64.b64decode(str(body.get("data") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("That file didn't come through whole. Try adding it again.") from None
        got = read_notes(name, data)
        self.engine.set_notes(dict(hints=got["hints"], refs=list(got["refs"])))
        self.notes_info = dict(name=name, names=len([h for h in got["hints"].split(",") if h.strip()]),
                               refs=len(got["refs"]))
        return dict(ok=True, notes=self.notes_info)

    def glossary(self, body):
        g = self.settings.glossary
        if "hints" in body:
            g["hints"] = str(body["hints"])[:2000]
        if "fix" in body and isinstance(body["fix"], dict):
            from .church_words import fix_pairs
            g["fix"] = {str(k): fix_pairs(v) for k, v in body["fix"].items()}
        self.settings.save()

    def open_transcripts(self):
        """Shows the folder of saved service transcripts in Finder / Explorer."""
        import os
        import subprocess
        folder = self.transcript.folder
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            elif os.name == "nt":
                os.startfile(str(folder))
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError:
            raise ValueError(f"Couldn't open the transcripts folder. It's at {folder}") from None
        return dict(ok=True, folder=str(folder))

    def open_screen(self):
        layout = self.hub.display.get("layout") or "full"
        if self.open_screen_hook:
            self.open_screen_hook(layout)
            return dict(ok=True, opened="window")
        return dict(ok=True, opened="browser", layout=layout)

    def check_for_update(self):
        """Once, in the background: is a newer version out? The operator page shows a line if so."""
        def run():
            self.update_info = update.check()
        threading.Thread(target=run, name="update-check", daemon=True).start()

    def open_update(self):
        """Open the download page (it picks the right file for this computer) in the browser."""
        try:
            webbrowser.open(update.PAGE)
        except Exception:
            raise ValueError(f"Couldn't open the browser. The download page is {update.PAGE}") from None
        return dict(ok=True, url=update.PAGE)


def replay(hub, path, speed=1.0, loop=False):
    """Plays a recorded run (events.jsonl from --offline) into the screens with its real timing."""
    events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    summary = next((e for e in events if e.get("type") == "summary" and e.get("tgts")), None)
    while True:
        hub.publish(dict(type="clear"))
        if summary:                       # show the languages the run was recorded with
            hub.publish(dict(type="langs", src=summary.get("src", hub.langs["src"]), tgts=summary["tgts"]))
        hub.publish(dict(type="status", state="listening", detail="Replaying a recorded run."))
        timed = sorted((e for e in events if "at" in e), key=lambda e: e["at"])
        t0 = time.monotonic()
        for e in timed:
            delay = e["at"] / speed - (time.monotonic() - t0)
            if delay > 0:
                time.sleep(delay)
            hub.publish({k: v for k, v in e.items() if k not in ("at",)})
        hub.publish(dict(type="partial", text="", seg=None))
        hub.publish(dict(type="status", state="stopped", detail="Replay finished."))
        if not loop:
            return
        time.sleep(4)


def parse(argv=None):
    p = argparse.ArgumentParser(prog="riah-translate", description="Live sermon subtitles, side by side.")
    p.add_argument("--from", dest="src", choices=sorted(LANGS), help="language being spoken (default en)")
    p.add_argument("--to", dest="tgt", nargs="+", choices=sorted(LANGS), metavar="LANG",
                   help="one or two languages to show beside it, e.g. --to th zh (default th)")
    p.add_argument("--model", help="Whisper model: small.en (default for English), large-v3-turbo, medium…")
    p.add_argument("--mt", choices=["nllb", "llm", "none"], help="translator (default nllb)")
    p.add_argument("--input", type=int, help="input device number (see the operator page)")
    p.add_argument("--channel", type=_channel_number, help="listen to one channel of the input (1 = the first)")
    p.add_argument("--device", default="cpu", help="cpu (default) or cuda")
    p.add_argument("--file", help="play this recording as if it were live")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--lan", action="store_true", help="let other devices on the network open /screen")
    p.add_argument("--ui", choices=["window", "browser", "none"], default=None)
    p.add_argument("--autostart", action="store_true", help="start listening right away")
    p.add_argument("--no-isolate", action="store_true",
                   help="run the speech engine inside the app instead of in its own process (for debugging)")
    p.add_argument("--offline", metavar="AUDIO", help="test: run a recording through the pipeline, no screen")
    p.add_argument("--out", help="with --offline: write events here (JSON lines)")
    p.add_argument("--beam", type=int, default=1)
    p.add_argument("--hints", help="with --offline: names and words that may come up (like the Words box)")
    p.add_argument("--no-church-words", action="store_true", help="with --offline: skip the built-in church words")
    p.add_argument("--no-drafts", action="store_true", help="with --offline: translate finished lines only")
    p.add_argument("--replay", metavar="EVENTS", help="show a recorded run (from --offline) on the screen")
    p.add_argument("--loop", action="store_true", help="with --replay: repeat")
    p.add_argument("--version", action="version", version=__version__)
    return p.parse_args(argv)


def main(argv=None):
    args = parse(argv)
    if getattr(sys, "frozen", False):
        use_app_model_dir()

    if args.offline:
        mine = dict(hints=args.hints or "", fix={})
        events = run_offline(args.offline, args.src or "en", args.tgt or ["th"], model_name=args.model,
                             mt_kind=args.mt or "nllb", out_path=args.out, device=args.device, beam=args.beam,
                             glossary=mine if args.no_church_words else church_glossary(mine),
                             drafts=not args.no_drafts)
        print(json.dumps(events[-1]))
        return

    be_gentle()
    app = App(args)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    httpd = serve(app.hub, app, host, args.port)
    args.port = httpd.server_address[1]
    if args.lan:
        app.lan_port = args.port
    elif app.settings.data.get("lan"):
        try:
            app.start_lan()
        except OSError as e:
            print(f"Phone Wi-Fi server couldn't start ({e}); toggle it in the app to try again.", flush=True)
    control = f"http://127.0.0.1:{args.port}/"
    screen = f"http://127.0.0.1:{args.port}/screen"
    print(f"Riah Church Translate {__version__}\n  operator page: {control}\n  church screen: {screen}", flush=True)

    if args.replay:
        threading.Thread(target=replay, args=(app.hub, args.replay, 1.0, args.loop), daemon=True).start()
    elif args.autostart or args.file:
        app.start({})
    elif hasattr(app.engine, "warm"):
        app.engine.warm()             # the engine process loads its libraries now, so the first Start is quick
    if not (args.replay or os.environ.get("RIAH_TRANSLATE_NO_UPDATE_CHECK")):
        app.check_for_update()

    ui = args.ui or ("window" if getattr(sys, "frozen", False) else "browser")
    if ui == "window":
        try:
            run_windows(app, control, screen)
            _close_engine(app)
            return
        except Exception as e:  # no window toolkit (e.g. a PC without Edge WebView2): use the browser
            print(f"No app window ({e.__class__.__name__}: {e}); opening the browser instead.", flush=True)
            app.open_screen_hook = None
            ui = "browser"
    if ui == "browser":
        webbrowser.open(control)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        app.engine.stop()
        _close_engine(app)


def _close_engine(app):
    close = getattr(app.engine, "close", None)
    if close is not None:
        try:
            close()
        except Exception:
            pass


def run_windows(app, control, screen):
    """Native windows via pywebview (WKWebView on the Mac, Edge WebView2 on Windows).
    Closing the operator window quits."""
    import webview

    title = "Riah Church Translate — church screen"
    opened = []          # the church screen window, once open (one at a time)

    def open_screen(layout="full"):
        for w in opened[:]:
            try:
                w.destroy()
            except Exception:
                pass
        opened.clear()
        screens = list(getattr(webview, "screens", []) or [])
        # The church screen is the second display; with one display (a mirrored projector) it's this one.
        target = screens[1] if len(screens) > 1 else (screens[0] if screens else None)
        if layout in ("strip", "bar", "side") and target is not None:
            w, h = int(target.width), int(target.height)
            if layout == "strip":
                ww, wh = w, round(h * area(app.hub.display.get("stripSize"), STRIP))
                x, y = 0, (0 if app.hub.display.get("overlayPos") == "top" else h - wh)
            elif layout == "bar":
                ww, wh = w, round(h * area(app.hub.display.get("barSize"), BAR))
                x, y = 0, (0 if app.hub.display.get("overlayPos") == "top" else h - wh)
            else:
                ww, wh = round(w * area(app.hub.display.get("sideSize"), SIDE)), h
                x, y = (0 if app.hub.display.get("sidePos") == "left" else w - ww), 0
            spot = place_from(app.hub.display.get(PLACE_KEYS[layout]), w, h)
            if spot:                           # where the operator last dragged it
                x, y, ww, wh = spot
            if sys.platform != "darwin":       # Windows places windows on the whole desktop, the Mac per display
                x, y = x + int(target.x), y + int(target.y)
            # Frameless, on top of the slideshow, click-through so slides underneath keep receiving clicks
            # and clicker presses, and see-through where there are no words. Click-through pauses only
            # while "Arrange" (Move or resize) mode is active.
            api = BarApi(app, layout, target)
            win = webview.create_window(title, f"{screen}?layout={layout}", x=x, y=y, width=ww, height=wh,
                                        screen=target, frameless=True, on_top=True, focus=False,
                                        easy_drag=False, js_api=api,
                                        transparent=True, background_color="#000000", min_size=MIN_PLACE)
            api._win = win
            def _on_shown(w_ref=win):
                if sys.platform == "darwin":
                    _over_full_screen(w_ref)
                _set_click_through(w_ref, not bool(app.hub.display.get("arrange")))
            win.events.shown += _on_shown
        else:
            kw = dict(fullscreen=len(screens) > 1, background_color="#000000")
            if len(screens) > 1:
                kw["screen"] = target
            win = webview.create_window(title, screen, **kw)
        opened.append(win)
        win.events.closed += lambda: opened.remove(win) if win in opened else None

    def relayout(layout):
        if opened:           # the screen is up: put it where it now belongs
            open_screen(layout)

    def set_arrange(on):
        for w in opened:
            _set_click_through(w, not bool(on))

    app.open_screen_hook = open_screen
    app.relayout_hook = relayout
    app.arrange_hook = set_arrange
    win = webview.create_window("Riah Church Translate", control, width=1180, height=820, min_size=(860, 640),
                                background_color="#0f0f11")
    win.events.closed += lambda: app.engine.stop()
    # On Windows ask for Edge WebView2 by name: without it pywebview would quietly use old Internet Explorer.
    webview.start(gui="edgechromium" if sys.platform == "win32" else None)


class BarApi:
    """What the bar or column window's own page may call (window.pywebview.api) to be moved and resized
    with the mouse in Arrange mode. Positions are relative to the church screen, in the window toolkit's
    own units; the page converts its mouse moves using the ratio between geometry() and its own size."""

    def __init__(self, app, layout, target):
        self._app, self._layout, self._target = app, layout, target
        self._win = None
        # Windows places windows on the whole desktop, the Mac per display (as in open_screen).
        self._ox = 0 if sys.platform == "darwin" else int(target.x)
        self._oy = 0 if sys.platform == "darwin" else int(target.y)

    def geometry(self):
        w = self._win
        return dict(x=int(w.x) - self._ox, y=int(w.y) - self._oy, width=int(w.width), height=int(w.height))

    def place(self, x, y, width, height):
        sw, sh = int(self._target.width), int(self._target.height)
        x, y, width, height = fit_place(float(x), float(y), float(width), float(height), sw, sh)
        w = self._win
        if (int(w.width), int(w.height)) != (width, height):
            w.resize(width, height)
        w.move(x + self._ox, y + self._oy)
        return dict(x=x, y=y, width=width, height=height)

    def remember(self):
        g = self.geometry()
        sw, sh = int(self._target.width), int(self._target.height)
        x, y, w, h = fit_place(g["x"], g["y"], g["width"], g["height"], sw, sh)
        self._app.remember_place(self._layout, dict(x=round(x / sw, 4), y=round(y / sh, 4),
                                                    w=round(w / sw, 4), h=round(h / sh, 4)))
        return dict(ok=True)


def _over_full_screen(win):
    """Mac: let the overlay show on top of a slideshow playing full screen (its own Space)."""
    try:
        from PyObjCTools import AppHelper

        def go():
            ns = win.native
            ns.setCollectionBehavior_(ns.collectionBehavior() | (1 << 0) | (1 << 8))   # all Spaces, full-screen aux
        AppHelper.callAfter(go)
    except Exception as e:
        print(f"Overlay may not show over a full-screen slideshow ({e.__class__.__name__}: {e})", flush=True)


def _set_click_through(win, on: bool):
    """Let mouse clicks pass straight through the subtitle overlay to PowerPoint / Keynote /
    ProPresenter underneath when not in Arrange mode."""
    try:
        if sys.platform == "darwin":
            from PyObjCTools import AppHelper

            def go():
                win.native.setIgnoresMouseEvents_(bool(on))
            AppHelper.callAfter(go)
        elif sys.platform == "win32":
            import ctypes
            native = getattr(win, "native", None)
            handle = getattr(native, "Handle", None)
            hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else (int(handle) if handle else 0)
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_LAYERED = 0x00080000
            WS_EX_NOACTIVATE = 0x08000000
            get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            style = get_long(hwnd, GWL_EXSTYLE)
            if on:
                style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
            else:
                style &= ~WS_EX_TRANSPARENT
            set_long(hwnd, GWL_EXSTYLE, style)
    except Exception:
        pass
