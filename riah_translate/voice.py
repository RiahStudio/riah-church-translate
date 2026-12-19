"""Spoken translation — the words on the screen, read aloud into a headphone system.

Captain, 2026-11-26: "give a voice into some speaker systems so people can put on the
headphones or headphone boxes and it'll auto translate in voice."

How the church uses it: each translation language is sent to its own sound output (a USB
headphone amp, a second USB audio adapter, a transmitter's input), and two outputs speak at
the same time. A person puts on their headphones, chooses their language's channel, and hears
the sermon in their own language a few seconds behind. One multichannel interface can carry
several languages too: each language picks a pair of its channels (1+2, 3+4, ...), and those
languages speak at the same time. The voice goes into both channels of its pair (both ears).

An output that is unplugged mid-service is waited for, by name, and never swapped for another
one (it could be the main speakers). macOS is asked every few seconds whether it is plugged in
again; when it is, the device list is refreshed and that language speaks again.

Nothing leaves the room and nothing needs a subscription: macOS reads each finished line with
its own installed voices, and the sound goes straight to the chosen output. Spoken lines are
FINAL lines only — never drafts — because a draft is half a sentence.

If speech falls behind a fast speaker the OLDEST waiting line is dropped, never the newest:
people hear the latest sentence rather than a queue of stale ones. Every drop is counted and
reported so the operator knows the voice lagged, without anything crashing.

macOS only for now (the app the church runs is the Mac build). On Windows and Linux this
module reports itself as unavailable, and the app hides the panel rather than pretending.
"""

from __future__ import annotations

import ctypes
import queue
import subprocess
import sys
import threading
import time
import wave
from io import BytesIO

from . import audio
from . import mms_voice
from . import neural_voice
from . import piper_voice

# App language -> the locale prefixes macOS voices use for it. First match wins; a language
# with no installed voice is reported as unavailable (the UI then says so in plain words).
LOCALES = {
    "en": ("en_US", "en_GB", "en_AU", "en_"),
    "th": ("th_TH", "th_"),
    "zh": ("zh_CN", "zh_"),
    "zh-TW": ("zh_TW", "zh_HK"),
    "my": ("my_MM",),
    "shn": (),
    "lo": ("lo_LA",),
    "km": ("km_KH",),
    "vi": ("vi_VN", "vi_"),
    "ko": ("ko_KR", "ko_"),
    "ja": ("ja_JP", "ja_"),
    "id": ("id_ID", "id_"),
    "tl": ("fil_PH", "tl_PH"),
    "hi": ("hi_IN", "hi_"),
    "es": ("es_ES", "es_MX", "es_US", "es_"),
    "fr": ("fr_FR", "fr_CA", "fr_"),
    "de": ("de_DE", "de_"),
    "pt": ("pt_BR", "pt_PT", "pt_"),
    "ru": ("ru_RU", "ru_"),
    "ach": (),          # Acholi: no computer voice anywhere; the MMS voice is the only one
    "lug_Latn": (),     # Luganda: same
}

RATE = 190            # words per minute; slightly brisk reads keep up with a pulpit pace
MAX_WAITING = 2       # lines allowed to wait per language before the oldest is dropped
PAIR_MAX = 16         # channel pairs offered on one interface (1+2 ... 31+32)
LOOK_EVERY = 3.0      # seconds between asking macOS whether an output is (still) plugged in
REFRESH_WAIT = (20.0, 600.0)   # a refresh that didn't bring an output back waits longer each time
STALL_SEC = 3.0       # an output that takes nothing for this long has stopped playing


def available() -> bool:
    return sys.platform == "darwin"


def pair_of(value) -> int:
    """A language's channel pair: 1 is channels 1+2, 2 is 3+4, and so on."""
    ok = isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= PAIR_MAX
    return value if ok else 1


def outputs_plugged_in():
    """The names of the sound outputs macOS has right now, asked of macOS itself (PortAudio's own list
    is only as new as its last refresh). None when it can't tell (not a Mac, or the question failed)."""
    if sys.platform != "darwin":
        return None
    try:
        return _coreaudio_outputs()
    except Exception:
        return None


