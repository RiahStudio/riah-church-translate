"""Fast checks with no models: the screen state (hub), the draft/final translation worker, church
words and script tidy-ups. Safe to run anywhere:

    python tests/test_logic.py
"""
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from riah_translate.church_words import church_glossary, phrase_key  # noqa: E402
from riah_translate.engine import Translations, covers  # noqa: E402
from riah_translate.hub import Hub  # noqa: E402
from riah_translate.mt import EchoTranslator, exact_phrase, tidy  # noqa: E402


class FakeMt:
    """Upper-cases the text; remembers what it was asked."""
    drafts = True

    def __init__(self, delay=0.0):
        self.calls, self.delay = [], delay

    def translate_multi(self, text, src, tgts, context=None, glossary=None, keep=None, draft=False):
        self.calls.append(("draft" if draft else "final", text, tuple(tgts), bool(keep)))
        time.sleep(self.delay)
        return {t: (f"{t}:{text.upper()}", list(text.upper())) for t in tgts}


def wait_for(cond, secs=3):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_covers():
    assert covers("God so loved the world.", "God so loved")
    assert not covers("God so loved the world.", "God so loves")
    assert not covers("God", "God so loved")
    assert not covers("Anything", "")


def test_worker_drafts_then_final():
    finals, drafts = [], []
    mt = FakeMt()
    w = Translations(mt, "en", ["th", "zh"], {}, lambda *a: finals.append(a), lambda *a: drafts.append(a))
    w.want_draft(0, "God so")                    # too short: no draft
    w.want_draft(0, "God so loved")
    assert wait_for(lambda: len(drafts) == 2)
    assert {d[1] for d in drafts} == {"th", "zh"} and drafts[0][0] == 0
    w.want_draft(0, "God so loved the")          # only one new word: skipped
    time.sleep(0.05)
    assert len(drafts) == 2
    assert w.draft_covers(0, "God so loved the world.")
    w.add_line(1, 0, "God so loved the world.")
    assert wait_for(lambda: len(finals) == 2)
    assert finals[0][0] == 1 and finals[0][2] == "th:GOD SO LOVED THE WORLD."
    assert mt.calls[-1][0] == "final" and mt.calls[-1][3] is True      # kept the draft's start
    w.close()


def test_worker_drops_stale_draft():
    finals, drafts = [], []
    mt = FakeMt()
    started, go_on = threading.Event(), threading.Event()
    real = mt.translate_multi

    def held(text, src, tgts, draft=False, **kw):  # events, not sleeps: a slow CI Mac oversleeps
        if draft:
            started.set()
            go_on.wait(5)
        return real(text, src, tgts, draft=draft, **kw)

    mt.translate_multi = held
    w = Translations(mt, "en", ["th"], {}, lambda *a: finals.append(a), lambda *a: drafts.append(a))
    w.want_draft(0, "He went up the")
    assert started.wait(5)                        # draft is being made...
    w.add_line(7, 0, "He walked home.")          # ...but the line ended differently
    go_on.set()
    assert wait_for(lambda: len(finals) == 1)
    w.close()
    assert drafts == []                           # the wrong draft never reached the screen


def test_worker_set_targets():
    finals = []
    w = Translations(FakeMt(), "en", ["th"], {}, lambda *a: finals.append(a), lambda *a: None)
    w.set_targets(["th", "zh"])
    w.add_line(1, 0, "Amen.")
    assert wait_for(lambda: len(finals) == 2)
    w.close()


def test_hub_lines_drafts_translations():
    h = Hub(langs=dict(src="en", tgts=["th", "zh"]))
    h.publish(dict(type="partial", text="God so loved", seg=0))
    h.publish(dict(type="draft", seg=0, lang="th", text="พระเจ้าทรงรัก", src="God so loved"))
    assert h.snapshot()["drafts"] == {"th": "พระเจ้าทรงรัก"}
    h.publish(dict(type="line", id=10, seg=0, src="God so loved the world.", keepDraft=True))
    snap = h.snapshot()
    assert snap["lines"][0]["draft"] == {"th": "พระเจ้าทรงรัก"} and snap["drafts"] == {} and snap["seg"] == 1
    h.publish(dict(type="draft", seg=0, lang="zh", text="神爱", src="God so loved"))   # late draft for that line
    h.publish(dict(type="translation", id=10, lang="th", dst="พระเจ้าทรงรักโลก"))
    line = h.snapshot()["lines"][0]
    assert line["dst"] == {"th": "พระเจ้าทรงรักโลก"} and line["draft"]["zh"] == "神爱"
    h.publish(dict(type="partial", text="", seg=1))
    h.publish(dict(type="draft", seg=5, lang="th", text="x", src="x"))     # not the current line: ignored
    assert h.snapshot()["drafts"] == {}


def test_hub_old_recordings():
    h = Hub(langs=dict(src="en", tgt="th"))
    assert h.langs == dict(src="en", tgts=["th"])
    h.publish(dict(type="line", id=1, src="Hello.", lag=1.0))
    h.publish(dict(type="translation", id=1, dst="สวัสดี", lag=2.0))    # no `lang`
    assert h.snapshot()["lines"][0]["dst"] == {"th": "สวัสดี"}
    h.publish(dict(type="langs", src="en", tgt="zh"))
    assert h.langs["tgts"] == ["zh"]


def test_church_words():
    g = church_glossary(dict(hints="Pastor Joel", fix={"th": [["ก", "ข"]]}))
    assert g["hints"] == "Pastor Joel" and g["fix"]["th"][-1] == ["ก", "ข"]
    assert phrase_key("In Jesus' name, amen!") == "in jesus name amen"
    assert exact_phrase("Amen.", "zh", g) == "阿们"
    assert exact_phrase("Church.", "th", g) == "คริสตจักร"           # the people, not the building (โบสถ์)
    assert exact_phrase("Hallelujah!", "th", g) == "ฮาเลลูยา"
    assert exact_phrase("Amen, brothers and sisters.", "th", g) is None
    from riah_translate.mt import apply_fixes
    assert apply_fixes("พระเยซูพูดกับนิโกรดมัส", church_glossary()["fix"]["th"]) == "พระเยซูพูดกับนิโคเดมัส"
    assert "นิโกร" not in apply_fixes("นิโกร", church_glossary()["fix"]["th"])
    assert apply_fixes("อรุณสวัสดิ์ ชอร์ช", church_glossary()["fix"]["th"]) == "อรุณสวัสดิ์ คริสตจักร"
    out = EchoTranslator().translate_multi("Amen.", "en", ["th"], glossary=g)
    assert out["th"][0] == "Amen."               # echo shows the original, untouched


def test_hand_edited_words_file_never_stops_a_translation():
    """The words file can be edited by hand: a fix written as {find: replace}, a stray entry that isn't
    a pair, or a whole section of the wrong kind. Pairs in either shape still work, the rest is left
    out, and neither translator (the built-in one or the local AI) breaks on it."""
    import json as _json
    import riah_translate.mt as M
    from riah_translate.church_words import fix_pairs, fixes_for
    assert fix_pairs({"ก": "ข"}) == [["ก", "ข"]]
    assert fix_pairs([["ก", "ข"], ["only one"], "text", ["", "x"], [1, 2], None]) == [["ก", "ข"]]
    assert fix_pairs("nonsense") == [] and fixes_for({"fix": ["not", "a", "dict"]}, "th") == []
    mine = dict(hints=["not", "text"], fix={"th": {"ก": "ข"}, "zh": "oops"}, exact="oops")
    g = church_glossary(mine)
    assert g["hints"] == "" and g["fix"]["th"][-1] == ["ก", "ข"] and exact_phrase("Amen.", "zh", g) == "阿们"
    assert M.apply_fixes("กา", {"ก": "ข"}) == "ขา"
    assert exact_phrase("Amen.", "th", dict(exact={"amen": "not a dict"})) is None

    sent = []

    class Reply:
        def __init__(self, req, timeout=None):
            sent.append(_json.loads(req.data))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return _json.dumps(dict(message=dict(content="กา"))).encode()

    real = M.urllib.request.urlopen
    M.urllib.request.urlopen = Reply
    try:
        llm = M.LlmTranslator()
        for gloss in (dict(fix={"th": {"ก": "ข"}}), dict(fix={"th": [["ก", "ข"], ["bad"]]}),
                      dict(fix="oops"), dict(fix={"th": 5})):
            out = llm.translate_multi("Come.", "en", ["th"], glossary=gloss)["th"][0]
            assert out == ("ขา" if "ก" in str(gloss) else "กา"), (gloss, out)
        assert "Write 'ข', never 'ก'." in sent[0]["messages"][0]["content"]
    finally:
        M.urllib.request.urlopen = real


