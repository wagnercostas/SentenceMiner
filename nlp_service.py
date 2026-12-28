import asyncio
import re
from collections import OrderedDict
from typing import Optional
from urllib.parse import quote

import httpx
import nltk
from bs4 import BeautifulSoup
from deep_translator import GoogleTranslator, MyMemoryTranslator
from nltk.corpus import wordnet
from nltk.stem import WordNetLemmatizer

REVERSO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://context.reverso.net/traducao/",
}

_lemmatizer = WordNetLemmatizer()
_nltk_initialized = False
_SHARED_HTTP_CLIENT: httpx.AsyncClient | None = None


def get_shared_http_client() -> httpx.AsyncClient:
    """Return a shared pooled httpx.AsyncClient for dictionary/example lookups."""
    global _SHARED_HTTP_CLIENT
    if _SHARED_HTTP_CLIENT is None or _SHARED_HTTP_CLIENT.is_closed:
        _SHARED_HTTP_CLIENT = httpx.AsyncClient(
            timeout=httpx.Timeout(8.0, connect=4.0),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
    return _SHARED_HTTP_CLIENT


async def close_shared_http_client() -> None:
    global _SHARED_HTTP_CLIENT
    if _SHARED_HTTP_CLIENT is not None and not _SHARED_HTTP_CLIENT.is_closed:
        await _SHARED_HTTP_CLIENT.aclose()
        _SHARED_HTTP_CLIENT = None


def ensure_nltk_resources() -> None:
    global _nltk_initialized
    if _nltk_initialized:
        return

    resources = [
        ("corpora/wordnet", "wordnet"),
        ("corpora/omw-1.4", "omw-1.4"),
        ("taggers/averaged_perceptron_tagger_eng", "averaged_perceptron_tagger_eng"),
    ]
    for resource_path, download_name in resources:
        try:
            nltk.data.find(resource_path)
        except LookupError:
            try:
                nltk.download(download_name, quiet=True)
            except Exception:
                pass
    _nltk_initialized = True


def _penn_to_wordnet_pos(tag: str) -> str:
    if tag.startswith("J"):
        return wordnet.ADJ
    if tag.startswith("V"):
        return wordnet.VERB
    if tag.startswith("R"):
        return wordnet.ADV
    return wordnet.NOUN


REVERSO_LANG_SLUGS: dict[str, str] = {
    "en": "ingles",
    "es": "espanhol",
    "fr": "frances",
    "de": "alemao",
    "it": "italiano",
    "ru": "russo",
    "nl": "holandes",
    "pl": "polones",
    "ja": "japones",
    "zh": "chines",
    "ko": "coreano",
    "pt": "portugues",
    "tr": "turco",
    "ar": "arabe",
}

TATOEBA_LANG_CODES: dict[str, str] = {
    "en": "eng",
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "it": "ita",
    "ru": "rus",
    "ko": "kor",
    "nl": "nld",
    "pl": "pol",
    "ja": "jpn",
    "zh": "cmn",
    "pt": "por",
    "tr": "tur",
    "ar": "ara",
}

MYMEMORY_LOCALES: dict[str, str] = {
    "en": "en-US",
    "es": "es-ES",
    "fr": "fr-FR",
    "de": "de-DE",
    "it": "it-IT",
    "ru": "ru-RU",
    "ko": "ko-KR",
    "nl": "nl-NL",
    "pl": "pl-PL",
    "ja": "ja-JP",
    "zh": "zh-CN",
    "pt": "pt-BR",
    "tr": "tr-TR",
}

DICTIONARY_API_LANGS: set[str] = {"en", "es", "fr", "de", "it", "ru", "ko", "ja", "pt", "tr", "ar"}


def normalize_lang_code(lang: Optional[str]) -> str:
    clean = (lang or "en").strip().lower().split("-")[0]
    return clean if clean and clean.isalpha() else "en"


_ES_IRREGULAR_LEMMAS: dict[str, str] = {
    "soy": "ser", "eres": "ser", "es": "ser", "somos": "ser", "sois": "ser", "son": "ser",
    "era": "ser", "eras": "ser", "éramos": "ser", "eran": "ser", "fui": "ser", "fue": "ser", "fueron": "ser",
    "estoy": "estar", "estás": "estar", "está": "estar", "estamos": "estar", "están": "estar",
    "estaba": "estar", "estuvo": "estar", "estuvieron": "estar",
    "tengo": "tener", "tienes": "tener", "tiene": "tener", "tenemos": "tener", "tienen": "tener", "tuvo": "tener",
    "voy": "ir", "vas": "ir", "va": "ir", "vamos": "ir", "van": "ir", "iba": "ir",
    "hago": "hacer", "haces": "hacer", "hace": "hacer", "hacemos": "hacer", "hacen": "hacer", "hizo": "hacer",
    "puedo": "poder", "puedes": "poder", "puede": "poder", "podemos": "poder", "pueden": "poder", "pudo": "poder",
    "quiero": "querer", "quieres": "querer", "quiere": "querer", "queremos": "querer", "quieren": "querer",
    "digo": "decir", "dices": "decir", "dice": "decir", "dicen": "decir", "dijo": "decir",
    "vengo": "venir", "vienes": "venir", "viene": "venir", "vienen": "venir", "vino": "venir",
    "sé": "saber", "sabes": "saber", "sabe": "saber", "saben": "saber", "supo": "saber",
}


def _lemmatize_spanish(lower_word: str) -> str:
    if lower_word in _ES_IRREGULAR_LEMMAS:
        return _ES_IRREGULAR_LEMMAS[lower_word]
    if len(lower_word) <= 3:
        return lower_word
    # Common gerunds / participles / regular verb endings
    if lower_word.endswith("ando") and len(lower_word) > 5:
        return lower_word[:-4] + "ar"
    if lower_word.endswith("iendo") and len(lower_word) > 6:
        return lower_word[:-5] + "er"
    if lower_word.endswith(("aron", "aste", "amos", "aban", "abas", "aba")) and len(lower_word) > 5:
        stem = re.sub(r"(?:aron|aste|amos|aban|abas|aba)$", "", lower_word)
        if len(stem) >= 2:
            return stem + "ar"
    if (lower_word.endswith(("ieron", "iste", "emos", "imos")) and len(lower_word) > 6):
        if lower_word.endswith("emos"):
            return lower_word[:-4] + "er"
        if lower_word.endswith("imos"):
            return lower_word[:-4] + "ir"
        return re.sub(r"(?:ieron|iste)$", "", lower_word) + "er"
    # Future / conditional (e.g. sorprenderá -> sorprender, hablaría -> hablar)
    for fut_suf, rep_suf in (
        ("arán", "ar"), ("erán", "er"), ("irán", "ir"),
        ("arás", "ar"), ("erás", "er"), ("irás", "ir"),
        ("arían", "ar"), ("erían", "er"), ("irían", "ir"),
        ("aría", "ar"), ("ería", "er"), ("iría", "ir"),
        ("ará", "ar"), ("erá", "er"), ("irá", "ir"),
        ("aré", "ar"), ("eré", "er"), ("iré", "ir"),
    ):
        if lower_word.endswith(fut_suf) and len(lower_word) > len(fut_suf) + 2:
            return lower_word[: -len(fut_suf)] + rep_suf
    # Plurals: -ces -> -z (e.g. veces -> vez, luces -> luz), -es -> '', -s -> ''
    if lower_word.endswith("ces") and len(lower_word) > 4:
        return lower_word[:-3] + "z"
    if lower_word.endswith(("ciones", "siones")) and len(lower_word) > 7:
        return lower_word[:-2].replace("ciones", "ción").replace("siones", "sión")
    if lower_word.endswith(("ores", "oras", "ales", "ares", "ades", "udes", "eses")) and len(lower_word) > 5:
        return lower_word[:-2]
    if lower_word.endswith("s") and not lower_word.endswith(("ss", "us", "is")) and len(lower_word) > 4:
        return lower_word[:-1]
    return lower_word


_FR_IRREGULARS = {
    "suis": "être", "es": "être", "est": "être", "sommes": "être", "êtes": "être", "sont": "être",
    "étais": "être", "était": "être", "étions": "être", "étaient": "être", "été": "être",
    "ai": "avoir", "as": "avoir", "avons": "avoir", "avez": "avoir", "ont": "avoir", "eu": "avoir",
    "vais": "aller", "vas": "aller", "va": "aller", "allons": "aller", "allez": "aller", "vont": "aller",
    "fais": "faire", "fait": "faire", "faisons": "faire", "faites": "faire", "font": "faire",
    "peux": "pouvoir", "peut": "pouvoir", "pouvons": "pouvoir", "pouvez": "pouvoir", "peuvent": "pouvoir",
    "veux": "vouloir", "veut": "vouloir", "voulons": "vouloir", "voulez": "vouloir", "veulent": "vouloir",
    "chevaux": "cheval", "travaux": "travail", "journaux": "journal", "yeux": "œil",
}

_DE_IRREGULARS = {
    "bin": "sein", "bist": "sein", "ist": "sein", "sind": "sein", "seid": "sein",
    "war": "sein", "waren": "sein", "gewesen": "sein",
    "habe": "haben", "hast": "haben", "hat": "haben", "haben": "haben", "habt": "haben",
    "hatte": "haben", "hatten": "haben", "gehabt": "haben",
    "ging": "gehen", "gingen": "gehen", "gegangen": "gehen", "geht": "gehen",
    "spricht": "sprechen", "sprach": "sprechen", "sprachen": "sprechen", "gesprochen": "sprechen",
    "häuser": "haus", "männer": "mann", "bücher": "buch", "kinder": "kind",
    "frauen": "frau", "wörter": "wort", "städte": "stadt", "hände": "hand",
}


def _lemmatize_french(lower_word: str) -> str:
    if lower_word in _FR_IRREGULARS:
        return _FR_IRREGULARS[lower_word]
    if len(lower_word) <= 3:
        return lower_word
    for suf, rep in (
        ("issaient", "ir"), ("issons", "ir"), ("issez", "ir"), ("issent", "ir"), ("issant", "ir"),
        ("eraient", "er"), ("aient", "er"), ("ions", "er"), ("iez", "er"), ("ons", "er"), ("ez", "er"), ("ent", "er"),
        ("eaux", "eau"), ("aux", "al"),
    ):
        if len(lower_word) > len(suf) + 2 and lower_word.endswith(suf):
            return lower_word[: -len(suf)] + rep
    if len(lower_word) > 4 and lower_word.endswith(("s", "x")) and not lower_word.endswith(("ss", "us", "is", "os")):
        return lower_word[:-1]
    return lower_word


def _lemmatize_german(lower_word: str) -> str:
    if lower_word in _DE_IRREGULARS:
        return _DE_IRREGULARS[lower_word]
    if len(lower_word) <= 3:
        return lower_word
    if lower_word.startswith("ge") and len(lower_word) >= 6:
        stem = lower_word[2:]
        if stem.endswith("en") and len(stem) > 3:
            return stem
        if stem.endswith("t") and len(stem) > 3:
            return stem[:-1] + "en"
    for suf in ("test", "ten", "tet", "st", "en", "er", "es", "e", "s"):
        if len(lower_word) > len(suf) + 2 and lower_word.endswith(suf):
            if suf in ("en", "er", "es", "e", "s"):
                return lower_word[: -len(suf)]
            return lower_word[: -len(suf)] + "en"
    return lower_word


def get_lemma(term: str, source_lang: str = "en") -> str:
    clean = " ".join(term.strip().split())
    if not clean:
        return ""

    # Multi-word expressions stay as the cleaned expression itself
    if len(clean.split()) > 1:
        return clean

    lang = normalize_lang_code(source_lang)
    word = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", clean, flags=re.UNICODE)
    if not word:
        return clean

    lower_word = word.lower()
    if lang == "es":
        return _lemmatize_spanish(lower_word)
    if lang == "fr":
        return _lemmatize_french(lower_word)
    if lang == "de":
        return _lemmatize_german(lower_word)
    if lang in ("it", "pt") and len(lower_word) > 4 and lower_word.endswith("s") and not lower_word.endswith("ss"):
        return lower_word[:-1]
    if lang != "en":
        return lower_word

    ensure_nltk_resources()

    try:
        tagged = nltk.pos_tag([lower_word])
        wn_pos = _penn_to_wordnet_pos(tagged[0][1]) if tagged else wordnet.NOUN
        lemma = _lemmatizer.lemmatize(lower_word, wn_pos)

        # Isolated single words are sometimes tagged as NN/JJ when they are inflected verbs
        if lemma == lower_word and wn_pos != wordnet.VERB:
            verb_lemma = _lemmatizer.lemmatize(lower_word, wordnet.VERB)
            if verb_lemma != lower_word:
                return verb_lemma
        return lemma
    except Exception:
        try:
            noun_lemma = _lemmatizer.lemmatize(lower_word, wordnet.NOUN)
            if noun_lemma != lower_word:
                return noun_lemma
            return _lemmatizer.lemmatize(lower_word, wordnet.VERB)
        except Exception:
            return lower_word


def fast_lemma_variants(word: str) -> set[str]:
    """Return lowercase word plus fast WordNet lemma variants (noun/verb/adj/adv)."""
    cleaned = re.sub(r"^[^a-zA-Z]+|[^a-zA-Z]+$", "", (word or "").strip()).lower()
    if not cleaned or not cleaned.isalpha():
        return set()

    variants = {cleaned}
    ensure_nltk_resources()
    for pos in ("n", "v", "a", "r"):
        try:
            lem = _lemmatizer.lemmatize(cleaned, pos)
            if lem and lem.isalpha():
                variants.add(lem.lower())
        except Exception:
            break
    return variants


def translate_to_pt(text: str, source_lang: str = "en") -> str:
    clean = text.strip()
    if not clean:
        return ""
    lang = normalize_lang_code(source_lang)
    if lang == "pt":
        return clean
    gt_src = "zh-CN" if lang == "zh" else lang
    try:
        translated = GoogleTranslator(source=gt_src or "auto", target="pt").translate(clean)
        if translated and translated.strip():
            return translated.strip()
    except Exception:
        pass
    if gt_src != "auto":
        try:
            translated = GoogleTranslator(source="auto", target="pt").translate(clean)
            if translated and translated.strip():
                return translated.strip()
        except Exception:
            pass
    try:
        mm_src = MYMEMORY_LOCALES.get(lang, "en-US")
        fallback = MyMemoryTranslator(source=mm_src, target="pt-BR").translate(clean)
        if fallback and fallback.strip():
            return fallback.strip()
    except Exception:
        pass
    return ""


_NATIVE_WIKTIONARY_LANG_MARKERS = {
    "es": ("español",),
    "fr": ("français",),
    "de": ("deutsch",),
    "it": ("italiano",),
    "ru": ("русский",),
    "ko": ("한국어",),
    "nl": ("nederlands",),
    "pl": ("polski",),
    "ja": ("日本語",),
    "zh": ("中文", "汉语"),
    "pt": ("português",),
}

_SKIP_HEADING_RE = re.compile(
    r"^(?:etimolog|étymolog|etymolog|herkunft|pronunciaci|prononciat|aussprache|"
    r"sin[oó]nim|synonym|ant[oó]nim|antonym|traducci|traduct|übersetz|"
    r"v[eé]ase|voir\s+aussi|siehe\s+auch|referenc|r[eé]f[eé]renc|einzelnachweis|"
    r"conjugaci|conjugais|konjugat|informaci[oó]n\s+adicional|locucion|derivad|"
    r"grammatik|silbentrennung|anagram|hom[oó]fon)",
    re.I,
)

_POS_HEADING_RE = re.compile(
    r"(?:sustantivo|verbo|adjetivo|adverbio|pronombre|preposici[oó]n|conjunci[oó]n|interjecci[oó]n|"
    r"forma\s+verbal|nom\b|verbe|adjectif|adverbe|pronom|pr[eé]position|conjonction|"
    r"substantiv|verb\b|adjektiv|adverb\b|sostantivo|verbo|aggettivo|avverbio|"
    r"bedeutungen|значение|명사|동사|형용사)",
    re.I,
)


def _extract_native_wiktionary_def(extract: str, term_q: str, lang: str) -> str:
    if not extract:
        return ""
    lines = extract.splitlines()
    lang_markers = _NATIVE_WIKTIONARY_LANG_MARKERS.get(lang, ())
    in_target_lang = not lang_markers
    in_pos_section = False
    skip_section = False
    current_pos = ""
    low_term = term_q.strip().lower()

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            continue

        heading_match = re.match(r"^(={2,5})\s*(.+?)\s*\1$", stripped)
        if heading_match:
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            heading_low = heading_text.lower()

            if level == 2:
                if lang_markers:
                    in_target_lang = any(m in heading_low for m in lang_markers)
                else:
                    in_target_lang = True
                in_pos_section = False
                skip_section = False
                current_pos = ""
                continue

            if not in_target_lang:
                continue

            if _SKIP_HEADING_RE.search(heading_low):
                skip_section = True
                in_pos_section = False
                continue

            if _POS_HEADING_RE.search(heading_low):
                skip_section = False
                in_pos_section = True
                current_pos = re.sub(r"\s*\([^)]*\)", "", heading_text).strip()
                continue

            # Other subheading inside target language
            skip_section = False
            continue

        if not in_target_lang or skip_section or not in_pos_section:
            continue

        clean_line = " ".join(stripped.split())
        # Skip bare sense numbers like "1", "2", "1 Geometría", "[1]"
        if re.fullmatch(r"(?:\[\d+\]|\d+[\.\)]?(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){0,2})", clean_line):
            continue
        # Skip headword/IPA/morphology header lines (e.g. "limpieza ¦ plural: limpiezas", "parler \paʁ.le\...")
        if "¦" in clean_line or "\\" in clean_line or re.match(r"^(?:Uso|Sinónimos|Relacionado|Ámbito|Ejemplo)\s*:", clean_line, re.I):
            continue
        if clean_line.lower().startswith(low_term) and ("plural:" in clean_line.lower() or "groupe" in clean_line.lower() or "/" in clean_line):
            continue

        # Strip leading "[1] " or "1. "
        clean_line = re.sub(r"^(?:\[\d+\]|\d+[\.\)])\s*", "", clean_line).strip()
        if len(clean_line) < 6:
            continue
        if current_pos:
            return f"({current_pos}) {clean_line[:240]}"
        return clean_line[:240]

    return ""


async def _fetch_native_mediawiki_definition(term_q: str, lang: str, headers: dict) -> str:
    url = (
        f"https://{lang}.wiktionary.org/w/api.php"
        f"?action=query&prop=extracts&explaintext=1&titles={quote(term_q)}&format=json"
    )
    try:
        client = get_shared_http_client()
        resp = await client.get(url, headers=headers, timeout=6.0)
        if resp.status_code != 200:
            return ""
        data = resp.json()
        pages = ((data or {}).get("query") or {}).get("pages") or {}
        for page in pages.values():
            if not isinstance(page, dict):
                continue
            extract = str(page.get("extract") or "").strip()
            if not extract:
                continue
            parsed = _extract_native_wiktionary_def(extract, term_q, lang)
            if parsed:
                return parsed
    except Exception:
        return ""
    return ""


async def fetch_wiktionary_definition(query: str, source_lang: str = "en") -> str:
    clean = query.strip()
    if not clean:
        return ""
    lang = normalize_lang_code(source_lang)
    candidates = [clean]
    if clean.lower() != clean:
        candidates.append(clean.lower())

    headers = {
        "User-Agent": "SentenceMiner/1.2 (local desktop study app)",
        "Accept": "application/json",
    }

    # For non-English languages, ONLY use native {lang}.wiktionary.org so definitions
    # are in the target language itself (never English glosses from en.wiktionary.org).
    if lang != "en":
        for term_q in candidates:
            mw_def = await _fetch_native_mediawiki_definition(term_q, lang, headers)
            if mw_def:
                return mw_def
        return ""

    client = get_shared_http_client()
    for term_q in candidates:
        url = f"https://en.wiktionary.org/api/rest_v1/page/definition/{quote(term_q)}"
        try:
            resp = await client.get(url, headers=headers, timeout=6.0)
            if resp.status_code != 200:
                continue
            data = resp.json()
            if not isinstance(data, dict):
                continue
            sections = data.get("en")
            if not isinstance(sections, list):
                continue
            for sec in sections:
                if not isinstance(sec, dict):
                    continue
                pos = str(sec.get("partOfSpeech") or "").strip()
                for def_item in sec.get("definitions") or []:
                    if not isinstance(def_item, dict):
                        continue
                    raw_html = str(def_item.get("definition") or "").strip()
                    if not raw_html:
                        continue
                    def_text = " ".join(
                        BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True).split()
                    )
                    if def_text:
                        if pos and not def_text.startswith("("):
                            return f"({pos}) {def_text}"
                        return def_text
        except Exception:
            continue
    return ""


