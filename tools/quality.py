"""Does the translation actually read like the Bible a Thai or Ugandan church already owns?

Captain, 2026-11-29, after Felix Rieseberg's "How to be more ambitious": insist on the same instruments
the best in the field use. For machine translation that instrument is chrF++ against a human
reference — not a spot check, not a vibe, and never the model grading itself.

The reference is the rawest material available and it is free: the Thai KJV and the Luganda Bible are
public domain, they are the same King James family as the English source, and a Thai church already
knows how those sentences should read. If the model's Thai drifts from that, the score drops before a
congregation ever sees it.

    python tools/quality.py                 # every language in the held-out set
    python tools/quality.py --lang th       # one language
    python tools/quality.py --save baseline.json --floor 25

The score is chrF++ (character and word n-grams, sacrebleu), which is the metric the field uses when
there is one reference and no trained judge. Higher is better; ~30 is a readable translation, ~45 is
good, 60+ means it is close to the human wording.

This is a measurement, not a test: it prints, and only fails when asked (`--floor`) so it can gate a
release without pretending a number is a bright line on every language.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
HELDOUT = HERE / "research" / "quality" / "heldout.json"
VERSE_NO = re.compile(r"^\s*\d+\s*")


def load_pairs(lang: str | None) -> list[dict]:
    data = json.loads(HELDOUT.read_text(encoding="utf-8"))
    rows = []
    for p in data["pairs"]:
        ref = (p.get("refs") or {}).get(lang) if lang else None
        if lang and not ref:
            continue
        row = dict(p)
        row["src"] = VERSE_NO.sub("", p["src"]).strip()
        if lang:
            row["ref"] = VERSE_NO.sub("", ref).strip()
        rows.append(row)
    return rows


def score(lang: str, model_dir: str | None, threads: int, limit: int | None, log=print) -> dict:
    import sacrebleu

    from riah_translate.langs import lang as lang_info
    from riah_translate.mt import NllbTranslator

    rows = load_pairs(lang)
    if limit:
        rows = rows[:limit]
    tr = NllbTranslator(model_dir=model_dir, threads=threads)
    hyps, refs, took = [], [], []
    for i, r in enumerate(rows, 1):
        t0 = time.perf_counter()
        out = tr.translate(r["src"], "en", lang)
        took.append(time.perf_counter() - t0)
        hyps.append(out[0] if isinstance(out, tuple) else out)
        refs.append(r["ref"])
        if log and i % 25 == 0:
            log(f"  {lang}: {i}/{len(rows)}")
    chrf = sacrebleu.corpus_chrf(hyps, [refs], word_order=2)   # word_order=2 is chrF++
    per_line = [sacrebleu.sentence_chrf(h, [r], word_order=2).score for h, r in zip(hyps, refs)]
    return dict(language=lang, name=lang_info(lang)["name"], n=len(rows),
                chrf_pp=round(chrf.score, 2),
                median_line=round(statistics.median(per_line), 1),
                worst=round(min(per_line), 1),
                secs_per_line=round(statistics.median(took), 2),
                model=Path(model_dir).name if model_dir else "auto",
                samples=[dict(src=rows[i]["src"][:90], hyp=hyps[i][:90], ref=refs[i][:90], score=round(per_line[i], 1))
                         for i in sorted(range(len(per_line)), key=lambda i: per_line[i])[:2]])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="chrF++ against a human Bible reference")
    ap.add_argument("--lang", action="append", help="language code (th, lug_Latn); default: all")
    ap.add_argument("--model-dir", default=None, help="a local CTranslate2 NLLB folder")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--limit", type=int, default=None, help="first N verses only")
    ap.add_argument("--save", default=None, help="write the scores to this JSON file")
    ap.add_argument("--floor", type=float, default=None, help="exit 1 when any language scores below this")
    a = ap.parse_args(argv)

    first = json.loads(HELDOUT.read_text(encoding="utf-8"))["pairs"][0]["refs"]
    langs = a.lang or list(first)
    results = [score(l, a.model_dir, a.threads, a.limit) for l in langs]

    print(f"\n{'language':22} {'n':>4} {'chrF++':>7} {'median':>7} {'worst':>6} {'s/line':>7}")
    for r in results:
        print(f"{r['name']:22} {r['n']:>4} {r['chrf_pp']:>7} {r['median_line']:>7} {r['worst']:>6} {r['secs_per_line']:>7}")
    for r in results:
        print(f"\n{r['name']}: the two furthest from the Bible a church knows")
        for s in r["samples"]:
            print(f"  {s['score']:>5}  src: {s['src']}")
            print(f"         ours: {s['hyp']}")
            print(f"         ref:  {s['ref']}")

    if a.save:
        Path(a.save).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nsaved {a.save}")
    if a.floor is not None:
        bad = [r for r in results if r["chrf_pp"] < a.floor]
        if bad:
            print(f"\nBELOW THE FLOOR ({a.floor}): " + ", ".join(f"{b['name']} {b['chrf_pp']}" for b in bad))
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