_CA = None


class _Address(ctypes.Structure):
    """AudioObjectPropertyAddress. One class for the life of the process: the CoreAudio calls are
    typed with it once, and ctypes refuses an argument made from any other class, even an identical one."""
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def _coreaudio_outputs() -> list:
    from ctypes import POINTER, byref, c_bool, c_char_p, c_int32, c_long, c_uint32, c_void_p
    Address = _Address

    def code(s):
        return int.from_bytes(s.encode("ascii"), "big")

    system, scope_global, scope_out = 1, code("glob"), code("outp")      # kAudioObjectSystemObject, scopes
    global _CA
    if _CA is None:
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ca.AudioObjectGetPropertyDataSize.argtypes = [c_uint32, POINTER(Address), c_uint32, c_void_p,
                                                      POINTER(c_uint32)]
        ca.AudioObjectGetPropertyDataSize.restype = c_int32
        ca.AudioObjectGetPropertyData.argtypes = [c_uint32, POINTER(Address), c_uint32, c_void_p,
                                                  POINTER(c_uint32), c_void_p]
        ca.AudioObjectGetPropertyData.restype = c_int32
        ca.AudioObjectSetPropertyData.argtypes = [c_uint32, POINTER(Address), c_uint32, c_void_p, c_uint32,
                                                  c_void_p]
        ca.AudioObjectSetPropertyData.restype = c_int32
        cf.CFStringGetCString.argtypes = [c_void_p, c_char_p, c_long, c_uint32]
        cf.CFStringGetCString.restype = c_bool
        cf.CFRelease.argtypes = [c_void_p]
        # The engine runs no Cocoa run loop, and without one this process may never hear that a device
        # was plugged in. NULL tells CoreAudio to keep its device list current on a thread of its own.
        loop, none = Address(code("rnlp"), scope_global, 0), c_void_p(None)   # kAudioHardwarePropertyRunLoop
        ca.AudioObjectSetPropertyData(system, byref(loop), 0, None, ctypes.sizeof(none), byref(none))
        _CA = (ca, cf)
    ca, cf = _CA
    size = c_uint32(0)
    devices = Address(code("dev#"), scope_global, 0)                       # kAudioHardwarePropertyDevices
    if ca.AudioObjectGetPropertyDataSize(system, byref(devices), 0, None, byref(size)):
        raise OSError("CoreAudio wouldn't list the devices")
    ids = (c_uint32 * (size.value // 4))()
    if ca.AudioObjectGetPropertyData(system, byref(devices), 0, None, byref(size), ids):
        raise OSError("CoreAudio wouldn't list the devices")
    names = []
    for dev in ids:
        streams, n = Address(code("stm#"), scope_out, 0), c_uint32(0)    # kAudioDevicePropertyStreams
        if ca.AudioObjectGetPropertyDataSize(dev, byref(streams), 0, None, byref(n)) or not n.value:
            continue                                                       # no outputs on this one
        name_of, ref = Address(code("lnam"), scope_global, 0), c_void_p()  # kAudioObjectPropertyName
        n = c_uint32(ctypes.sizeof(ref))
        if ca.AudioObjectGetPropertyData(dev, byref(name_of), 0, None, byref(n), byref(ref)) or not ref.value:
            continue
        try:
            buf = ctypes.create_string_buffer(1024)
            if cf.CFStringGetCString(ref, buf, len(buf), 0x08000100):     # kCFStringEncodingUTF8
                names.append(buf.value.decode("utf-8", "replace"))
        finally:
            cf.CFRelease(ref)
    return names


def _has(names, name) -> bool:
    return any(n == name or audio.bare_name(n) == audio.bare_name(name) for n in names)


class NotEnoughChannels(ValueError):
    pass


# A Mac lists every voice it can speak with, and the list mixes three very different things: the
# compact voices that ship with the system, the Enhanced and Premium ones a user downloads (they
# sound like a person), and the joke voices from 1993 (Zarvox, Trinoids, Bubbles). Picking the first
# line of that list — which is what this module used to do — is how a church ends up with a robotic
# reader even when a good voice was sitting right there, installed and unused.
QUALITY_SUFFIXES = {"(premium)": 3, "(enhanced)": 2}

# The novelty set. Fun in a demo, wrong in a service.
NOVELTY = {
    "albert", "bad news", "bahh", "bells", "boing", "bubbles", "cellos", "deranged", "good news",
    "hysterical", "jester", "organ", "pipe organ", "superstar", "trinoids", "whisper", "wobble",
    "zarvox", "fred", "junior", "ralph", "kathy", "grandma", "grandpa", "reed", "rocko", "sandy",
    "flo", "shelley", "eddy", "grandma (enhanced)", "grandpa (enhanced)",
}


def voice_rank(entry: str) -> int:
    """How good this listed voice sounds: 3 Premium, 2 Enhanced, 1 compact, 0 a joke voice."""
    name = (entry or "").strip().lower()
    if name in NOVELTY:
        return 0
    for suffix, q in QUALITY_SUFFIXES.items():
        if name.endswith(suffix):
            return q
    return 1


def _parse_say_voices(raw: str) -> list[tuple[str, str]]:
    """[(locale, listed name)] from `say -v ?`.

    The name is everything before the locale, not the single word before it: "Ava (Premium)" is one
    voice, and reading only the token immediately before "en_US" turns it into "(Premium)" — which is
    what the old parser did, losing every Enhanced and Premium voice on the machine.
    """
    found = []
    for line in (raw or "").splitlines():
        head = line.split("#", 1)[0]
        parts = head.split()
        if not parts:
            continue
        loc = next((p for p in parts if len(p) == 5 and p[2] == "_" and p[:2].isalpha()), None)
        if not loc:
            continue
        before = parts[:parts.index(loc)]
        if not before:
            continue
        found.append((loc, " ".join(before)))
    return found


def _sorted_for(names: list[str]) -> list[str]:
    """Best first: Premium, then Enhanced, then the compact voices, novelty voices last."""
    return sorted(dict.fromkeys(names), key=lambda n: (-voice_rank(n), n.lower()))


# Voices worth downloading from System Settings → Accessibility → Spoken Content → System Voice →
# Manage Voices. Apple ships these free; the Premium ones are the ones that stop sounding like a
# machine. Names differ a little between macOS versions, so this is a shopping list, not a promise.
SUGGESTED = {
    "en": ["Ava", "Samantha", "Allison", "Susan", "Tom", "Zoe", "Evan", "Nathan", "Joelle", "Noelle",
           "Serena", "Daniel", "Karen", "Moira", "Tessa"],
    "th": ["Kanya"],
    "zh": ["Tingting", "Meijia", "Sinji", "Li-mu"],
    "es": ["Mónica", "Paulina", "Marisol", "Jorge", "Diego", "Angelica"],
    "fr": ["Amélie", "Audrey", "Aurélie", "Thomas"],
    "de": ["Anna", "Helena", "Markus", "Yannick"],
    "ko": ["Yuna", "Sora"],
    "ja": ["Kyoko", "Otoya", "O-ren"],
    "vi": ["Linh"],
    "id": ["Damayanti"],
    "pt": ["Luciana", "Felipe"],
    "ru": ["Milena", "Yuri"],
}


def plain_name(name: str) -> str:
    """"Ava (Premium)" and "Ava" are the same voice to Apple: compare them that way."""
    n = (name or "").strip().lower()
    for suffix in QUALITY_SUFFIXES:
        if n.endswith(suffix):
            n = n[: -len(suffix)].strip()
    return n


def suggestions(lang: str, installed: list[str]) -> list[str]:
    """Which of the good voices this Mac does not have yet — the ones worth a download."""
    have = {plain_name(n) for n in installed}
    out = []
    for name in SUGGESTED.get(lang, []):
        if plain_name(name) not in have:
            out.append(name)
    return out


def list_voices() -> dict:
    """{app_language: [voice names installed on this machine]}, best first. Empty list = no voice."""
    # The neural voices are the app's own and need no macOS, so they are listed even where `say`
    # is not available at all.
    out = {k: neural_voice.voices_for(k) for k in LOCALES}
    if not available():
        return out
    try:
        raw = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return out
    found = _parse_say_voices(raw)          # [(locale, listed name)]
    for lang, prefixes in LOCALES.items():
        names = []
        for pref in prefixes:
            names += [n for loc, n in found if loc == pref and n not in names]
        # The neural voices come first when they are installed: they are the least robotic thing the
        # app can offer, and pick_voice() simply takes the head of this list.
        out[lang] = neural_voice.voices_for(lang) + _sorted_for(names)
    return out


def pick_voice(lang: str, voices: dict | None = None) -> str | None:
    v = (voices or list_voices()).get(lang) or []
    return v[0] if v else None


def list_outputs(fresh: bool = False) -> list[dict]:
    """[{id, name, channels, default}] — the outputs a church can point a language at. Fresh: includes
    one plugged in since the app started (the operator page asks for that)."""
    if not available():
        return []
    if fresh:
        audio.refresh_devices()
    try:
        import sounddevice as sd
        rows = []
        with audio.PA_LOCK:
            default_out = sd.default.device[1] if sd.default.device else None
            for i, d in enumerate(sd.query_devices()):
                ch = int(d.get("max_output_channels") or 0)
                if ch:
                    rows.append(dict(id=i, name=d.get("name") or f"output {i}", channels=ch,
                                     default=(i == default_out), hostapi=d.get("hostapi")))
        return rows
    except Exception:
        return []


def _offer(q, text: str, cap: int) -> bool:
    """Put a line in a language's queue, dropping the OLDEST waiting line when the queue is
    full (never the newest — a person needs the latest sentence, not a backlog). Returns True
    when a waiting line had to go."""
    dropped = False
    while q.qsize() >= cap:
        try:
            q.get_nowait()
            dropped = True
        except queue.Empty:
            break
    q.put(text)
    return dropped


class VoiceOut:
    """Reads finished lines aloud: one queue per language, and one speaker thread per output (per
    channel pair, on an output with several), so languages going to different places speak at the
    same time instead of taking turns and falling behind. Languages sharing one pair take turns.

    say(lang, text) is called from the translation worker and never blocks it: the line goes
    into a small queue and a speaker thread reads it when it gets there.
    """

    def __init__(self, plan: dict, on_note=None):
        """plan: {lang: {"voice": str|None, "device": int|None, "deviceName": str|None, "pair": int,
        "on": bool}}. An output is found by its name (numbers shift when anything is plugged in or
        out); no output is the computer's default one. Pair 1 is channels 1+2, pair 2 is 3+4, ..."""
        self.on_note = on_note or (lambda text: None)
        wanted = {k: dict(v) for k, v in plan.items() if isinstance(v, dict) and v.get("on")}
        self.away = {}               # output name -> its waiting state, while it can't be played into
        self.looked = {}             # output name -> when macOS was last asked whether it's there
        self.seen = set()            # output names macOS has listed, so its "not there" can be believed
        self.gone = {}               # output name -> looks in a row that macOS didn't list it
        self.refreshed = {}          # output name -> when a refresh last ran for it (kept across losses)
        self.told = set()            # one-time notes already given
        self.plan = _resolve(wanted, self.on_note, self.away)
        there = outputs_plugged_in() if self.plan else None
        if there:
            self.seen.update(c["deviceName"] for c in self.plan.values() if _has(there, c["deviceName"]))
        self.qs = {lang: queue.Queue() for lang in self.plan}
        self.voices = list_voices() if self.plan else {}
        self.dropped = 0
        self.spoken = 0
        self.handled = 0             # lines taken from the queues, spoken or not
        self.streams = {}            # (output name, pair) -> (stream, first channel); under audio.PA_LOCK
        self.closed = False
        groups = {}
        for lang, cfg in self.plan.items():
            groups.setdefault((cfg["deviceName"], cfg["pair"]), []).append(lang)
        self.threads = [threading.Thread(target=self._run, args=(langs,), daemon=True) for langs in groups.values()]
        if self.threads:
            audio.HOLDERS.append(self)
        for th in self.threads:
            th.start()

    # ------------------------------------------------------------------ from the translator
    def say(self, lang: str, text: str):
        q = self.qs.get(lang)
        if q is None or not text:
            return
        if _offer(q, text, MAX_WAITING):
            self.dropped += 1

    def note(self) -> str:
        if not self.plan:
            return ""
        s = f"Spoken in {len(self.plan)} language{'s' if len(self.plan) != 1 else ''}"
        if self.dropped:
            s += f", {self.dropped} line{'s' if self.dropped != 1 else ''} skipped to keep up"
        return s + "."

    def close(self, timeout=10):
        self.closed = True
        for q in self.qs.values():
            try:
                q.put_nowait(None)           # wake the speaker threads
            except queue.Full:
                pass
        end = time.monotonic() + timeout
        for th in self.threads:
            th.join(max(0.0, end - time.monotonic()))
        with audio.PA_LOCK:
            for st, _ in self.streams.values():
                try:
                    st.stop()
                    st.close()
                except Exception:
                    pass
            self.streams = {}
            if self in audio.HOLDERS:
                audio.HOLDERS.remove(self)

    def drop_streams(self):
        """PortAudio is about to refresh its device list (audio.refresh_devices, under PA_LOCK): let go
        of every output now. Each one opens again, by name, for its next line (or the rest of this one)."""
        for st, _ in self.streams.values():
            _close(st)
        self.streams = {}

    # ------------------------------------------------------------------ speaker threads
    def _run(self, langs):
        import numpy as np
        qs = [(lang, self.qs[lang]) for lang in langs]
        while not self.closed:
            did = False
            for lang, q in qs:
                try:
                    text = q.get(timeout=0.2 if not did else 0)
                except queue.Empty:
                    continue
                if text is None:
                    return
                did = True
                try:
                    if self._speak(lang, text, np):
                        self.spoken += 1
                except Exception as e:        # a voice problem must never stop the subtitles
                    self.on_note(f"The voice for {_name(lang)} had a problem: {str(e)[:80]}")
                finally:
                    self.handled += 1
            if not did:
                time.sleep(0.05)

    def _speak(self, lang: str, text: str, np) -> bool:
        """One line out loud. False when it stays on the screen only: its output is away, the output
        hasn't the channels picked, or this Mac has no voice for the language."""
        cfg = self.plan[lang]
        name, pair = cfg["deviceName"], cfg["pair"]
        if ("pair", lang) in self.told or not self._usable(name):
            return False
        voice = cfg.get("voice") or pick_voice(lang, self.voices)
        if not voice:
            self._tell(("voice", lang), f"No {_name(lang)} voice is installed on this Mac, so {_name(lang)} "
                                        "is on the screen only.")
            return False
        data, rate = self._synth(voice, cfg, text, np)
        try:
            self._play((name, pair), data if data.ndim == 2 else data.reshape(-1, 1), rate, np)
        except NotEnoughChannels as e:
            self._tell(("pair", lang), f"{e} so {_name(lang)} is on the screen only.")
            return False
        except Exception as e:
            self._lost(name, e)
            return False
        if self.closed:
            return False             # Stop cut it short: nothing came back, and nothing more is said
        self._back(name)
        return True

    def _tell(self, key, text):
        if key not in self.told:
            self.told.add(key)
            self.on_note(text)

    def _usable(self, name) -> bool:
        """May this line go to that output? An output that went away is looked for every LOOK_EVERY
        seconds. PortAudio only sees an output plugged in again after its device list is refreshed, and
        in the middle of a service that refresh pauses the live input for a moment, so it is done only
        when macOS says the output is there again (and if that didn't bring it back, the next refresh
        waits longer). An output that's working is asked about as often, because PortAudio can go on
        taking sound for an output that has been unplugged."""
        now = time.monotonic()
        with audio.PA_LOCK:
            a = self.away.get(name)
            if a is None:
                if now - self.looked.get(name, -1e9) < LOOK_EVERY:
                    return True
                self.looked[name] = now
            elif now < a["next_look"]:
                return False
            else:
                a["next_look"] = now + LOOK_EVERY
        there = outputs_plugged_in()
        if there is not None and _has(there, name):
            self.seen.add(name)
            present = True
        elif there is not None and name in self.seen:
            present = False
        else:
            present = None           # macOS can't say, or names this output differently: no guessing
        if a is None:
            if present is not False:
                self.gone.pop(name, None)
                return True
            self.gone[name] = self.gone.get(name, 0) + 1
            if self.gone[name] < 2:
                return True          # twice in a row before it counts, so a blink never stops a voice
            self._lost(name, "macOS no longer lists it")
            return False
        self.gone.pop(name, None)
        if present is False:
            a["there"] = False
            return False             # still unplugged
        with audio.PA_LOCK:
            fresh = present is True and not a["there"]    # macOS has only now started listing it again
            a["there"] = present is True
            due = ((fresh or now >= a["refresh_at"])
                   and now - self.refreshed.get(name, -1e9) >= REFRESH_WAIT[0])   # the input pauses rarely
        # macOS has it again: refresh even with the sermon's input live (it pauses a moment). If macOS
        # can't say, only when no input is live, so a guess never pauses the sermon. Only a refresh that
        # ran pushes the next one back: a refused one changes nothing, so it can't delay the real one.
        if due and audio.refresh_devices(pause_inputs=present is True):
            with audio.PA_LOCK:
                self.refreshed[name] = time.monotonic()
                a["refresh_at"] = self.refreshed[name] + a["wait"]
                a["wait"] = min(REFRESH_WAIT[1], a["wait"] * 2)
        return True

    def _lost(self, name, why=None):
        """That output stopped taking sound, or isn't there: its languages stay on the screen until it's
        back. Never moved to another output."""
        with audio.PA_LOCK:
            for key in [k for k in self.streams if k[0] == name]:
                _close(self.streams.pop(key)[0])
            first = name not in self.away
            if first:
                self.away[name] = _waiting(time.monotonic() + LOOK_EVERY)
        if first:
            print(f"voice output lost: {name} ({why})", flush=True)
            self.on_note(f"The output “{name}” stopped working, so the voice there is off until it's back. "
                         "The lines stay on the screen.")

    def _back(self, name):
        with audio.PA_LOCK:
            was = self.away.pop(name, None)
        if was is not None:
            print(f"voice output back: {name}", flush=True)
            self.on_note(f"The output “{name}” is back, and the voice there carries on.")

    def _synth(self, voice, cfg, text, np):
        """The line as sound: a neural voice when one is installed for the language, otherwise
        macOS's own voice."""
        if mms_voice.is_mms(voice):
            try:
                return mms_voice.synthesize(text, voice, self._lang_of(voice, cfg), speed=self._speed(cfg))
            except Exception as e:
                self._tell(("mms", id(cfg)), f"The natural voice could not start ({e}).")
                raise
        if piper_voice.is_piper(voice):
            try:
                return piper_voice.synthesize(text, voice, self._lang_of(voice, cfg), speed=self._speed(cfg))
            except Exception as e:
                self._tell(("piper", id(cfg)), f"The Thai voice could not start ({e}); using the Mac's voice.")
                cfg = dict(cfg, voice=None)
                voice = pick_voice(self._lang_of(voice, cfg), self.voices) or ""
                if not voice:
                    raise
        if neural_voice.is_neural(voice):
            try:
                return neural_voice.synthesize(text, voice, self._lang_of(voice, cfg), speed=self._speed(cfg))
            except Exception as e:
                # A neural voice that will not load must not silence the language: say it once and
                # speak with the Mac's voice instead.
                self._tell(("neural", id(cfg)), f"The neural voice could not start ({e}); using the Mac's voice.")
                cfg = dict(cfg, voice=None)
                voice = pick_voice(self._lang_of(voice, cfg), self.voices) or ""
                if not voice:
                    raise
        proc = subprocess.run(
            ["say", "-v", voice, "-r", str(cfg.get("rate") or RATE), "-o", "-",
             "--file-format=WAVE", "--data-format=LEI16@22050", "--", text],
            capture_output=True, timeout=120)
        if proc.returncode != 0 or not proc.stdout:
            raise RuntimeError((proc.stderr or b"").decode("utf-8", "replace").strip()[:120] or "say failed")
        with wave.open(BytesIO(proc.stdout), "rb") as w:
            rate, ch = w.getframerate(), w.getnchannels()
            frames = w.readframes(w.getnframes())
        data = np.frombuffer(frames, dtype=np.int16)
        return (data.reshape(-1, ch) if ch > 1 else data), rate

    def _lang_of(self, voice, cfg):
        """Which language this voice is speaking: the plan row's own language is authoritative."""
        for lang, row in (self.plan or {}).items():
            if row is cfg:
                return lang
        return (self.langs or ["en"])[0]

    def _speed(self, cfg):
        """A neural voice takes a speed multiplier, not words per minute, so the operator's rate is
        mapped onto the 0.6–1.6 band the model tolerates."""
        try:
            rate = float(cfg.get("rate") or RATE)
        except (TypeError, ValueError):
            rate = RATE
        return max(0.6, min(1.6, rate / float(RATE)))

    def _play(self, key, data, rate, np):
        """Into the output a little at a time, never waiting while holding PA_LOCK: a device refresh or
        the other outputs never wait behind a long sentence. Stop cuts the sentence short. An output
        that takes nothing for STALL_SEC has stopped playing (unplugged, as PortAudio sometimes sees it)."""
        pos, n = 0, len(data)
        moved = time.monotonic()
        while pos < n and not self.closed:
            with audio.PA_LOCK:
                try:
                    got = self.streams.get(key)
                    if got is not None and getattr(got[0], "samplerate", rate) != rate:
                        _close(self.streams.pop(key)[0])
                        got = None
                    if got is None:
                        got = self.streams[key] = _open_output(key[0], rate, key[1])
                    st, first = got
                    k = min(n - pos, max(0, int(st.write_available)))
                    if k:
                        st.write(_fit(data[pos:pos + k], st.channels, first, np))
                        pos += k
                        moved = time.monotonic()
                    elif time.monotonic() - moved > STALL_SEC:
                        raise RuntimeError("it stopped taking sound")
                except NotEnoughChannels:
                    raise
                except Exception:
                    got = self.streams.pop(key, None)     # opened afresh for the next line
                    if got is not None:
                        _close(got[0])
                    raise
            if pos < n:
                time.sleep(0.02)


def _waiting(next_look=0.0) -> dict:
    return dict(next_look=next_look, refresh_at=0.0, wait=REFRESH_WAIT[0], there=False)


def _name(code) -> str:
    try:
        from .langs import lang
        return lang(code)["name"]
    except Exception:
        return str(code)


def pair_label(pair) -> str:
    p = pair_of(pair)
    return f"channels {2 * p - 1}+{2 * p}"


def _close(st):
    try:
        st.abort(ignore_errors=True)
        st.close(ignore_errors=True)
    except Exception:
        pass


def _fit(out, chans, first, np):
    """The line into its pair of the output's channels (both ears get it), the channels before the
    pair silent. A stream is only as wide as it needs to be to reach its pair."""
    want = np.zeros((out.shape[0], chans), dtype=np.int16)
    for i, c in enumerate(range(first, chans)):
        want[:, c] = out[:, min(i, out.shape[1] - 1)]
    return want


def _open_output(name, rate, pair=1):
    """Open an output by its name, wide enough to reach its pair of channels (call under PA_LOCK).
    Returns (stream, the pair's first channel, counting from 0)."""
    import sounddevice as sd
    dev = audio.find_device(sd, name, "output")
    if dev is None:
        raise RuntimeError(f"the output “{name}” isn't connected")
    have = max(1, int(sd.query_devices(dev).get("max_output_channels") or 1))
    first = 2 * (pair_of(pair) - 1)
    if first >= have:
        raise NotEnoughChannels(f"“{name}” has {have} channel{'s' if have != 1 else ''}, not {pair_label(pair)},")
    st = sd.OutputStream(device=dev, channels=min(have, first + 2), samplerate=rate, dtype="int16")
    try:
        st.start()
    except Exception:
        st.close(ignore_errors=True)
        raise
    return st, first


def _resolve(plan: dict, on_note, away: dict) -> dict:
    """Each language's output, by name, and its channel pair. A named output that isn't connected is
    waited for: that language is on the screen only until it's plugged in, and never sent into some
    other output instead (it could be the church's main speakers). No output picked is the default one."""
    if not plan:
        return {}
    outs = list_outputs()
    default = next((o for o in outs if o["default"]), outs[0] if outs else None)
    out = {}
    for lang, cfg in plan.items():
        name, dev = cfg.get("deviceName"), cfg.get("device")
        if isinstance(name, str) and name.strip():
            import sounddevice as sd
            with audio.PA_LOCK:
                found = audio.find_device(sd, name, "output")
            if found is None and name not in away:
                on_note(f"The output “{name}” isn't connected, so {_name(lang)} is on the screen only "
                        "until it's plugged in.")
                away[name] = _waiting()
        elif dev is None:
            if default is None:
                on_note("No sound output was found, so the translations are on the screen only.")
                continue
            name = default["name"]
        else:
            name = next((o["name"] for o in outs if o["id"] == dev), None)
            if name is None:
                on_note(f"The output picked for {_name(lang)} isn't connected, so {_name(lang)} is on the "
                        "screen only.")
                continue
        out[lang] = dict(cfg, deviceName=name, pair=pair_of(cfg.get("pair")))
    return out


def test_voice(lang: str, voice: str | None, device: int | None, text: str | None = None, pair: int = 1,
               device_name: str | None = None) -> dict:
    """Read one sentence out loud now (the panel's Test button). Returns {ok} or {error}. The output is
    found by its name when the page sends one (its number may have changed since the page listed it)."""
    if not available():
        return dict(ok=False, error="The spoken voice needs the Mac app for now.")
    if not device_name and device is None:
        devs = list_outputs()
        device = next((d["id"] for d in devs if d["default"]), devs[0]["id"] if devs else None)
        if device is None:
            return dict(ok=False, error="No sound output was found to speak into.")
    sample = text or {
        "th": "ทดสอบเสียงแปล",
        "zh": "这是翻译声音的测试。",
        "zh-TW": "這是翻譯聲音的測試。",
        "ko": "번역 음성 테스트입니다.",
        "ja": "翻訳音声のテストです。",
        "vi": "Đây là bài kiểm tra giọng dịch.",
        "es": "Esta es una prueba de la voz de traducción.",
        "fr": "Ceci est un test de la voix de traduction.",
        "de": "Dies ist ein Test der Übersetzungsstimme.",
        "pt": "Este é um teste da voz de tradução.",
        "ru": "Это проверка голоса перевода.",
        "hi": "यह अनुवाद आवाज़ का परीक्षण है।",
        "id": "Ini adalah uji suara terjemahan.",
    }.get(lang, "This is the translation voice. When the preacher speaks, you hear it here.")
    notes = []
    v = VoiceOut({lang: dict(on=True, device=device, deviceName=device_name or None, voice=voice, pair=pair)},
                 on_note=notes.append)
    try:
        if not v.plan:
            return dict(ok=False, error=notes[-1] if notes else "No sound output was found to speak into.")
        if v.away:                   # a test never refreshes the device list (that would pause the input)
            return dict(ok=False, error="That output isn't plugged in, or it isn't taking sound.")
        v.say(lang, sample)
        deadline = time.time() + 30
        while v.handled == 0 and time.time() < deadline and any(th.is_alive() for th in v.threads):
            time.sleep(0.05)
        if v.spoken:
            return dict(ok=True, error=None)
        if v.away:
            return dict(ok=False, error="That output isn't plugged in, or it isn't taking sound.")
        return dict(ok=False, error=notes[-1] if notes else "Nothing came out of that output.")
    finally:
        v.close(5)