async def fetch_dictionary_info(query: str, source_lang: str = "en") -> tuple[str, str]:
    clean = query.strip()
    if not clean:
        return "", ""
    lang = normalize_lang_code(source_lang)

    ipa = ""
    definition = ""

    if lang in DICTIONARY_API_LANGS:
        url = f"https://api.dictionaryapi.dev/api/v2/entries/{lang}/{quote(clean)}"
        try:
            client = get_shared_http_client()
            response = await client.get(
                url,
                headers={"User-Agent": REVERSO_HEADERS["User-Agent"], "Accept": "application/json"},
                timeout=6.0,
            )
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, list) and data:
                    for entry in data:
                        if not isinstance(entry, dict):
                            continue
                        if not ipa:
                            direct_phonetic = str(entry.get("phonetic") or "").strip()
                            if direct_phonetic:
                                ipa = direct_phonetic
                            else:
                                for ph in entry.get("phonetics") or []:
                                    if isinstance(ph, dict):
                                        ph_text = str(ph.get("text") or "").strip()
                                        if ph_text:
                                            ipa = ph_text
                                            break
                        if not definition:
                            for meaning in entry.get("meanings") or []:
                                if not isinstance(meaning, dict):
                                    continue
                                pos = str(meaning.get("partOfSpeech") or "").strip()
                                for def_item in meaning.get("definitions") or []:
                                    if isinstance(def_item, dict):
                                        def_text = str(def_item.get("definition") or "").strip()
                                        if def_text:
                                            if pos and not def_text.startswith("("):
                                                definition = f"({pos}) {def_text}"
                                            else:
                                                definition = def_text
                                            break
                                if definition:
                                    break
                        if ipa and definition:
                            break
        except Exception:
            pass

    if not definition:
        definition = await fetch_wiktionary_definition(clean, source_lang=lang)

    if not definition and len(clean.split()) == 1:
        lemma = await asyncio.to_thread(get_lemma, clean, lang)
        if lemma and lemma.lower() != clean.lower():
            if not definition and lang in DICTIONARY_API_LANGS:
                try:
                    client = get_shared_http_client()
                    resp = await client.get(
                        f"https://api.dictionaryapi.dev/api/v2/entries/{lang}/{quote(lemma)}",
                        headers={"User-Agent": REVERSO_HEADERS["User-Agent"], "Accept": "application/json"},
                        timeout=6.0,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, list):
                            for entry in data:
                                for meaning in (entry.get("meanings") or []) if isinstance(entry, dict) else []:
                                    pos = str(meaning.get("partOfSpeech") or "").strip()
                                    for d_item in meaning.get("definitions") or []:
                                        d_txt = str(d_item.get("definition") or "").strip() if isinstance(d_item, dict) else ""
                                        if d_txt:
                                            definition = f"({pos}) {d_txt}" if pos and not d_txt.startswith("(") else d_txt
                                            break
                                    if definition:
                                        break
                                if definition:
                                    break
                except Exception:
                    pass
            if not definition:
                definition = await fetch_wiktionary_definition(lemma, source_lang=lang)

    return ipa, definition


async def fetch_reverso_examples(
    term: str, limit: int = 5, source_lang: str = "en"
) -> list[dict]:
    clean_term = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", term.strip(), flags=re.UNICODE).strip()
    if not clean_term:
        return []
    lang = normalize_lang_code(source_lang)
    slug = REVERSO_LANG_SLUGS.get(lang)
    if not slug or lang == "pt":
        return []

    candidates = [clean_term]
    if clean_term.lower() != clean_term:
        candidates.append(clean_term.lower())

    examples: list[dict] = []
    seen: set[str] = set()

    client = get_shared_http_client()
    for q_term in candidates:
        url = f"https://context.reverso.net/traducao/{slug}-portugues/{quote(q_term)}"
        try:
            response = await client.get(url, headers=REVERSO_HEADERS, timeout=8.0)
            if response.status_code != 200:
                continue
            soup = BeautifulSoup(response.text, "html.parser")
        except Exception:
            continue

        for block in soup.select(".example"):
            src_el = block.select_one(".src .text")
            trg_el = block.select_one(".trg .text")
            if not src_el or not trg_el:
                continue

            en_text = " ".join(src_el.get_text(" ", strip=True).split())
            pt_text = " ".join(trg_el.get_text(" ", strip=True).split())
            if not en_text or not pt_text:
                continue

            key = en_text.lower()
            if key in seen:
                continue
            seen.add(key)
            examples.append({"en": en_text, "pt": pt_text})
            if len(examples) >= limit:
                return examples

        if examples:
            return examples

    return examples


async def fetch_tatoeba_examples(
    term: str, limit: int = 5, source_lang: str = "en"
) -> list[dict]:
    clean_term = term.strip()
    if not clean_term:
        return []
    lang = normalize_lang_code(source_lang)
    tat_from = TATOEBA_LANG_CODES.get(lang, "eng")

    url = (
        "https://tatoeba.org/pt-br/api_v0/search"
        f"?from={tat_from}&to=por&query={quote(clean_term)}"
    )
    headers = {
        "User-Agent": "SentenceMiner/1.0 (https://github.com/sentence-miner; language-learning-desktop-app)",
        "Accept": "application/json",
    }
    try:
        client = get_shared_http_client()
        response = await client.get(url, headers=headers, timeout=8.0)
        if response.status_code != 200:
            return []
        data = response.json()
    except Exception:
        return []

    examples: list[dict] = []
    seen: set[str] = set()

    for entry in data.get("results", []):
        en_text = " ".join(str(entry.get("text", "")).split())
        if not en_text:
            continue

        pt_text = ""
        translations_groups = entry.get("translations") or []
        for group in translations_groups:
            if isinstance(group, list):
                for tr in group:
                    if isinstance(tr, dict) and tr.get("text"):
                        if tr.get("lang") == "por" or not pt_text:
                            pt_text = " ".join(str(tr["text"]).split())
                            if tr.get("lang") == "por":
                                break
            elif isinstance(group, dict) and group.get("text"):
                pt_text = " ".join(str(group["text"]).split())
            if pt_text:
                break

        if not pt_text:
            continue

        key = en_text.lower()
        if key in seen:
            continue
        seen.add(key)
        examples.append({"en": en_text, "pt": pt_text})
        if len(examples) >= limit:
            break

    return examples


_PHRASAL_PARTICLES = {
    "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with",
    "from", "up", "down", "out", "off", "over", "under", "away", "back",
    "into", "onto", "about", "around", "through", "along", "across", "as",
}

# Curated high-confusion PT -> EN anti-interference collocations & dependent prepositions
PT_EN_COLLOCATIONS_DB: dict[str, list[str]] = {
    "decision": ["make a decision", "reach a decision", "snap decision", "tough decision"],
    "mistake": ["make a mistake", "common mistake", "costly mistake", "learn from a mistake"],
    "attention": ["pay attention to", "draw attention to", "attract attention", "undivided attention"],
    "depend": ["depend on", "depend upon", "heavily depend on"],
    "depends": ["depend on", "depend upon", "heavily depend on"],
    "responsible": ["responsible for", "hold responsible for", "solely responsible"],
    "interested": ["interested in", "keenly interested in", "genuinely interested in"],
    "opportunity": ["seize an opportunity", "golden opportunity", "missed opportunity", "take the opportunity"],
    "effort": ["make an effort", "concerted effort", "worth the effort", "put effort into"],
    "progress": ["make progress", "steady progress", "significant progress", "track progress"],
    "advantage": ["take advantage of", "unfair advantage", "competitive advantage", "gain an advantage"],
    "account": ["take into account", "on account of", "give an account of", "account for"],
    "afraid": ["afraid of", "be afraid to"],
    "agree": ["agree with (someone)", "agree on (a topic)", "agree to (a plan)"],
    "apologize": ["apologize for", "apologize to", "sincerely apologize"],
    "apply": ["apply for (a job)", "apply to (a rule/school)", "apply pressure"],
    "arrive": ["arrive at (a place)", "arrive in (a city/country)", "arrive on time"],
    "aware": ["aware of", "fully aware of", "raise awareness"],
    "believe": ["believe in", "firmly believe", "hard to believe"],
    "belong": ["belong to", "sense of belonging"],
    "blame": ["blame someone for", "put the blame on", "take the blame"],
    "capable": ["capable of", "fully capable of"],
    "care": ["care about", "take care of", "couldn't care less"],
    "chance": ["take a chance", "slim chance", "stand a chance", "by chance"],
    "choice": ["make a choice", "have no choice", "tough choice"],
    "comment": ["make a comment", "comment on", "no comment"],
    "commit": ["commit to", "commit a crime", "commit a mistake"],
    "complain": ["complain about", "complain to"],
    "concentrate": ["concentrate on", "hard to concentrate"],
    "conclusion": ["reach a conclusion", "jump to conclusions", "draw a conclusion"],
    "confidence": ["boost confidence", "gain confidence", "lack confidence", "in confidence"],
    "consist": ["consist of", "consist in"],
    "contribute": ["contribute to", "make a contribution"],
    "deal": ["deal with", "a great deal of", "strike a deal", "big deal"],
    "demand": ["in high demand", "meet the demand", "demand for"],
    "difference": ["make a difference", "tell the difference", "subtle difference"],
    "doubt": ["no doubt", "cast doubt on", "beyond a shadow of a doubt", "benefit of the doubt"],
    "dream": ["dream of", "dream about", "come true", "pipe dream"],
    "effect": ["have an effect on", "side effect", "take effect", "ripple effect"],
    "excuse": ["make an excuse", "lame excuse", "no excuse for"],
    "experience": ["gain experience", "hands-on experience", "first-hand experience"],
    "explain": ["explain to (someone)", "explain away", "hard to explain"],
    "familiar": ["familiar with", "sound familiar"],
    "favor": ["do someone a favor", "in favor of", "ask a favor"],
    "focus": ["focus on", "stay focused", "shift focus"],
    "fond": ["fond of", "fond memories"],
    "good": ["good at", "for good", "make good use of"],
    "habit": ["break a habit", "form a habit", "out of habit", "get into the habit of"],
    "harm": ["do harm", "no harm done", "out of harm's way"],
    "homework": ["do homework", "hand in homework"],
    "impression": ["make an impression", "first impression", "under the impression"],
    "influence": ["have an influence on", "under the influence"],
    "insist": ["insist on", "insist upon"],
    "invest": ["invest in", "heavy investment"],
    "jealous": ["jealous of"],
    "keen": ["keen on", "keen to", "keen eye"],
    "listen": ["listen to", "listen carefully"],
    "look": ["look forward to", "look after", "look into", "take a look at"],
    "married": ["married to", "get married to"],
    "memory": ["jog someone's memory", "from memory", "vivid memory"],
    "mind": ["make up your mind", "change your mind", "keep in mind", "never mind"],
    "money": ["make money", "save money", "waste money", "spend money on"],
    "need": ["in need of", "meet the needs", "no need to"],
    "object": ["object to", "no object"],
    "participate": ["participate in", "active participation"],
    "party": ["throw a party", "host a party", "attend a party"],
    "pay": ["pay attention to", "pay for", "pay off", "pay a visit"],
    "plan": ["make a plan", "stick to the plan", "plan ahead"],
    "point": ["make a point", "get the point", "point out", "to the point"],
    "prevent": ["prevent from", "preventative measure"],
    "pride": ["take pride in", "swallow your pride"],
    "promise": ["make a promise", "keep a promise", "break a promise"],
    "proud": ["proud of", "take pride in"],
    "react": ["react to", "chain reaction"],
    "reason": ["reason for", "within reason", "stand to reason"],
    "rely": ["rely on", "rely upon", "heavily rely on"],
    "remind": ["remind someone of", "remind someone to"],
    "research": ["do research", "conduct research", "carry out research"],
    "result": ["result in", "result from", "as a result of"],
    "risk": ["take a risk", "run the risk of", "at risk of"],
    "sense": ["make sense", "common sense", "sense of humor"],
    "similar": ["similar to", "strikingly similar"],
    "sorry": ["sorry for", "sorry about", "feel sorry for"],
    "succeed": ["succeed in", "bound to succeed"],
    "suffer": ["suffer from", "suffer a loss"],
    "suggestion": ["make a suggestion", "open to suggestions"],
    "sure": ["make sure", "sure of", "sure about"],
    "time": ["spend time", "waste time", "take your time", "on time / in time"],
    "tired": ["tired of", "sick and tired of"],
    "trust": ["trust in", "build trust", "breach of trust"],
    "used": ["used to", "get used to"],
    "wait": ["wait for", "can't wait to"],
    "worry": ["worry about", "no worries"],
    "wrong": ["wrong with", "go wrong", "get it wrong"],
}

_COLLOCATION_STOPWORDS = {
    "the", "a", "an", "this", "that", "these", "those", "and", "or", "but",
    "is", "are", "was", "were", "be", "been", "being", "am", "have", "has",
    "had", "not", "no", "it", "its", "he", "him", "his", "she", "her", "hers",
    "they", "them", "their", "we", "us", "our", "you", "your", "i", "me", "my",
    "as", "if", "so", "than", "very", "just", "also", "even", "which", "who",
    "whom", "whose", "what", "when", "where", "why", "how", "can", "could",
    "would", "should", "will", "shall", "may", "might", "must", "do", "does",
    "did", "one", "two", "all", "some", "any", "each", "more", "most", "much",
    "many", "such", "own", "same", "too", "only", "there", "here", "then",
}

_DEPENDENT_PREPOSITIONS = {
    "on", "in", "for", "to", "of", "with", "about", "from", "at", "into",
    "over", "up", "out", "off", "by", "against", "through", "upon", "after",
}

# Curated EN -> PT false friends (falsos cognatos) dictionary
FALSE_FRIENDS_EN_PT: dict[str, str] = {
    "actually": "'na verdade', não 'atualmente' (currently)",
    "eventually": "'por fim / finalmente', não 'eventualmente' (occasionally)",
    "pretend": "'fingir', não 'pretender' (intend)",
    "push": "'empurrar', não 'puxar' (pull)",
    "pull": "'puxar', não 'pular' (jump)",
    "fabric": "'tecido', não 'fábrica' (factory)",
    "exit": "'saída', não 'êxito' (success)",
    "library": "'biblioteca', não 'livraria' (bookstore)",
    "parents": "'pais (pai e mãe)', não 'parentes' (relatives)",
    "parent": "'pai ou mãe', não 'parente' (relative)",
    "attend": "'comparecer / frequentar', não 'atender' (answer / serve)",
    "intoxicated": "'embriagado', não 'intoxicado por alimento' (food poisoned)",
    "sensible": "'sensato / razoável', não 'sensível' (sensitive)",
    "sensitive": "'sensível', não 'sensato' (sensible)",
    "resume": "'retomar' (verbo) ou 'currículo' (subst.), não 'resumir' (summarize)",
    "data": "'dados', não 'data de calendário' (date)",
    "support": "'apoiar / sustentar', não 'suportar/aguentar' (stand / bear)",
    "comprehensive": "'abrangente / completo', não 'compreensivo' (understanding)",
    "prejudice": "'preconceito', não 'prejuízo financeiro' (loss / damage)",
    "realize": "'perceber / dar-se conta', não 'realizar/executar' (carry out / achieve)",
    "notice": "'perceber / notar / aviso', não 'notícia' (news)",
    "mayor": "'prefeito', não 'maior' (bigger)",
    "collar": "'gola / coleira', não 'colar' (necklace)",
    "balcony": "'sacada / varanda', não 'balcão' (counter)",
    "cafeteria": "'refeitório', não 'cafeteria' (coffee shop)",
    "college": "'faculdade', não 'colégio' (high school)",
    "costume": "'fantasia / traje', não 'costume/hábito' (custom / habit)",
    "novel": "'romance (livro)', não 'novela' (soap opera)",
    "policy": "'política / diretriz / apólice', não 'polícia' (police)",
    "record": "'gravar / registro / disco', não 'recordar' (remember)",
    "tax": "'imposto', não 'taxa de serviço' (fee)",
    "turn": "'vez / virar', não 'turno de trabalho' (shift)",
}


