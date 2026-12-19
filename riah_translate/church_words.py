"""Built-in church words: fixes for Bible names and church terms the translator gets wrong.

Found by running sermon sentences through the translator (tests/mt_probe.py) and checking the result
against the usual Protestant Bibles (Thai Standard Version / 1971, Chinese Union Version). A Thai and
a Chinese speaker should still look these over. The operator's own fixes (the Words box) are applied
after these, so they always win.

* `exact`: short church phrases that are said on their own ("Amen.", "Hallelujah!"), with the words
  churches use. The translator gets several of them badly wrong (Amen came out as "may we go together").
* `fix`: find -> replace on the translation, for names and terms the translator spells its own way.
  Only words that can't mean anything else go here: "Mark" could be a person, "favor" and
  "mercy" aren't "grace", and "thank goodness" isn't "Hallelujah", so those stay as translated.
"""
from __future__ import annotations

import re

EXACT = {
    "amen": {
        "th": "อาเมน", "zh": "阿们", "zh-TW": "阿們", "es": "Amén", "fr": "Amen", "pt": "Amém",
        "de": "Amen", "ru": "Аминь", "id": "Amin", "tl": "Amen", "vi": "A-men", "ko": "아멘",
        "ja": "アーメン", "my": "အာမင်", "km": "អាម៉ែន", "lo": "ອາແມນ", "hi": "आमीन",
        "arb_Arab": "آمين", "swh_Latn": "Amina", "lug_Latn": "Amiina", "ach": "Amen",
    },
    "church": {
        "th": "คริสตจักร", "zh": "教会", "zh-TW": "教會", "es": "Iglesia", "fr": "Église", "pt": "Igreja",
        "de": "Gemeinde", "ru": "Церковь", "id": "Gereja", "tl": "Simbahan", "vi": "Hội Thánh",
        "ko": "교회", "ja": "教会", "my": "အသင်းတော်", "km": "ក្រុមជំនុំ", "lo": "ຄຣິສຕະຈັກ",
        "hi": "कलीसिया", "arb_Arab": "الكنيسة", "swh_Latn": "Kanisa", "lug_Latn": "Ekkanisa", "ach": "Kanica",
    },
    "amen amen": {
        "th": "อาเมน อาเมน", "zh": "阿们，阿们", "zh-TW": "阿們，阿們", "es": "Amén, amén",
        "fr": "Amen, amen", "pt": "Amém, amém", "de": "Amen, amen", "ru": "Аминь, аминь",
        "id": "Amin, amin", "tl": "Amen, amen", "vi": "A-men, a-men", "ko": "아멘, 아멘",
        "ja": "アーメン、アーメン", "my": "အာမင် အာမင်", "km": "អាម៉ែន អាម៉ែន", "lo": "ອາແມນ ອາແມນ",
        "hi": "आमीन, आमीन", "arb_Arab": "آمين، آمين", "swh_Latn": "Amina, amina",
        "lug_Latn": "Amiina, amiina", "ach": "Amen, amen",
    },
    "hallelujah": {
        "th": "ฮาเลลูยา", "zh": "哈利路亚", "zh-TW": "哈利路亞", "es": "Aleluya", "fr": "Alléluia",
        "pt": "Aleluia", "de": "Halleluja", "ru": "Аллилуйя", "id": "Haleluya", "tl": "Aleluya",
        "vi": "Ha-lê-lu-gia", "ko": "할렐루야", "ja": "ハレルヤ", "my": "ဟာလေလုယာ",
        "km": "ហាឡេលូយ៉ា", "lo": "ຮາເລລູຢາ", "hi": "हल्लिलूयाह", "arb_Arab": "هللويا",
        "swh_Latn": "Haleluya", "lug_Latn": "Alleluya", "ach": "Aleluya",
    },
    "alleluia": {
        "th": "ฮาเลลูยา", "zh": "哈利路亚", "zh-TW": "哈利路亞", "es": "Aleluya", "fr": "Alléluia",
        "pt": "Aleluia", "de": "Halleluja", "ru": "Аллилуйя", "id": "Haleluya", "tl": "Aleluya",
        "vi": "Ha-lê-lu-gia", "ko": "할렐루야", "ja": "ハレルヤ", "my": "ဟာလေလုယာ",
        "km": "ហាឡេលូយ៉ា", "lo": "ຮາເລລູຢາ", "hi": "हल्लिलूयाह", "arb_Arab": "هللويا",
        "swh_Latn": "Haleluya", "lug_Latn": "Alleluya", "ach": "Aleluya",
    },
    "praise the lord": {
        "th": "สรรเสริญพระเจ้า", "zh": "赞美主", "zh-TW": "讚美主", "es": "Alabado sea el Señor",
        "fr": "Louez le Seigneur", "pt": "Louvado seja o Senhor", "de": "Preist den Herrn",
        "ru": "Слава Господу", "id": "Puji Tuhan", "tl": "Purihin ang Panginoon", "vi": "Ngợi khen Chúa",
        "ko": "주님을 찬양합니다", "ja": "主を賛美します", "my": "ထာဝရဘုရားကို ချီးမွမ်းကြလော့",
        "km": "សរសើរតម្កើងព្រះអម្ចាស់", "lo": "ສັນລະເສີນພຣະເຈົ້າ", "hi": "प्रभु की स्तुति हो",
        "arb_Arab": "سبّحوا الرب", "swh_Latn": "Bwana asifiwe", "lug_Latn": "Mukama yeebazibwe",
        "ach": "Wupak Rwot",
    },
    "praise god": {
        "th": "สรรเสริญพระเจ้า", "zh": "赞美神", "zh-TW": "讚美神", "es": "Alabado sea Dios",
        "fr": "Louez Dieu", "pt": "Louvado seja Deus", "de": "Gelobt sei Gott", "ru": "Слава Богу",
        "id": "Puji Tuhan", "tl": "Purihin ang Diyos", "vi": "Ngợi khen Đức Chúa Trời",
        "ko": "하나님을 찬양합니다", "ja": "神を賛美します", "my": "ဘုရားသခင်ကို ချီးမွမ်းကြလော့",
        "km": "សរសើរតម្កើងព្រះជាម្ចាស់", "lo": "ສັນລະເສີນພຣະເຈົ້າ", "hi": "परमेश्वर की स्तुति हो",
        "arb_Arab": "المجد لله", "swh_Latn": "Mungu asifiwe", "lug_Latn": "Katonda yeebazibwe",
        "ach": "Wupak Lubanga",
    },
    "thank you jesus": {
        "th": "ขอบคุณพระเยซู", "zh": "感谢耶稣", "zh-TW": "感謝耶穌", "es": "Gracias Jesús",
        "fr": "Merci Jésus", "pt": "Obrigado Jesus", "de": "Danke Jesus", "ru": "Спасибо, Иисус",
        "id": "Terima kasih Yesus", "tl": "Salamat Hesus", "vi": "Cảm ơn Chúa Giê-xu",
        "ko": "예수님 감사합니다", "ja": "イエス様ありがとう", "my": "ကျေးဇူးတင်ပါတယ် ယေရှု",
        "km": "អរព្រះគុណព្រះយេស៊ូ", "lo": "ຂອບພຣະຄຸນພຣະເຍຊູ", "hi": "धन्यवाद यीशु",
        "arb_Arab": "شكراً يا يسوع", "swh_Latn": "Asante Yesu", "lug_Latn": "Webale Yesu",
        "ach": "Apwoyo Yecu",
    },
    "thank you lord": {
        "th": "ขอบคุณพระเจ้า", "zh": "感谢主", "zh-TW": "感謝主", "es": "Gracias Señor",
        "fr": "Merci Seigneur", "pt": "Obrigado Senhor", "de": "Danke Herr", "ru": "Спасибо, Господь",
        "id": "Terima kasih Tuhan", "tl": "Salamat Panginoon", "vi": "Cảm tạ Chúa",
        "ko": "주님 감사합니다", "ja": "主よ感謝します", "my": "ကျေးဇူးတင်ပါတယ် ကိုယ်တော်",
        "km": "អរព្រះគុណព្រះអម្ចាស់", "lo": "ຂອບພຣະຄຸນພຣະອົງ", "hi": "धन्यवाद प्रभु",
        "arb_Arab": "شكراً يا رب", "swh_Latn": "Asante Bwana", "lug_Latn": "Webale Mukama",
        "ach": "Apwoyo Rwot",
    },
    "let us pray": {
        "th": "ให้เราอธิษฐาน", "zh": "让我们祷告", "zh-TW": "讓我們禱告", "es": "Oremos",
        "fr": "Prions", "pt": "Vamos orar", "de": "Lasst uns beten", "ru": "Помолимся",
        "id": "Mari kita berdoa", "tl": "Manalangin tayo", "vi": "Chúng ta hãy cầu nguyện",
        "ko": "함께 기도합시다", "ja": "お祈りしましょう", "my": "ဆုတောင်းကြပါစို့",
        "km": "សូមយើងអធិស្ឋាន", "lo": "ໃຫ້ພວກເຮົາອະທິຖານ", "hi": "आइए प्रार्थना करें",
        "arb_Arab": "لنصلِّ", "swh_Latn": "Tuombe", "lug_Latn": "Tusabe", "ach": "Waleg",
    },
    "lets pray": {
        "th": "ให้เราอธิษฐาน", "zh": "让我们祷告", "zh-TW": "讓我們禱告", "es": "Oremos",
        "fr": "Prions", "pt": "Vamos orar", "de": "Lasst uns beten", "ru": "Помолимся",
        "id": "Mari kita berdoa", "tl": "Manalangin tayo", "vi": "Chúng ta hãy cầu nguyện",
        "ko": "함께 기도합시다", "ja": "お祈りしましょう", "my": "ဆုတောင်းကြပါစို့",
        "km": "សូមយើងអធិស្ឋាន", "lo": "ໃຫ້ພວກເຮົາອະທິຖານ", "hi": "आइए प्रार्थना करें",
        "arb_Arab": "لنصلِّ", "swh_Latn": "Tuombe", "lug_Latn": "Tusabe", "ach": "Waleg",
    },
    "god bless you": {
        "th": "ขอพระเจ้าอวยพรท่าน", "zh": "愿神祝福你", "zh-TW": "願神祝福你",
        "es": "Que Dios te bendiga", "fr": "Que Dieu vous bénisse", "pt": "Deus te abençoe",
        "de": "Gott segne euch", "ru": "Да благословит вас Бог", "id": "Tuhan memberkati Anda",
        "tl": "Pagpalain ka ng Diyos", "vi": "Nguyện Chúa ban phước cho bạn", "ko": "하나님의 축복이 있기를",
        "ja": "神の祝福がありますように", "my": "ဘုရားသခင် ကောင်းချီးပေးပါစေ",
        "km": "សូមព្រះជាម្ចាស់ប្រទានពរដល់អ្នក", "lo": "ຂໍພຣະເຈົ້າອວຍພອນທ່ານ",
        "hi": "परमेश्वर आपको आशीष दे", "arb_Arab": "الرب يباركك", "swh_Latn": "Mungu akubariki",
        "lug_Latn": "Katonda akuwe omukisa", "ach": "Lubanga omii gum",
    },
    "in jesus name amen": {
        "th": "ในพระนามพระเยซู อาเมน", "zh": "奉耶稣的名，阿们", "zh-TW": "奉耶穌的名，阿們",
        "es": "En el nombre de Jesús, amén", "fr": "Au nom de Jésus, amen", "pt": "Em nome de Jesus, amém",
        "de": "In Jesu Namen, Amen", "ru": "Во имя Иисуса, аминь", "id": "Dalam nama Yesus, amin",
        "tl": "Sa pangalan ni Hesus, amen", "vi": "Nhân danh Chúa Giê-xu, a-men",
        "ko": "예수님의 이름으로, 아멘", "ja": "イエス様の御名によって、アーメン",
        "my": "ယေရှုနာမ၌ အာမင်", "km": "នៅក្នុងព្រះនាមព្រះយេស៊ូ អាម៉ែន",
        "lo": "ໃນພຣະນາມພຣະເຍຊູ ອາແມນ", "hi": "यीशु के नाम में, आमीन",
        "arb_Arab": "باسم يسوع، آمين", "swh_Latn": "Katika jina la Yesu, amina",
        "lug_Latn": "Mu linnya lya Yesu, amiina", "ach": "I nying Yecu, amen",
    },
    "in jesus name we pray amen": {
        "th": "ในพระนามพระเยซูเราอธิษฐาน อาเมน", "zh": "奉耶稣的名祷告，阿们", "zh-TW": "奉耶穌的名禱告，阿們",
        "es": "Oramos en el nombre de Jesús, amén", "fr": "Nous prions au nom de Jésus, amen",
        "pt": "Oramos em nome de Jesus, amém", "de": "In Jesu Namen beten wir, Amen",
        "ru": "Во имя Иисуса молимся, аминь", "id": "Dalam nama Yesus kami berdoa, amin",
        "tl": "Sa pangalan ni Hesus kami nananalangin, amen",
        "vi": "Chúng con cầu nguyện nhân danh Chúa Giê-xu, a-men", "ko": "예수님의 이름으로 기도합니다, 아멘",
        "ja": "イエス様の御名によってお祈りします、アーメン", "my": "ယေရှုနာမ၌ ဆုတောင်းပါ၏ အာမင်",
        "km": "យើងអធិស្ឋានក្នុងព្រះនាមព្រះយេស៊ូ អាម៉ែន", "lo": "ພວກເຮົາອະທິຖານໃນພຣະນາມພຣະເຍຊູ ອາແມນ",
        "hi": "यीशु के नाम में हम प्रार्थना करते हैं, आमीन", "arb_Arab": "باسم يسوع نصلي، آمين",
        "swh_Latn": "Tunaomba katika jina la Yesu, amina",
        "lug_Latn": "Tusabye mu linnya lya Yesu, amiina", "ach": "Walego i nying Yecu, amen",
    },
    "god is good": {
        "th": "พระเจ้าทรงดี", "zh": "神是美善的", "zh-TW": "神是美善的", "es": "Dios es bueno",
        "fr": "Dieu est bon", "pt": "Deus é bom", "de": "Gott ist gut", "ru": "Бог благ",
        "id": "Tuhan itu baik", "tl": "Ang Diyos ay mabuti", "vi": "Đức Chúa Trời là tốt lành",
        "ko": "하나님은 선하십니다", "ja": "神は良いお方です", "my": "ဘုရားသခင်သည် ကောင်းမြတ်တော်မူ၏",
        "km": "ព្រះជាម្ចាស់ល្អប្រសើរ", "lo": "ພຣະເຈົ້າຊົງດີ", "hi": "परमेश्वर भला है",
        "arb_Arab": "الله صالح", "swh_Latn": "Mungu ni mwema", "lug_Latn": "Katonda mulungi",
        "ach": "Lubanga ber",
    },
    "glory to god": {
        "th": "ถวายพระเกียรติแด่พระเจ้า", "zh": "荣耀归于神", "zh-TW": "榮耀歸於神",
        "es": "Gloria a Dios", "fr": "Gloire à Dieu", "pt": "Glória a Deus", "de": "Ehre sei Gott",
        "ru": "Слава Богу", "id": "Kemuliaan bagi Tuhan", "tl": "Luwalhati sa Diyos",
        "vi": "Vinh hiển thuộc về Đức Chúa Trời", "ko": "하나님께 영광", "ja": "神に栄光あれ",
        "my": "ဘုရားသခင်အား ဘုန်းကြီးပါစေ", "km": "សិរីល្អចំពោះព្រះជាម្ចាស់",
        "lo": "ຂໍສະຫງ່າລາສີຈົ່ງມີແດ່ພຣະເຈົ້າ", "hi": "परमेश्वर की महिमा हो",
        "arb_Arab": "المجد لله", "swh_Latn": "Utukufu kwa Mungu", "lug_Latn": "Ekitiibwa kibeere eri Katonda",
        "ach": "Deyo obed bot Lubanga",
    },
    "good morning church": {
        "th": "สวัสดีตอนเช้าครับคริสตจักร", "zh": "教会早安", "zh-TW": "教會早安",
        "es": "Buenos días, iglesia", "fr": "Bonjour l'église", "pt": "Bom dia, igreja",
        "de": "Guten Morgen, Gemeinde", "ru": "Доброе утро, церковь", "id": "Selamat pagi, gereja",
        "tl": "Magandang umaga, simbahan", "vi": "Chào buổi sáng Hội Thánh", "ko": "좋은 아침입니다, 성도 여러분",
        "ja": "おはようございます、教会の皆さん", "hi": "सुप्रभात, कलीसिया", "swh_Latn": "Habari za asubuhi, kanisa",
        "lug_Latn": "Wasuze otya nno, ekkanisa", "ach": "Ibuto maber, kanica",
    },
    "open your bibles": {
        "th": "ขอเชิญเปิดพระคัมภีร์ของท่าน", "zh": "请打开你们的圣经", "zh-TW": "請打開你們的聖經",
        "es": "Abran sus Biblias", "fr": "Ouvrez vos Bibles", "pt": "Abram suas Bíblias",
        "de": "Schlagt eure Bibeln auf", "ru": "Откройте ваши Библии", "id": "Bukalah Alkitab Anda",
        "tl": "Buksan ang inyong mga Bibliya", "vi": "Xin mở Kinh Thánh của anh chị em",
        "ko": "성경을 펴시기 바랍니다", "ja": "聖書を開いてください", "hi": "अपनी बाइबल खोलें",
        "swh_Latn": "Fungueni Biblia zenu", "lug_Latn": "Mubikkule Bayibuli zammwe",
    },
}

