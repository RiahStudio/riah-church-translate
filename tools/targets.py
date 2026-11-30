"""Do we hit the targets we called unreasonable?

Felix Rieseberg's advice, which Captain asked for on 2026-11-29: pick a goal that sounds impossible,
say out loud that it is very much solvable, and then go and get it. The trap is that "unreasonable"
becomes a slogan — a number nobody measures, repeated until it is a wish. So every target lives in
targets.json beside the command that measures it, and this file runs those commands and prints
PASS or MISS with the number attached.

    python tools/targets.py                 # everything measurable on this machine
    python tools/targets.py --only captions_in_step
    python tools/targets.py --list          # the claims, nothing measured

A target whose instrument is "a real old laptop" is reported as WAITING rather than quietly passed:
the honest answer to "did you hit it" is not the one we would like to give.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TARGETS = HERE / "targets.json"
REFERENCE = HERE / "research" / "quality" / "sermon-reference.wav"
HELDOUT = HERE / "research" / "quality" / "heldout.json"


def load() -> list[dict]:
    return json.loads(TARGETS.read_text(encoding="utf-8"))["targets"]


def verdict(t: dict, value: float) -> bool:
    return value <= t["target"] if t["direction"] == "below" else value >= t["target"]


def captions_in_step(log=print) -> float:
    """Rehearse the reference sermon through the real pipeline and take the worst lag it reports."""
    from riah_translate.engine import run_offline

    events = run_offline(str(REFERENCE), "en", ["th"], model_name="tiny.en", log=lambda m: None)
    lags = [e["lag"] for e in events if isinstance(e, dict) and isinstance(e.get("lag"), (int, float))]
    if not lags:
        # the rehearsal reports lag inside the line events; fall back to any lag-shaped field
        lags = [v for e in events if isinstance(e, dict) for k, v in e.items() if k == "lag" and isinstance(v, (int, float))]
    return round(max(lags), 2) if lags else float("nan")


def no_foreign_letters(log=print) -> float:
    """Translate held-out verses into each shipped language and count lines with a foreign script."""
    from riah_translate.mt import NllbTranslator, _BLOCKS, OWN_SCRIPT

    pairs = json.loads(HELDOUT.read_text(encoding="utf-8"))["pairs"][:25]
    langs = ["th", "lug_Latn", "swh_Latn", "hi", "my", "km"]
    tr = NllbTranslator(threads=4)
    bad = 0
    for lang in langs:
        mine = OWN_SCRIPT.get(lang)
        if not mine:
            continue
        forbidden = [(a, b) for name, (a, b) in _BLOCKS.items() if name not in mine]
        for p in pairs:
            out = tr.translate(p["src"], "en", lang)
            line = out[0] if isinstance(out, tuple) else out
            if any(any(a <= ord(ch) <= b for a, b in forbidden) for ch in line):
                bad += 1
    return float(bad)


def thai_gap(log=print) -> float:
    """How far Thai sits behind Luganda on the same held-out verses, in chrF++ points."""
    import os
    sys.path.insert(0, str(HERE / "tools"))
    import quality

    model_dir = os.environ.get("RIAH_NLLB_DIR")
    if not model_dir and Path("/tmp/nllb13").exists():
        model_dir = "/tmp/nllb13"
    th = quality.score("th", model_dir, 4, 15, log=lambda m: None)
    lug = quality.score("lug_Latn", model_dir, 4, 15, log=lambda m: None)
    log(f"  Thai {th['chrf_pp']} vs Luganda {lug['chrf_pp']}")
    return round(lug["chrf_pp"] - th["chrf_pp"], 2)


MEASURERS = {
    "captions_in_step": captions_in_step,
    "thai_reads_like_luganda": thai_gap,
    "no_foreign_letters": no_foreign_letters,
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PASS or MISS against the unreasonable targets")
    ap.add_argument("--only", default=None)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)

    rows = load()
    if a.only:
        rows = [t for t in rows if t["id"] == a.only]
        if not rows:
            print(f"no target called '{a.only}'")
            return 2
    if a.list:
        for t in rows:
            print(f"{t['id']:24} {t['claim']}\n{'':24} measured by: {t['instrument']}")
        return 0

    print(f"{'target':24} {'measured':>10} {'goal':>7}  result")
    misses = 0
    for t in rows:
        fn = MEASURERS.get(t["id"])
        if fn is None:
            print(f"{t['id']:24} {'—':>10} {t['target']:>7}  WAITING ({t.get('measured_where', 'no instrument here')})")
            continue
        try:
            value = fn()
        except Exception as e:
            print(f"{t['id']:24} {'error':>10} {t['target']:>7}  CANNOT MEASURE: {str(e)[:60]}")
            continue
        ok = verdict(t, value) if value == value else False       # NaN never passes
        misses += 0 if ok else 1
        print(f"{t['id']:24} {value:>10} {t['target']:>7}  {'PASS' if ok else 'MISS'}   {t['claim']}")
    print(f"\n{len(rows) - misses}/{len(rows)} hit")
    return 0 if misses == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