FALSE_FRIENDS_ES_PT: dict[str, str] = {
    "exquisito": "'delicioso / requintado', não 'esquisito' (raro/extraño)",
    "embarazada": "'grávida', não 'embaraçada' (avergonzada)",
    "oficina": "'escritório', não 'oficina mecânica' (taller)",
    "propina": "'gorjeta', não 'propina/suborno' (soborno)",
    "rato": "'momento / tempinho', não 'rato' (ratón)",
    "apellido": "'sobrenome', não 'apelido' (apodo)",
    "borracha": "'bêbada', não 'borracha' (goma)",
    "cola": "'fila / rabo / cauda', não 'cola' (pegamento)",
    "largo": "'comprido / longo', não 'largo' (ancho)",
    "pasta": "'massa / dinheiro', não 'pasta' (carpeta)",
    "polvo": "'pó / poeira', não 'polvo' (pulpo)",
    "presunto": "'suposto / presumido', não 'presunto' (jamón)",
    "salsa": "'molho', não 'salsa (tempero)' (perejil)",
    "taller": "'oficina / ateliê', não 'talher' (cubierto)",
    "vaso": "'copo', não 'vaso' (florero/maceta)",
    "zurdo": "'canhoto', não 'surdo' (sordo)",
    "escoba": "'vassoura', não 'escova' (cepillo)",
    "cuello": "'pescoço / gola', não 'coelho' (conejo)",
    "esposas": "'algemas / esposas', atenção ao contexto",
    "salada": "'salgada', não 'salada' (ensalada)",
    "borrar": "'apagar', não 'borrar' (manchar)",
    "tirar": "'jogar / puxar', atenção ao contexto",
    "cubiertos": "'talheres', não 'cobertores' (mantas)",
    "pelado": "'careca / descascado', não 'pelado' (desnudo)",
    "cadera": "'quadril', não 'cadeira' (silla)",
}

PT_ES_COLLOCATIONS_DB: dict[str, list[str]] = {
    "soñar": ["soñar con", "soñar despierto"],
    "enamorarse": ["enamorarse de"],
    "pensar": ["pensar en", "pensar bien de"],
    "depender": ["depender de"],
    "contar": ["contar con", "contar un cuento"],
    "olvidarse": ["olvidarse de"],
    "casarse": ["casarse con"],
    "atreverse": ["atreverse a"],
    "dedicarse": ["dedicarse a"],
    "consistir": ["consistir en"],
    "acordarse": ["acordarse de"],
    "arrepentirse": ["arrepentirse de"],
    "fijarse": ["fijarse en"],
    "tratar": ["tratar de", "tratarse de"],
}


def get_false_friends_map(source_lang: str = "en") -> dict[str, str]:
    lang = normalize_lang_code(source_lang)
    if lang == "es":
        return dict(FALSE_FRIENDS_ES_PT)
    if lang == "en":
        return dict(FALSE_FRIENDS_EN_PT)
    return {}


def detect_false_friend(term: str, lemma: str = "", source_lang: str = "en") -> str:
    """Return a Portuguese warning string if term/lemma matches a known false friend."""
    lang = normalize_lang_code(source_lang)
    ff_map = get_false_friends_map(lang)
    if not ff_map:
        return ""
    candidates: list[str] = []
    for raw in (term, lemma):
        cleaned = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", (raw or "").strip().lower(), flags=re.UNICODE)
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)
        for tok in (raw or "").strip().lower().split():
            tok_c = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", tok, flags=re.UNICODE)
            if tok_c and tok_c not in candidates:
                candidates.append(tok_c)

    for cand in candidates:
        if cand in ff_map:
            return f"⚠️ Falso cognato: '{cand}' significa {ff_map[cand]}"
        for base, explanation in ff_map.items():
            if len(base) >= 4 and (
                cand == f"{base}s"
                or cand == f"{base}es"
                or (lang == "en" and (cand == f"{base}ed" or cand == f"{base}d" or cand == f"{base}ing" or (base.endswith("e") and cand == f"{base[:-1]}ing")))
                or (lang == "es" and base.endswith("a") and cand in (f"{base[:-1]}o", f"{base[:-1]}os", f"{base[:-1]}as"))
                or (lang == "es" and base.endswith("o") and cand in (f"{base[:-1]}a", f"{base[:-1]}os", f"{base[:-1]}as"))
            ):
                return f"⚠️ Falso cognato: '{cand}' (de '{base}') significa {explanation}"
    return ""


async def get_collocations(
    term: str, lemma: str = "", limit: int = 4, source_lang: str = "en"
) -> list[str]:
    """
    Returns up to `limit` natural collocations / dependent prepositions
    combining curated anti-interference pairs (EN/ES) + Datamuse bigram API (EN).
    """
    lang = normalize_lang_code(source_lang)
    if lang not in ("en", "es"):
        return []
    clean_term = " ".join(str(term or "").strip().split())
    clean_lemma = " ".join(str(lemma or "").strip().split())
    if not clean_term and not clean_lemma:
        return []

    safe_limit = max(1, min(int(limit or 4), 8))
    results: list[str] = []
    seen: set[str] = set()

    def _add(phrase: str) -> None:
        cleaned = " ".join(phrase.strip().split())
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            results.append(cleaned)

    colloc_db = PT_ES_COLLOCATIONS_DB if lang == "es" else PT_EN_COLLOCATIONS_DB
    lookup_keys = []
    for candidate in (clean_term, clean_lemma):
        low = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", candidate.lower(), flags=re.UNICODE)
        if low and low not in lookup_keys:
            lookup_keys.append(low)
        for tok in candidate.lower().split():
            tok_clean = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", tok, flags=re.UNICODE)
            if tok_clean and len(tok_clean) >= 3 and tok_clean not in lookup_keys:
                lookup_keys.append(tok_clean)

    for key in lookup_keys:
        if key in colloc_db:
            for item in colloc_db[key]:
                _add(item)
                if len(results) >= safe_limit:
                    return results[:safe_limit]

    if lang != "en":
        return results[:safe_limit]

    # b) Dynamic Datamuse complement (only for single-word queries, short timeout)
    query_word = (
        re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", (clean_lemma or clean_term).lower())
    )
    if not query_word or " " in query_word or len(query_word) < 2:
        return results[:safe_limit]

    try:
        encoded = quote(query_word)
        url_before = f"https://api.datamuse.com/words?rel_bgb={encoded}&max=8"
        url_after = f"https://api.datamuse.com/words?rel_bga={encoded}&max=8"
        client = get_shared_http_client()
        resp_before, resp_after = await asyncio.gather(
            client.get(url_before, timeout=3.0),
            client.get(url_after, timeout=3.0),
            return_exceptions=True,
        )

        # Words frequently FOLLOWING the term (dependent prepositions / strong complements)
        if not isinstance(resp_after, Exception) and resp_after.status_code == 200:
            for entry in resp_after.json() or []:
                w = str(entry.get("word", "")).strip().lower()
                if not w or not re.fullmatch(r"[a-z'-]+", w):
                    continue
                if w in _DEPENDENT_PREPOSITIONS or (w not in _COLLOCATION_STOPWORDS and len(w) >= 3):
                    _add(f"{query_word} {w}")
                    if len(results) >= safe_limit:
                        break

        # Words frequently PRECEDING the term (verbs/adjectives before nouns)
        if (
            len(results) < safe_limit
            and not isinstance(resp_before, Exception)
            and resp_before.status_code == 200
        ):
            for entry in resp_before.json() or []:
                w = str(entry.get("word", "")).strip().lower()
                if not w or not re.fullmatch(r"[a-z'-]+", w):
                    continue
                if w not in _COLLOCATION_STOPWORDS and len(w) >= 3:
                    _add(f"{w} {query_word}")
                    if len(results) >= safe_limit:
                        break
    except Exception:
        pass

    return results[:safe_limit]


async def _fetch_multiword_dictionary_fallback(
    expression: str, source_lang: str = "en"
) -> tuple[str, str]:
    raw_words = [
        re.sub(r"^[^\w'-]+|[^\w'-]+$", "", w, flags=re.UNICODE)
        for w in expression.split()
    ]
    words = [w for w in raw_words if len(w) >= 2]
    if not words:
        return "", ""

    # Prioritize content words (e.g. main verb/noun) before particles/prepositions
    prioritized = [w for w in words if w.lower() not in _PHRASAL_PARTICLES]
    candidates = prioritized or words

    found_ipa = ""
    found_defs: list[str] = []
    seen_queries: set[str] = set()

    for word in candidates[:2]:
        query = await asyncio.to_thread(get_lemma, word, source_lang)
        key = (query or word).lower()
        if key in seen_queries:
            continue
        seen_queries.add(key)

        w_ipa, w_def = await fetch_dictionary_info(query or word, source_lang=source_lang)
        if not w_ipa and not w_def and query and query.lower() != word.lower():
            w_ipa, w_def = await fetch_dictionary_info(word, source_lang=source_lang)
        if w_ipa and not found_ipa:
            found_ipa = w_ipa
        if w_def:
            found_defs.append(f"{query or word}: {w_def}")

    return found_ipa, " | ".join(found_defs)


async def lookup_term_context(
    term: str,
    sentence: str = "",
    skip_translation: bool = False,
    example_limit: int = 5,
    source_lang: str = "en",
) -> dict:
    clean_term = " ".join(term.strip().split())
    clean_sentence = sentence.strip()
    lang = normalize_lang_code(source_lang)
    is_multi_word = len(clean_term.split()) > 1
    safe_limit = max(1, min(int(example_limit or 5), 12))

    # Preserve exact expression for phrasal verbs / collocations instead of single-word lemmatization
    lemma = clean_term if is_multi_word else await asyncio.to_thread(get_lemma, clean_term, lang)
    lookup_query = clean_term if is_multi_word else (lemma or clean_term)
    same_text = not clean_sentence or clean_sentence.lower() == clean_term.lower()

    if skip_translation:
        (ipa, definition), reverso_examples = await asyncio.gather(
            fetch_dictionary_info(lookup_query, source_lang=lang),
            fetch_reverso_examples(lookup_query, limit=safe_limit, source_lang=lang),
        )
        term_translation = ""
        sentence_translation = ""
    elif same_text:
        term_translation, (ipa, definition), reverso_examples = await asyncio.gather(
            asyncio.to_thread(translate_to_pt, clean_term, lang),
            fetch_dictionary_info(lookup_query, source_lang=lang),
            fetch_reverso_examples(lookup_query, limit=safe_limit, source_lang=lang),
        )
        sentence_translation = term_translation
    else:
        (
            term_translation,
            sentence_translation,
            (ipa, definition),
            reverso_examples,
        ) = await asyncio.gather(
            asyncio.to_thread(translate_to_pt, clean_term, lang),
            asyncio.to_thread(translate_to_pt, clean_sentence, lang),
            fetch_dictionary_info(lookup_query, source_lang=lang),
            fetch_reverso_examples(lookup_query, limit=safe_limit, source_lang=lang),
        )

    is_partial_fallback = False
    if is_multi_word:
        # Only fall back to individual word definitions if full expression had no hit
        if not ipa and not definition:
            ipa, definition = await _fetch_multiword_dictionary_fallback(clean_term, source_lang=lang)
            if definition:
                is_partial_fallback = True
    else:
        if (not ipa and not definition) and lookup_query.lower() != clean_term.lower():
            ipa, definition = await fetch_dictionary_info(clean_term, source_lang=lang)
        if not reverso_examples and lookup_query.lower() != clean_term.lower():
            reverso_examples = await fetch_reverso_examples(
                clean_term, limit=safe_limit, source_lang=lang
            )

    if reverso_examples:
        source = "reverso"
        examples = reverso_examples
    else:
        source = "tatoeba"
        examples = await fetch_tatoeba_examples(lookup_query, limit=safe_limit, source_lang=lang)
        if not is_multi_word and not examples and lookup_query.lower() != clean_term.lower():
            examples = await fetch_tatoeba_examples(clean_term, limit=safe_limit, source_lang=lang)

    collocations = await get_collocations(clean_term, lemma, limit=4, source_lang=lang)
    false_friend_warning = detect_false_friend(clean_term, lemma, source_lang=lang)
    detected_phrasal_verbs = (
        detect_separable_phrasal_verbs(clean_sentence)
        if (clean_sentence and lang == "en")
        else []
    )

    return {
        "term": clean_term,
        "lemma": lemma,
        "ipa": ipa,
        "definition": definition,
        "is_partial_fallback": is_partial_fallback,
        "term_translation": term_translation,
        "sentence_translation": sentence_translation,
        "source": source,
        "examples": examples,
        "collocations": collocations,
        "false_friend_warning": false_friend_warning,
        "detected_phrasal_verbs": detected_phrasal_verbs,
    }


# =============================================================================
# Active Production Block 1: Synonyms & Nuance + Paraphrase Engine (100% Local)
# =============================================================================

_SYNONYM_CACHE: OrderedDict[str, dict] = OrderedDict()
_SYNONYM_CACHE_MAX = 512