FIX = {
    "th": [
        # Bible books and names (Thai Bible spelling)
        ["หนังสือประกอบพรรษา", "หนังสือปฐมกาล"],
        ["ยะซายา", "อิสยาห์"],
        ["เอเฟโซ", "เอเฟซัส"],
        ["ฟิลิปเปีย", "ฟีลิปปี"],
        ["มัดธาย", "มัทธิว"],
        ["ลูคา", "ลูกา"],
        ["โยฮัน", "ยอห์น"],
        ["อับราฮาม", "อับราฮัม"],
        ["นิโกรดมัส", "นิโคเดมัส"],                     # Nicodemus came out starting with an offensive word
        ["นิโกรเดมัส", "นิโคเดมัส"],
        ["นิโกร", "นิโคร"],                             # ...so that word never reaches the screen at all
        ["โกเลียต", "โกลิอัท"],
        # church terms (Thai Protestant usage)
        ["ชอร์ช", "คริสตจักร"],                         # "Good morning, church" came out as English in Thai letters
        ["เชิร์ช", "คริสตจักร"],
        ["เชอร์ช", "คริสตจักร"],
        ["อเมน", "อาเมน"],
        ["แกะหมา", "ลูกแกะ"],                          # Lamb of God came out as "sheepdog"
        ["เกียรติของพระเจ้า", "พระสิริของพระเจ้า"],        # glory of God
        ["เคารพพระเจ้า", "นมัสการพระเจ้า"],              # worship God
        ["จิตวิญญาณบริสุทธิ์", "พระวิญญาณบริสุทธิ์"],      # Holy Spirit
        ["วิญญาณศักดิ์สิทธิ์", "พระวิญญาณบริสุทธิ์"],        # Holy Spirit (literal/secular)
        ["อาณาจักรของพระเจ้า", "แผ่นดินของพระเจ้า"],        # Kingdom of God (Thai Bible)
        ["อาณาจักรพระเจ้า", "แผ่นดินของพระเจ้า"],
        ["อาณาจักรสวรรค์", "แผ่นดินสวรรค์"],               # Kingdom of Heaven
        ["คำพูดของพระเจ้า", "พระวจนะของพระเจ้า"],          # Word of God
        ["การล้างบาป", "พิธีบัพติศมา"],                   # Baptism (Protestant term)
        ["พิธีล้างบาป", "พิธีบัพติศมา"],
        ["ปฎิเสธ", "ปฏิเสธ"],                          # common misspelling
        # Thai places the translator leaves in English letters
        ["Chiang Mai", "เชียงใหม่"],
        ["Chiang Rai", "เชียงราย"],
        ["Bangkok", "กรุงเทพฯ"],
    ],
    "zh": [
        ["约翰书", "约翰福音"],
        ["哥利亚特", "歌利亚"],
        ["这话成为肉身", "道成了肉身"],
        ["神的话语", "神的话"],
    ],
    "zh-TW": [
        ["約翰書", "約翰福音"],
        ["哥利亞特", "歌利亞"],
        ["這話成為肉身", "道成了肉身"],
    ],
}


