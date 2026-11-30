"""Writes the full list of translation languages for the app and the browser version.

The translation model (NLLB-200) is one model that already knows all of these languages, so adding
one costs no extra download. The hand-picked languages in riah_translate/langs.py and
browser/langs.js stay first and keep their short codes; every other language the model knows is
added after them under its NLLB code. They are translation targets only (nothing is listened to
in them yet).

Run after changing NAMES:  python tools/make-langs.py
Writes riah_translate/more_langs.py and browser/more-langs.js (both generated, don't hand-edit).
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# NLLB code -> English name. All 202 codes in the model's tokenizer (facebook/nllb-200-distilled-600M).
NAMES = {
    "ace_Arab": "Acehnese (Arabic script)", "ace_Latn": "Acehnese", "acm_Arab": "Arabic (Iraqi)",
    "acq_Arab": "Arabic (Ta'izzi-Adeni)", "aeb_Arab": "Arabic (Tunisian)", "afr_Latn": "Afrikaans",
    "ajp_Arab": "Arabic (South Levantine)", "aka_Latn": "Akan", "amh_Ethi": "Amharic",
    "apc_Arab": "Arabic (North Levantine)", "arb_Arab": "Arabic", "ars_Arab": "Arabic (Najdi)",
    "ary_Arab": "Arabic (Moroccan)", "arz_Arab": "Arabic (Egyptian)", "asm_Beng": "Assamese",
    "ast_Latn": "Asturian", "awa_Deva": "Awadhi", "ayr_Latn": "Aymara", "azb_Arab": "Azerbaijani (South)",
    "azj_Latn": "Azerbaijani", "bak_Cyrl": "Bashkir", "bam_Latn": "Bambara", "ban_Latn": "Balinese",
    "bel_Cyrl": "Belarusian", "bem_Latn": "Bemba", "ben_Beng": "Bengali", "bho_Deva": "Bhojpuri",
    "bjn_Arab": "Banjar (Arabic script)", "bjn_Latn": "Banjar", "bod_Tibt": "Tibetan", "bos_Latn": "Bosnian",
    "bug_Latn": "Buginese", "bul_Cyrl": "Bulgarian", "cat_Latn": "Catalan", "ceb_Latn": "Cebuano",
    "ces_Latn": "Czech", "cjk_Latn": "Chokwe", "ckb_Arab": "Kurdish (Sorani)", "crh_Latn": "Crimean Tatar",
    "cym_Latn": "Welsh", "dan_Latn": "Danish", "deu_Latn": "German", "dik_Latn": "Dinka",
    "dyu_Latn": "Dyula", "dzo_Tibt": "Dzongkha", "ell_Grek": "Greek", "eng_Latn": "English",
    "epo_Latn": "Esperanto", "est_Latn": "Estonian", "eus_Latn": "Basque", "ewe_Latn": "Ewe",
    "fao_Latn": "Faroese", "pes_Arab": "Persian (Farsi)", "fij_Latn": "Fijian", "fin_Latn": "Finnish",
    "fon_Latn": "Fon", "fra_Latn": "French", "fur_Latn": "Friulian", "fuv_Latn": "Fulfulde (Nigerian)",
    "gla_Latn": "Scottish Gaelic", "gle_Latn": "Irish", "glg_Latn": "Galician", "grn_Latn": "Guarani",
    "guj_Gujr": "Gujarati", "hat_Latn": "Haitian Creole", "hau_Latn": "Hausa", "heb_Hebr": "Hebrew",
    "hin_Deva": "Hindi", "hne_Deva": "Chhattisgarhi", "hrv_Latn": "Croatian", "hun_Latn": "Hungarian",
    "hye_Armn": "Armenian", "ibo_Latn": "Igbo", "ilo_Latn": "Ilocano", "ind_Latn": "Indonesian",
    "isl_Latn": "Icelandic", "ita_Latn": "Italian", "jav_Latn": "Javanese", "jpn_Jpan": "Japanese",
    "kab_Latn": "Kabyle", "kac_Latn": "Jingpho (Kachin)", "kam_Latn": "Kamba", "kan_Knda": "Kannada",
    "kas_Arab": "Kashmiri (Arabic script)", "kas_Deva": "Kashmiri (Devanagari)", "kat_Geor": "Georgian",
    "knc_Arab": "Kanuri (Arabic script)", "knc_Latn": "Kanuri", "kaz_Cyrl": "Kazakh", "kbp_Latn": "Kabiyè",
    "kea_Latn": "Cape Verdean Creole", "khm_Khmr": "Khmer", "kik_Latn": "Kikuyu", "kin_Latn": "Kinyarwanda",
    "kir_Cyrl": "Kyrgyz", "kmb_Latn": "Kimbundu", "kon_Latn": "Kikongo", "kor_Hang": "Korean",
    "kmr_Latn": "Kurdish (Kurmanji)", "lao_Laoo": "Lao", "lvs_Latn": "Latvian", "lij_Latn": "Ligurian",
    "lim_Latn": "Limburgish", "lin_Latn": "Lingala", "lit_Latn": "Lithuanian", "lmo_Latn": "Lombard",
    "ltg_Latn": "Latgalian", "ltz_Latn": "Luxembourgish", "lua_Latn": "Luba-Kasai", "lug_Latn": "Luganda",
    "luo_Latn": "Luo (Dholuo)", "lus_Latn": "Mizo", "mag_Deva": "Magahi", "mai_Deva": "Maithili",
    "mal_Mlym": "Malayalam", "mar_Deva": "Marathi", "min_Latn": "Minangkabau", "mkd_Cyrl": "Macedonian",
    "plt_Latn": "Malagasy", "mlt_Latn": "Maltese", "mni_Beng": "Manipuri (Meitei)", "khk_Cyrl": "Mongolian",
    "mos_Latn": "Mossi", "mri_Latn": "Maori", "zsm_Latn": "Malay", "mya_Mymr": "Burmese",
    "nld_Latn": "Dutch", "nno_Latn": "Norwegian (Nynorsk)", "nob_Latn": "Norwegian (Bokmål)",
    "npi_Deva": "Nepali", "nso_Latn": "Northern Sotho", "nus_Latn": "Nuer", "nya_Latn": "Chichewa (Nyanja)",
    "oci_Latn": "Occitan", "gaz_Latn": "Oromo", "ory_Orya": "Odia", "pag_Latn": "Pangasinan",
    "pan_Guru": "Punjabi", "pap_Latn": "Papiamento", "pol_Latn": "Polish", "por_Latn": "Portuguese",
    "prs_Arab": "Dari", "pbt_Arab": "Pashto", "quy_Latn": "Quechua", "ron_Latn": "Romanian",
    "run_Latn": "Kirundi", "rus_Cyrl": "Russian", "sag_Latn": "Sango", "san_Deva": "Sanskrit",
    "sat_Beng": "Santali", "scn_Latn": "Sicilian", "shn_Mymr": "Shan", "sin_Sinh": "Sinhala",
    "slk_Latn": "Slovak", "slv_Latn": "Slovenian", "smo_Latn": "Samoan", "sna_Latn": "Shona",
    "snd_Arab": "Sindhi", "som_Latn": "Somali", "sot_Latn": "Sesotho", "spa_Latn": "Spanish",
    "als_Latn": "Albanian", "srd_Latn": "Sardinian", "srp_Cyrl": "Serbian", "ssw_Latn": "Swati",
    "sun_Latn": "Sundanese", "swe_Latn": "Swedish", "swh_Latn": "Swahili", "szl_Latn": "Silesian",
    "tam_Taml": "Tamil", "tat_Cyrl": "Tatar", "tel_Telu": "Telugu", "tgk_Cyrl": "Tajik",
    "tgl_Latn": "Tagalog", "tha_Thai": "Thai", "tir_Ethi": "Tigrinya", "taq_Latn": "Tamasheq",
    "taq_Tfng": "Tamasheq (Tifinagh)", "tpi_Latn": "Tok Pisin", "tsn_Latn": "Setswana", "tso_Latn": "Tsonga",
    "tuk_Latn": "Turkmen", "tum_Latn": "Tumbuka", "tur_Latn": "Turkish", "twi_Latn": "Twi",
    "tzm_Tfng": "Tamazight (Central Atlas)", "uig_Arab": "Uyghur", "ukr_Cyrl": "Ukrainian",
    "umb_Latn": "Umbundu", "urd_Arab": "Urdu", "uzn_Latn": "Uzbek", "vec_Latn": "Venetian",
    "vie_Latn": "Vietnamese", "war_Latn": "Waray", "wol_Latn": "Wolof", "xho_Latn": "Xhosa",
    "ydd_Hebr": "Yiddish", "yor_Latn": "Yoruba", "yue_Hant": "Cantonese", "zho_Hans": "Chinese (Simplified)",
    "zho_Hant": "Chinese (Traditional)", "zul_Latn": "Zulu",
}

# Scripts written without spaces between words (changes how a long line is measured and cut).
UNSPACED_SCRIPTS = {"Thai", "Laoo", "Khmr", "Mymr", "Jpan", "Hans", "Hant", "Tibt"}

# The hand-picked list's NLLB codes (riah_translate/langs.py); those keep their short codes.
PICKED = {"eng_Latn", "tha_Thai", "zho_Hans", "zho_Hant", "mya_Mymr", "shn_Mymr", "lao_Laoo", "khm_Khmr",
          "vie_Latn", "kor_Hang", "jpn_Jpan", "ind_Latn", "tgl_Latn", "hin_Deva", "spa_Latn", "fra_Latn",
          "deu_Latn", "por_Latn", "rus_Cyrl"}


def more():
    assert len(NAMES) == 202, len(NAMES)
    out = {}
    for code, name in sorted(NAMES.items(), key=lambda kv: kv[1].lower()):
        if code in PICKED:
            continue
        out[code] = dict(name=name, native=name, whisper=None, nllb=code,
                         spaced=code.split("_")[1] not in UNSPACED_SCRIPTS)
    return out


def main():
    m = more()
    head = "Generated by tools/make-langs.py; don't hand-edit."
    py = [f'"""Every other language the translation model knows. {head}"""', "", "MORE_LANGS = {"]
    for k, v in m.items():
        py.append(f'    {json.dumps(k)}: dict(name={json.dumps(v["name"], ensure_ascii=False)}, '
                  f'native={json.dumps(v["native"], ensure_ascii=False)}, whisper=None, '
                  f'nllb={json.dumps(v["nllb"])}, spaced={v["spaced"]}),')
    py.append("}")
    with open(os.path.join(ROOT, "riah_translate", "more_langs.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(py) + "\n")
    js = [f"// Every other language the translation model knows. {head}", "", "export const MORE_LANGS = {"]
    for k, v in m.items():
        js.append(f'  {json.dumps(k)}: {{ name: {json.dumps(v["name"], ensure_ascii=False)}, '
                  f'native: {json.dumps(v["native"], ensure_ascii=False)}, whisper: null, '
                  f'nllb: {json.dumps(v["nllb"])}, spaced: {"true" if v["spaced"] else "false"} }},')
    js.append("};")
    with open(os.path.join(ROOT, "browser", "more-langs.js"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(js) + "\n")
    print(f"{len(m)} more languages written ({len(m) + len(PICKED)} in all)")


if __name__ == "__main__":
    main()