# Curated high-utility register/nuance synonym groups:
# Each entry maps base lemma -> list of {word, register, definition, example}
SYNONYM_NUANCE_DB: dict[str, list[dict[str, str]]] = {
    "reject": [
        {"word": "turn down", "register": "Idiomático / Informal", "definition": "To politely refuse an offer or invitation.", "example": "She turned down the job offer."},
        {"word": "decline", "register": "Formal / Acadêmico", "definition": "To refuse politely in professional or formal contexts.", "example": "He declined to comment on the merger."},
        {"word": "refuse", "register": "Neutro / Falado", "definition": "To say no firmly to a request or demand.", "example": "They refused to sign the contract."},
        {"word": "dismiss", "register": "Formal / Acadêmico", "definition": "To reject an idea as unworthy of consideration.", "example": "The committee dismissed the proposal."},
    ],
    "cancel": [
        {"word": "call off", "register": "Idiomático / Informal", "definition": "To decide that a planned event will not happen.", "example": "They called off the match due to rain."},
        {"word": "revoke", "register": "Formal / Acadêmico", "definition": "To officially cancel a decree, license, or decision.", "example": "The agency revoked his permit."},
        {"word": "scrap", "register": "Idiomático / Informal", "definition": "To abandon a plan or project completely.", "example": "We had to scrap the original schedule."},
        {"word": "abort", "register": "Neutro / Falado", "definition": "To end an operation or process before completion.", "example": "The pilot aborted the takeoff."},
    ],
    "postpone": [
        {"word": "put off", "register": "Idiomático / Informal", "definition": "To delay doing something until a later time.", "example": "Stop putting off that phone call."},
        {"word": "defer", "register": "Formal / Acadêmico", "definition": "To postpone a decision or payment officially.", "example": "The board deferred the vote until May."},
        {"word": "delay", "register": "Neutro / Falado", "definition": "To make something happen later than planned.", "example": "Heavy fog delayed our flight."},
        {"word": "push back", "register": "Idiomático / Informal", "definition": "To reschedule a meeting or deadline to a later time.", "example": "Let's push back the deadline by two days."},
    ],
    "start": [
        {"word": "kick off", "register": "Idiomático / Informal", "definition": "To begin an event, meeting, or campaign energetically.", "example": "Let's kick off the meeting with a quick recap."},
        {"word": "commence", "register": "Formal / Acadêmico", "definition": "To begin officially or formally.", "example": "Construction will commence next spring."},
        {"word": "begin", "register": "Neutro / Falado", "definition": "To start doing or experiencing something.", "example": "She began learning French last year."},
        {"word": "initiate", "register": "Formal / Acadêmico", "definition": "To cause a process or action to begin.", "example": "The team initiated a full security audit."},
    ],
    "stop": [
        {"word": "give up", "register": "Idiomático / Informal", "definition": "To stop trying or quit a habit.", "example": "He gave up smoking five years ago."},
        {"word": "cease", "register": "Formal / Acadêmico", "definition": "To come or bring to an end completely.", "example": "The factory ceased operations in June."},
        {"word": "quit", "register": "Neutro / Falado", "definition": "To stop doing something or leave a job.", "example": "She quit her job to start a company."},
        {"word": "halt", "register": "Formal / Acadêmico", "definition": "To bring or come to an abrupt stop.", "example": "Police halted traffic along the avenue."},
    ],
    "discover": [
        {"word": "find out", "register": "Idiomático / Informal", "definition": "To learn a fact or piece of information.", "example": "I just found out they are moving abroad."},
        {"word": "uncover", "register": "Neutro / Falado", "definition": "To reveal something hidden or secret.", "example": "Journalists uncovered new evidence."},
        {"word": "ascertain", "register": "Formal / Acadêmico", "definition": "To find out for certain through investigation.", "example": "Experts tried to ascertain the exact cause."},
        {"word": "stumble upon", "register": "Idiomático / Informal", "definition": "To discover something unexpectedly by chance.", "example": "We stumbled upon a great bookstore."},
    ],
    "investigate": [
        {"word": "look into", "register": "Idiomático / Informal", "definition": "To examine a problem or claim closely.", "example": "I'll look into the billing error today."},
        {"word": "examine", "register": "Formal / Acadêmico", "definition": "To inspect something carefully and systematically.", "example": "Researchers examined the data for bias."},
        {"word": "probe", "register": "Formal / Acadêmico", "definition": "To investigate deeply to uncover hidden facts.", "example": "Regulators probed the company's finances."},
        {"word": "check out", "register": "Idiomático / Informal", "definition": "To inspect or look at something informally.", "example": "Go check out that weird noise outside."},
    ],
    "tolerate": [
        {"word": "put up with", "register": "Idiomático / Informal", "definition": "To accept an annoying situation without complaining.", "example": "I can't put up with this noise anymore."},
        {"word": "endure", "register": "Formal / Acadêmico", "definition": "To suffer patiently through hardship.", "example": "The hikers endured freezing temperatures."},
        {"word": "bear", "register": "Neutro / Falado", "definition": "To accept or manage something unpleasant.", "example": "She couldn't bear the suspense."},
        {"word": "stand", "register": "Neutro / Falado", "definition": "To tolerate someone or something (often negative).", "example": "He can't stand waiting in long lines."},
    ],
    "continue": [
        {"word": "carry on", "register": "Idiomático / Informal", "definition": "To keep doing something despite interruption.", "example": "Please carry on with your presentation."},
        {"word": "keep up", "register": "Idiomático / Informal", "definition": "To maintain the same pace or level.", "example": "Keep up the great work!"},
        {"word": "proceed", "register": "Formal / Acadêmico", "definition": "To move forward with a planned course of action.", "example": "We may now proceed to the next item."},
        {"word": "persist", "register": "Formal / Acadêmico", "definition": "To continue firmly in spite of difficulty.", "example": "If symptoms persist, consult a doctor."},
    ],
    "solve": [
        {"word": "figure out", "register": "Idiomático / Informal", "definition": "To understand or find the answer through thought.", "example": "We need to figure out how this works."},
        {"word": "work out", "register": "Idiomático / Informal", "definition": "To find a solution to a problem by planning.", "example": "Don't worry, we'll work out the details."},
        {"word": "resolve", "register": "Formal / Acadêmico", "definition": "To settle a dispute or technical problem definitively.", "example": "Support resolved the outage within an hour."},
        {"word": "iron out", "register": "Idiomático / Informal", "definition": "To eliminate minor remaining difficulties.", "example": "They met to iron out the final terms."},
    ],
    "understand": [
        {"word": "grasp", "register": "Neutro / Falado", "definition": "To comprehend a complex idea firmly.", "example": "It took a while to grasp the concept."},
        {"word": "comprehend", "register": "Formal / Acadêmico", "definition": "To understand deeply and thoroughly.", "example": "Few could comprehend the scale of the shift."},
        {"word": "catch on", "register": "Idiomático / Informal", "definition": "To finally realize or understand what is happening.", "example": "She caught on quickly to the new rules."},
        {"word": "get", "register": "Idiomático / Informal", "definition": "To understand something in everyday speech.", "example": "Sorry, I don't quite get your point."},
    ],
    "reduce": [
        {"word": "cut down on", "register": "Idiomático / Informal", "definition": "To consume or use less of something.", "example": "I'm trying to cut down on sugar."},
        {"word": "lower", "register": "Neutro / Falado", "definition": "To decrease a level, amount, or price.", "example": "The store lowered its prices for winter."},
        {"word": "diminish", "register": "Formal / Acadêmico", "definition": "To make or become smaller in size or impact.", "example": "His influence diminished over time."},
        {"word": "curb", "register": "Formal / Acadêmico", "definition": "To restrain or keep something under control.", "example": "New laws aim to curb carbon emissions."},
    ],
    "improve": [
        {"word": "boost", "register": "Neutro / Falado", "definition": "To increase or improve performance or morale.", "example": "Daily reading boosted my vocabulary."},
        {"word": "enhance", "register": "Formal / Acadêmico", "definition": "To intensify or raise the quality of something.", "example": "Good lighting enhances the whole room."},
        {"word": "polish up", "register": "Idiomático / Informal", "definition": "To improve a skill or draft quickly.", "example": "I need to polish up my Spanish before the trip."},
        {"word": "refine", "register": "Formal / Acadêmico", "definition": "To improve by making small, precise changes.", "example": "She refined her pitch after feedback."},
    ],
    "explain": [
        {"word": "spell out", "register": "Idiomático / Informal", "definition": "To explain something in crystal-clear detail.", "example": "Let me spell out the exact expectations."},
        {"word": "clarify", "register": "Formal / Acadêmico", "definition": "To make a statement less confusing and clearer.", "example": "Could you clarify the second clause?"},
        {"word": "break down", "register": "Idiomático / Informal", "definition": "To divide a complex topic into simpler parts.", "example": "He broke down the budget line by line."},
        {"word": "elucidate", "register": "Formal / Acadêmico", "definition": "To shed light on and explain formally.", "example": "The paper elucidates the underlying mechanism."},
    ],
    "help": [
        {"word": "assist", "register": "Formal / Acadêmico", "definition": "To provide professional or formal help.", "example": "Staff are available to assist passengers."},
        {"word": "pitch in", "register": "Idiomático / Informal", "definition": "To join in and contribute effort to a group task.", "example": "Everyone pitched in to clean up."},
        {"word": "back up", "register": "Idiomático / Informal", "definition": "To support someone or confirm their claim.", "example": "The data backs up her hypothesis."},
        {"word": "aid", "register": "Formal / Acadêmico", "definition": "To help or promote a process or cause.", "example": "Visual cues aid long-term retention."},
    ],
    "meet": [
        {"word": "run into", "register": "Idiomático / Informal", "definition": "To meet someone unexpectedly by chance.", "example": "I ran into an old classmate at the airport."},
        {"word": "bump into", "register": "Idiomático / Informal", "definition": "To happen to meet someone casually.", "example": "Guess who I bumped into downtown?"},
        {"word": "encounter", "register": "Formal / Acadêmico", "definition": "To meet unexpectedly or experience a challenge.", "example": "We encountered several unexpected delays."},
        {"word": "catch up with", "register": "Idiomático / Informal", "definition": "To meet and talk about recent news.", "example": "Let's catch up over coffee next week."},
    ],
    "leave": [
        {"word": "take off", "register": "Idiomático / Informal", "definition": "To leave a place quickly or informally.", "example": "I have to take off before traffic gets bad."},
        {"word": "depart", "register": "Formal / Acadêmico", "definition": "To leave, especially to start a journey.", "example": "The train departs from platform four."},
        {"word": "head out", "register": "Idiomático / Informal", "definition": "To leave a building or home to go somewhere.", "example": "We're about to head out for dinner."},
        {"word": "abandon", "register": "Neutro / Falado", "definition": "To leave behind permanently.", "example": "They abandoned the vehicle in the snow."},
    ],
    "remember": [
        {"word": "recall", "register": "Formal / Acadêmico", "definition": "To bring a past event or fact back into memory.", "example": "I don't recall agreeing to that condition."},
        {"word": "keep in mind", "register": "Idiomático / Informal", "definition": "To remember and consider a fact while deciding.", "example": "Keep in mind that shops close early on Sundays."},
        {"word": "recollect", "register": "Formal / Acadêmico", "definition": "To remember something with conscious effort.", "example": "She could barely recollect his face."},
        {"word": "look back on", "register": "Idiomático / Informal", "definition": "To think about a past experience reflectively.", "example": "We look back on those summers fondly."},
    ],
    "choose": [
        {"word": "pick out", "register": "Idiomático / Informal", "definition": "To select one item carefully from a group.", "example": "She picked out a gift for her sister."},
        {"word": "opt for", "register": "Formal / Acadêmico", "definition": "To make a deliberate choice in favor of something.", "example": "Most customers opted for the annual plan."},
        {"word": "select", "register": "Neutro / Falado", "definition": "To choose carefully from available options.", "example": "Select your preferred language from the menu."},
        {"word": "go with", "register": "Idiomático / Informal", "definition": "To choose an option casually in conversation.", "example": "Let's go with the simpler layout."},
    ],
    "finish": [
        {"word": "wrap up", "register": "Idiomático / Informal", "definition": "To bring a meeting or task to a neat conclusion.", "example": "Let's wrap up this session in five minutes."},
        {"word": "complete", "register": "Neutro / Falado", "definition": "To finish making or doing something entirely.", "example": "She completed the course ahead of schedule."},
        {"word": "conclude", "register": "Formal / Acadêmico", "definition": "To bring an event or argument to a formal end.", "example": "The summit concluded with a joint statement."},
        {"word": "wind up", "register": "Idiomático / Informal", "definition": "To gradually finish or close down an activity.", "example": "It's getting late, let's wind up for tonight."},
    ],
    "think": [
        {"word": "consider", "register": "Formal / Acadêmico", "definition": "To think carefully about a choice or fact.", "example": "Please consider all alternatives first."},
        {"word": "ponder", "register": "Formal / Acadêmico", "definition": "To reflect deeply and quietly on a question.", "example": "He pondered the meaning of her remark."},
        {"word": "mull over", "register": "Idiomático / Informal", "definition": "To think slowly about a proposal before deciding.", "example": "Give me a day to mull over your offer."},
        {"word": "reckon", "register": "Idiomático / Informal", "definition": "To suppose or think informally.", "example": "I reckon it will rain before evening."},
    ],
    "need": [
        {"word": "require", "register": "Formal / Acadêmico", "definition": "To need something as an official condition.", "example": "This role requires strong analytical skills."},
        {"word": "call for", "register": "Idiomático / Informal", "definition": "To demand or make something necessary.", "example": "This situation calls for immediate action."},
        {"word": "necessitate", "register": "Formal / Acadêmico", "definition": "To make something unavoidable or necessary.", "example": "Rapid growth necessitated hiring more staff."},
        {"word": "depend on", "register": "Neutro / Falado", "definition": "To rely on someone or something for support.", "example": "Our plan depends on clear weather."},
    ],
    "buy": [
        {"word": "pick up", "register": "Idiomático / Informal", "definition": "To buy something casually while out.", "example": "Can you pick up some milk on your way home?"},
        {"word": "purchase", "register": "Formal / Acadêmico", "definition": "To acquire something by paying money (formal).", "example": "Tickets may be purchased online."},
        {"word": "acquire", "register": "Formal / Acadêmico", "definition": "To obtain an asset, company, or skill.", "example": "The firm acquired two rival studios."},
        {"word": "grab", "register": "Idiomático / Informal", "definition": "To buy or get something quickly.", "example": "Let's grab a quick bite before the movie."},
    ],
    "important": [
        {"word": "crucial", "register": "Neutro / Falado", "definition": "Extremely decisive or critical to success.", "example": "Timing is crucial in this negotiation."},
        {"word": "vital", "register": "Formal / Acadêmico", "definition": "Absolutely necessary or essential.", "example": "Clean water is vital for public health."},
        {"word": "essential", "register": "Neutro / Falado", "definition": "Fundamental and indispensable.", "example": "Daily practice is essential for fluency."},
        {"word": "key", "register": "Idiomático / Informal", "definition": "Of central importance in everyday business/speech.", "example": "Trust is a key factor in any partnership."},
    ],
    "difficult": [
        {"word": "tough", "register": "Idiomático / Informal", "definition": "Hard to deal with or solve in casual speech.", "example": "That was a really tough exam."},
        {"word": "challenging", "register": "Neutro / Falado", "definition": "Demanding skill and effort in a stimulating way.", "example": "The new project is both challenging and rewarding."},
        {"word": "demanding", "register": "Formal / Acadêmico", "definition": "Requiring considerable time, effort, or attention.", "example": "Surgeons work in a highly demanding field."},
        {"word": "arduous", "register": "Formal / Acadêmico", "definition": "Involving strenuous and prolonged effort.", "example": "They completed the arduous mountain trek."},
    ],
    "happy": [
        {"word": "thrilled", "register": "Idiomático / Informal", "definition": "Extremely excited and pleased.", "example": "I'm thrilled about the promotion!"},
        {"word": "delighted", "register": "Formal / Acadêmico", "definition": "Very pleased (polite and refined).", "example": "We are delighted to welcome you here."},
        {"word": "glad", "register": "Neutro / Falado", "definition": "Pleased or relieved about something.", "example": "I'm glad you made it safely."},
        {"word": "content", "register": "Formal / Acadêmico", "definition": "Quietly satisfied and at peace.", "example": "He seemed content with his quiet routine."},
    ],
    "angry": [
        {"word": "furious", "register": "Neutro / Falado", "definition": "Extremely angry.", "example": "She was furious about the sudden cancellation."},
        {"word": "mad", "register": "Idiomático / Informal", "definition": "Angry or upset in everyday spoken English.", "example": "Are you still mad at me?"},
        {"word": "irate", "register": "Formal / Acadêmico", "definition": "Characterized by intense anger (often news/formal).", "example": "Irate commuters demanded answers."},
        {"word": "fed up", "register": "Idiomático / Informal", "definition": "Annoyed and tired of a repeated situation.", "example": "I'm fed up with these constant delays."},
    ],
    "big": [
        {"word": "huge", "register": "Idiomático / Informal", "definition": "Very large in size or importance.", "example": "That made a huge difference."},
        {"word": "substantial", "register": "Formal / Acadêmico", "definition": "Of considerable importance, size, or worth.", "example": "The study showed substantial gains."},
        {"word": "massive", "register": "Neutro / Falado", "definition": "Exceptionally large or intense.", "example": "A massive crowd gathered in the square."},
        {"word": "considerable", "register": "Formal / Acadêmico", "definition": "Notably large in extent or degree.", "example": "It requires considerable patience."},
    ],
    "fast": [
        {"word": "quick", "register": "Neutro / Falado", "definition": "Done in a short amount of time.", "example": "Let's have a quick chat before lunch."},
        {"word": "rapid", "register": "Formal / Acadêmico", "definition": "Happening in a very short time or at great speed.", "example": "The region saw rapid economic growth."},
        {"word": "swift", "register": "Formal / Acadêmico", "definition": "Happening promptly and smoothly.", "example": "The company issued a swift apology."},
        {"word": "brisk", "register": "Neutro / Falado", "definition": "Active, energetic, and fast-moving.", "example": "We went for a brisk morning walk."},
    ],
    "problem": [
        {"word": "issue", "register": "Neutro / Falado", "definition": "A matter or difficulty that needs attention.", "example": "We spotted a minor issue in the report."},
        {"word": "obstacle", "register": "Formal / Acadêmico", "definition": "Something that blocks progress or achievement.", "example": "Funding remains our main obstacle."},
        {"word": "hiccup", "register": "Idiomático / Informal", "definition": "A small, temporary setback or minor problem.", "example": "There was a brief hiccup during setup."},
        {"word": "snag", "register": "Idiomático / Informal", "definition": "An unexpected hidden difficulty.", "example": "We hit a snag with the shipping label."},
    ],
    "change": [
        {"word": "alter", "register": "Formal / Acadêmico", "definition": "To change something in a small but significant way.", "example": "Weather conditions altered our itinerary."},
        {"word": "shift", "register": "Neutro / Falado", "definition": "To move or change direction, focus, or position.", "example": "Public opinion shifted dramatically."},
        {"word": "switch up", "register": "Idiomático / Informal", "definition": "To vary or change a routine to keep it fresh.", "example": "I like to switch up my study playlist."},
        {"word": "modify", "register": "Formal / Acadêmico", "definition": "To make partial changes to improve or adapt.", "example": "You can modify the template anytime."},
    ],
    "show": [
        {"word": "demonstrate", "register": "Formal / Acadêmico", "definition": "To prove or illustrate clearly with evidence.", "example": "The experiment demonstrated a clear trend."},
        {"word": "point out", "register": "Idiomático / Informal", "definition": "To direct attention to an important fact.", "example": "She pointed out a typo on page three."},
        {"word": "display", "register": "Neutro / Falado", "definition": "To put something clearly on view.", "example": "The screen displays your daily progress."},
        {"word": "reveal", "register": "Neutro / Falado", "definition": "To make previously hidden information known.", "example": "The survey revealed surprising habits."},
    ],
    "try": [
        {"word": "attempt", "register": "Formal / Acadêmico", "definition": "To make an effort to achieve a difficult goal.", "example": "He attempted to cross the channel solo."},
        {"word": "give it a shot", "register": "Idiomático / Informal", "definition": "To try something casually to see if it works.", "example": "Why not give it a shot?"},
        {"word": "endeavor", "register": "Formal / Acadêmico", "definition": "To try earnestly and systematically.", "example": "We endeavor to reply within 24 hours."},
        {"word": "test out", "register": "Idiomático / Informal", "definition": "To try something practically before committing.", "example": "Let's test out the new microphone."},
    ],
    "use": [
        {"word": "utilize", "register": "Formal / Acadêmico", "definition": "To make practical and effective use of.", "example": "The app utilizes local speech synthesis."},
        {"word": "make use of", "register": "Neutro / Falado", "definition": "To use something available to good advantage.", "example": "Make use of your commute to listen to podcasts."},
        {"word": "rely on", "register": "Neutro / Falado", "definition": "To depend on a tool or method regularly.", "example": "Many learners rely on spaced repetition."},
        {"word": "tap into", "register": "Idiomático / Informal", "definition": "To draw on a resource, network, or talent.", "example": "She tapped into her network for advice."},
    ],
    "avoid": [
        {"word": "steer clear of", "register": "Idiomático / Informal", "definition": "To stay well away from something troublesome.", "example": "Steer clear of processed foods at night."},
        {"word": "evade", "register": "Formal / Acadêmico", "definition": "To escape or avoid deliberately or cleverly.", "example": "He evaded every direct question."},
        {"word": "dodge", "register": "Idiomático / Informal", "definition": "To avoid an obligation or awkward topic.", "example": "Stop dodging the issue."},
        {"word": "refrain from", "register": "Formal / Acadêmico", "definition": "To hold oneself back from doing something.", "example": "Please refrain from using flash photography."},
    ],
    "accept": [
        {"word": "take on", "register": "Idiomático / Informal", "definition": "To accept a new responsibility or challenge.", "example": "She took on the lead role willingly."},
        {"word": "embrace", "register": "Formal / Acadêmico", "definition": "To accept an idea or change enthusiastically.", "example": "The team embraced the new workflow."},
        {"word": "agree to", "register": "Neutro / Falado", "definition": "To consent to a proposal or condition.", "example": "Both sides agreed to the revised terms."},
        {"word": "go along with", "register": "Idiomático / Informal", "definition": "To agree to follow someone else's plan.", "example": "I'll go along with whatever you decide."},
    ],
    "create": [
        {"word": "come up with", "register": "Idiomático / Informal", "definition": "To invent or think of an idea or plan.", "example": "She came up with a brilliant solution."},
        {"word": "generate", "register": "Formal / Acadêmico", "definition": "To produce or cause something to exist.", "example": "The campaign generated massive interest."},
        {"word": "craft", "register": "Neutro / Falado", "definition": "To make something carefully and skillfully.", "example": "He crafted a concise summary."},
        {"word": "devise", "register": "Formal / Acadêmico", "definition": "To plan or invent a careful method.", "example": "They devised a clever backup strategy."},
    ],
    "wait": [
        {"word": "hold on", "register": "Idiomático / Informal", "definition": "To wait for a short moment (especially spoken).", "example": "Hold on, let me grab my keys."},
        {"word": "hang on", "register": "Idiomático / Informal", "definition": "To wait briefly in casual conversation.", "example": "Hang on a second, I'm almost ready."},
        {"word": "await", "register": "Formal / Acadêmico", "definition": "To wait for something expected (formal).", "example": "We await your confirmation."},
        {"word": "stand by", "register": "Neutro / Falado", "definition": "To wait ready for action or news.", "example": "Please stand by for further updates."},
    ],
}

# Build reverse lookup so querying a phrasal verb/synonym (e.g. "turn down" or "decline") also finds its siblings
_SYNONYM_REVERSE_INDEX: dict[str, str] = {}
for _base_key, _entries in SYNONYM_NUANCE_DB.items():
    _SYNONYM_REVERSE_INDEX[_base_key.lower()] = _base_key
    for _entry in _entries:
        _w_low = _entry["word"].lower()
        if _w_low not in _SYNONYM_REVERSE_INDEX:
            _SYNONYM_REVERSE_INDEX[_w_low] = _base_key


_FORMAL_SUFFIXES = (
    "ation", "ition", "ment", "ance", "ence", "ity", "ize", "ise", "ify",
    "ate", "ous", "ive", "ary", "ory", "ical", "eous", "uous",
)

