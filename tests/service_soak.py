"""A whole church service, the way it really runs: a real 45-minute sermon played into the REAL app as if
live (engine in its own process, Thai and Chinese together), watched the way the church screen watches
it. Heavy (speech models for most of an hour): run it on a spare computer, not the one in use.

    python tests/service_soak.py

What it checks, minute by minute: lines keep coming (no long silence on the screen while he talks),
every line gets both translations, the delay at the end of the sermon is no worse than at the start
(it doesn't fall behind), memory doesn't keep growing, and the service never drops to "reconnecting"
or "error" on its own. Then Stop. Nothing is ever played out loud. Linux/macOS only (reads /proc).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from clip_test import SCRIPTS, wer  # noqa: E402


def get(base, path, timeout=5):
    with urllib.request.urlopen(base + path, timeout=timeout) as r:
        return json.loads(r.read())


def post(base, path, body=None):
    req = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"{}")


def vtt_words(path):
    """YouTube's own captions: the lines with word timings are the new words."""
    out = []
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        if "<c>" in ln:
            out.append(re.sub(r"<[^>]+>", "", ln))
    return " ".join(out)


def rss_mb(pid):
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20
    except OSError:
        return 0.0


def tree(pid):
    kids = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    return [pid] + [int(k) for k in kids]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default=str(ROOT / "tests/clips/real/tanchi-full.wav"))
    ap.add_argument("--captions", default=str(ROOT / "tests/clips/real/tanchi-full.en-orig.vtt"))
    ap.add_argument("--to", nargs="+", default=["th", "zh"])
    ap.add_argument("--port", type=int, default=5392)
    ap.add_argument("--out", default=str(ROOT / "tests/results/service-soak.jsonl"))
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = f"http://127.0.0.1:{a.port}"
    log = open(a.out, "w", encoding="utf-8")
    app = subprocess.Popen([sys.executable, "-m", "riah_translate", "--file", a.audio, "--autostart", "--ui", "none",
                            "--port", str(a.port), "--to", *a.to],
                           cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out_tail = []
    threading.Thread(target=lambda: [out_tail.append(l) or out_tail.__delitem__(slice(0, -400))
                                     for l in app.stdout], daemon=True).start()
    events, states, mem = [], [], []
    t_start = time.time()

    def listen():
        while app.poll() is None:
            try:
                with urllib.request.urlopen(base + "/events", timeout=120) as r:
                    for raw in r:
                        raw = raw.decode("utf-8", "replace").strip()
                        if not raw.startswith("data:"):
                            continue
                        ev = json.loads(raw[5:])
                        ev["_got"] = time.time()
                        if ev.get("type") in ("line", "translation", "status", "draft"):
                            events.append(ev)
                            log.write(json.dumps(ev, ensure_ascii=False) + "\n")
                        if ev.get("type") == "status":
                            states.append((round(ev["_got"] - t_start), ev.get("state"), ev.get("detail")))
                            print(f"[{ev['_got'] - t_start:6.0f}s] status {ev.get('state')}: {ev.get('detail')}", flush=True)
            except Exception:
                time.sleep(1)
    threading.Thread(target=listen, daemon=True).start()

    problems = []
    try:
        live_at = None
        while app.poll() is None:
            time.sleep(15)
            pids = tree(app.pid)
            m = sum(rss_mb(p) for p in pids)
            mem.append((round(time.time() - t_start), round(m)))
            lines = [e for e in events if e["type"] == "line"]
            if live_at is None and lines:
                live_at = time.time()
            print(f"[{time.time() - t_start:6.0f}s] {len(lines)} lines, memory {m:.0f} MB in {len(pids)} processes",
                  flush=True)
            try:
                st = get(base, "/api/state")
            except Exception:
                continue
            if live_at and st.get("status", {}).get("state") == "stopped":
                break
        # The recording ran out: "Recording finished."
    finally:
        try:
            post(base, "/api/stop")
        except Exception:
            pass
        app.terminate()
        try:
            app.wait(20)
        except subprocess.TimeoutExpired:
            app.kill()
        log.close()

    lines = {e["id"]: e for e in events if e["type"] == "line"}
    trans = {(e["id"], e["lang"]): e for e in events if e["type"] == "translation"}
    if not lines:
        problems.append("no lines at all")
    t0 = min(e["_got"] for e in lines.values()) if lines else t_start
    dur = (max(e["_got"] for e in lines.values()) - t0) if lines else 0
    print()
    print(f"{len(lines)} lines over {dur / 60:.1f} min of service")

    # Long quiet on screen while he is talking (the sermon has no long pauses).
    got = sorted(e["_got"] for e in lines.values())
    gaps = sorted(((b - a_, a_ - t0) for a_, b in zip(got, got[1:])), reverse=True)[:5]
    print("longest waits between lines: " + ", ".join(f"{g:.0f}s at {at / 60:.0f} min" for g, at in gaps))
    if gaps and gaps[0][0] > 45:
        problems.append(f"the screen went {gaps[0][0]:.0f} s without a line")

    # A blank translation is right when it's the rest of a Bible verse already shown whole, with its
    # reference, on one of the lines just above (verses.py: "continued", nothing new to show).
    order = sorted(lines, key=lambda i: lines[i]["seg"])
    VERSE = re.compile(r"[(（][^()（）]*\d+:\d+")

    def verse_above(i, lang):
        k = order.index(i)
        return any(VERSE.search((trans.get((j, lang)) or {}).get("dst") or "") for j in order[max(0, k - 4):k])

    for lang in a.to:
        blank = [i for i in lines if (i, lang) in trans and not trans[(i, lang)]["dst"].strip()]
        continued = [i for i in blank if verse_above(i, lang)]
        if continued:
            print(f"{lang}: {len(continued)} lines left blank as the rest of a verse already on screen")
        missing = [i for i in lines if ((i, lang) not in trans or not trans[(i, lang)]["dst"].strip())
                   and i not in continued]
        pat = SCRIPTS.get(lang)
        # Only numbers ("20, Ten." in Thai is "20, 10") is right with no letters of the script in it.
        wrong = [i for i in lines if (i, lang) in trans and pat and i not in continued
                 and re.search(r"[^\W\d_]", trans[(i, lang)]["dst"])
                 and not re.search(pat, trans[(i, lang)]["dst"])]
        lags = [trans[(i, lang)]["lag"] for i in lines if (i, lang) in trans]
        print(f"{lang}: {len(lines) - len(missing)}/{len(lines)} lines translated, {len(wrong)} not in {lang} script")
        if len(missing) > max(2, len(lines) // 100):
            problems.append(f"{len(missing)} lines without {lang}")
        if wrong:
            problems.append(f"{len(wrong)} {lang} lines in the wrong script")

        # Delay by ten-minute stretch: it must not fall further behind as the sermon goes on.
        buckets = {}
        for i, l in lines.items():
            if (i, lang) in trans:
                buckets.setdefault(int((l["_got"] - t0) // 600), []).append(trans[(i, lang)]["lag"])
        meds = []
        for b in sorted(buckets):
            xs = sorted(buckets[b])
            meds.append(xs[len(xs) // 2])
            print(f"  {b * 10:3d}-{b * 10 + 10} min: {lang} settled median {xs[len(xs) // 2]:.1f}s, worst {xs[-1]:.1f}s "
                  f"({len(xs)} lines)")
        if len(meds) >= 3 and meds[-2] > 2 * meds[0] + 2:
            problems.append(f"{lang} falls behind: {meds[0]:.1f}s at the start, {meds[-2]:.1f}s near the end")
        if lags and sorted(lags)[len(lags) // 2] > 10:
            problems.append(f"{lang} median delay {sorted(lags)[len(lags) // 2]:.1f}s")

    src_lags = sorted(l["lag"] for l in lines.values() if l.get("lag") is not None)
    if src_lags:
        print(f"original on screen: median {src_lags[len(src_lags) // 2]:.1f}s, worst {src_lags[-1]:.1f}s after the line ended")

    bad_states = [s for s in states if s[1] in ("reconnecting", "error")]
    if bad_states:
        problems.append(f"went to {bad_states[0][1]} at {bad_states[0][0]} s: {bad_states[0][2]}")

    if len(mem) > 8:
        early = max(m for _, m in mem[2:6])
        late = max(m for _, m in mem[-5:])
        print(f"memory: {early} MB early on, {late} MB at the end (peak {max(m for _, m in mem)} MB)")
        if late > early * 1.35 + 150:
            problems.append(f"memory grew from {early} MB to {late} MB")

    if Path(a.captions).is_file() and lines:
        score = wer(vtt_words(a.captions), " ".join(l["src"] for l in lines.values()))
        print(f"English differs from YouTube's own captions by {score:.1%} of words (they aren't perfect either)")
        if score > 0.30:
            problems.append(f"English differs from the captions by {score:.0%}")

    print()
    print("sample lines:")
    ids = list(lines)
    for i in ids[:: max(1, len(ids) // 12)]:
        print(f"  [{(lines[i]['_got'] - t0) / 60:4.1f} min] {lines[i]['src']}")
        for lang in a.to:
            print(f"      {lang}: {trans.get((i, lang), {}).get('dst', '(none)')}")
    print()
    print("--- app output (tail) ---\n" + "".join(out_tail[-60:]))
    if problems:
        print("FAIL: " + "; ".join(problems))
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