def phrase_key(text: str) -> str:
    """'In Jesus' name, amen!' -> 'in jesus name amen' (how EXACT is looked up)."""
    t = text.lower().replace("'", "").replace("’", "")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", t)).strip()


def church_glossary(mine: dict | None = None) -> dict:
    """The built-in words plus the operator's own (theirs applied last, so they win)."""
    mine = mine if isinstance(mine, dict) else {}
    fix = {k: [list(p) for p in v] for k, v in FIX.items()}
    theirs = mine.get("fix")
    for k, pairs in (theirs.items() if isinstance(theirs, dict) else ()):
        fix.setdefault(k, []).extend(fix_pairs(pairs))
    exact = dict(EXACT)
    if isinstance(mine.get("exact"), dict):
        exact.update(mine["exact"])
    hints = mine.get("hints")
    return dict(hints=hints if isinstance(hints, str) else "", fix=fix, exact=exact)


def fix_pairs(fixes) -> list:
    """One language's find -> replace fixes as [find, replace] pairs, whatever shape a hand-edited
    words file gave them: a list of pairs, or {find: replace}. Anything else is left out, so a slip
    in that file can never stop a translation."""
    if isinstance(fixes, dict):
        fixes = list(fixes.items())
    if not isinstance(fixes, (list, tuple)):
        return []
    return [[p[0], p[1]] for p in fixes
            if isinstance(p, (list, tuple)) and len(p) == 2
            and isinstance(p[0], str) and isinstance(p[1], str) and p[0]]


def fixes_for(glossary, tgt: str) -> list:
    """The fixes for one language out of a glossary, as clean pairs."""
    fix = glossary.get("fix") if isinstance(glossary, dict) else None
    return fix_pairs(fix.get(tgt)) if isinstance(fix, dict) else []