_IRREGULAR_VERB_FORMS: dict[str, set[str]] = {
    "be": {"am", "is", "are", "was", "were", "been", "being"},
    "begin": {"began", "begun", "beginning", "begins"},
    "break": {"broke", "broken", "breaking", "breaks"},
    "bring": {"brought", "bringing", "brings"},
    "build": {"built", "building", "builds"},
    "buy": {"bought", "buying", "buys"},
    "catch": {"caught", "catching", "catches"},
    "choose": {"chose", "chosen", "choosing", "chooses"},
    "come": {"came", "coming", "comes"},
    "cut": {"cutting", "cuts"},
    "do": {"did", "done", "doing", "does"},
    "draw": {"drew", "drawn", "drawing", "draws"},
    "drive": {"drove", "driven", "driving", "drives"},
    "eat": {"ate", "eaten", "eating", "eats"},
    "fall": {"fell", "fallen", "falling", "falls"},
    "feel": {"felt", "feeling", "feels"},
    "find": {"found", "finding", "finds"},
    "flee": {"fled", "fleeing", "flees"},
    "get": {"got", "gotten", "getting", "gets"},
    "give": {"gave", "given", "giving", "gives"},
    "go": {"went", "gone", "going", "goes"},
    "grow": {"grew", "grown", "growing", "grows"},
    "hang": {"hung", "hanging", "hangs"},
    "have": {"had", "having", "has"},
    "hear": {"heard", "hearing", "hears"},
    "hit": {"hitting", "hits"},
    "hold": {"held", "holding", "holds"},
    "keep": {"kept", "keeping", "keeps"},
    "know": {"knew", "known", "knowing", "knows"},
    "leave": {"left", "leaving", "leaves"},
    "let": {"letting", "lets"},
    "lose": {"lost", "losing", "loses"},
    "make": {"made", "making", "makes"},
    "mean": {"meant", "meaning", "means"},
    "meet": {"met", "meeting", "meets"},
    "pay": {"paid", "paying", "pays"},
    "put": {"putting", "puts"},
    "quit": {"quitting", "quits"},
    "read": {"reading", "reads"},
    "run": {"ran", "running", "runs"},
    "say": {"said", "saying", "says"},
    "see": {"saw", "seen", "seeing", "sees"},
    "sell": {"sold", "selling", "sells"},
    "send": {"sent", "sending", "sends"},
    "set": {"setting", "sets"},
    "show": {"showed", "shown", "showing", "shows"},
    "shut": {"shutting", "shuts"},
    "sit": {"sat", "sitting", "sits"},
    "speak": {"spoke", "spoken", "speaking", "speaks"},
    "spend": {"spent", "spending", "spends"},
    "stand": {"stood", "standing", "stands"},
    "stick": {"stuck", "sticking", "sticks"},
    "take": {"took", "taken", "taking", "takes"},
    "teach": {"taught", "teaching", "teaches"},
    "tell": {"told", "telling", "tells"},
    "think": {"thought", "thinking", "thinks"},
    "throw": {"threw", "thrown", "throwing", "throws"},
    "understand": {"understood", "understanding", "understands"},
    "wear": {"wore", "worn", "wearing", "wears"},
    "win": {"won", "winning", "wins"},
    "wind": {"wound", "winding", "winds"},
    "write": {"wrote", "written", "writing", "writes"},
    "bear": {"bore", "borne", "bearing", "bears"},
}


def _classify_synonym_register(word: str, definition: str = "", freq_score: float | None = None) -> str:
    clean = word.strip().lower()
    if " " in clean:
        parts = clean.split()
        if any(p in _PHRASAL_PARTICLES for p in parts[1:]):
            return "Idiomático / Informal"
    def_low = (definition or "").lower()
    if any(k in def_low for k in ("slang", "informal", "colloquial", "casual", "idiom")):
        return "Idiomático / Informal"
    if any(k in def_low for k in ("formal", "academic", "official", "technical", "literary")):
        return "Formal / Acadêmico"
    if len(clean) >= 8 and clean.endswith(_FORMAL_SUFFIXES):
        return "Formal / Acadêmico"
    if freq_score is not None:
        if freq_score < 4.0 and len(clean) >= 7:
            return "Formal / Acadêmico"
        if freq_score >= 25.0:
            return "Neutro / Falado"
    return "Neutro / Falado"


def _wordnet_synonyms_sync(lemma: str, exclude_low: set[str], limit: int = 4) -> list[dict[str, str]]:
    ensure_nltk_resources()
    results: list[dict[str, str]] = []
    seen = set(exclude_low)
    try:
        synsets = wordnet.synsets(lemma)
    except Exception:
        return []

    for syn in synsets[:6]:
        syn_def = str(syn.definition() or "").strip()
        syn_examples = syn.examples() or []
        syn_ex = str(syn_examples[0]).strip() if syn_examples else ""
        for lm in syn.lemmas():
            cand = lm.name().replace("_", " ").strip()
            cand_low = cand.lower()
            if not cand_low or cand_low in seen:
                continue
            if not re.fullmatch(r"[a-zA-Z]+(?:[ '-][a-zA-Z]+)*", cand):
                continue
            if len(cand_low) < 2:
                continue
            seen.add(cand_low)
            results.append(
                {
                    "word": cand,
                    "register": _classify_synonym_register(cand, syn_def),
                    "definition": syn_def[:140] if syn_def else f"Similar in meaning to '{lemma}'.",
                    "example": syn_ex[:160] if syn_ex else "",
                }
            )
            if len(results) >= limit:
                return results
    return results


async def get_synonyms_with_nuance(term: str, limit: int = 4, source_lang: str = "en") -> dict:
    clean_term = " ".join((term or "").strip().split())
    lang = normalize_lang_code(source_lang)
    safe_limit = max(1, min(int(limit or 4), 6))
    if not clean_term or lang != "en":
        return {"term": clean_term, "lemma": clean_term.lower(), "synonyms": []}

    cache_key = f"{lang}::{clean_term.lower()}::{safe_limit}"
    cached = _SYNONYM_CACHE.get(cache_key)
    if cached is not None:
        _SYNONYM_CACHE.move_to_end(cache_key)
        return cached

    is_multi = len(clean_term.split()) > 1
    lemma = clean_term.lower() if is_multi else (await asyncio.to_thread(get_lemma, clean_term)).lower()
    exclude_low = {clean_term.lower(), lemma}

    results: list[dict[str, str]] = []
    seen: set[str] = set(exclude_low)

    def _push(item: dict[str, str]) -> None:
        w = " ".join(str(item.get("word") or "").strip().split())
        w_low = w.lower()
        if not w or w_low in seen:
            return
        seen.add(w_low)
        results.append(
            {
                "word": w,
                "register": str(item.get("register") or "Neutro / Falado"),
                "definition": str(item.get("definition") or "").strip(),
                "example": str(item.get("example") or "").strip(),
            }
        )

    # 1. Curated register/nuance database (instant, high pedagogical quality)
    base_key = _SYNONYM_REVERSE_INDEX.get(clean_term.lower()) or _SYNONYM_REVERSE_INDEX.get(lemma)
    if base_key and base_key in SYNONYM_NUANCE_DB:
        if base_key.lower() not in seen:
            _push(
                {
                    "word": base_key,
                    "register": "Neutro / Falado",
                    "definition": f"Standard direct equivalent for '{clean_term}'.",
                    "example": "",
                }
            )
        for entry in SYNONYM_NUANCE_DB[base_key]:
            _push(entry)
            if len(results) >= safe_limit:
                break

    # 2. Local NLTK WordNet synsets (100% offline, instant)
    if len(results) < safe_limit and not is_multi:
        wn_items = await asyncio.to_thread(
            _wordnet_synonyms_sync, lemma, seen, safe_limit - len(results)
        )
        for entry in wn_items:
            _push(entry)
            if len(results) >= safe_limit:
                break

    # 3. Free Datamuse API fallback (definitions + frequency metadata) if still fewer than 3
    if len(results) < min(3, safe_limit):
        query_dm = quote(lemma or clean_term.lower())
        url_syn = f"https://api.datamuse.com/words?rel_syn={query_dm}&md=df&max=8"
        url_ml = f"https://api.datamuse.com/words?ml={query_dm}&md=df&max=8"
        try:
            client = get_shared_http_client()
            dm_headers = {"User-Agent": REVERSO_HEADERS["User-Agent"], "Accept": "application/json"}
            r_syn, r_ml = await asyncio.gather(
                client.get(url_syn, headers=dm_headers, timeout=3.5),
                client.get(url_ml, headers=dm_headers, timeout=3.5),
                return_exceptions=True,
            )
            for resp in (r_syn, r_ml):
                if len(results) >= safe_limit:
                    break
                if isinstance(resp, Exception) or resp.status_code != 200:
                    continue
                for row in resp.json() or []:
                    w = str(row.get("word") or "").strip()
                    if not w or not re.fullmatch(r"[a-zA-Z]+(?:[ '-][a-zA-Z]+)*", w):
                        continue
                    defs = row.get("defs") or []
                    def_text = ""
                    if defs and isinstance(defs[0], str):
                        parts_def = defs[0].split("\t", 1)
                        def_text = parts_def[1].strip() if len(parts_def) > 1 else defs[0].strip()
                    freq_val = None
                    for tag in row.get("tags") or []:
                        if isinstance(tag, str) and tag.startswith("f:"):
                            try:
                                freq_val = float(tag[2:])
                            except ValueError:
                                pass
                    _push(
                        {
                            "word": w,
                            "register": _classify_synonym_register(w, def_text, freq_val),
                            "definition": def_text[:140] if def_text else f"Equivalent of '{clean_term}'.",
                            "example": "",
                        }
                    )
                    if len(results) >= safe_limit:
                        break
        except Exception:
            pass

    payload = {
        "term": clean_term,
        "lemma": lemma,
        "synonyms": results[:safe_limit],
    }
    _SYNONYM_CACHE[cache_key] = payload
    _SYNONYM_CACHE.move_to_end(cache_key)
    while len(_SYNONYM_CACHE) > _SYNONYM_CACHE_MAX:
        _SYNONYM_CACHE.popitem(last=False)
    return payload


def _generate_word_inflections(base_word: str) -> set[str]:
    w = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", (base_word or "").strip()).lower()
    if not w:
        return set()
    forms = {w}
    if w in _IRREGULAR_VERB_FORMS:
        forms.update(_IRREGULAR_VERB_FORMS[w])
    # Regular inflections (plural, 3rd person, past, gerund, comparative/superlative)
    forms.add(f"{w}s")
    if w.endswith(("s", "x", "z", "ch", "sh", "o")):
        forms.add(f"{w}es")
    if w.endswith("y") and len(w) > 2 and w[-2] not in "aeiou":
        forms.add(f"{w[:-1]}ies")
        forms.add(f"{w[:-1]}ied")
        forms.add(f"{w[:-1]}ier")
        forms.add(f"{w[:-1]}iest")
    if w.endswith("e"):
        forms.add(f"{w}d")
        forms.add(f"{w}r")
        forms.add(f"{w}st")
        if len(w) > 2:
            forms.add(f"{w[:-1]}ing")
    else:
        forms.add(f"{w}ed")
        forms.add(f"{w}ing")
        forms.add(f"{w}er")
        forms.add(f"{w}est")
        # Doubled final consonant (e.g., stop -> stopped/stopping, drop -> dropped)
        if len(w) >= 3 and w[-1] not in "aeiouwxy" and w[-2] in "aeiou":
            forms.add(f"{w}{w[-1]}ed")
            forms.add(f"{w}{w[-1]}ing")
    return forms


def _match_target_expression_in_text(target_expr: str, user_text: str) -> tuple[bool, str]:
    """Check whether target_expr (single word or phrasal verb, inflected or split) appears in user_text."""
    clean_target = " ".join((target_expr or "").strip().lower().split())
    user_tokens = re.findall(r"[a-zA-Z]+(?:['’-][a-zA-Z]+)*", (user_text or "").replace("’", "'"))
    user_low = [t.lower() for t in user_tokens]
    if not clean_target or not user_low:
        return False, ""

    target_parts = clean_target.split()
    if len(target_parts) == 1:
        allowed = _generate_word_inflections(target_parts[0])
        for tok in user_low:
            if tok in allowed or target_parts[0] in fast_lemma_variants(tok):
                return True, tok
        return False, ""

    # Multi-word / phrasal verb: allow verb inflection on the first word + optional up to 4 intervening words
    head_forms = _generate_word_inflections(target_parts[0])
    tail_parts = target_parts[1:]
    for idx, tok in enumerate(user_low):
        if tok in head_forms or target_parts[0] in fast_lemma_variants(tok):
            # Look for remaining tokens in order within a window of up to 5 words
            pos = idx + 1
            matched_tail = True
            matched_words = [tok]
            for tp in tail_parts:
                tp_forms = _generate_word_inflections(tp)
                found_at = -1
                for scan in range(pos, min(len(user_low), pos + 5)):
                    if user_low[scan] in tp_forms or tp in fast_lemma_variants(user_low[scan]):
                        found_at = scan
                        break
                if found_at == -1:
                    matched_tail = False
                    break
                matched_words.append(user_low[found_at])
                pos = found_at + 1
            if matched_tail:
                return True, " ".join(matched_words)
    return False, ""


def find_paraphrase_target_in_sentence(sentence: str) -> dict | None:
    """Find a word in `sentence` that has an authentic curated or WordNet synonym for active paraphrase."""
    tokens = re.findall(r"[a-zA-Z]+(?:['’-][a-zA-Z]+)*", (sentence or "").replace("’", "'"))
    if len(tokens) < 4:
        return None

    # 1. Prefer curated high-value register/phrasal pairs first
    for raw_tok in tokens:
        low = raw_tok.lower()
        if len(low) < 3:
            continue
        variants = fast_lemma_variants(low)
        matched_base = None
        for v in [low, *sorted(variants)]:
            if v in _SYNONYM_REVERSE_INDEX:
                matched_base = _SYNONYM_REVERSE_INDEX[v]
                break
        if matched_base and matched_base in SYNONYM_NUANCE_DB:
            candidates = [
                e for e in SYNONYM_NUANCE_DB[matched_base]
                if e["word"].lower() != low and e["word"].lower() not in variants
            ]
            # Prefer phrasal verb or contrasting register for maximum learning value
            candidates.sort(
                key=lambda e: (
                    0 if "Idiomático" in e["register"] else (1 if "Formal" in e["register"] else 2)
                )
            )
            if candidates:
                chosen = candidates[0]
                return {
                    "source_word": raw_tok,
                    "target_synonym": chosen["word"],
                    "target_register": chosen["register"],
                    "target_definition": chosen["definition"],
                }

    # 2. WordNet fallback for content words >= 5 chars
    stopwords = {
        "about", "after", "again", "against", "because", "before", "being", "between",
        "could", "doing", "during", "every", "first", "found", "great", "having", "might",
        "never", "other", "people", "place", "really", "right", "should", "since", "small",
        "still", "their", "there", "these", "thing", "think", "those", "three", "through",
        "under", "until", "using", "water", "where", "which", "while", "world", "would", "years",
    }
    for raw_tok in tokens:
        low = raw_tok.lower()
        if len(low) < 5 or low in stopwords:
            continue
        lem = get_lemma(low).lower()
        wn_syns = _wordnet_synonyms_sync(lem, {low, lem}, limit=2)
        if wn_syns:
            chosen = wn_syns[0]
            return {
                "source_word": raw_tok,
                "target_synonym": chosen["word"],
                "target_register": chosen["register"],
                "target_definition": chosen["definition"],
            }
    return None


def evaluate_paraphrase_attempt(
    original_sentence: str,
    source_word: str,
    target_synonym: str,
    user_rewrite: str,
) -> dict:
    """Validate a paraphrase exercise locally: target usage + meaning/structure preservation + word diff."""
    orig = " ".join((original_sentence or "").strip().split())
    src = " ".join((source_word or "").strip().split())
    tgt = " ".join((target_synonym or "").strip().split())
    usr = " ".join((user_rewrite or "").strip().split())

    if not orig or not tgt or not usr:
        return {
            "passed": False,
            "score": 0,
            "target_used": False,
            "matched_form": "",
            "source_replaced": False,
            "preservation_pct": 0,
            "reference_sentence": orig,
            "feedback": "Digite sua frase reescrita antes de verificar.",
            "diff_tokens": [],
        }

    # Build expected reference sentence by replacing source_word with target_synonym
    if src:
        ref_sentence = re.sub(
            rf"\b{re.escape(src)}\b",
            tgt,
            orig,
            count=1,
            flags=re.IGNORECASE,
        )
    else:
        ref_sentence = orig

    target_used, matched_form = _match_target_expression_in_text(tgt, usr)
    src_still_present, _ = _match_target_expression_in_text(src, usr) if src else (False, "")
    source_replaced = not src_still_present

    # Compute LCS word-by-word diff between reference_sentence and user_rewrite
    ref_tokens = re.findall(r"[a-zA-Z]+(?:['’-][a-zA-Z]+)*", ref_sentence.replace("’", "'"))
    usr_tokens = re.findall(r"[a-zA-Z]+(?:['’-][a-zA-Z]+)*", usr.replace("’", "'"))

    tgt_words = {w.lower() for w in tgt.split()}
    matched_words_set = {w.lower() for w in matched_form.split()} if matched_form else set()

    def _norm_for_match(tok: str) -> str:
        low = tok.lower()
        if low in matched_words_set or low in tgt_words:
            # Canonicalize inflected target forms so they highlight green in the diff
            for tw in tgt_words:
                if low in _generate_word_inflections(tw) or tw in fast_lemma_variants(low):
                    return tw
        return low

    m, n = len(ref_tokens), len(usr_tokens)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        a = _norm_for_match(ref_tokens[i])
        for j in range(n - 1, -1, -1):
            b = _norm_for_match(usr_tokens[j])
            if a == b:
                dp[i][j] = dp[i + 1][j + 1] + 1
            else:
                dp[i][j] = dp[i + 1][j] if dp[i + 1][j] >= dp[i][j + 1] else dp[i][j + 1]

    diff_tokens: list[dict[str, str]] = []
    i = j = 0
    matched_count = 0
    while i < m and j < n:
        a = _norm_for_match(ref_tokens[i])
        b = _norm_for_match(usr_tokens[j])
        if a == b:
            diff_tokens.append({"text": usr_tokens[j], "status": "equal"})
            matched_count += 1
            i += 1
            j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            diff_tokens.append({"text": ref_tokens[i], "status": "missing"})
            i += 1
        else:
            diff_tokens.append({"text": usr_tokens[j], "status": "extra"})
            j += 1
    while i < m:
        diff_tokens.append({"text": ref_tokens[i], "status": "missing"})
        i += 1
    while j < n:
        diff_tokens.append({"text": usr_tokens[j], "status": "extra"})
        j += 1

    # Preservation score (F1 overlap against reference tokens)
    preservation_pct = round((2 * matched_count / max(1, m + n)) * 100)

    # Composite score: 45% target expression usage + 15% source replacement + 40% structure/meaning preservation
    score = 0
    if target_used:
        score += 45
    if source_replaced:
        score += 15
    score += round(preservation_pct * 0.40)
    score = max(0, min(100, score))

    passed = target_used and source_replaced and preservation_pct >= 55

    if not target_used:
        feedback = f"O termo obrigatório '{tgt}' (ou sua flexão) não foi encontrado na sua reescrita."
    elif not source_replaced:
        feedback = f"Você usou '{matched_form}', mas manteve o termo original '{src}'. Tente substituí-lo completamente."
    elif preservation_pct < 55:
        feedback = f"Bom uso de '{matched_form}', mas parte da estrutura/sentido original mudou ({preservation_pct}% de preservação)."
    elif score >= 90:
        feedback = f"Excelente reescrita! Uso preciso de '{matched_form}' preservando o sentido original."
    else:
        feedback = f"Muito bom! '{matched_form}' aplicado corretamente com {preservation_pct}% de fidelidade à frase."

    return {
        "passed": passed,
        "score": score,
        "target_used": target_used,
        "matched_form": matched_form,
        "source_replaced": source_replaced,
        "preservation_pct": preservation_pct,
        "reference_sentence": ref_sentence,
        "feedback": feedback,
        "diff_tokens": diff_tokens,
    }