def test_bible_words():
    import json
    import tempfile
    from riah_translate.bible_words import BibleWords
    doc = dict(
        names={"Zacchaeus": dict(th="ศักเคียส", zh="撒该", **{"zh-TW": "撒該"}),
               "Jesus": dict(th="พระเยซู", zh="耶稣"), "Jews": dict(th="ชาวยิว"),
               "Lot": dict(th="โลท"), "John": dict(th="ยอห์น", zh="约翰"),
               "Jordan": dict(zh="约旦河"), "Galatians": dict(th="ชาวกาลาเทีย")},
        books=[dict(code="JHN", en="John", num=None, say=["John"], th="ยอห์น", zh="约翰福音"),
               dict(code="1CO", en="Corinthians", num="1", say=["Corinthians"], th="1 โครินธ์", zh="哥林多前书"),
               dict(code="GAL", en="Galatians", num=None, say=["Galatians"], th="กาลาเทีย", zh="加拉太书")],
        miss={"th": {"Zacchaeus": ["แซคเคียส"], "Lot": ["ล็อต"]},
              "zh": {"Zacchaeus": ["扎凯"], "JHN": ["约翰"], "1CO": ["哥林多书"]}})
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "w.json"
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        bw = BibleWords(str(p))
    fix = bw.fix
    assert fix("Zacchaeus climbed a tree.", "แซคเคียสปีนต้นไม้", "th") == "ศักเคียสปีนต้นไม้"
    assert fix("Zacchaeus climbed a tree.", "扎凯爬上了树。", "zh") == "撒该爬上了树。"
    assert fix("Zacchaeus climbed a tree.", "Zacchaeus ปีนต้นไม้", "th") == "ศักเคียส ปีนต้นไม้"  # left in English
    assert fix("He climbed a tree.", "แซคเคียสปีนต้นไม้", "th") == "แซคเคียสปีนต้นไม้"   # name not said
    assert fix("Jesus wept.", "เยซูร้องไห้", "th") == "พระเยซูร้องไห้"
    assert fix("Jesus wept.", "พระเยซูร้องไห้", "th") == "พระเยซูร้องไห้"
    assert fix("The Jews came.", "คนยิวมา", "th") == "คนยิวมา"                 # คนยิว is fine as it is
    assert fix("Lot's wife looked back.", "ภรรยาของล็อตมองกลับไป", "th") == "ภรรยาของโลทมองกลับไป"
    assert fix("a lot of people", "ล็อตของคน", "th") == "ล็อตของคน"           # lower-case "lot" isn't the name
    assert fix("They crossed the Jordan.", "他们过了约旦。", "zh") == "他们过了约旦。"  # 约旦 = 约旦河
    assert fix("Open to John 3:16.", "打开约翰3:16。", "zh") == "打开约翰福音3:16。"
    assert fix("John said this.", "约翰说了这话。", "zh") == "约翰说了这话。"   # the man, not the book
    assert fix("Read First Corinthians 13.", "读哥林多书13章。", "zh") == "读哥林多前书13章。"
    assert fix("Galatians 2:20 says this.", "กาลาเทีย 2:20 กล่าวว่า", "th") == "กาลาเทีย 2:20 กล่าวว่า"  # the book
    assert fix("Paul wrote to the Galatians.", "เปาโลเขียนถึงกาลาเทีย", "th") == "เปาโลเขียนถึงชาวกาลาเทีย"
    assert fix("Let us pray.", "让我们祈祷吧。", "zh") == "让我们祷告吧。"
    assert fix("We worship Him.", "เราบูชาพระองค์", "th") == "เรานมัสการพระองค์"
    assert fix("They offered a sacrifice.", "พวกเขาถวายบูชายัญ", "th") == "พวกเขาถวายบูชายัญ"
    assert fix("Jesus wept.", "Jesus wept.", "en") == "Jesus wept."
    assert bw.hints("Zacchaeus met Jesus.", "th") == [("Zacchaeus", "ศักเคียส"), ("Jesus", "พระเยซู")]
    # The real word list loads and knows the big names.
    from riah_translate.bible_words import bible_words
    real = bible_words()
    assert real and real.names["Jesus"]["th"] == "พระเยซู" and real.names["Moses"]["zh"] == "摩西"
    # Its known misspellings are names only: never words from the test sentences, which a swap would drop.
    frame = re.compile(r"回家|圣经|聖經|关于|關於|故事|อ่าน|กลับบ้าน|พระคัมภีร์|เรื่อง|[，、。]")
    stray = [(t, w, m) for t, d in real.miss.items() for w, ms in d.items() for m in ms if frame.search(m)]
    assert not stray, stray[:5]
    assert real.fix("Then Moses went home.", "แล้วมูซาก็กลับบ้าน", "th") == "แล้วโมเสสก็กลับบ้าน"
    # A Chinese name sounded out a little off (seen on the test sermon), and only the whole name swapped.
    assert real.fix("Nicodemus had questions.", "尼哥底摩有问题，", "zh") == "尼哥德慕有问题，"
    assert real.fix("A man named Nicodemus.", "一个叫尼哥底马的老师", "zh") == "一个叫尼哥德慕的老师"
    assert real.fix("Then Hebron went home.", "然后希伯回家了。", "zh") == "然后希伯回家了。"  # 希伯 is Heber
    assert real.fix("David went home.", "大为回家了。", "zh") == "大为回家了。"       # two characters: left alone
    # "verse 16" that came out as "chapter 16", and "the Gospel of John" as "the Word of John".
    assert real.fix("In verse 16, Jesus says this.", "ในบทที่ 16 พระเยซูตรัสว่า", "th") == "ในข้อ 16 พระเยซูตรัสว่า"
    assert real.fix("In verse 16, Jesus says", "ในบทความ 16 พระเยซูบอกว่า", "th") == "ในข้อ 16 พระเยซูบอกว่า"
    assert real.fix("Chapter 16 says this.", "บทที่ 16 กล่าวว่า", "th") == "บทที่ 16 กล่าวว่า"
    assert real.fix("John chapter 3 verse 3.", "ยอห์น บทที่ 3 ข้อ 3", "th") == "ยอห์น บทที่ 3 ข้อ 3"
    assert real.fix("In verse 5 we see it.", "在第5章我们看到。", "zh") == "在第5节我们看到。"
    assert real.fix("Open to the Gospel of John, chapter 3.", "เปิดไปยังพระวจนะของยอห์น บทที่ 3", "th") == \
        "เปิดไปยังพระกิตติคุณยอห์น บทที่ 3"
    # Seen on the Mac run of the test sermon.
    assert real.fix("Please open your Bibles with me to the Gospel of John.",
                    "โปรดเปิดพระคัมภีร์ของคุณกับผมในวัสดุยอห์น", "th") == "โปรดเปิดพระคัมภีร์ของคุณกับผมในพระกิตติคุณยอห์น"
    assert real.fix("Turn to the Gospel of Luke.", "เปิดไปที่ลูกา", "th") == "เปิดไปที่พระกิตติคุณลูกา"
    assert real.fix("John wrote the Gospel of John.", "ยอห์นเขียนข่าวประเสริฐของยอห์น", "th") == \
        "ยอห์นเขียนข่าวประเสริฐของยอห์น"                                  # two Johns: left alone
    assert real.fix("Carry that love into Chiang Mai.", "นำความรักนั้น เข้าสู่เมืองชางไม", "th") == \
        "นำความรักนั้น เข้าสู่เมืองเชียงใหม่"
    assert real.fix("Into Chiang Mai.", "เข้าสู่เชียงใหม่", "th") == "เข้าสู่เชียงใหม่"
    assert real.fix("Nicodemus had questions.", "นิโกรธีโมสมีคำถาม", "th") == "นิโคเดมัสมีคำถาม"
    assert real.fix("Nicodemus came.", "นิโคเดมัสมา", "th") == "นิโคเดมัสมา"
    assert real.fix("Chapter 3 3.", "บทที่ 33", "th") == "บทที่ 3"
    # Seen on the Intel Mac run.
    assert real.fix("Please open your Bibles with me to the Gospel of John.",
                    "กรุณาเปิดพระคัมภีร์ ของคุณกับผม ไปยังพระวจนะของจอห์น", "th") == \
        "กรุณาเปิดพระคัมภีร์ ของคุณกับผม ไปยังพระกิตติคุณยอห์น"
    assert real.fix("Jesus is talking with a man named Nicodemus, a teacher who came to him at night.",
                    "耶稣正在和一个叫尼哥底马的老师说话，尼哥德慕是一个晚上来见他的老师。", "zh") == \
        "耶稣正在和一个叫尼哥德慕的老师说话，尼哥德慕是一个晚上来见他的老师。"
    assert real.fix("Notice that the verse begins with love.", "สังเกตว่าบทนี้เริ่มด้วยความรัก", "th") == \
        "สังเกตว่าข้อนี้เริ่มด้วยความรัก"
    assert real.fix("Let us pray together.", "ขอให้เราภาวนาด้วยกัน", "th") == "ขอให้เราอธิษฐานด้วยกัน"
    assert real.fix("Chapter 33.", "บทที่ 33", "th") == "บทที่ 33"
    # Seen on the Windows and Mac runs: "Chiang Mai" losing half its Chinese name.
    line = "So when we leave this building today, let us carry that love into Chiang Mai."
    assert real.fix(line, "所以当我们今天离开这楼时，让我们把爱带到迈。", "zh") == "所以当我们今天离开这楼时，让我们把爱带到清迈。"
    assert real.fix(line, "让我们把爱带到长迈", "zh") == "让我们把爱带到清迈"
    assert real.fix(line, "让我们把爱带到清迈。", "zh") == "让我们把爱带到清迈。"
    assert real.fix("Step out into Chiang Mai.", "迈出去，到清迈。", "zh") == "迈出去，到清迈。"
    assert real.fix("Mike went to Chiang Mai.", "迈克去了迈。", "zh") == "迈克去了清迈。"
    assert real.fix("Step into Chiang Mai.", "迈入清迈", "zh") == "迈入清迈"
    assert real.fix("Wright drove to Chiang Rai.", "莱特开车去了莱。", "zh") == "莱特开车去了清莱。"


def test_tidy():
    assert tidy("เปาโล เป็น อัครสาวก", "th") == "เปาโลเป็นอัครสาวก"
    phrase = "สุภาษิตบอกว่า ความกลัวพระเจ้า คือจุดเริ่มต้นของความฉลาด"
    assert tidy(phrase, "th") == phrase           # real phrase spaces stay
    assert tidy("因为众人都得罪,脱离了神的荣耀.", "zh") == "因为众人都得罪，脱离了神的荣耀。"
    assert tidy("约翰福音3.16", "zh") == "约翰福音3.16"


def test_transcript():
    import tempfile
    from riah_translate.transcript import Transcript
    with tempfile.TemporaryDirectory() as d:
        tr = Transcript(Path(d))
        h = Hub(langs=dict(src="en", tgts=["th"]))
        h.taps.append(tr.event)
        h.publish(dict(type="line", id=1, seg=0, src="Before start."))      # not recording yet
        path = tr.begin("en", ["th", "zh"])
        h.publish(dict(type="line", id=2, seg=1, src="God so loved the world."))
        h.publish(dict(type="draft", seg=2, lang="th", text="x", src="x"))  # drafts aren't kept
        h.publish(dict(type="translation", id=2, lang="th", dst="พระเจ้าทรงรักโลก"))
        tr.close()
        text = path.read_text(encoding="utf-8")
        assert "Before start." not in text and "God so loved the world." in text
        assert "Thai: พระเจ้าทรงรักโลก" in text and "Thai, Chinese" in text and "x" not in text.split()


