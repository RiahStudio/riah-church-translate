"""Shared live state + fan-out to every open screen (Server-Sent Events subscribers)."""
from __future__ import annotations

import queue
import threading
import time
from collections import deque


class Hub:
    def __init__(self, display=None, langs=None):
        self.lock = threading.Lock()
        self.subs: set[queue.Queue] = set()
        self._sub_meta: dict[queue.Queue, tuple[str | None, bool]] = {}   # q -> (phone_lang, voice_on)
        self.lines = deque(maxlen=80)   # {id, seg, src, dst: {lang: text}, draft: {lang: text}, lag, t}
        self.partial = ""
        self.seg = None                 # line number the partial row will become
        self.drafts = {}                # lang -> draft translation of the partial row
        self.status = dict(state="stopped", detail="Press Start when the service begins.")
        self.display = dict(
            fontScale=1.0, swap=False, labels=True, visibleRows=3, wakeLock=False, showSrc=True,
            hidden=False, stripSize=0.13, barSize=0.28, sideSize=0.30, overlayBg="", showQr=False,
            overlayPos="bottom", sidePos="right", textAlign="left",
            textColor="#ededef", dstColor="", bgColor="#000000", bgOpacity=0.84,
            lineHeight=1.3, padX=5.0, padY=4.5, srcRatio=0.5,
            textShadow=False, fadeOld=True, animate=True,
            qrPos="tr", qrSize="md", churchName="", standbyText="",
        )
        if display:
            self.display.update(display)
        self.langs = norm_langs(langs or dict(src="en", tgts=["th"]))
        self.stats = dict(lag=None, mtLag=None, level=0.0)
        self.phone = dict(allowAnyLang=True)
        self.taps = []                  # callables that also get every event (the transcript, phone audio)
        self.on_listeners_change = None

    # ------------------------------------------------------------------ subscribers
    def subscribe(self, lang: str | None = None, voice: bool = False):
        q = queue.Queue(maxsize=1000)
        notify = False
        with self.lock:
            self.subs.add(q)
            if lang or voice:
                self._sub_meta[q] = (lang or None, bool(voice))
                notify = True
            q.put_nowait(self._snapshot())
        if notify:
            self._notify_listeners()
        return q

    def unsubscribe(self, q):
        notify = False
        with self.lock:
            self.subs.discard(q)
            if q in self._sub_meta:
                del self._sub_meta[q]
                notify = True
        if notify:
            self._notify_listeners()

    def _notify_listeners(self):
        cb = self.on_listeners_change
        if cb is not None:
            try:
                cb(self.phone_stats())
            except Exception:
                pass

    def phone_stats(self) -> dict:
        """How many phones are connected, which languages they read, and which want voice."""
        langs: dict[str, int] = {}
        voice_langs: dict[str, int] = {}
        total = 0
        voice_total = 0
        with self.lock:
            for code, v_on in self._sub_meta.values():
                total += 1
                if code:
                    langs[code] = langs.get(code, 0) + 1
                if v_on:
                    voice_total += 1
                    if code:
                        voice_langs[code] = voice_langs.get(code, 0) + 1
        return dict(total=total, voiceTotal=voice_total, langs=langs, voiceLangs=voice_langs)

    def has(self, q):
        with self.lock:
            return q in self.subs

    def snapshot(self):
        with self.lock:
            return self._snapshot()

    def _snapshot(self):
        return dict(type="snapshot", lines=[dict(l, dst=dict(l["dst"]), draft=dict(l["draft"])) for l in self.lines],
                    partial=self.partial, seg=self.seg, drafts=dict(self.drafts), status=self.status,
                    display=self.display, langs=self.langs, stats=self.stats, phone=dict(self.phone))

    # ------------------------------------------------------------------ events
    def publish(self, ev: dict):
        ev.setdefault("t", time.time())
        with self.lock:
            if ev.get("type") == "note":
                # A side note (the spoken translation's): it becomes the status line's words while the
                # service runs normally, and never changes the state. While the microphone reconnects,
                # or once stopped, that line says something more important, so the note is left out.
                if self.status["state"] not in ("loading", "listening"):
                    return
                ev = dict(type="status", state=self.status["state"], detail=str(ev.get("text") or ""), t=ev["t"])
            self._apply(ev)
            dead = []
            for q in self.subs:
                try:
                    q.put_nowait(ev)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subs.discard(q)
                self._sub_meta.pop(q, None)
        for tap in self.taps:
            try:
                tap(ev)
            except Exception:
                pass

    def next_seg(self) -> int:
        """The number a new service's first line gets: after every line still on the screen."""
        with self.lock:
            segs = [l["seg"] for l in self.lines if isinstance(l.get("seg"), int)]
            if isinstance(self.seg, int):
                segs.append(self.seg - 1)
            return max(segs, default=-1) + 1

    def _line(self, seg):
        if seg is None:
            return None
        for line in reversed(self.lines):
            if line.get("seg") == seg:
                return line
        return None

    def _apply(self, ev):
        k = ev["type"]
        if k == "line":
            seg = ev.get("seg")
            keep = dict(self.drafts) if ev.get("keepDraft") and seg == self.seg else {}
            self.lines.append(dict(id=ev["id"], seg=seg, src=ev["src"], dst={}, draft=keep, lag=ev.get("lag"),
                                   t=ev["t"]))
            self.partial, self.drafts = "", {}
            self.seg = None if seg is None else seg + 1
            if ev.get("lag") is not None:
                self.stats["lag"] = ev["lag"]
        elif k == "translation":
            code = ev.get("lang") or self.langs["tgts"][0]   # older recordings had one language, no `lang`
            for line in reversed(self.lines):
                if line["id"] == ev["id"]:
                    line["dst"][code] = ev["dst"]
                    break
            if ev.get("lag") is not None:
                self.stats["mtLag"] = ev["lag"]
        elif k == "draft":
            line = self._line(ev["seg"])
            if line is not None:
                if ev["lang"] not in line["dst"]:
                    line["draft"][ev["lang"]] = ev["text"]
            elif self.seg is None or ev["seg"] == self.seg:
                self.seg = ev["seg"]
                self.drafts[ev["lang"]] = ev["text"]
        elif k == "partial":
            self.partial = ev["text"]
            if ev.get("seg") is not None:
                if ev["seg"] != self.seg:
                    self.drafts = {}
                self.seg = ev["seg"]
        elif k == "status":
            self.status = dict(state=ev["state"], detail=ev.get("detail", ""))
        elif k == "display":
            self.display.update(ev["display"])
        elif k == "langs":
            self.langs = norm_langs(ev)
            self.drafts = {}
        elif k == "clear":
            self.lines.clear()
            self.partial, self.drafts = "", {}
        elif k == "level":
            self.stats["level"] = ev["level"]


def norm_langs(d) -> dict:
    """{src, tgts}. Older recordings and settings had a single `tgt`."""
    tgts = d.get("tgts")
    if tgts is None:
        tgts = [d["tgt"]] if d.get("tgt") else []
    return dict(src=d.get("src", "en"), tgts=list(tgts))