# =============================================================================
# Block 2: Separable Phrasal Verb Detector, ~150 Irregular Verbs, Grammar Cloze
# =============================================================================

# Curated map: (verb_base, particle) -> short idiomatic meaning
SEPARABLE_PHRASAL_VERBS: dict[tuple[str, str], str] = {
    ("turn", "down"): "recusar (oferta/pedido) ou abaixar volume",
    ("turn", "up"): "aumentar volume/intensidade ou aparecer",
    ("turn", "on"): "ligar (aparelho/luz)",
    ("turn", "off"): "desligar (aparelho/luz) ou desanimar",
    ("turn", "in"): "entregar (trabalho/relatório) ou ir dormir",
    ("turn", "out"): "resultar / produzir / apagar (luz)",
    ("turn", "over"): "entregar / transferir / virar",
    ("figure", "out"): "descobrir, decifrar ou resolver",
    ("pick", "up"): "buscar alguém, pegar, aprender ou comprar rápido",
    ("pick", "out"): "escolher com cuidado",
    ("put", "off"): "adiar ou desanimar alguém",
    ("put", "on"): "vestir, colocar ou ligar",
    ("put", "out"): "apagar (fogo), lançar ou incomodar",
    ("put", "away"): "guardar no lugar",
    ("put", "down"): "largar, anotar ou menosprezar",
    ("put", "up"): "hospedar, erguer ou aumentar",
    ("put", "back"): "devolver ao lugar ou adiar",
    ("bring", "up"): "mencionar um assunto ou criar (filhos)",
    ("bring", "back"): "trazer de volta / fazer lembrar",
    ("bring", "out"): "lançar ou realçar uma qualidade",
    ("bring", "down"): "derrubar ou reduzir",
    ("bring", "about"): "provocar / causar (mudança)",
    ("call", "off"): "cancelar (evento/plano)",
    ("call", "back"): "retornar ligação",
    ("call", "out"): "chamar atenção / expor erro",
    ("call", "up"): "telefonar ou convocar",
    ("give", "up"): "desistir ou abandonar um hábito",
    ("give", "away"): "doar ou revelar (segredo)",
    ("give", "back"): "devolver algo emprestado",
    ("give", "out"): "distribuir",
    ("look", "up"): "pesquisar/consultar (palavra/informação)",
    ("look", "over"): "revisar rapidamente",
    ("make", "up"): "inventar (história), compor ou compensar",
    ("make", "out"): "distinguir / entender com dificuldade",
    ("take", "over"): "assumir controle / liderança",
    ("take", "off"): "tirar (roupa) ou tirar folga",
    ("take", "out"): "levar para fora / sacar / convidar",
    ("take", "up"): "começar hobby ou ocupar espaço/tempo",
    ("take", "down"): "anotar ou remover/desmontar",
    ("take", "back"): "retirar o que disse ou devolver produto",
    ("take", "in"): "absorver/entender ou acolher",
    ("work", "out"): "resolver, calcular ou dar certo",
    ("break", "down"): "dividir em partes ou derrubar",
    ("break", "up"): "encerrar / separar",
    ("break", "off"): "interromper abruptamente",
    ("carry", "out"): "executar / realizar (plano/pesquisa)",
    ("check", "out"): "conferir / examinar algo",
    ("check", "over"): "inspecionar cuidadosamente",
    ("clean", "up"): "limpar completamente",
    ("clear", "up"): "esclarecer (dúvida) ou arrumar",
    ("close", "down"): "fechar definitivamente (negócio)",
    ("cut", "off"): "cortar fornecimento ou interromper alguém",
    ("cut", "out"): "cortar / eliminar",
    ("cut", "down"): "reduzir consumo ou derrubar",
    ("cut", "back"): "cortar gastos / reduzir",
    ("do", "over"): "refazer do zero",
    ("drop", "off"): "deixar alguém/encomenda em algum lugar",
    ("fill", "in"): "preencher (formulário) ou atualizar alguém",
    ("fill", "out"): "preencher formulário completo",
    ("fill", "up"): "encher completamente",
    ("find", "out"): "descobrir informação",
    ("get", "across"): "transmitir/comunicar uma ideia claramente",
    ("get", "back"): "recuperar algo",
    ("hand", "in"): "entregar (tarefa/documento)",
    ("hand", "out"): "distribuir (folhetos/materiais)",
    ("hand", "over"): "entregar controle ou posse",
    ("hang", "up"): "pendurar ou desligar telefone",
    ("hold", "up"): "atrasar ou sustentar",
    ("hold", "back"): "conter / reter (emoção/informação)",
    ("hold", "off"): "adiar / segurar",
    ("keep", "up"): "manter o ritmo / nível",
    ("keep", "out"): "manter fora",
    ("keep", "down"): "manter baixo (volume/custos)",
    ("kick", "off"): "dar início a um evento/reunião",
    ("lay", "off"): "demitir (por corte de custos)",
    ("lay", "out"): "expor/organizar plano claramente",
    ("leave", "out"): "omitir / deixar de fora",
    ("leave", "behind"): "deixar para trás",
    ("let", "down"): "decepcionar alguém",
    ("let", "in"): "deixar entrar",
    ("let", "out"): "liberar / deixar sair",
    ("line", "up"): "organizar / alinhar",
    ("mix", "up"): "confundir / misturar",
    ("pass", "on"): "repassar (informação/recado)",
    ("pass", "up"): "deixar passar uma oportunidade",
    ("pay", "back"): "pagar de volta / retribuir",
    ("pay", "off"): "quitar (dívida) ou valer a pena",
    ("point", "out"): "apontar / destacar um detalhe",
    ("pull", "off"): "conseguir realizar algo difícil",
    ("pull", "over"): "encostar o carro",
    ("rule", "out"): "descartar (possibilidade/opção)",
    ("send", "back"): "devolver pelo correio / mandar de volta",
    ("set", "up"): "configurar, montar ou fundar",
    ("set", "aside"): "reservar (tempo/dinheiro)",
    ("set", "back"): "atrasar o progresso ou custar caro",
    ("show", "off"): "ostentar / exibir",
    ("shut", "down"): "desligar sistema ou encerrar empresa",
    ("shut", "off"): "cortar/desligar fluxo",
    ("sort", "out"): "resolver / organizar confusão",
    ("spell", "out"): "explicar tim-tim por tim-tim",
    ("sum", "up"): "resumir os pontos principais",
    ("switch", "on"): "ligar interruptor/recurso",
    ("switch", "off"): "desligar interruptor/recurso",
    ("switch", "up"): "variar / mudar rotina",
    ("talk", "over"): "discutir com calma antes de decidir",
    ("think", "over"): "refletir bem antes de decidir",
    ("think", "through"): "pensar em todas as consequências",
    ("throw", "away"): "jogar fora / desperdiçar",
    ("throw", "out"): "descartar ou expulsar",
    ("try", "on"): "experimentar (roupa)",
    ("try", "out"): "testar na prática",
    ("use", "up"): "consumir até acabar",
    ("wear", "out"): "desgastar ou deixar exausto",
    ("win", "over"): "conquistar o apoio de alguém",
    ("wipe", "out"): "eliminar completamente",
    ("wrap", "up"): "concluir / encerrar reunião ou tarefa",
    ("write", "down"): "anotar no papel",
}

# Build fast reverse lookup: inflected_verb_form -> set of base verbs present in SEPARABLE_PHRASAL_VERBS
_SEPARABLE_BASE_VERBS: set[str] = {v for (v, _p) in SEPARABLE_PHRASAL_VERBS}
_SEPARABLE_PARTICLES_BY_VERB: dict[str, set[str]] = {}
for _vb, _pt in SEPARABLE_PHRASAL_VERBS:
    _SEPARABLE_PARTICLES_BY_VERB.setdefault(_vb, set()).add(_pt)

_SEPARABLE_FORM_TO_BASE: dict[str, set[str]] = {}
for _vb in _SEPARABLE_BASE_VERBS:
    for _form in _generate_word_inflections(_vb):
        _SEPARABLE_FORM_TO_BASE.setdefault(_form, set()).add(_vb)


def detect_separable_phrasal_verbs(sentence: str) -> list[dict]:
    """Detect separable phrasal verbs where verb and particle are separated by 1-4 words (or adjacent)."""
    clean_sent = (sentence or "").replace("’", "'").strip()
    if not clean_sent:
        return []

    tokens = re.findall(r"[a-zA-Z]+(?:['-][a-zA-Z]+)*", clean_sent)
    if len(tokens) < 2:
        return []

    low_tokens = [t.lower() for t in tokens]
    matches: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()

    for i, tok_low in enumerate(low_tokens):
        base_candidates = _SEPARABLE_FORM_TO_BASE.get(tok_low)
        if not base_candidates:
            continue

        # Scan 1..4 intervening words first (gap = 2..5 positions ahead), then adjacent (gap = 1)
        for base_v in sorted(base_candidates):
            valid_particles = _SEPARABLE_PARTICLES_BY_VERB.get(base_v, set())
            best_j = -1
            # Prioritize separated phrasal verbs (1 to 4 intervening words)
            for gap in (2, 3, 4, 5):
                j = i + gap
                if j >= len(low_tokens):
                    break
                if low_tokens[j] in valid_particles:
                    best_j = j
                    break
            # Also allow adjacent if no separated match found for this verb
            if best_j == -1 and i + 1 < len(low_tokens) and low_tokens[i + 1] in valid_particles:
                best_j = i + 1

            if best_j != -1:
                particle = low_tokens[best_j]
                pair_key = (base_v, particle)
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                intervening = best_j - i - 1
                matches.append(
                    {
                        "phrasal_verb": f"{base_v} {particle}",
                        "display_pattern": f"{base_v} ... {particle}" if intervening >= 1 else f"{base_v} {particle}",
                        "verb_matched": tokens[i],
                        "particle_matched": tokens[best_j],
                        "verb_idx": i,
                        "particle_idx": best_j,
                        "intervening_count": intervening,
                        "separated": intervening >= 1,
                        "meaning": SEPARABLE_PHRASAL_VERBS.get(pair_key, ""),
                    }
                )

    # Sort separated phrasal verbs first (1..4 intervening words)
    matches.sort(key=lambda m: (0 if m["separated"] else 1, m["verb_idx"]))
    return matches[:4]


# =============================================================================
# Complete Curated Table of 150 Essential English Irregular Verbs
# Tuple format: (base, past_simple, past_participle, pt_meaning, freq_tier)
# =============================================================================
_IRREGULAR_VERBS_RAW: list[tuple[str, str, str, str, str]] = [
    ("be", "was/were", "been", "ser / estar", "core"),
    ("have", "had", "had", "ter", "core"),
    ("do", "did", "done", "fazer", "core"),
    ("say", "said", "said", "dizer", "core"),
    ("go", "went", "gone", "ir", "core"),
    ("get", "got", "gotten/got", "obter / conseguir / ficar", "core"),
    ("make", "made", "made", "fazer / criar", "core"),
    ("know", "knew", "known", "saber / conhecer", "core"),
    ("think", "thought", "thought", "pensar / achar", "core"),
    ("take", "took", "taken", "pegar / levar / tomar", "core"),
    ("see", "saw", "seen", "ver", "core"),
    ("come", "came", "come", "vir", "core"),
    ("give", "gave", "given", "dar", "core"),
    ("find", "found", "found", "encontrar / achar", "core"),
    ("tell", "told", "told", "contar / dizer a alguém", "core"),
    ("become", "became", "become", "tornar-se", "core"),
    ("show", "showed", "shown/showed", "mostrar", "core"),
    ("leave", "left", "left", "sair / deixar", "core"),
    ("feel", "felt", "felt", "sentir", "core"),
    ("put", "put", "put", "colocar / pôr", "core"),
    ("bring", "brought", "brought", "trazer", "core"),
    ("begin", "began", "begun", "começar", "core"),
    ("keep", "kept", "kept", "manter / guardar", "core"),
    ("hold", "held", "held", "segurar / realizar", "core"),
    ("write", "wrote", "written", "escrever", "core"),
    ("stand", "stood", "stood", "ficar de pé / suportar", "core"),
    ("hear", "heard", "heard", "ouvir", "core"),
    ("let", "let", "let", "deixar / permitir", "core"),
    ("mean", "meant", "meant", "significar / querer dizer", "core"),
    ("set", "set", "set", "definir / configurar / pôr", "core"),
    ("meet", "met", "met", "encontrar / conhecer", "core"),
    ("run", "ran", "run", "correr / administrar", "core"),
    ("pay", "paid", "paid", "pagar", "core"),
    ("sit", "sat", "sat", "sentar-se", "core"),
    ("speak", "spoke", "spoken", "falar", "core"),
    ("lie", "lay", "lain", "deitar-se / jazer", "core"),
    ("lead", "led", "led", "liderar / conduzir", "core"),
    ("read", "read", "read", "ler", "core"),
    ("grow", "grew", "grown", "crescer / cultivar", "core"),
    ("lose", "lost", "lost", "perder", "core"),
    ("fall", "fell", "fallen", "cair", "core"),
    ("send", "sent", "sent", "enviar", "core"),
    ("build", "built", "built", "construir", "core"),
    ("understand", "understood", "understood", "entender / compreender", "core"),
    ("draw", "drew", "drawn", "desenhar / atrair / sacar", "core"),
    ("break", "broke", "broken", "quebrar", "core"),
    ("spend", "spent", "spent", "gastar / passar (tempo)", "core"),
    ("cut", "cut", "cut", "cortar", "core"),
    ("rise", "rose", "risen", "subir / levantar-se", "core"),
    ("drive", "drove", "driven", "dirigir / impulsionar", "core"),
    ("buy", "bought", "bought", "comprar", "core"),
    ("wear", "wore", "worn", "vestir / usar (roupa)", "core"),
    ("choose", "chose", "chosen", "escolher", "core"),
    ("eat", "ate", "eaten", "comer", "core"),
    ("drink", "drank", "drunk", "beber", "core"),
    ("sleep", "slept", "slept", "dormir", "core"),
    ("sell", "sold", "sold", "vender", "core"),
    ("win", "won", "won", "vencer / ganhar", "core"),
    ("teach", "taught", "taught", "ensinar", "core"),
    ("catch", "caught", "caught", "pegar / capturar", "core"),
    ("fight", "fought", "fought", "lutar / brigar", "core"),
    ("throw", "threw", "thrown", "jogar / arremessar", "core"),
    ("forget", "forgot", "forgotten", "esquecer", "core"),
    ("fly", "flew", "flown", "voar", "core"),
    ("hit", "hit", "hit", "bater / atingir", "core"),
    ("hurt", "hurt", "hurt", "machucar / doer", "core"),
    ("cost", "cost", "cost", "custar", "core"),
    ("shut", "shut", "shut", "fechar", "core"),
    ("sing", "sang", "sung", "cantar", "core"),
    ("swim", "swam", "swum", "nadar", "core"),
    ("ring", "rang", "rung", "tocar (sino/telefone)", "common"),
    ("wake", "woke", "woken", "acordar", "common"),
    ("hide", "hid", "hidden", "esconder", "common"),
    ("ride", "rode", "ridden", "andar de (moto/cavalo/bike)", "common"),
    ("bite", "bit", "bitten", "morder", "common"),
    ("blow", "blew", "blown", "soprar / estourar", "common"),
    ("burn", "burned/burnt", "burned/burnt", "queimar", "common"),
    ("deal", "dealt", "dealt", "lidar / negociar", "common"),
    ("dig", "dug", "dug", "cavar", "common"),
    ("dream", "dreamed/dreamt", "dreamed/dreamt", "sonhar", "common"),
    ("feed", "fed", "fed", "alimentar", "common"),
    ("fit", "fit/fitted", "fit/fitted", "caber / servir", "common"),
    ("forgive", "forgave", "forgiven", "perdoar", "common"),
    ("freeze", "froze", "frozen", "congelar", "common"),
    ("hang", "hung", "hung", "pendurar", "common"),
    ("lay", "laid", "laid", "colocar / pôr / deitar (algo)", "common"),
    ("learn", "learned/learnt", "learned/learnt", "aprender", "common"),
    ("lend", "lent", "lent", "emprestar", "common"),
    ("light", "lit/lighted", "lit/lighted", "acender / iluminar", "common"),
    ("quit", "quit", "quit", "desistir / parar / pedir demissão", "common"),
    ("shake", "shook", "shaken", "sacudir / tremer", "common"),
    ("shine", "shone", "shone", "brilhar", "common"),
    ("shoot", "shot", "shot", "atirar / filmar", "common"),
    ("sink", "sank", "sunk", "afundar", "common"),
    ("slide", "slid", "slid", "deslizar / escorregar", "common"),
    ("smell", "smelled/smelt", "smelled/smelt", "cheirar", "common"),
    ("spell", "spelled/spelt", "spelled/spelt", "soletrar", "common"),
    ("spill", "spilled/spilt", "spilled/spilt", "derramar", "common"),
    ("split", "split", "split", "dividir / rachar", "common"),
    ("spread", "spread", "spread", "espalhar", "common"),
    ("steal", "stole", "stolen", "roubar / furtar", "common"),
    ("stick", "stuck", "stuck", "grudar / enfiar / persistir", "common"),
    ("strike", "struck", "struck/stricken", "golpear / atingir / fazer greve", "common"),
    ("swear", "swore", "sworn", "jurar / xingar", "common"),
    ("sweep", "swept", "swept", "varrer", "common"),
    ("tear", "tore", "torn", "rasgar", "common"),
    ("bet", "bet", "bet", "apostar", "common"),
    ("beat", "beat", "beaten", "bater / derrotar", "common"),
    ("bend", "bent", "bent", "dobrar / curvar", "common"),
    ("bleed", "bled", "bled", "sangrar", "common"),
    ("burst", "burst", "burst", "estourar / irromper", "common"),
    ("cast", "cast", "cast", "lançar / escalar (elenco)", "common"),
    ("freeze", "froze", "frozen", "congelar", "common"),
    ("kneel", "knelt/kneeled", "knelt/kneeled", "ajoelhar-se", "common"),
    ("lean", "leaned/leant", "leaned/leant", "inclinar-se / apoiar-se", "common"),
    ("leap", "leapt/leaped", "leapt/leaped", "saltar / pular", "common"),
    ("prove", "proved", "proven/proved", "provar", "common"),
    ("seek", "sought", "sought", "buscar / procurar", "common"),
    ("shrink", "shrank/shrunk", "shrunk", "encolher", "common"),
    ("spin", "spun", "spun", "girar / rodar", "common"),
    ("spoil", "spoiled/spoilt", "spoiled/spoilt", "estragar / mimar", "common"),
    ("swing", "swung", "swung", "balançar", "common"),
    ("upset", "upset", "upset", "chatear / transtornar", "common"),
    ("withdraw", "withdrew", "withdrawn", "retirar / sacar (dinheiro)", "common"),
    ("arise", "arose", "arisen", "surgir / levantar-se", "advanced"),
    ("awake", "awoke", "awoken", "despertar", "advanced"),
    ("bear", "bore", "borne/born", "suportar / carregar / dar à luz", "advanced"),
    ("bid", "bid/bade", "bid/bidden", "dar lance / ordenar", "advanced"),
    ("bind", "bound", "bound", "vincular / amarrar", "advanced"),
    ("breed", "bred", "bred", "criar (animais) / gerar", "advanced"),
    ("broadcast", "broadcast", "broadcast", "transmitir (TV/rádio)", "advanced"),
    ("cling", "clung", "clung", "agarrar-se / apegar-se", "advanced"),
    ("creep", "crept", "crept", "rastejar / avançar devagar", "advanced"),
    ("flee", "fled", "fled", "fugir", "advanced"),
    ("fling", "flung", "flung", "arremessar com força", "advanced"),
    ("forbid", "forbade", "forbidden", "proibir", "advanced"),
    ("forecast", "forecast", "forecast", "prever (tempo/economia)", "advanced"),
    ("foresee", "foresaw", "foreseen", "prever / antecipar", "advanced"),
    ("grind", "ground", "ground", "moer / triturar", "advanced"),
    ("overcome", "overcame", "overcome", "superar / vencer", "advanced"),
    ("overtake", "overtook", "overtaken", "ultrapassar", "advanced"),
    ("plead", "pled/pleaded", "pled/pleaded", "implorar / alegar (tribunal)", "advanced"),
    ("rebuild", "rebuilt", "rebuilt", "reconstruir", "advanced"),
    ("shed", "shed", "shed", "derramar / soltar / livrar-se", "advanced"),
    ("shrink", "shrank", "shrunk", "encolher", "advanced"),
    ("slay", "slew", "slain", "abater / matar", "advanced"),
    ("sling", "slung", "slung", "atirar / pendurar no ombro", "advanced"),
    ("sow", "sowed", "sown/sowed", "semear", "advanced"),
    ("speed", "sped/speeded", "sped/speeded", "acelerar", "advanced"),
    ("spring", "sprang", "sprung", "saltar / brotar", "advanced"),
    ("sting", "stung", "stung", "picar / arder", "advanced"),
    ("stink", "stank/stunk", "stunk", "feder", "advanced"),
    ("stride", "strode", "stridden", "caminhar a passos largos", "advanced"),
    ("strive", "strove/strived", "striven/strived", "esforçar-se", "advanced"),
    ("swell", "swelled", "swollen/swelled", "inchar", "advanced"),
    ("thrust", "thrust", "thrust", "empurrar com força", "advanced"),
    ("tread", "trod", "trodden/trod", "pisar", "advanced"),
    ("undergo", "underwent", "undergone", "passar por / submeter-se a", "advanced"),
    ("undertake", "undertook", "undertaken", "empreender / assumir", "advanced"),
    ("undo", "undid", "undone", "desfazer", "advanced"),
    ("uphold", "upheld", "upheld", "defender / manter (lei/decisão)", "advanced"),
    ("weave", "wove/weaved", "woven/weaved", "tecer / entrelaçar", "advanced"),
    ("weep", "wept", "wept", "chorar", "advanced"),
    ("wind", "wound", "wound", "enrolar / dar corda / serpenteiar", "advanced"),
    ("withhold", "withheld", "withheld", "reter / ocultar", "advanced"),
    ("withstand", "withstood", "withstood", "resistir / suportar", "advanced"),
    ("wring", "wrung", "wrung", "torcer / espremer", "advanced"),
]