def test_slow_computer():
    """Finished lines that keep coming late narrow the translator's search (4 -> 2 -> 1), and the
    speech check falls back small.en -> base.en -> tiny.en."""
    from riah_translate import models
    from riah_translate.mt import NllbTranslator
    mt = NllbTranslator.__new__(NllbTranslator)
    mt.final_beam, mt._slow = 4, 0
    for secs in (2, 2, 0.4, 2, 2):        # a quick line in between resets the count
        mt._pace(secs)
    assert mt.final_beam == 4
    for _ in range(3):
        mt._pace(2)
    assert mt.final_beam == 2
    for _ in range(9):
        mt._pace(2)
    assert mt.final_beam == 1

    # The draft's start is kept unless it reads clearly worse, or the line stopped early with it.
    free, short = list("abcdefghij"), list("abcde")
    assert mt._keep_wins(free, list("abcdefghiz"), (-0.5, -0.55))
    assert not mt._keep_wins(free, list("abcdefghiz"), (-0.5, -0.8))
    assert not mt._keep_wins(free, short, (-0.5, -0.3))
    assert mt._keep_wins(free, free, None)

    # Half a sentence translated: spotted, split at the comma, joined back.
    from riah_translate.mt import too_short, halves, join_halves
    line = "So when we leave this building today, let us carry that love into Chiang Mai."
    assert too_short(line, "让我们把爱带到清迈。", "zh")
    assert not too_short(line, "所以当我们今天离开这栋楼时，让我们把爱带到清迈。", "zh")
    assert too_short("Nicodemus had questions, and Jesus did not send him away.", "นิโคเดมัสมีคำถาม", "th")
    assert not too_short("Good morning, church.", "สวัสดี", "th")              # short lines: never
    assert not too_short(line, "x", "ko")                                     # only where measured
    assert halves(line) == ["So when we leave this building today,", "let us carry that love into Chiang Mai."]
    assert halves("Hear this clearly, church.") is None
    assert join_halves("所以当我们今天离开这楼时，", "让我们把爱带到清迈。", "zh") == "所以当我们今天离开这楼时，让我们把爱带到清迈。"
    assert join_halves("นิโคเดมัสมีคำถาม", "และพระเยซูไม่ได้ขับไล่เขา", "th") == "นิโคเดมัสมีคำถาม และพระเยซูไม่ได้ขับไล่เขา"

    speed = {}
    old = models.load_whisper, models._pass_seconds
    models.load_whisper = lambda name, *a, **k: name
    models._pass_seconds = lambda name: speed[name]
    try:
        for small, base, want in ((0.5, 9, "small.en"), (1.5, 9, "base.en"), (3.0, 0.6, "base.en"), (3.0, 1.2, "tiny.en")):
            speed.update({"small.en": small, "base.en": base})
            assert models.choose_whisper("en") == want, (small, base)
        assert models.choose_whisper("th") != "tiny.en"
    finally:
        models.load_whisper, models._pass_seconds = old


def test_hidden_not_saved():
    from riah_translate.app import DISPLAY_KEYS
    assert "hidden" in DISPLAY_KEYS
    assert Hub().display["hidden"] is False


def test_sound_board_channel():
    """A sound board's USB input: listen to one channel (the preacher's mic) or both of a stereo pair."""
    import types
    import numpy as np
    from riah_translate.app import clean_channel
    from riah_translate.audio import MicSource
    assert [clean_channel(c) for c in (None, True, "x", -1, 64, 0, "3", 5.0)] == [None, None, None, None, None, 0, 3, 5]

    opened = {}

    class FakeStream:
        def __init__(self, **kw):
            opened.update(kw)

        def start(self):
            pass

    fake = types.SimpleNamespace(InputStream=FakeStream,
                                 query_devices=lambda dev, kind: dict(max_input_channels=8, default_samplerate=16000))
    real = sys.modules.get("sounddevice")
    sys.modules["sounddevice"] = fake
    try:
        frames = np.array([[0.1, 0.3, 0.5, 0.7]] * 4, np.float32)   # four channels, four samples
        for channel, chans, want in ((None, 2, 0.2), (2, 3, 0.5), (3, 4, 0.7), (11, 2, 0.2)):
            m = MicSource(None, channel).start()
            assert opened["channels"] == chans, (channel, opened["channels"])
            opened["callback"](frames[:, :chans], 4, None, None)
            got = m.read(0.01)[0]
            assert np.allclose(got, want), (channel, got)
            m.stream = None            # its fake stream can't close; let it go
    finally:
        if real is None:
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = real


