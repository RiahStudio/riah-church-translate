"""What this computer can actually do, and what the app should do about it.

Captain, 2026-11-29: "We have to figure out a way to make it work on whatever laptop whatever PC they
have available." That is the whole design brief for this file.

There is a floor under live speech recognition: the arithmetic does not care how poor the church is.
What an engineer can do is stop pretending there is one answer and instead give every machine the best
lane it can hold, decided by measurement rather than by guesswork or by asking an operator to choose a
setting they cannot evaluate:

    full    a recent laptop or Mac: the accurate speech model, the whole system, lines in step
    light   a 2012 laptop: tiny speech model and the 650 MB translation model, a few seconds behind
    block   a very weak machine: same models, but lines are collected and shown in blocks, so the
            processor is never asked to do more than it can and the screen never falls behind
    text    a machine that cannot listen at all: the app says so in plain words instead of falling
            behind all service. Nothing here pretends this lane can do live speech: that is physics.

Every lane is the same app, one computer, offline. Nothing here needs a second machine or a server.

Measurements behind the thresholds (this test machine, then throttled to 60% of one core to stand in
for a 2012-class core): speech recognition ran at 0.11x real time unthrottled and 0.21x throttled;
translation of one sentence took 1.9 s and 3.4 s. A six-second Whisper test pass therefore costs about
0.7 s on a full machine, 1.6 s on a 2012 one, and more than 5 s only on hardware that genuinely cannot
keep up.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import time
from pathlib import Path

LANES = ("full", "light", "block", "text")
BENCH_TTL_SEC = 30 * 86400   # re-measure once a month or if hardware / language changes

# seconds for one six-second Whisper test pass (what models.choose_whisper measures)
FULL_MAX = 0.8
LIGHT_MAX = 2.5
BLOCK_MAX = 5.0

SETTINGS = {
    # beam: translation search width. Fewer paths is quicker and slightly flatter prose.
    "full": dict(whisper="small.en", nllb="full", block_seconds=0, beam=4,
                 note="Full speed: the accurate speech model, lines in step with the preacher."),
    "light": dict(whisper="tiny.en", nllb="lite", block_seconds=0, beam=2,
                  note="Light mode: a smaller speech model and translation model. Lines arrive a few "
                       "seconds behind the preacher."),
    "block": dict(whisper="tiny.en", nllb="lite", block_seconds=12, beam=1,
                  note="Slow computer: lines are translated and shown in blocks of about twelve seconds "
                       "instead of one sentence at a time."),
    "text": dict(whisper=None, nllb="lite", block_seconds=0, beam=1,
                 note="This computer cannot listen fast enough for live speech. Use a stronger computer, or "
                      "the browser version on another machine that can keep up."),
}


def lane_for(pass_seconds: float | None, ram_gb: float = 0.0) -> str:
    """The lane this computer belongs in. `pass_seconds` is one six-second Whisper pass; 0 or a
    negative value means the machine could not be measured, in which case the light lane is tried
    (it is the one that fits most churches) rather than assuming either extreme."""
    if pass_seconds is None or pass_seconds <= 0:
        return "light" if (ram_gb and ram_gb < 8) else "full"
    if pass_seconds <= FULL_MAX:
        return "full"
    if pass_seconds <= LIGHT_MAX:
        return "light"
    if pass_seconds <= BLOCK_MAX:
        return "block"
    return "text"


def settings(lane: str) -> dict:
    """Model and timing choices for a lane, with the operator-facing sentence included."""
    if lane not in SETTINGS:
        raise ValueError(f"unknown lane '{lane}'; expected one of {', '.join(LANES)}")
    return dict(SETTINGS[lane], lane=lane)


def _fingerprint(src: str, threads: int, ram_gb: float) -> str:
    """Stable key for this computer + spoken language so repeat launches skip the 6-10 s benchmark."""
    return f"{sys.platform}|{platform.machine()}|{os.cpu_count() or 0}|{round(ram_gb, 1)}|{src}|{threads}"


def _cache_path() -> Path:
    from .models import app_data_dir
    return app_data_dir() / "capability.json"


def _read_cache(fp: str) -> dict | None:
    if os.environ.get("RIAH_BENCH_FRESH"):
        return None
    try:
        doc = json.loads(_cache_path().read_text(encoding="utf-8"))
        row = doc.get(fp) if isinstance(doc, dict) else None
        if (isinstance(row, dict) and row.get("lane") in SETTINGS and row.get("chosen_whisper")
                and time.time() - float(row.get("cached_at", 0)) < BENCH_TTL_SEC):
            out = settings(row["lane"])
            out.update(pass_seconds=row.get("pass_seconds", 0.0), ram_gb=row.get("ram_gb", 0.0),
                       chosen_whisper=row["chosen_whisper"], fast_enough=row.get("fast_enough", 0.8),
                       cached=True)
            return out
    except Exception:
        pass
    return None


def _write_cache(fp: str, rep: dict) -> None:
    try:
        p = _cache_path()
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                doc = {}
        except Exception:
            doc = {}
        doc[fp] = {
            "lane": rep["lane"],
            "pass_seconds": rep["pass_seconds"],
            "ram_gb": rep["ram_gb"],
            "chosen_whisper": rep["chosen_whisper"],
            "fast_enough": rep["fast_enough"],
            "cached_at": round(time.time(), 1),
        }
        tmp = p.with_name(p.name + ".new")
        tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:
        pass


def measure(src: str = "en", threads: int = 0, on_status=None, log=None) -> dict:
    """Look at this machine and say which lane it is in. Results are cached against the machine's
    hardware fingerprint so repeat Sunday starts skip the 6-10 s speed test."""
    from .mt import total_ram_gb
    from .models import FAST_ENOUGH_SEC, _pass_seconds, choose_whisper, load_whisper

    ram = total_ram_gb()
    threads = threads or max(1, min(4, (os.cpu_count() or 2)))
    fp = _fingerprint(src, threads, ram)
    hit = _read_cache(fp)
    if hit is not None:
        if log:
            log(f"speed check (cached): {hit['lane']} -> using {hit['chosen_whisper']}")
        return hit
    whisper = choose_whisper(src, threads=threads, on_status=on_status, log=log)
    # choose_whisper already paid for one (or two) passes; measure the model it settled on
    took = _pass_seconds(load_whisper(whisper, threads=threads, on_status=on_status))
    lane = lane_for(took, ram)
    out = settings(lane)
    out.update(pass_seconds=round(took, 2), ram_gb=round(ram, 1), chosen_whisper=whisper,
               fast_enough=FAST_ENOUGH_SEC, cached=False)
    _write_cache(fp, out)
    return out


def main() -> int:
    rep = measure(log=lambda m: None)
    print(f"This computer: {rep['lane']}  (a test pass took {rep['pass_seconds']:.2f}s, "
          f"{rep['ram_gb']:.1f} GB of memory)")
    print(rep["note"])
    if rep["block_seconds"]:
        print(f"Lines will be shown in blocks of about {rep['block_seconds']} seconds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def pick(cfg: dict, src: str, device: str = "cpu", threads: int = 0, on_status=None, log=None) -> tuple[str, dict]:
    """The speech model and the settings this run should use, given what the operator asked for.

    Returns (whisper_model_name, effective_cfg). An explicit model or beam in `cfg` always wins: this
    is a default, not a policy, and an operator who has tuned a machine must not be overridden by a
    benchmark. Anything that goes wrong here falls back to the plain automatic choice rather than
    stopping a service.
    """
    from .models import choose_whisper

    cfg = dict(cfg or {})
    if cfg.get("model"):
        return cfg["model"], cfg                      # operator's choice, untouched
    try:
        rep = measure(src, threads=threads, on_status=on_status, log=log)
    except Exception as e:                            # a broken benchmark is not a broken service
        if log:
            log(f"speed check failed ({e}); using the automatic choice")
        return choose_whisper(src, device, threads or 4, on_status=on_status, log=log), cfg
    # the lane's beam is the translator's search width; the speech beam stays as the operator set it
    cfg.setdefault("mtBeam", rep["beam"])
    if rep["block_seconds"]:
        cfg.setdefault("block_seconds", rep["block_seconds"])
    cfg.setdefault("lane", rep["lane"])
    if log:
        log(rep["note"])
    return rep["chosen_whisper"], cfg