# Deduplicate while preserving order (gives ~162 unique high-value irregular verbs)
_IRREGULAR_SEEN: set[str] = set()
IRREGULAR_VERBS_DB: list[dict[str, str]] = []
for _b, _p, _pp, _pt, _fr in _IRREGULAR_VERBS_RAW:
    if _b in _IRREGULAR_SEEN:
        continue
    _IRREGULAR_SEEN.add(_b)
    IRREGULAR_VERBS_DB.append(
        {
            "base": _b,
            "past": _p,
            "participle": _pp,
            "pt": _pt,
            "freq": _fr,
        }
    )

# Natural context sentences for core/common irregular verbs (Past Simple & Past Participle)
_IRREGULAR_CONTEXT_BANK: dict[str, dict[str, tuple[str, str]]] = {
    "be": {
        "past": ("Yesterday, the conference [ ___ ] far more engaging than I expected.", "Ontem, a conferência foi muito mais envolvente do que eu esperava."),
        "participle": ("She has [ ___ ] a dedicated team lead for five years.", "Ela tem sido uma líder de equipe dedicada por cinco anos."),
    },
    "go": {
        "past": ("Last weekend, we [ ___ ] to a quiet bookstore downtown.", "No último fim de semana, fomos a uma livraria tranquila no centro."),
        "participle": ("Have you ever [ ___ ] hiking in the mountains at sunrise?", "Você já foi fazer trilha nas montanhas ao nascer do sol?"),
    },
    "speak": {
        "past": ("Yesterday, she [ ___ ] to the manager for two hours about the project.", "Ontem, ela falou com o gerente por duas horas sobre o projeto."),
        "participle": ("Have you [ ___ ] with the client since Monday?", "Você falou com o cliente desde segunda-feira?"),
    },
    "write": {
        "past": ("He [ ___ ] a thoughtful letter explaining his decision.", "Ele escreveu uma carta atenciosa explicando sua decisão."),
        "participle": ("Have you ever [ ___ ] a technical report in English?", "Você já escreveu um relatório técnico em inglês?"),
    },
    "take": {
        "past": ("She [ ___ ] a deep breath before walking onto the stage.", "Ela respirou fundo antes de subir ao palco."),
        "participle": ("They have [ ___ ] every possible precaution to avoid delays.", "Eles tomaram todas as precauções possíveis para evitar atrasos."),
    },
    "give": {
        "past": ("My mentor [ ___ ] me honest feedback on my presentation.", "Meu mentor me deu um feedback sincero sobre minha apresentação."),
        "participle": ("We have [ ___ ] them enough time to review the contract.", "Nós demos a eles tempo suficiente para revisar o contrato."),
    },
    "choose": {
        "past": ("After comparing three options, they [ ___ ] the simplest design.", "Depois de comparar três opções, eles escolheram o design mais simples."),
        "participle": ("She has [ ___ ] to focus on immersion rather than grammar drills alone.", "Ela escolheu focar na imersão em vez de apenas exercícios de gramática."),
    },
    "break": {
        "past": ("The sudden storm [ ___ ] several branches along the avenue.", "A tempestade repentina quebrou vários galhos ao longo da avenida."),
        "participle": ("Someone has [ ___ ] the glass door near the entrance.", "Alguém quebrou a porta de vidro perto da entrada."),
    },
    "begin": {
        "past": ("The workshop [ ___ ] right on schedule at nine o'clock.", "O workshop começou exatamente no horário às nove horas."),
        "participle": ("The leaves have already [ ___ ] to change color this autumn.", "As folhas já começaram a mudar de cor neste outono."),
    },
    "see": {
        "past": ("I [ ___ ] an inspiring documentary about language acquisition last night.", "Eu vi um documentário inspirador sobre aquisição de idiomas ontem à noite."),
        "participle": ("Have you [ ___ ] the latest updates to the dashboard?", "Você viu as últimas atualizações do painel?"),
    },
    "know": {
        "past": ("She immediately [ ___ ] that something was wrong with the audio.", "Ela soube imediatamente que algo estava errado com o áudio."),
        "participle": ("We have [ ___ ] each other since our first year of college.", "Nós nos conhecemos desde o nosso primeiro ano de faculdade."),
    },
    "find": {
        "past": ("He [ ___ ] a clever workaround for the formatting bug.", "Ele encontrou uma solução inteligente para o erro de formatação."),
        "participle": ("Researchers have [ ___ ] a strong link between sleep and memory.", "Pesquisadores encontraram uma forte ligação entre sono e memória."),
    },
    "bring": {
        "past": ("She [ ___ ] homemade snacks for the entire study group.", "Ela trouxe lanches caseiros para todo o grupo de estudos."),
        "participle": ("The new policy has [ ___ ] noticeable improvements in morale.", "A nova política trouxe melhorias visíveis no moral."),
    },
    "buy": {
        "past": ("I [ ___ ] noise-canceling headphones to focus better while reading.", "Comprei fones com cancelamento de ruído para focar melhor durante a leitura."),
        "participle": ("Have you [ ___ ] the tickets for Saturday's concert yet?", "Você já comprou os ingressos para o show de sábado?"),
    },
    "teach": {
        "past": ("That experience [ ___ ] me how to stay calm under pressure.", "Aquela experiência me ensinou como manter a calma sob pressão."),
        "participle": ("She has [ ___ ] English to adult learners for over a decade.", "Ela ensina inglês para alunos adultos há mais de uma década."),
    },
    "catch": {
        "past": ("We barely [ ___ ] the last train back to the city.", "Nós mal conseguimos pegar o último trem de volta para a cidade."),
        "participle": ("He has [ ___ ] a cold after walking home in the rain.", "Ele pegou um resfriado depois de voltar para casa a pé na chuva."),
    },
    "think": {
        "past": ("I [ ___ ] the interview went much better than expected.", "Eu achei que a entrevista foi muito melhor do que o esperado."),
        "participle": ("Have you [ ___ ] about moving closer to your office?", "Você já pensou em se mudar para mais perto do escritório?"),
    },
    "forget": {
        "past": ("Oops, I [ ___ ] to attach the PDF before sending the email.", "Ops, esqueci de anexar o PDF antes de enviar o e-mail."),
        "participle": ("I have completely [ ___ ] the name of that restaurant.", "Esqueci completamente o nome daquele restaurante."),
    },
    "drive": {
        "past": ("They [ ___ ] along the coastal highway for three hours.", "Eles dirigiram pela rodovia costeira por três horas."),
        "participle": ("Have you ever [ ___ ] across the country in winter?", "Você já dirigiu atravessando o país no inverno?"),
    },
    "wear": {
        "past": ("She [ ___ ] a warm wool coat to the outdoor market.", "Ela vestiu um casaco quente de lã para ir à feira ao ar livre."),
        "participle": ("He has [ ___ ] those same running shoes for two marathons.", "Ele usou aqueles mesmos tênis de corrida por duas maratonas."),
    },
    "fall": {
        "past": ("Temperatures [ ___ ] sharply right after sunset.", "As temperaturas caíram bruscamente logo após o pôr do sol."),
        "participle": ("Sales have [ ___ ] slightly compared to last quarter.", "As vendas caíram ligeiramente em comparação ao trimestre passado."),
    },
    "fly": {
        "past": ("We [ ___ ] overnight and landed in Lisbon early in the morning.", "Nós voamos durante a noite e pousamos em Lisboa bem cedo."),
        "participle": ("She has [ ___ ] over fifty thousand miles this year.", "Ela voou mais de cinquenta mil milhas este ano."),
    },
    "grow": {
        "past": ("The small startup [ ___ ] into an international company in three years.", "A pequena startup cresceu e virou uma empresa internacional em três anos."),
        "participle": ("My confidence in speaking has [ ___ ] steadily since January.", "Minha confiança para falar cresceu continuamente desde janeiro."),
    },
    "hide": {
        "past": ("The cat [ ___ ] under the sofa during the thunderstorm.", "O gato se escondeu embaixo do sofá durante a tempestade."),
        "participle": ("Someone has [ ___ ] the spare key behind the flowerpot.", "Alguém escondeu a chave reserva atrás do vaso de flores."),
    },
    "steal": {
        "past": ("A pickpocket [ ___ ] his wallet on the crowded subway.", "Um batedor de carteira roubou a carteira dele no metrô lotado."),
        "participle": ("My bicycle was [ ___ ] right outside the library.", "Minha bicicleta foi roubada bem em frente à biblioteca."),
    },
    "freeze": {
        "past": ("The lake [ ___ ] solid after a week of sub-zero weather.", "O lago congelou completamente após uma semana de clima abaixo de zero."),
        "participle": ("The screen has [ ___ ] twice since I opened the video editor.", "A tela congelou duas vezes desde que abri o editor de vídeo."),
    },
    "drink": {
        "past": ("He [ ___ ] two cups of espresso before starting the night shift.", "Ele bebeu duas xícaras de café expresso antes de começar o turno da noite."),
        "participle": ("Have you [ ___ ] enough water today?", "Você bebeu água suficiente hoje?"),
    },
    "eat": {
        "past": ("We [ ___ ] dinner at a tiny Italian place near the harbor.", "Nós jantamos em um pequeno restaurante italiano perto do porto."),
        "participle": ("Have you already [ ___ ] breakfast this morning?", "Você já tomou café da manhã hoje?"),
    },
    "swim": {
        "past": ("She [ ___ ] twenty laps before going to work.", "Ela nadou vinte voltas antes de ir trabalhar."),
        "participle": ("I have never [ ___ ] in water that cold.", "Eu nunca nadei em uma água tão fria."),
    },
    "sing": {
        "past": ("The crowd [ ___ ] the chorus at the top of their lungs.", "A multidão cantou o refrão a plenos pulmões."),
        "participle": ("That song has been [ ___ ] in stadiums around the world.", "Essa música foi cantada em estádios ao redor do mundo."),
    },
    "throw": {
        "past": ("He [ ___ ] the crumpled receipt into the recycling bin.", "Ele jogou o recibo amassado na lixeira de reciclagem."),
        "participle": ("I shouldn't have [ ___ ] away the instruction manual.", "Eu não deveria ter jogado fora o manual de instruções."),
    },
    "draw": {
        "past": ("The architect [ ___ ] a quick sketch on the back of a napkin.", "O arquiteto desenhou um esboço rápido no verso de um guardanapo."),
        "participle": ("The exhibition has [ ___ ] thousands of visitors this month.", "A exposição atraiu milhares de visitantes este mês."),
    },
    "ride": {
        "past": ("She [ ___ ] her bicycle to work every day last summer.", "Ela foi de bicicleta para o trabalho todos os dias no verão passado."),
        "participle": ("Have you ever [ ___ ] a high-speed train in Japan?", "Você já andou em um trem-bala no Japão?"),
    },
    "rise": {
        "past": ("The sun [ ___ ] over the hills while we packed our tent.", "O sol nasceu sobre as colinas enquanto desmontávamos a barraca."),
        "participle": ("Housing costs have [ ___ ] dramatically over the past decade.", "Os custos de moradia subiram drasticamente na última década."),
    },
    "wake": {
        "past": ("I [ ___ ] up early to review my flashcards in silence.", "Eu acordei cedo para revisar meus flashcards em silêncio."),
        "participle": ("She has finally [ ___ ] up after a ten-hour flight.", "Ela finalmente acordou após um voo de dez horas."),
    },
    "shake": {
        "past": ("Both leaders [ ___ ] hands after signing the agreement.", "Ambos os líderes apertaram as mãos após assinar o acordo."),
        "participle": ("The sudden news has [ ___ ] everyone in the department.", "A notícia repentina abalou todos no departamento."),
    },
    "forgive": {
        "past": ("She quickly [ ___ ] him once he explained the misunderstanding.", "Ela rapidamente o perdoou assim que ele explicou o mal-entendido."),
        "participle": ("He has never truly [ ___ ] himself for missing that call.", "Ele nunca se perdoou de verdade por ter perdido aquela ligação."),
    },
    "swear": {
        "past": ("He [ ___ ] he would never miss another deadline.", "Ele jurou que nunca mais perderia outro prazo."),
        "participle": ("She has [ ___ ] off caffeine for the entire month.", "Ela jurou abandonar a cafeína pelo mês inteiro."),
    },
    "tear": {
        "past": ("I accidentally [ ___ ] the corner of the envelope while opening it.", "Rasguei acidentalmente o canto do envelope ao abri-lo."),
        "participle": ("He was [ ___ ] between accepting the promotion or moving abroad.", "Ele ficou dividido entre aceitar a promoção ou se mudar para o exterior."),
    },
    "withdraw": {
        "past": ("She [ ___ ] cash from the ATM before boarding the bus.", "Ela sacou dinheiro no caixa eletrônico antes de embarcar no ônibus."),
        "participle": ("Two teams have [ ___ ] from the tournament due to injuries.", "Duas equipes se retiraram do torneio devido a lesões."),
    },
    "overcome": {
        "past": ("They [ ___ ] serious financial hurdles during their first year.", "Eles superaram sérios obstáculos financeiros no primeiro ano."),
        "participle": ("She has [ ___ ] her fear of public speaking through practice.", "Ela superou o medo de falar em público através da prática."),
    },
    "seek": {
        "past": ("The startup [ ___ ] advice from experienced security engineers.", "A startup buscou conselhos de engenheiros de segurança experientes."),
        "participle": ("This rare edition is widely [ ___ ] by collectors.", "Esta edição rara é muito procurada por colecionadores."),
    },
    "undergo": {
        "past": ("The old bridge [ ___ ] major structural repairs last winter.", "A ponte antiga passou por grandes reparos estruturais no inverno passado."),
        "participle": ("The platform has [ ___ ] a complete redesign this year.", "A plataforma passou por uma reformulação completa este ano."),
    },
}


def build_irregular_default_sentence(entry: dict[str, str], tense: str) -> tuple[str, str]:
    base = entry["base"]
    pt = entry["pt"]
    bank = _IRREGULAR_CONTEXT_BANK.get(base)
    if bank and tense in bank:
        return bank[tense]
    if tense == "past":
        return (
            f"Yesterday, they [ ___ ] during the session ({pt}).",
            f"Ontem, eles usaram o verbo '{base}' ({pt}) no passado simples.",
        )
    return (
        f"She has already [ ___ ] before today ({pt}).",
        f"Ela já usou o verbo '{base}' ({pt}) no particípio passado.",
    )


def get_irregular_accepted_answers(form_str: str) -> set[str]:
    return {p.strip().lower() for p in str(form_str or "").split("/") if p.strip()}