def test_auto_level():
    """A feed sent far too quiet is brought up to a level Whisper likes; silence is not pumped into hiss."""
    import numpy as np
    from riah_translate.audio import SR, AutoLevel
    lv = AutoLevel()
    t = np.arange(SR // 5) / SR
    quiet = (0.004 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)      # about 30 dB too low
    for _ in range(25):                                                     # five seconds of speech
        out = lv(quiet)
    rms = float(np.sqrt(np.mean(out ** 2)))
    assert 0.03 < rms < 0.09, rms
    gain = lv.gain
    hush = np.full(SR // 5, 1e-5, np.float32)
    for _ in range(25):
        out = lv(hush)
    assert lv.gain == gain and float(np.abs(out).max()) < 0.001
    loud = np.full(SR // 5, 0.9, np.float32)
    for _ in range(25):
        out = lv(loud)
    assert float(np.abs(out).max()) <= 1.0 and lv.gain >= AutoLevel.MIN_GAIN


def test_number_scrap_dropped():
    """A turned-up feed rings on after "three" and Whisper adds a bare "8." right after the sentence."""
    from riah_translate.asr import Word, _drop_echoes
    before = Word(10.5, 10.95, " 3.")
    assert _drop_echoes([Word(11.03, 11.49, " 8.")], before) == []
    kept = _drop_echoes([Word(11.6, 12.0, " 8.")], before)              # a real pause: keep it
    assert [w.text for w in kept] == [" 8."]
    kept = _drop_echoes([Word(11.0, 11.4, " 16")], Word(10.5, 10.95, " verse"))   # "verse 16" stays
    assert [w.text for w in kept] == [" 16"]


def test_mic_reconnects():
    """The sound input drops out mid-service: the app keeps trying to open it again until it's back."""
    import types
    import numpy as np
    from riah_translate.audio import MicSource
    state = dict(back=False, opened=0)

    class FakeStream:
        def __init__(self, **kw):
            if state["opened"] and not state["back"]:
                raise OSError("device unavailable")
            state["opened"] += 1
            self.cb = kw["callback"]

        def start(self):
            pass

        def abort(self, ignore_errors=True):
            pass

        def close(self, ignore_errors=True):
            pass

    fake = types.SimpleNamespace(
        InputStream=FakeStream, _terminate=lambda: None, _initialize=lambda: None,
        query_devices=lambda *a: ([dict(name="Board", max_input_channels=2)] if not a or a[0] is None and len(a) == 1
                                  else dict(name="Board", max_input_channels=2, default_samplerate=16000)))
    real = sys.modules.get("sounddevice")
    sys.modules["sounddevice"] = fake
    try:
        m = MicSource(None, None).start()
        assert m.read(0.01)[0].size == 0 and not m.reconnecting
        m.last = time.monotonic() - 3                      # nothing for three seconds: the cable came out
        m.read(0.01)
        assert m.reconnecting and m.stream is None         # tried, not back yet
        state["back"] = True
        m.next_try = 0
        m.read(0.01)
        assert m.stream is not None and state["opened"] == 2
        m.stream.cb(np.full((4, 2), 0.25, np.float32), 4, None, None)
        assert m.read(0.01)[0].size == 4 and not m.reconnecting
        m.stop()
    finally:
        if real is None:
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = real


def test_engine_starts_again_after_a_problem():
    from riah_translate.engine import Engine
    hub = Hub()
    seen = []
    hub.taps.append(lambda ev: seen.append(ev) if ev.get("type") == "status" else None)
    e = Engine(hub)
    e.stop_flag.wait = lambda secs=None: False          # no real waiting in a test
    e._sleep = lambda secs: False
    calls = []

    def session(cfg):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("the sound input went away")
    e._session = session
    e._run(dict(src="en", tgts=["th"]))
    assert len(calls) == 3
    assert [s["state"] for s in seen] == ["reconnecting", "reconnecting"], seen
    assert "again" in seen[0]["detail"].lower() or "reconnect" in seen[0]["detail"].lower(), seen[0]

    seen.clear()
    e._session = lambda cfg: (_ for _ in ()).throw(ValueError("can't listen to that language"))
    e._run(dict(src="en", tgts=["th"]))
    assert [s["state"] for s in seen] == ["error"], seen     # a choice that can't work stops, with a message


def test_notes_and_layout_api():
    """Sermon notes keep only names and Bible passages; the layout only takes the three known values."""
    import base64
    import types
    from riah_translate.app import App
    got = {}
    fake = types.SimpleNamespace(engine=types.SimpleNamespace(set_notes=lambda n: got.update(n=n)), notes_info=None)
    text = "This week our guest Somchai talks about the night visit.\nRead John 3:16-18 and Romans 8:28 together.\n"
    out = App.notes(fake, dict(name="C:\\Users\\x\\week 12.txt", data=base64.b64encode(text.encode()).decode()))
    assert out["notes"]["name"] == "week 12.txt" and out["notes"]["refs"] == 2, out
    assert set(got["n"]) == {"hints", "refs"} and "Somchai" in got["n"]["hints"], got
    try:
        App.notes(fake, dict(name="x.txt", data="not base64!"))
        raise AssertionError("bad data accepted")
    except ValueError:
        pass
    assert App.notes(fake, dict(clear=True))["notes"] is None and got["n"] is None

    moved = []
    hub = Hub()
    fake = types.SimpleNamespace(hub=hub, relayout_hook=moved.append,
                                 settings=types.SimpleNamespace(data={}, save=lambda: None))
    App.display(fake, dict(layout="sideways"))
    App.display(fake, dict(layout="bar"))
    App.display(fake, dict(layout="bar", fontScale=1.2))
    assert moved == ["bar"] and hub.display["layout"] == "bar" and fake.settings.data["display"]["layout"] == "bar"


def test_bar_drags_and_resizes():
    """Arrange mode moves and resizes the bar window, keeps it whole on the church screen, remembers the
    spot for next time, and the size slider puts it back along the edge."""
    import types
    from riah_translate.app import App, BarApi, fit_place, place_from, MIN_PLACE
    assert fit_place(-50, 900, 4000, 10, 1920, 1080) == (0, 900, 1920, MIN_PLACE[1])
    assert fit_place(100, 1050, 300, 10, 1920, 1080) == (100, 1080 - MIN_PLACE[1], 300, MIN_PLACE[1])
    assert place_from(dict(x=0.1, y=0.5, w=0.5, h=0.25), 1920, 1080) == (192, 540, 960, 270)
    assert place_from(None, 1920, 1080) is None and place_from(dict(x=2, y=0, w=1, h=1), 1920, 1080) is None
    assert place_from(dict(x="a", y=0, w=1, h=1), 1920, 1080) is None

    hub = Hub()
    saves = []
    app = types.SimpleNamespace(hub=hub, relayout_hook=None, settings=types.SimpleNamespace(data={}, save=lambda: saves.append(1)))
    app.remember_place = lambda layout, frac: App.remember_place(app, layout, frac)

    class Win:                        # stands in for a pywebview window on a second screen at x=1920
        x, y, width, height = 1920, 778, 1920, 302
        def resize(self, w, h): self.width, self.height = w, h
        def move(self, x, y): self.x, self.y = x, y
    target = types.SimpleNamespace(x=1920, y=0, width=1920, height=1080)
    api = BarApi(app, "bar", target)
    api._win = win = Win()
    g = api.geometry()
    if sys.platform != "darwin":
        assert g == dict(x=0, y=778, width=1920, height=302), g
    assert api.place(400, 2000, 1200, 200) == dict(x=400, y=880, width=1200, height=200)   # kept on screen
    assert api.remember() == dict(ok=True)
    spot = app.settings.data["display"]["barPlace"]
    assert hub.display["barPlace"] == spot and saves, spot
    assert place_from(spot, 1920, 1080) == (400, 880, 1200, 200), spot
    assert "barPlace" not in {k for k in BarApi.__dict__ if not k.startswith("_")}   # only the three calls

    App.display(app, dict(arrange=True))
    assert hub.display["arrange"] is True and "arrange" not in app.settings.data["display"]   # this run only
    App.display(app, dict(barSize=0.3))
    assert "barPlace" not in app.settings.data["display"] and "barPlace" not in hub.display


def test_settings_never_stop_a_start():
    """A full or locked disk costs remembering the settings, never the Start; a refused value doesn't stick."""
    import json
    import tempfile
    import types
    from pathlib import Path
    from riah_translate.app import App, Settings
    with tempfile.TemporaryDirectory() as d:
        st = Settings.__new__(Settings)
        st.data, st.glossary = dict(src="en", tgts=["th"]), dict(hints="", fix={})
        st.path, st.gpath = Path(d) / "settings.json", Path(d) / "glossary.json"
        st.save()
        assert json.loads(st.path.read_text(encoding="utf-8"))["tgts"] == ["th"]
        assert not list(Path(d).glob("*.new")), "the whole file is swapped in, nothing left over"
        st.path = Path(d) / "no such folder" / "settings.json"
        st.save()                                   # can't be written: says so in the log, no error

        started = []
        fake = types.SimpleNamespace(settings=st, hub=Hub(), args=types.SimpleNamespace(device="cpu", file=None),
                                     engine=types.SimpleNamespace(start=started.append),
                                     transcript=types.SimpleNamespace(begin=lambda *a: None),
                                     _glossary=lambda: {})
        st.data.update(input=None, channel=None, llmUrl="http://127.0.0.1:11434")
        for bad in (dict(src="xx"), dict(tgts=["xx"]), dict(llmUrl="file:///etc/passwd")):
            try:
                App.start(fake, bad)
                raise AssertionError(f"accepted {bad}")
            except ValueError:
                pass
        assert st.data["src"] == "en" and st.data["tgts"] == ["th"] and st.data["llmUrl"].startswith("http://")
        assert not started
        assert App.start(fake, dict(tgts=["zh", "th"]))["ok"] and started[-1]["tgts"] == ["zh", "th"]
        assert st.data["tgts"] == ["zh", "th"], "an accepted change is kept"


def test_hostile_notes():
    """A notes file built to hang or swamp the computer is read quickly or turned away."""
    import io
    import zipfile
    from riah_translate.notes import NotesError, notes_from_text, read_notes
    t = time.monotonic()
    notes_from_text("Dr. " * 8000)                                          # one 32 KB line of abbreviations
    notes_from_text(("Dr. " * 500 + "\n") * 2000)                           # many long lines
    assert time.monotonic() - t < 8, time.monotonic() - t           # bounded by the size caps

    def odt(xml):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
            z.writestr("content.xml", xml)
        return b.getvalue()
    head = ('<?xml version="1.0" encoding="UTF-8"?><office:document-content '
            'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>')
    for c in ("2000000000", "abc", "-5"):
        out = read_notes("x.odt", odt(f'{head}<text:p>This week our guest<text:s text:c="{c}"/>Somchai talks about the night visit.'
                                       '</text:p></office:text></office:body></office:document-content>'))
        assert "Somchai" in out["hints"] and len(out["hints"]) < 1000, (c, out)
    try:
        read_notes("x.odt", odt((head + "<text:p>Hi</text:p></office:text></office:body>"
                                 "</office:document-content>").replace("UTF-8", "UTF-16").encode("utf-16")))
        raise AssertionError("UTF-16 part accepted")
    except NotesError:
        pass


def test_lan_host_check():
    """With --lan, other devices must name this computer by address or local name (no DNS rebinding)."""
    from riah_translate.server import make_handler
    ok = make_handler(Hub(), None)._host_ok
    for h in ("192.168.1.20:8765", "[fe80::1]:8765", "ChurchMac.local:8765", "10.0.0.5"):
        assert ok(h), h
    for h in ("evil.example.com:8765", "", None, "192.168.1.20.evil.com"):
        assert not ok(h), h


def _fail_first(k, exc=RuntimeError):
    """A fault that hits the first k calls and then stops."""
    def fault(n):
        if n <= k:
            raise exc("injected fault")
    return fault


class _rig:
    """A whole live session with the real engine and the real StreamingTranscriber, and fakes only
    where the real thing needs a model, a microphone or a network: a stand-in Whisper that says
    "w0 w1 w2 ..." in step with the audio clock, a microphone that plays loud audio, a quiet
    translator. Each stage takes an optional fault function that may raise, so a test can break
    any step of the live loop on purpose."""

    AMP = dict(speech=0.3, silence=0.0, offmic=0.003, mumble=0.05, blast=1.0)

    def __init__(self, fault=None, chunks=200, read_fault=None, level_fault=None, mt_fault=None,
                 publish_fault=None, load_fault=None, script=None, open_fault=None):
        self.open_fault, self.opened, self.stops, self.hearings, self.kinds = open_fault, 0, 0, 0, []
        self.reader_log = []              # which sound input (by number) each read came from   # sound inputs opened and closed; every event type seen
        self.fault, self.read_fault, self.level_fault = fault, read_fault, level_fault
        self.mt_fault, self.publish_fault, self.load_fault = mt_fault, publish_fault, load_fault
        # script: [(seconds, "speech" | "silence" | "offmic" | "mumble" | "blast"), ...] plays real
        # odd audio levels, and the stand-in Whisper and VAD answer the way the real ones do to them
        self.amps = [self.AMP[m] for secs, m in script for _ in range(int(secs / 0.2))] if script else None
        self.left = len(self.amps) if script else chunks
        self.total = self.left
        self.tr = None
        self.lines, self.states, self.details = [], [], []
        self.reads = self.levels = self.mt_calls = self.publishes = 0
        self.loads = self.forgets = 0
        self.recovers = []
        self.cfg = dict(src="en", tgts=["th"], input=None, channel=None, model="small.en")

    def __enter__(self):
        import contextlib
        import io
        import math
        import types
        import numpy as np
        import riah_translate.audio as A
        import riah_translate.engine as E
        from riah_translate.asr import StreamingTranscriber
        r = self
        self._saved = (A.MicSource, A.AutoLevel, E.StreamingTranscriber, E.load_whisper, E.choose_whisper,
                       E.Translations, E.forget_whisper)
        self._quiet = contextlib.ExitStack()
        self._quiet.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self._quiet.enter_context(contextlib.redirect_stdout(io.StringIO()))

        class Whisper:
            calls = 0
            owner = None

            def transcribe(self, audio, **kw):
                Whisper.calls += 1
                if r.fault:
                    r.fault(Whisper.calls)
                t0 = self.owner.offset
                t1 = t0 + len(audio) / 16000
                if r.amps:
                    a = float(np.abs(audio[-16000:]).mean())
                    if a > 0.9 or (0.02 <= a < 0.2 and Whisper.calls % 4 == 0):
                        return [], None                                   # a blast, or mumbling it can't make out
                    if a < 0.2:                                           # mumbling, or silence it was asked about
                        said = ("Thank you.", "you", "uh")[Whisper.calls % 3]
                        low = types.SimpleNamespace(start=0.1, end=0.9, word=f" {said}")
                        return [types.SimpleNamespace(no_speech_prob=0.9 if said != "uh" else 0.95,
                                                      avg_logprob=-1.5, text=said, words=[low])], None
                words =[types.SimpleNamespace(start=k * 0.5 - t0, end=k * 0.5 + 0.4 - t0, word=f" w{k}")
                         for k in range(math.ceil(t0 / 0.5 - 1e-9), int((t1 - 0.4) / 0.5 + 1e-9) + 1)]
                return [types.SimpleNamespace(no_speech_prob=0.0, avg_logprob=-0.1, text="w", words=words)], None

        class Source:
            def start(self): return self
            def stop(self): r.stops += 1
            def read(self, secs):
                r.reader_log.append(self.n)
                r.reads += 1
                if r.read_fault:
                    r.read_fault(r.reads)
                if r.left <= 0:
                    return np.zeros(0, dtype=np.float32), True
                amp = r.amps[r.total - r.left] if r.amps else 0.3
                r.left -= 1
                return np.full(int(0.2 * 16000), amp, dtype=np.float32), False

        class Level:
            def __call__(self, chunk):
                r.levels += 1
                if r.level_fault:
                    r.level_fault(r.levels)
                return chunk

        class Mt:
            def __init__(self, *a, **k): self.thread = types.SimpleNamespace(is_alive=lambda: False)
            def draft_covers(self, seg, text): return False
            def add_line(self, *a):
                r.mt_calls += 1
                if r.mt_fault:
                    r.mt_fault("add", r.mt_calls)
            def want_draft(self, *a):
                if r.mt_fault:
                    r.mt_fault("draft", r.mt_calls)
            def close(self, timeout=30): pass
            def set_targets(self, t): pass

        self.model = Whisper()

        def make_transcriber(*a, **k):
            r.hearings += 1
            tr = StreamingTranscriber(r.model, "en", max_words=6)
            r.model.owner = tr
            r.tr = tr
            if r.amps:       # the VAD's plain loudness fallback: seconds of near-silence at the end
                def silent_tail():
                    tail = np.abs(tr.audio[-int(4 * 16000):])
                    quiet = 0
                    for i in range(len(tail) - 800, -1, -800):
                        if tail[i:i + 800].max() >= 0.01:
                            break
                        quiet += 800
                    return quiet / 16000
                tr._silent_tail_sec = silent_tail
            else:
                tr._silent_tail_sec = lambda: 0.0
            real = tr.recover

            def spy(hard=False):
                r.recovers.append(hard)
                real(hard)
            tr.recover = spy
            return tr

        def load(*a, **k):
            r.loads += 1
            if r.load_fault:
                r.load_fault(r.loads)
            return r.model

        def forget(*a, **k):
            r.forgets += 1

        def open_mic(*a, **k):
            r.opened += 1
            if r.open_fault:
                r.open_fault(r.opened)
            s = Source()
            s.n = r.opened - 1
            return s
        A.MicSource = open_mic
        A.AutoLevel = Level
        E.StreamingTranscriber = make_transcriber
        E.load_whisper = load
        E.choose_whisper = lambda *a, **k: "small.en"
        E.Translations = Mt
        E.forget_whisper = forget
        hub = Hub()

        def tap(ev):
            r.kinds.append(ev.get("type"))
            if ev.get("type") == "status":
                r.states.append(ev["state"])
                r.details.append(ev.get("detail", ""))
            elif ev.get("type") == "line":
                r.lines.append(ev)
        hub.taps.append(tap)
        publish = hub.publish

        def flaky_publish(ev):
            if r.publish_fault and ev.get("type") != "status":
                r.publishes += 1
                r.publish_fault(r.publishes)
            return publish(ev)
        hub.publish = flaky_publish
        self.eng = E.Engine(hub)
        self.eng._translator = lambda cfg, threads: object()
        self.waits = []
        self.eng.stop_flag.wait = lambda secs=None: False
        self.eng._sleep = lambda secs: False        # no real pause before a retry in a test
        self.eng._spawn = lambda fn: fn()           # Restart's new sound input opens at once, not on a thread
        return self

    def __exit__(self, *exc):
        import riah_translate.audio as A
        import riah_translate.engine as E
        (A.MicSource, A.AutoLevel, E.StreamingTranscriber, E.load_whisper, E.choose_whisper,
         E.Translations, E.forget_whisper) = self._saved
        self._quiet.close()


def test_one_bad_pass_does_not_end_the_service():
    """A failed Whisper pass costs only that pass's words (2026-11-26: on a Mac one bad pass
    mid-sermon dropped the operator from the live screen back to setup). A run of them climbs a
    ladder - tidy, start the hearing afresh, load the model again - and the sound input and the
    translations keep running the whole time. Only ten in a row rebuild the session."""
    import riah_translate.engine as E
    for fails, soft_then_hard, reloaded in ((1, [False], 0), (2, [False, False], 0),
                                            (4, [False, False, True, True], 0),
                                            (7, [False, False, True, True, True, True, True], 1)):
        with _rig(fault=_fail_first(fails)) as r:
            r.eng._session(r.cfg)
        assert r.recovers == soft_then_hard, (fails, r.recovers)
        assert r.forgets == reloaded and r.loads == 1 + reloaded, (fails, r.forgets, r.loads)
        assert "error" not in r.states and "reconnecting" not in r.states, (fails, r.states)
        assert len(r.lines) >= 5, (fails, len(r.lines))          # words came back after the bad passes
    with _rig(fault=_fail_first(E.FAILS_RESTART + 2)) as r:
        try:
            r.eng._session(r.cfg)
            raise AssertionError("ten bad passes in a row should rebuild the session")
        except E.PassesFailed:
            pass
        assert r.eng.mt is None and r.eng.tr is None            # and it cleaned up after itself


def test_every_stage_can_fail_without_ending_the_service():
    """The level meter, the auto-level, a translation job, a draft, a screen update, the sound
    input's reconnect check: each failing now and then costs that step, never the service, and
    every finished line still reaches the translator under its own number."""
    def every(n):
        return lambda i, *a: (_ for _ in ()).throw(OSError("injected fault")) if i % n == 0 else None

    def mt_fault(which, i):
        if i % 5 == 0 or (which == "draft" and i % 2 == 0):
            raise RuntimeError("injected fault")
    with _rig(level_fault=every(7), mt_fault=mt_fault, publish_fault=every(11),
              fault=lambda n: (_ for _ in ()).throw(ValueError("injected")) if n % 9 == 0 else None) as r:
        r.eng._session(r.cfg)
    assert r.eng.seg >= 8 and r.mt_calls == r.eng.seg, (r.eng.seg, r.mt_calls)
    assert len(r.lines) >= r.eng.seg - r.publishes // 11 - 1, (len(r.lines), r.eng.seg)
    assert "error" not in r.states and r.states[-1] == "stopped", r.states


def test_a_value_error_mid_service_never_stops_it():
    """Before the service goes live a choice that can't work stops with a message; after that,
    whatever the error is (even a ValueError, even twenty-five bad passes), only Stop ends it."""
    import riah_translate.engine as E
    with _rig(fault=_fail_first(25, ValueError)) as r:
        r.eng._sleep = lambda secs: r.waits.append(secs) or False
        r.eng._run(r.cfg)
    assert "error" not in r.states, r.states
    assert r.states.count("reconnecting") == 2 and r.states[-1] == "stopped", r.states
    assert [w for w in r.waits if w >= 1][:2] == [1, 2] and len(r.lines) >= 5, (r.waits, len(r.lines))
    # a sound input that raises a ValueError mid-sermon is retried too
    with _rig(read_fault=lambda n: (_ for _ in ()).throw(ValueError("injected")) if n == 30 else None) as r:
        r.eng._run(r.cfg)
    assert "error" not in r.states and r.states.count("reconnecting") == 1 and r.states[-1] == "stopped", r.states


def test_a_failed_start_keeps_its_message():
    """Start failing before everything was set up (no internet for the first download) must show
    the download message, not an error from the cleanup (an unset `voice` once hid it)."""
    import riah_translate.engine as E

    def no_internet(n):
        raise E.DownloadFailed("No internet.")
    with _rig(load_fault=no_internet) as r:
        try:
            r.eng._session(r.cfg)
            raise AssertionError("a failed download should raise")
        except E.DownloadFailed:
            pass
        r.eng._sleep = lambda secs: r.waits.append(secs) or len(r.waits) >= 2
        r.eng._run(r.cfg)
        rec = [d for s, d in zip(r.states, r.details) if s == "reconnecting"]
        assert len(rec) == 2 and "No internet" in rec[0], (r.states, r.details)
        assert r.waits == [1, 2], r.waits


def _words(r):
    return sum(len(ln["src"].split()) for ln in r.lines)


def test_restart_button_is_instant_and_loses_nothing():
    """The sound person's Restart: a new sound input and a fresh hearing in the same breath, with
    the screen's lines, their numbering and the translator carried straight on. Nothing is cleared,
    no words are lost or said twice, and pressing it twice in a row is fine."""
    with _rig(chunks=300) as r:
        r.eng._session(r.cfg)
    base_words, base_segs = _words(r), r.eng.seg
    presses = (40, 90, 91, 140, 141, 200)
    with _rig(chunks=300, read_fault=lambda n: r.eng.restart_flag.set() if n in presses else None) as r:
        r.eng._session(r.cfg)
    assert r.hearings == 1 + len(presses), r.hearings               # a fresh hearing per press
    assert r.reader_log == sorted(r.reader_log) and r.reader_log[-1] == len(presses), "new input not used"
    assert r.opened == 1 + len(presses) and r.stops == r.opened, (r.opened, r.stops)   # a fresh input per press, none left open
    assert "error" not in r.states and r.states[-1] == "stopped", r.states
    assert r.states.count("reconnecting") == len(presses), r.states
    for i, s in enumerate(r.states):                              # every Restart ends back on "listening"
        if s == "reconnecting":
            assert r.states[i + 1] == "listening", r.states
    assert "clear" not in r.kinds, "Restart must never wipe the church screen"
    ids = [ln["id"] for ln in r.lines]
    assert ids == sorted(set(ids)), "line ids repeat or go backwards"
    assert [ln["seg"] for ln in r.lines] == list(range(len(r.lines))), "numbering skipped or repeated"
    assert r.mt_calls == r.eng.seg == len(r.lines), (r.mt_calls, r.eng.seg, len(r.lines))
    lost = base_words - _words(r)
    assert -3 <= lost <= 3 * len(presses), (base_words, _words(r))     # a moment of audio, never a sentence
    assert r.eng.mt is None and r.eng.tr is None


def test_restart_survives_bad_moments():
    """Restart while the hearing is failing, and a sound input that won't open straight away: the
    service still never ends. Only Stop does."""
    with _rig(chunks=300, fault=_fail_first(3),
              read_fault=lambda n: r.eng.restart_flag.set() if n in (2, 60) else None) as r:
        r.eng._session(r.cfg)
    assert "error" not in r.states and r.states[-1] == "stopped", r.states
    assert len(r.lines) >= 5
    # the new sound input won't open: the old one carries on, and nothing else changes
    with _rig(chunks=300, read_fault=lambda n: r.eng.restart_flag.set() if n == 50 else None,
              open_fault=lambda n: (_ for _ in ()).throw(OSError("busy")) if n == 2 else None) as r:
        r.eng._run(r.cfg)
    assert "error" not in r.states and r.states[-1] == "stopped" and r.opened == 2, (r.states, r.opened)
    assert r.states.count("reconnecting") == 1 and r.left == 0 and r.stops == 1 and len(r.lines) >= 20, (r.states, r.left, r.stops)
    # Stop pressed while the new input is still opening: it is closed as soon as it opens, never left running
    late = []
    with _rig(chunks=60, read_fault=lambda n: r.eng.restart_flag.set() if n == 55 else None) as r:
        r.eng._spawn = late.append
        r.eng._run(r.cfg)
        assert len(late) == 1 and r.opened == 1 and r.stops == 1, (len(late), r.opened, r.stops)
        late[0]()
    assert r.opened == 2 and r.stops == 2, (r.opened, r.stops)


def test_restart_state_and_pause():
    """restart() only does something while a service is live, and a Restart pressed during the pause
    before a retry cuts that pause short; Stop still ends it."""
    import types
    from riah_translate.engine import Engine
    e = Engine(Hub())
    assert e.restart() is False and not e.restart_flag.is_set()          # nothing running
    e.thread = types.SimpleNamespace(is_alive=lambda: True)
    assert e.restart() is False                                          # running, but not live yet
    e._live = True
    assert e.restart() is True and e.restart_flag.is_set()
    e.stop_flag.set()
    e.restart_flag.clear()
    assert e.restart() is False and not e.restart_flag.is_set()          # Stop is already on its way
    e.stop_flag.clear()
    for who, expect in ((e.restart_flag, False), (e.stop_flag, True)):
        e.restart_flag.clear()
        e.stop_flag.clear()
        t = time.monotonic()
        threading.Timer(0.05, who.set).start()
        assert e._sleep(5) is expect and time.monotonic() - t < 1.0


def test_flush_finishes_the_words_without_a_speech_pass():
    """Restart uses flush(): what was heard but not yet a line becomes a line at once, with no
    Whisper pass (the model here would blow up if it were asked), and it never raises."""
    from riah_translate.asr import StreamingTranscriber, Word
    tr = StreamingTranscriber(object(), "en")
    tr.pending = [Word(1.0, 1.4, " hello"), Word(1.5, 1.9, " there")]
    tr.hyp.buffer = [Word(2.0, 2.4, " friends")]
    lines = tr.flush()
    assert [ln["text"] for ln in lines] == ["Hello there friends"], lines
    assert tr.pending == [] and tr.hyp.buffer == []
    assert tr.flush() == []
    tr.hyp = None                                        # broken state: still no exception
    assert tr.flush() == [] and tr.pending == []


def test_a_long_service_with_random_faults_never_ends():
    """Ten minutes of audio with faults sprinkled over every stage at random (seeded, so a failure
    reproduces): the service must reach the end of the audio on its own, with no error shown."""
    import random
    import riah_translate.engine as E
    rnd = random.Random(2026)
    boom = (RuntimeError, ValueError, OSError, IndexError, MemoryError, ZeroDivisionError, KeyError)

    def maybe(p):
        def fault(*a):
            if rnd.random() < p:
                raise rnd.choice(boom)("injected fault")
        return fault
    t = time.monotonic()
    with _rig(chunks=3000, fault=maybe(0.12), level_fault=maybe(0.04), publish_fault=maybe(0.03),
              mt_fault=maybe(0.06), read_fault=maybe(0.002)) as r:
        r.eng._run(r.cfg)
    assert "error" not in r.states and r.states[-1] == "stopped", (r.states[-5:], r.states.count("reconnecting"))
    assert r.left == 0 and r.eng.seg >= 120, (r.left, r.eng.seg)
    assert time.monotonic() - t < 60, time.monotonic() - t


def test_mumbling_silence_and_going_off_the_mic_are_normal():
    """A preacher mumbles, steps away from the mic to make a point, goes quiet, bumps it. None of
    that is a fault: no repair, no restart, no status change, no lost or repeated lines, and the
    next real words come out as normal. (The stand-in Whisper answers mumbling with nothing, a
    low-confidence guess or one of its known inventions, the way the real one does.)"""
    script = [(20, "speech"), (60, "silence"), (20, "speech"), (40, "mumble"), (30, "offmic"), (20, "speech"),
              (10, "blast"), (20, "speech"), (120, "silence"), (30, "mumble"), (20, "speech")]
    with _rig(script=script) as r:
        r.eng._run(r.cfg)
        buffer_sec = len(r.tr.audio) / 16000
    assert r.recovers == [] and r.forgets == 0 and r.loads == 1, (r.recovers, r.forgets, r.loads)
    assert r.states == ["loading", "listening", "stopped"], r.states       # nothing the operator would notice
    words = [int(w[1:]) for ln in r.lines for w in ln["src"].split() if w.startswith("w")]
    assert words == sorted(set(words)), "a word came out twice or out of order"
    assert len(words) >= 5 * 20 * 2 * 0.6, len(words)                       # each stretch of real speech got through
    assert not any(w in ln["src"].lower() for ln in r.lines for w in ("thank you", "uh")), "an invention reached the screen"
    assert [ln["seg"] for ln in r.lines] == list(range(len(r.lines))), "line numbers skipped"
    assert buffer_sec < 25, buffer_sec                                      # long quiet stretches don't pile up audio


def test_recover_keeps_the_clock():
    """The repair after a failed pass keeps line times right, throws away odd audio, and (hard)
    forgets what was waiting to become a line. It never raises."""
    import numpy as np
    from riah_translate.asr import SR, StreamingTranscriber, Word
    tr = StreamingTranscriber(object(), "en")
    tr.push(np.full(10 * SR, 0.2, dtype=np.float32))
    tr.audio[100] = np.nan
    tr.pending = [Word(1.0, 1.4, "hello")]
    tr.hyp.buffer = [Word(9.0, 9.4, "there")]
    end = tr.now
    tr.recover()
    assert abs(tr.now - end) < 1e-6 and len(tr.audio) == 2 * SR and np.isfinite(tr.audio).all()
    assert tr.hyp.buffer == [] and [w.text for w in tr.pending] == ["hello"]
    tr.recover(hard=True)
    assert tr.pending == [] and abs(tr.now - end) < 1e-6 and tr.hyp.last_time == tr.offset
    tr.audio = None                      # even a broken buffer is put right, not raised about
    tr.recover(hard=True)
    assert len(tr.audio) == 0


def test_whisper_going_round_in_a_loop_never_reaches_the_screen():
    """On a real 45-minute sermon Whisper once wrote "No." 330 times in place of half a minute of
    what the preacher said: 15 lines of it on the church screen, and the translations a minute
    behind. The lines read back to it as its prompt set it off, so such a pass is heard again with
    the plain opening prompt (punctuation kept), then with a little randomness, and his real words
    come through; if it still loops, that pass shows nothing. Real repetition is left alone."""
    import types
    import numpy as np
    from riah_translate.asr import SR, StreamingTranscriber, Word, _loops

    said = "Have you thought about it? Sodom and Gomorrah is God's act of mercy. Let me explain to you."

    class Whisper:
        def __init__(self, loops_on):
            self.loops_on, self.calls = loops_on, []

        def transcribe(self, audio, temperature=0.0, initial_prompt=None, **kw):
            self.calls.append((temperature, initial_prompt))
            ws = ["No."] * 220 if self.loops_on(temperature, initial_prompt or "") else said.split()
            step = len(audio) / SR / len(ws)
            words = [types.SimpleNamespace(start=k * step, end=(k + 0.8) * step, word=" " + w) for k, w in enumerate(ws)]
            return [types.SimpleNamespace(no_speech_prob=0.0, avg_logprob=-0.2, text=" ".join(ws), words=words)], None

    def run(loops_on):
        tr = StreamingTranscriber(Whisper(loops_on), "en", hints="Pastor Tan")
        tr.history.extend(["Are you bothered when you read Sodom and Gomorrah?", "What God did, everybody died?"])
        tr._silent_tail_sec = lambda: 0.0
        tr.push(np.full(8 * SR, 0.2, dtype=np.float32))
        lines = tr.step()[0] + tr.step()[0] + tr.step(final=True)[0]
        return tr, " ".join(ln["text"] for ln in lines)

    # Set off by the prompt: the plain prompt, with no randomness, hears him right.
    tr, shown = run(lambda temp, prompt: "everybody died" in prompt)
    assert "No." not in shown and "act of mercy" in shown and "explain to you" in shown, shown
    assert tr.loops >= 1 and all(t == 0.0 for t, _ in tr.model.calls), tr.model.calls
    assert any(p.startswith("Pastor Tan Good morning") for _, p in tr.model.calls)   # the operator's words stay
    assert "No." not in " ".join(tr.history)           # the loop never becomes the next pass's prompt

    # Loops whatever the prompt: a little randomness gets it out.
    tr, shown = run(lambda temp, prompt: temp == 0.0)
    assert "No." not in shown and "act of mercy" in shown, shown
    assert 0.2 in [t for t, _ in tr.model.calls]

    # Stuck for good: nothing on the screen rather than junk.
    tr, shown = run(lambda temp, prompt: True)
    assert shown == "" and "No." not in " ".join(tr.history), shown

    w = lambda text: [Word(k, k + 0.5, " " + t) for k, t in enumerate(text.split())]
    assert not _loops(w("Holy, holy, holy is the Lord God Almighty, who was and is and is to come. "
                        "Holy, holy, holy. No, no, no, no. Amen, amen, amen. Say it with me, God is good."))
    assert not _loops(w("No. " * 15)) and _loops(w("No. " * 16))   # a short "no, no, no" is speech
    assert not _loops(w("Hallelujah! " * 8 + "He is risen. He is risen indeed. He is risen. He is risen indeed."))
    # The Intel Mac build test, in the quiet after the sermon: too short for the first check.
    assert _loops(w("Let us pray together before we sing. I'm going to go ahead and see if I can get "
                    "a little bit of a little bit of a little bit of a little bit of a little bit of a"))


def test_voice_keeps_the_newest_line():
    """Spoken translation: when speech falls behind a fast speaker the OLDEST waiting line is
    dropped, never the newest (a person needs the latest sentence, not a backlog)."""
    import queue
    from riah_translate.voice import _offer

    q = queue.Queue()
    assert _offer(q, "one", 2) is False
    assert _offer(q, "two", 2) is False
    assert q.qsize() == 2
    assert _offer(q, "three", 2) is True        # room is made by dropping "one"
    assert [q.get_nowait(), q.get_nowait()] == ["two", "three"]

    # A line never silently disappears when there is room.
    q2 = queue.Queue()
    for w in ("a", "b", "c", "d"):
        assert _offer(q2, w, 2) is (w in ("c", "d"))
    assert q2.qsize() == 2


class FakeSD:
    """A stand-in for sounddevice: devices that can be unplugged and plugged into another port (which
    PortAudio only notices after a refresh), and output streams with a small buffer that plays at its
    real speed, so a write that would have to wait is caught."""

    def __init__(self, devices, default_in=None, default_out=None):
        import types
        self.devices = devices                  # what is really plugged in
        self.listed = list(devices)             # what PortAudio saw when it last started
        self.refreshes = 0
        self.default = types.SimpleNamespace(device=[default_in, default_out])
        self.opened = []
        sd = self

        class Stream:
            CAP = 2205                          # a tenth of a second at 22 kHz

            def __init__(self, device=None, channels=1, samplerate=16000, dtype=None, blocksize=None,
                         callback=None):
                if device is None or not (0 <= device < len(sd.listed)) or sd.listed[device] not in sd.devices:
                    raise OSError("device unavailable")
                self.device, self.channels, self.samplerate, self.cb = device, channels, samplerate, callback
                self.dev = sd.listed[device]
                self.queued, self.t, self.written, self.closed = 0.0, time.monotonic(), 0, False
                self.heard = None               # which of its channels got any sound
                sd.opened.append(self)

            def start(self):
                pass

            def stop(self):
                self.closed = True

            def abort(self, ignore_errors=True):
                self.closed = True

            def close(self, ignore_errors=True):
                self.closed = True

            def _drain(self):
                now = time.monotonic()
                self.queued = max(0.0, self.queued - (now - self.t) * self.samplerate)
                self.t = now

            @property
            def write_available(self):
                self._drain()
                return int(self.CAP - self.queued)

            def write(self, data):
                if self.closed or self.dev not in sd.devices:
                    raise OSError("device gone")
                self._drain()
                assert len(data) <= self.CAP - self.queued + 1, "a write that would have to wait"
                assert data.shape[1] == self.channels, "as many channels as the stream opened with"
                self.queued += len(data)
                self.written += len(data)
                heard = (data != 0).any(axis=0)
                self.heard = heard if self.heard is None else self.heard | heard

        self.InputStream = self.OutputStream = Stream

    @staticmethod
    def dev(name, ins=0, outs=0):
        return dict(name=name, max_input_channels=ins, max_output_channels=outs, hostapi=0,
                    default_samplerate=16000)

    def _terminate(self):
        pass

    def _initialize(self):
        time.sleep(0.005)            # a real PortAudio restart takes a moment, never zero time
        self.refreshes += 1
        self.listed = list(self.devices)

    def query_devices(self, device=None, kind=None):
        if device is None and kind is None:
            return [dict(d) for d in self.listed]
        if device is None:
            device = self.default.device[0 if kind == "input" else 1]
        return dict(self.listed[device])


class _UseFakeSD:
    def __init__(self, sd):
        self.sd = sd

    def __enter__(self):
        self.real = sys.modules.get("sounddevice")
        sys.modules["sounddevice"] = self.sd
        return self.sd

    def __exit__(self, *exc):
        if self.real is None:
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = self.real


def _until(cond, secs=5.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_input_is_found_by_name_and_never_swapped():
    """The sound board is found by its name, because numbers shift when anything is plugged in or out.
    Pulled out mid-service, the app waits for THAT board (never the laptop's microphone in its place),
    and finds it again when it's plugged into another port under a new number."""
    import riah_translate.audio as A
    laptop, board = FakeSD.dev("Built-in Microphone", ins=1), FakeSD.dev("Microphone (USB Board)", ins=2)
    sd = FakeSD([laptop, board], default_in=0)
    with _UseFakeSD(sd):
        m = A.MicSource(1, None, "Microphone (USB Board)").start()
        assert m.stream.dev is board
        assert A.refresh_devices() is False, "never refresh (and cut) a live input"
        sd.devices.remove(board)                       # the cable came out
        m.last = time.monotonic() - 3
        m.read(0.01)
        assert m.reconnecting and m.stream is None, "waiting for the board"
        assert all(s.dev is not laptop for s in sd.opened), "never the laptop microphone instead"
        board2 = FakeSD.dev("Microphone (2- USB Board)", ins=2)     # another USB port: Windows numbers it
        sd.devices.insert(0, board2)
        m.next_try = 0
        m.read(0.01)
        assert m.stream is not None and m.stream.dev is board2 and m.stream.device == 0
        m.stop()
        before = sd.refreshes
        assert A.refresh_devices() is True and sd.refreshes == before + 1
        # A board plugged in after the app opened shows up in the list, and a Start with an input that
        # isn't plugged in says which one (and keeps waiting for it) instead of opening another.
        sd.devices.append(FakeSD.dev("Behringer UMC", ins=2))
        assert "Behringer UMC" in [d["name"] for d in A.list_input_devices()]
        try:
            A.MicSource(None, None, "Focusrite").start()
            raise AssertionError("opened something that isn't the Focusrite")
        except A.InputMissing as e:
            assert e.name == "Focusrite"
        # Old settings with only a number still open that input, and learn its name.
        m = A.MicSource(1, None).start()
        assert m.name == "Built-in Microphone" or m.name == sd.listed[1]["name"]
        m.stop()
    from riah_translate.engine import retry_note
    assert "Focusrite" in retry_note(A.InputMissing("Focusrite"), 2)
    assert A.bare_name("Microphone (2- USB Board)") == A.bare_name("Microphone (USB Board)")


def test_voice_two_outputs_speak_at_once():
    """Two languages into two headphone outputs speak at the same time (one after the other, each
    would fall behind). An output is found by name; one that isn't connected leaves that language on
    the screen only, never sent into another output (it could be the church's main speakers)."""
    import numpy as np
    import riah_translate.audio as A
    import riah_translate.voice as V
    main, a, b = (FakeSD.dev(n, outs=2) for n in ("Main speakers", "Headphones A", "Headphones B"))
    sd = FakeSD([main, a, b], default_out=0)
    saved = (V.available, V.list_voices, V.VoiceOut._synth, V.LOOK_EVERY)
    V.available = lambda: True
    V.list_voices = lambda: {"th": ["Kanya"], "zh": ["Tingting"], "ko": ["Yuna"]}
    V.VoiceOut._synth = lambda self, voice, cfg, text, np: (np.full(22050, 900, np.int16), 22050)   # a second
    V.LOOK_EVERY = 0.1
    notes = []
    try:
        with _UseFakeSD(sd):
            v = V.VoiceOut({"th": dict(on=True, device=1, deviceName="Headphones A"),
                            "zh": dict(on=True, device=7, deviceName="Headphones B"),
                            "ko": dict(on=True, deviceName="Gone Box")}, on_note=notes.append)
            try:
                # Korean waits for its own box: on the screen only until it's plugged in, never elsewhere.
                assert set(v.plan) == {"th", "zh", "ko"} and len(v.threads) == 3, v.plan
                assert "Gone Box" in v.away
                assert any("“Gone Box” isn't connected, so Korean is on the screen only" in n for n in notes), notes
                t = time.monotonic()
                v.say("th", "one")
                v.say("zh", "one")
                assert _until(lambda: v.spoken == 2)
                took = time.monotonic() - t
                assert took < 1.6, f"two one-second lines took {took:.1f} s: they took turns"
                assert {s.dev["name"] for s in sd.opened} == {"Headphones A", "Headphones B"}
                # A mono voice reaches both ears of a stereo output (it used to be the left one only).
                assert all(list(s.heard) == [True, True] for s in sd.opened), [s.heard for s in sd.opened]
                # Something new plugged in: the device list is refreshed, the voice lets go of its outputs
                # and opens them again by name, at their new numbers.
                sd.devices.insert(0, FakeSD.dev("New USB thing", outs=2))
                assert A.refresh_devices() is True and not v.streams
                v.say("th", "two")
                assert _until(lambda: v.spoken == 3)
                assert sd.opened[-1].dev is a and sd.opened[-1].device == 2
                # Unplugged mid-service: the voice there stops and says so once; the other one carries on,
                # and once it's back the voice there carries on too, saying so.
                sd.devices.remove(a)
                v.say("th", "three")
                assert _until(lambda: "Headphones A" in v.away)
                assert sum("“Headphones A” stopped working" in n for n in notes) == 1, notes
                assert not any(k[0] == "Headphones A" for k in v.streams)
                v.say("zh", "two")
                assert _until(lambda: v.spoken == 4)
                sd.devices.insert(2, a)
                time.sleep(0.15)
                v.say("th", "four")
                assert _until(lambda: v.spoken == 5), notes
                assert "Headphones A" not in v.away and any("“Headphones A” is back" in n for n in notes)
                assert not any("had a problem" in n for n in notes), notes
            finally:
                v.close(3)
            assert v not in A.HOLDERS and not any(t.is_alive() for t in v.threads)
        # No output picked: the computer's default output, not silence.
        sd2 = FakeSD([FakeSD.dev("Speakers", outs=2), FakeSD.dev("Phones", outs=2)], default_out=1)
        with _UseFakeSD(sd2):
            v = V.VoiceOut({"th": dict(on=True, device=None)})
            try:
                assert v.plan["th"]["deviceName"] == "Phones" and v.plan["th"]["pair"] == 1
            finally:
                v.close(3)
    finally:
        V.available, V.list_voices, V.VoiceOut._synth, V.LOOK_EVERY = saved


def test_voice_pairs_on_one_interface():
    """One interface with several outputs carries several languages at once: each language picks a pair
    of its channels (1+2, 3+4, ...), and its voice goes into both channels of that pair (both ears) and
    nowhere else. A pair the interface hasn't got says so, and that language stays on the screen."""
    import numpy as np
    import riah_translate.voice as V
    box = FakeSD.dev("Interface", outs=4)
    sd = FakeSD([FakeSD.dev("Main speakers", outs=2), box], default_out=0)
    saved = (V.available, V.list_voices, V.VoiceOut._synth, V.outputs_plugged_in)
    V.available = lambda: True
    V.list_voices = lambda: {"th": ["Kanya"], "zh": ["Tingting"], "ko": ["Yuna"]}
    V.VoiceOut._synth = lambda self, voice, cfg, text, np: (np.full(22050, 1000, np.int16), 22050)
    V.outputs_plugged_in = lambda: ["MacBook Speakers"]    # macOS names it differently: no guessing from that
    notes = []
    try:
        assert [V.pair_of(x) for x in (1, 3, 16, 17, 0, "2", True, None, 2.0)] == [1, 3, 16, 1, 1, 1, 1, 1, 1]
        two = np.array([[5, 7]] * 3, np.int16)
        assert V._fit(two, 4, 2, np).tolist() == [[0, 0, 5, 7]] * 3            # stereo into channels 3+4
        assert V._fit(two[:, :1], 3, 2, np).tolist() == [[0, 0, 5]] * 3         # an odd one: channel 3 alone
        with _UseFakeSD(sd):
            v = V.VoiceOut({"th": dict(on=True, deviceName="Interface", pair=1),
                            "zh": dict(on=True, deviceName="Interface", pair=2),
                            "ko": dict(on=True, deviceName="Interface", pair=3)}, on_note=notes.append)
            try:
                assert len(v.threads) == 3 and not v.seen
                t = time.monotonic()
                v.say("th", "one")
                v.say("zh", "one")
                assert _until(lambda: v.spoken == 2), notes
                took = time.monotonic() - t
                assert took < 1.6, f"two pairs of one interface took {took:.1f} s: they took turns"
                assert all(s.dev is box for s in sd.opened)
                by = {s.channels: s for s in sd.opened}
                assert list(by[2].heard) == [True, True], "Thai in both of channels 1+2"
                assert list(by[4].heard) == [False, False, True, True], "Chinese in channels 3+4 only"
                v.say("ko", "one")
                assert _until(lambda: v.handled == 3)
                assert v.spoken == 2 and not v.away, "a missing pair never counts as an unplugged output"
                assert any("“Interface” has 4 channels, not channels 5+6, so Korean is on the screen only" in n
                           for n in notes), notes
                v.say("ko", "two")
                assert _until(lambda: v.handled == 4)
                assert sum("has 4 channels" in n for n in notes) == 1, "said once"
            finally:
                v.close(3)
            # The Test button, by name and pair.
            assert V.test_voice("zh", None, None, pair=2, device_name="Interface") == dict(ok=True, error=None)
            r = V.test_voice("ko", None, None, pair=3, device_name="Interface")
            assert not r["ok"] and "has 4 channels" in r["error"], r
            r = V.test_voice("th", None, None, device_name="Gone Box")
            assert not r["ok"] and "isn't plugged in" in r["error"], r
    finally:
        V.available, V.list_voices, V.VoiceOut._synth, V.outputs_plugged_in = saved


def test_voice_output_found_again_mid_service():
    """A headphone output pulled out mid-service and plugged back in speaks again with no restart, even
    though the sound library only sees it after its device list is refreshed. macOS is asked whether it
    is back, and only then is the list refreshed: the sermon's live input pauses for that moment and
    carries on. While macOS says it's still out, nothing is refreshed."""
    import numpy as np
    import riah_translate.audio as A
    import riah_translate.voice as V
    mic, phones = FakeSD.dev("Sound board", ins=2), FakeSD.dev("Headphones A", outs=2)
    sd = FakeSD([mic, phones], default_in=0, default_out=1)
    saved = (V.available, V.list_voices, V.VoiceOut._synth, V.outputs_plugged_in, V.LOOK_EVERY)
    V.available = lambda: True
    V.list_voices = lambda: {"th": ["Kanya"]}
    V.VoiceOut._synth = lambda self, voice, cfg, text, np: (np.full(2205, 1000, np.int16), 22050)  # 0.1 s
    V.outputs_plugged_in = lambda: [d["name"] for d in sd.devices if d["max_output_channels"]]
    V.LOOK_EVERY = 0.1
    notes = []
    try:
        with _UseFakeSD(sd):
            m = A.MicSource(0, None, "Sound board").start()
            v = V.VoiceOut({"th": dict(on=True, deviceName="Headphones A")}, on_note=notes.append)
            try:
                assert "Headphones A" in v.seen
                v.say("th", "one")
                assert _until(lambda: v.spoken == 1)
                sd.devices.remove(phones)                       # pulled out
                time.sleep(0.15)
                v.say("th", "two")
                assert _until(lambda: "Headphones A" in v.away)
                assert any("“Headphones A” stopped working" in n for n in notes), notes
                refreshes, stream = sd.refreshes, m.stream
                for i in range(3):                              # still out: looked for, never refreshed
                    time.sleep(0.15)
                    v.say("th", "still out")
                    assert _until(lambda: v.handled == 3 + i)
                assert sd.refreshes == refreshes and v.spoken == 1 and m.stream is stream
                # Plugged back in: to the sound library a new device, unknown until its list is refreshed.
                sd.devices.append(dict(FakeSD.dev("Headphones A", outs=2), port=2))   # not == the old one
                time.sleep(0.15)
                v.say("th", "three")
                assert _until(lambda: v.spoken == 2), notes
                assert sd.refreshes == refreshes + 1, "one refresh, once macOS said it was back"
                assert sd.opened[-1].dev is sd.devices[-1] and not v.away
                assert m.stream is not None and m.stream is not stream and m.stream.dev is mic, "the input carried on"
                assert not m.q.empty(), "the moment it paused goes to Whisper as silence"
                assert any("“Headphones A” is back" in n for n in notes), notes
                # It went quiet without macOS dropping it (a stream that stops taking sound): caught too.
                class Stuck:
                    channels, samplerate, write_available = 2, 22050, 0
                    def abort(self, ignore_errors=True): pass
                    def close(self, ignore_errors=True): pass
                saved_stall, V.STALL_SEC = V.STALL_SEC, 0.2
                try:
                    with A.PA_LOCK:
                        v.streams[("Headphones A", 1)] = (Stuck(), 0)
                    v.say("th", "four")
                    assert _until(lambda: "Headphones A" in v.away)
                finally:
                    V.STALL_SEC = saved_stall
            finally:
                v.close(3)
                m.stop()
        # A Mac that can't say which outputs it has: a lost output is only looked for again when no
        # input is live, so a guess never pauses the sermon.
        sd2 = FakeSD([mic, phones], default_in=0, default_out=1)
        V.outputs_plugged_in = lambda: None
        with _UseFakeSD(sd2):
            m = A.MicSource(0, None, "Sound board").start()
            v = V.VoiceOut({"th": dict(on=True, deviceName="Headphones A")}, on_note=notes.append)
            try:
                sd2.devices.remove(phones)
                v.say("th", "one")
                assert _until(lambda: "Headphones A" in v.away)
                sd2.devices.append(dict(FakeSD.dev("Headphones A", outs=2), port=2))
                refreshes = sd2.refreshes
                time.sleep(0.15)
                v.say("th", "two")
                assert _until(lambda: v.handled == 2)
                assert sd2.refreshes == refreshes and v.spoken == 0 and m.stream is not None
                # Those refused tries pushed nothing back: once no input is live, the next look refreshes.
                m.stop()
                time.sleep(0.15)
                v.say("th", "three")
                assert _until(lambda: v.spoken == 1), notes
                assert sd2.refreshes == refreshes + 1
            finally:
                v.close(3)
                m.stop()
    finally:
        V.available, V.list_voices, V.VoiceOut._synth, V.outputs_plugged_in, V.LOOK_EVERY = saved


def test_mac_output_check_works_every_time():
    """Asking macOS which outputs are plugged in works on every call, not only the first. The CoreAudio
    calls are typed once, and ctypes refuses an argument built from another class, even an identical
    one made on a later call. Here the calls are stand-ins that check types the way ctypes does."""
    import ctypes
    import riah_translate.voice as V

    def code(s):
        return int.from_bytes(s.encode("ascii"), "big")

    class Fn:
        def __init__(self, impl):
            self.impl, self.argtypes, self.restype = impl, None, None

        def __call__(self, *args):
            for want, got in zip(self.argtypes or [], args):
                inner = getattr(want, "_type_", None)
                if isinstance(inner, type) and hasattr(got, "_obj") and not isinstance(got._obj, inner):
                    raise ctypes.ArgumentError(f"expected {want.__name__}")
            return self.impl(*args)

    def size_of(obj, addr, qs, qd, size):
        sel = addr._obj.selector
        size._obj.value = 8 if sel == code("dev#") else (4 if obj == 10 else 0)
        return 0

    def data_of(obj, addr, qs, qd, size, out):
        if addr._obj.selector == code("dev#"):
            out[0], out[1] = 10, 11                    # Headphones A has outputs, the microphone none
        else:
            out._obj.value = 1000 + obj
        return 0

    def cstr(ref, buf, n, enc):
        buf.value = {1010: "Headphones A".encode(), 1011: b"Microphone"}[ref.value]
        return True

    class Lib:
        pass
    ca, cf = Lib(), Lib()
    ca.AudioObjectGetPropertyDataSize, ca.AudioObjectGetPropertyData = Fn(size_of), Fn(data_of)
    ca.AudioObjectSetPropertyData = Fn(lambda *a: 0)
    cf.CFStringGetCString, cf.CFRelease = Fn(cstr), Fn(lambda ref: None)
    saved = (ctypes.CDLL, V._CA)
    ctypes.CDLL, V._CA = (lambda path: ca if "CoreAudio" in path else cf), None
    try:
        assert V._coreaudio_outputs() == ["Headphones A"]
        assert V._coreaudio_outputs() == ["Headphones A"], "the second call works too"
    finally:
        ctypes.CDLL, V._CA = saved


def test_voice_notes_never_change_the_state():
    """A note from the spoken translation changes the status line's words, never the state: it can't
    make a reconnecting microphone look live, or a stopped service look running."""
    hub = Hub()
    q = hub.subscribe()
    hub.publish(dict(type="status", state="listening", detail="Listening to the sound board."))
    hub.publish(dict(type="note", text="The output “A” stopped working."))
    assert hub.status == dict(state="listening", detail="The output “A” stopped working.")
    hub.publish(dict(type="status", state="reconnecting", detail="The microphone stopped. Starting again in 2 s…"))
    hub.publish(dict(type="note", text="The output “A” is back."))
    assert hub.status == dict(state="reconnecting", detail="The microphone stopped. Starting again in 2 s…")
    hub.publish(dict(type="status", state="stopped", detail="Stopped."))
    hub.publish(dict(type="note", text="The output “A” is back."))
    assert hub.status == dict(state="stopped", detail="Stopped.")
    sent = [q.get_nowait() for _ in range(q.qsize())]
    assert [e["type"] for e in sent] == ["snapshot", "status", "status", "status", "status"], sent
    assert sent[2]["state"] == "listening" and "stopped working" in sent[2]["detail"]


def test_start_after_stop_numbers_on():
    """Start again without Clear: the new lines are numbered after the ones still on the screen, so a
    draft of the first new line can't land on an old line with the same number."""
    hub = Hub()
    assert hub.next_seg() == 0
    for seg in (0, 1, 2):
        hub.publish(dict(type="line", id=100 + seg, seg=seg, src=f"line {seg}", lag=0.5))
    assert hub.next_seg() == 3
    hub.publish(dict(type="partial", text="and so", seg=3))
    assert hub.next_seg() == 3
    hub.publish(dict(type="clear"))
    assert hub.next_seg() >= 0


if __name__ == "__main__":
    tests =[(k, v) for k, v in list(globals().items()) if k.startswith("test_")]
    for name, fn in tests:
        fn()
        print("ok", name)
    print(f"PASS ({len(tests)} checks, {threading.active_count()} threads left)")