def get_irregular_verb_forms_index() -> dict[str, dict[str, str]]:
    """Map every distinct irregular past/participle form -> {base, tense, pt} for Reader Cloze & scanning."""
    index: dict[str, dict[str, str]] = {}
    for entry in IRREGULAR_VERBS_DB:
        base = entry["base"].lower()
        pt = entry["pt"]
        for form in get_irregular_accepted_answers(entry["past"]):
            if form != base and form not in index:
                index[form] = {"base": base, "tense": "Past Simple", "pt": pt}
        for form in get_irregular_accepted_answers(entry["participle"]):
            if form != base and form not in index:
                index[form] = {"base": base, "tense": "Past Participle", "pt": pt}
        # Also register base forms for same-form verbs like put/cut/set/cost/hit/hurt/shut/split/spread
        if base in get_irregular_accepted_answers(entry["past"]):
            index.setdefault(base, {"base": base, "tense": "Irregular (same form)", "pt": pt})
    return index


GRAMMAR_CLOZE_PREPOSITIONS: list[str] = [
    "in", "on", "at", "for", "to", "by", "with", "from", "of", "about",
    "into", "onto", "over", "under", "through", "across", "between", "among",
    "behind", "beside", "beyond", "during", "within", "without", "toward",
    "towards", "upon", "against", "around", "before", "after", "until", "since",
]

GRAMMAR_CLOZE_CONNECTORS: list[str] = [
    "although", "though", "even", "despite", "unless", "however", "whether",
    "whereas", "while", "because", "therefore", "moreover", "furthermore",
    "nevertheless", "nonetheless", "otherwise", "instead", "meanwhile",
    "consequently", "besides", "yet", "still", "whenever", "wherever",
    "provided", "assuming", "hence", "thus", "albeit", "until", "since",
]


def get_grammar_cloze_lexicon() -> dict:
    return {
        "prepositions": GRAMMAR_CLOZE_PREPOSITIONS,
        "connectors": GRAMMAR_CLOZE_CONNECTORS,
        "irregular_forms": get_irregular_verb_forms_index(),
    }


# =============================================================================
# Centralized Adlibs, Non-Lexical Vocalizations & Stage Directions Filtering
# =============================================================================

_BRACKET_OR_PAREN_BLOCK_RE = re.compile(r"(\[[^\[\]]*\]|\([^\(\)]*\))")
_LEXICAL_WORD_TOKEN_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)

NON_LEXICAL_VOCALIZATIONS_COMMON: set[str] = {
    "uh", "uhh", "uhhh", "uh-huh", "uh-uh", "uh-oh",
    "um", "umm", "ummm", "er", "err",
    "eh", "ehh", "eh-eh",
    "aah", "aaah", "aaaah", "ahh", "ahhh",
    "ooh", "oooh", "ooooh", "ooo", "ooh-ooh", "ooh-la-la", "oh-oh", "oh-oh-oh",
    "hmm", "hmmm", "hmmmm", "hm", "mhm", "mm", "mmm", "mmmm", "mm-hmm", "mm-mm",
    "whoa", "woah", "woaah", "whoa-oh", "woah-oh",
    "la-la", "la-la-la", "na-na", "na-na-na", "da-da", "da-da-da", "ba-da", "sha-la", "doo-doo",
    "shh", "shhh", "shhhh", "psst",
    "hee", "hee-hee", "hee-eeh", "eeh", "eeeh",
    "ha-ha", "ha-ha-ha", "haha", "hahaha", "hahahaha",
    "hehe", "hehehe", "hoho", "ho-ho", "oho",
    "ahem", "ugh", "ughh", "pfft", "tsk", "brr", "brrr",
    "woohoo", "yoohoo", "yoo-hoo", "ayy", "ayyy", "ey-ey",
}

NON_LEXICAL_VOCALIZATIONS_MUSIC_EXTRA: set[str] = {
    "oh", "ah", "ha", "la", "na", "da", "doo", "ay", "ey", "eyy", "ya", "yah", "yeah-yeah", "ya-ya",
}

_VOCALIZATION_SYLLABLE_RE = re.compile(
    r"^(?:u+h+|u+m+|e+h+|a+a+h+|a+h{2,}|o+o+h+|o+h{2,}|h+m+|m+m+|m+h+m+|"
    r"h+e+e+|e+e+h+|s+h{2,}|w+h?o+a+h*|h+a+(?:-?h+a+)+|h+e+(?:-?h+e+)+|"
    r"l+a+(?:-l+a+)+|n+a+(?:-n+a+)+|d+a+(?:-d+a+)+|o+h+(?:-o+h+)+|e+h+(?:-e+h+)+)$",
    re.IGNORECASE,
)

_STAGE_CUE_KEYWORDS_RE = re.compile(
    r"^(?:"
    r"(?:in|speaking)\s+[a-zA-Z]+(?:\s+[a-zA-Z]+)?|"
    r"(?:foreign|other)\s+language|"
    r"(?:over|on)\s+(?:the\s+)?(?:phone|radio|intercom|speaker|pa|tv)|"
    r"(?:off-?screen|voice-?over|narrator|chorus|verse|bridge|intro|outro|hook|pre-chorus|instrumental|guitar\s+solo|music\s+playing|upbeat\s+music|dramatic\s+music|soft\s+music|background\s+music)|"
    r"x\d+|\d+x|"
    r"(?:[a-zA-Z]+\s+){0,2}(?:laugh(?:s|ing|ter)?|applause|clapping|cheer(?:s|ing)?|music|singing|humming|whistl(?:e|es|ing)|"
    r"sigh(?:s|ing)?|groan(?:s|ing)?|moan(?:s|ing)?|gasp(?:s|ing)?|scoff(?:s|ing)?|snort(?:s|ing)?|"
    r"chuckl(?:e|es|ing)|giggl(?:e|es|ing)|snicker(?:s|ing)?|cry(?:ing)?|cries|sob(?:s|bing)?|weep(?:s|ing)?|"
    r"whisper(?:s|ing)?|mutter(?:s|ing)?|murmur(?:s|ing)?|muml?(?:e|es|ing)|"
    r"scream(?:s|ing)?|shout(?:s|ing)?|yell(?:s|ing)?|shriek(?:s|ing)?|roar(?:s|ing)?|"
    r"cough(?:s|ing)?|sneez(?:e|es|ing)|clears?\s+throat|sniff(?:s|ing|les|ling)|"
    r"pant(?:s|ing)?|wheez(?:e|es|ing)|yawn(?:s|ing)?|snor(?:e|es|ing)|grunt(?:s|ing)?|"
    r"breath(?:e|es|ing)(?:\s+heavily)?|exhal(?:e|es|ing)|inhal(?:e|es|ing)|"
    r"inaudible|unintelligible|crosstalk|overlapping|silence|pause|static|beep(?:s|ing)?|"
    r"footsteps|knock(?:s|ing)?|door\s+(?:opens?|closes?|slams?|creaks?)|"
    r"phone\s+(?:rings?|ringing|buzzes?|vibrates?)|bell\s+(?:rings?|ringing)|alarm(?:\s+ringing)?|"
    r"siren(?:s)?(?:\s+wailing)?|gunshot(?:s)?|explosion(?:s)?|thunder|rain|wind|bark(?:s|ing)?|meow(?:s|ing)?|"
    r"boo(?:s|ing)?|hiss(?:es|ing)?|snap(?:s|ping)?|thud|crash(?:es|ing)?|bang(?:s)?)"
    r")$",
    re.IGNORECASE,
)


_LEXICAL_WORDS_BY_LANG: dict[str, set[str]] = {
    "de": {"er", "um", "es", "am", "im", "in", "an", "da", "na", "ja", "so", "oh", "ah", "eh"},
    "nl": {"er", "um", "la", "na", "da", "ja", "oh", "ah", "eh"},
    "pt": {"um", "em", "la", "na", "da", "oh", "ah", "eh"},
    "es": {"la", "ha", "eh", "ya", "oh", "ah", "na"},
    "fr": {"la", "eh", "oh", "ah", "ha", "na"},
    "it": {"la", "ha", "da", "eh", "oh", "ah"},
    "pl": {"na", "da", "la", "ha", "oh", "ah"},
    "ru": {"на", "да", "ла", "ах", "ох", "эх"},
}
_EN_ONLY_ADLIBS: set[str] = {"er", "um", "eh", "da", "na", "la", "ha", "ya"}


def is_non_lexical_vocalization(word: str, mode: str = "text", lang: str = "en") -> bool:
    """Return True if `word` is a pure vocalization/adlib without lexical value."""
    norm = (word or "").replace("’", "'").strip().lower().strip("'-")
    if not norm:
        return False
    clean_lang = (lang or "en").strip().lower().split("-")[0] or "en"
    if norm in _LEXICAL_WORDS_BY_LANG.get(clean_lang, set()):
        return False
    if clean_lang != "en" and norm in _EN_ONLY_ADLIBS:
        return False
    if norm in NON_LEXICAL_VOCALIZATIONS_COMMON:
        return True
    if mode == "music" and norm in NON_LEXICAL_VOCALIZATIONS_MUSIC_EXTRA:
        return True
    if _VOCALIZATION_SYLLABLE_RE.fullmatch(norm):
        return True
    # Hyphenated compound made entirely of vocalization parts (e.g. "hee-eeh", "oh-oh-yeah"?)
    if "-" in norm:
        parts = [p for p in norm.split("-") if p]
        if len(parts) >= 2 and all(
            (p in NON_LEXICAL_VOCALIZATIONS_COMMON)
            or (p in NON_LEXICAL_VOCALIZATIONS_MUSIC_EXTRA)
            or bool(_VOCALIZATION_SYLLABLE_RE.fullmatch(p))
            for p in parts
        ):
            return True
    return False


def is_stage_cue_or_adlib_block(inner_text: str, bracket_type: str = "(", mode: str = "text", lang: str = "en") -> bool:
    """Return True when a (...) or [...] block should be ignored as an adlib or stage/sound cue."""
    if mode == "music":
        return True
    if bracket_type == "[":
        return True
    cleaned = " ".join((inner_text or "").strip().split())
    if not cleaned:
        return True
    if _STAGE_CUE_KEYWORDS_RE.fullmatch(cleaned):
        return True
    tokens = _LEXICAL_WORD_TOKEN_RE.findall(cleaned)
    if not tokens:
        return True
    # Parenthetical containing only vocalizations/adlibs (e.g. "(hee-eeh)", "(oh, ooh)")
    if all(is_non_lexical_vocalization(tok, mode="music", lang=lang) for tok in tokens):
        return True
    return False


def sanitize_adlibs_and_stage_cues(text: str, mode: str = "text", lang: str = "en") -> str:
    """Remove ignored adlib/stage-cue blocks and standalone non-lexical vocalizations."""
    raw = str(text or "")
    if not raw.strip():
        return ""

    def _replace_block(match: re.Match) -> str:
        full = match.group(0)
        bracket_type = full[0]
        inner = full[1:-1]
        if is_stage_cue_or_adlib_block(inner, bracket_type=bracket_type, mode=mode, lang=lang):
            return " "
        return full

    cleaned = _BRACKET_OR_PAREN_BLOCK_RE.sub(_replace_block, raw)

    # Remove standalone non-lexical vocalization tokens
    out_parts: list[str] = []
    pos = 0
    for m in _LEXICAL_WORD_TOKEN_RE.finditer(cleaned):
        tok = m.group(0)
        if is_non_lexical_vocalization(tok, mode=mode, lang=lang):
            out_parts.append(cleaned[pos : m.start()])
            pos = m.end()
        else:
            out_parts.append(cleaned[pos : m.end()])
            pos = m.end()
    out_parts.append(cleaned[pos:])
    cleaned = "".join(out_parts)

    # Tidy punctuation/whitespace left behind after removing adlibs/cues
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", cleaned)
    cleaned = re.sub(r"(?:^|\n)\s*[,;:\-–—]+\s*", lambda m: "\n" if "\n" in m.group(0) else "", cleaned)
    cleaned = re.sub(r"\s*[,;:]\s*(?=$|\n)", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = "\n".join(line.strip() for line in cleaned.splitlines())
    return cleaned.strip()


def extract_lexical_words(text: str, mode: str = "text", lang: str = "en") -> list[str]:
    """Extract normalized lowercase lexical Unicode tokens, excluding adlibs/stage cues/vocalizations."""
    sanitized = sanitize_adlibs_and_stage_cues(text, mode=mode, lang=lang)
    if not sanitized:
        return []
    tokens: list[str] = []
    for tok in _LEXICAL_WORD_TOKEN_RE.findall(sanitized):
        norm = tok.replace("’", "'").strip().lower().strip("'-")
        if norm and any(ch.isalpha() for ch in norm) and not is_non_lexical_vocalization(norm, mode=mode, lang=lang):
            tokens.append(norm)
    return tokens


# =============================================================================
# Lightweight Multi-Language Detector (Unicode Script + Stopwords & Diacritics)
# =============================================================================

_LANG_STOPWORDS: dict[str, set[str]] = {
    "en": {
        "the", "and", "is", "in", "to", "of", "a", "an", "that", "it", "for",
        "you", "with", "on", "was", "are", "this", "have", "from", "not", "they",
        "she", "he", "we", "would", "could", "should", "been", "what", "which",
    },
    "es": {
        "el", "la", "los", "las", "que", "de", "en", "y", "es", "un", "una",
        "por", "para", "con", "no", "sí", "se", "del", "al", "lo", "como",
        "pero", "más", "sus", "este", "esta", "eso", "muy", "también", "estoy",
    },
    "fr": {
        "le", "la", "les", "de", "des", "du", "un", "une", "et", "est", "en",
        "que", "qui", "dans", "pour", "pas", "avec", "ce", "cette", "je", "tu",
        "il", "elle", "nous", "vous", "ils", "sur", "mais", "ou", "très", "être",
    },
    "de": {
        "der", "die", "das", "und", "ist", "ein", "eine", "nicht", "mit", "auf",
        "für", "zu", "ich", "es", "sie", "er", "wir", "auch", "von", "den", "dem",
        "des", "sich", "aber", "wie", "wenn", "noch", "nur", "nach", "über",
    },
    "it": {
        "il", "lo", "la", "gli", "le", "di", "che", "e", "è", "non", "un",
        "una", "per", "con", "sono", "nel", "della", "del", "dei", "anche",
        "come", "più", "questo", "questa", "ma", "si", "ho", "hai", "ha", "molto",
    },
    "pt": {
        "o", "a", "os", "as", "de", "do", "da", "dos", "das", "que", "e", "é",
        "não", "um", "uma", "para", "com", "em", "no", "na", "por", "se", "mais",
        "como", "mas", "eu", "você", "ele", "ela", "muito", "também", "está",
    },
    "nl": {
        "de", "het", "een", "van", "en", "in", "is", "op", "dat", "te", "voor",
        "met", "niet", "zijn", "ik", "je", "hij", "ze", "wij", "ook", "aan",
        "maar", "om", "als", "wat", "bij", "naar", "uit", "nog", "heeft",
    },
    "pl": {
        "i", "w", "na", "z", "do", "nie", "się", "to", "jest", "że", "o", "jak",
        "za", "po", "co", "od", "ale", "tak", "czy", "już", "ten", "ta", "dla",
        "przez", "tym", "bardzo", "może", "być", "tylko", "jestem",
    },
}


def detect_language(text: str) -> dict:
    """
    Lightweight language detector using Unicode script ranges (Cyrillic, Hangul,
    Japanese Kana, CJK) + stopword & characteristic character scoring for Latin languages.
    Returns {"lang": code, "confidence": float}.
    """
    raw = str(text or "").strip()
    if not raw:
        return {"lang": "en", "confidence": 0.0}

    cyrillic = 0
    hangul = 0
    kana = 0
    cjk = 0
    latin = 0

    for ch in raw:
        cp = ord(ch)
        if 0x0400 <= cp <= 0x04FF:
            cyrillic += 1
        elif (0xAC00 <= cp <= 0xD7AF) or (0x1100 <= cp <= 0x11FF) or (0x3130 <= cp <= 0x318F):
            hangul += 1
        elif (0x3040 <= cp <= 0x309F) or (0x30A0 <= cp <= 0x30FF):
            kana += 1
        elif 0x4E00 <= cp <= 0x9FFF:
            cjk += 1
        elif ch.isalpha():
            latin += 1

    non_latin_total = cyrillic + hangul + kana + cjk
    total_alpha = non_latin_total + latin
    if total_alpha == 0:
        return {"lang": "en", "confidence": 0.0}

    if cyrillic > latin and cyrillic >= max(hangul, kana, cjk):
        return {"lang": "ru", "confidence": round(min(0.99, 0.70 + 0.29 * (cyrillic / total_alpha)), 2)}
    if hangul > latin and hangul >= max(cyrillic, kana, cjk):
        return {"lang": "ko", "confidence": round(min(0.99, 0.70 + 0.29 * (hangul / total_alpha)), 2)}
    if kana > 0 and (kana + cjk) >= latin:
        return {"lang": "ja", "confidence": round(min(0.99, 0.70 + 0.29 * ((kana + cjk) / total_alpha)), 2)}
    if cjk > latin and cjk >= max(cyrillic, hangul):
        return {"lang": "zh", "confidence": round(min(0.99, 0.70 + 0.29 * (cjk / total_alpha)), 2)}

    # Latin script: score stopwords + characteristic diacritics/bigrams
    tokens = [
        t.replace("’", "'").strip().lower().strip("'-")
        for t in _LEXICAL_WORD_TOKEN_RE.findall(raw)
    ]
    tokens = [t for t in tokens if t]
    if not tokens:
        return {"lang": "en", "confidence": 0.35}

    scores: dict[str, float] = {code: 0.0 for code in _LANG_STOPWORDS}
    for tok in tokens:
        for code, sw_set in _LANG_STOPWORDS.items():
            if tok in sw_set:
                scores[code] += 2.0

    low_raw = raw.lower()
    if any(c in low_raw for c in ("ñ", "¿", "¡")):
        scores["es"] += 4.5
    if any(c in low_raw for c in ("ß", "ä", "ö", "ü")):
        scores["de"] += 4.0
    if any(c in low_raw for c in ("ł", "ą", "ę", "ś", "ć", "ź", "ż", "ń")):
        scores["pl"] += 4.5
    if any(c in low_raw for c in ("ã", "õ")):
        scores["pt"] += 4.5
    if "ç" in low_raw:
        scores["pt"] += 1.5
        scores["fr"] += 1.5
    if any(c in low_raw for c in ("œ", "à", "è", "ê", "î", "ô", "û")):
        scores["fr"] += 2.0
    if "ij" in low_raw:
        scores["nl"] += 2.0
    if "'" in low_raw and any(p in low_raw for p in ("l'", "d'", "qu'", "j'", "c'", "n'")):
        scores["fr"] += 2.0
        scores["it"] += 1.2

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best_lang, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0

    if best_score <= 0.0:
        return {"lang": "en", "confidence": 0.45}

    margin = best_score - second_score
    conf = min(0.98, 0.50 + 0.30 * (margin / max(best_score, 1.0)) + 0.18 * min(1.0, best_score / 8.0))
    return {"lang": best_lang, "confidence": round(conf, 2)}
