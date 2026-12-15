import asyncio
import re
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


def get_lemma(term: str) -> str:
    clean = " ".join(term.strip().split())
    if not clean:
        return ""

    # Multi-word expressions stay as the cleaned expression itself
    if len(clean.split()) > 1:
        return clean

    word = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", clean)
    if not word:
        return clean

    lower_word = word.lower()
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


def translate_to_pt(text: str) -> str:
    clean = text.strip()
    if not clean:
        return ""
    try:
        translated = GoogleTranslator(source="auto", target="pt").translate(clean)
        if translated and translated.strip():
            return translated.strip()
    except Exception:
        pass
    try:
        fallback = MyMemoryTranslator(source="en-US", target="pt-BR").translate(clean)
        if fallback and fallback.strip():
            return fallback.strip()
    except Exception:
        pass
    return ""


async def fetch_dictionary_info(query: str) -> tuple[str, str]:
    clean = query.strip()
    if not clean:
        return "", ""

    url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(clean)}"
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": REVERSO_HEADERS["User-Agent"], "Accept": "application/json"},
            timeout=6.0,
            follow_redirects=True,
        ) as client:
            response = await client.get(url)
            if response.status_code != 200:
                return "", ""
            data = response.json()
    except Exception:
        return "", ""

    if not isinstance(data, list) or not data:
        return "", ""

    ipa = ""
    definition = ""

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

    return ipa, definition


async def fetch_reverso_examples(term: str, limit: int = 5) -> list[dict]:
    clean_term = term.strip()
    if not clean_term:
        return []

    url = f"https://context.reverso.net/traducao/ingles-portugues/{quote(clean_term)}"
    try:
        async with httpx.AsyncClient(
            headers=REVERSO_HEADERS, timeout=8.0, follow_redirects=True
        ) as client:
            response = await client.get(url)
            if response.status_code != 200:
                return []
            soup = BeautifulSoup(response.text, "html.parser")
    except Exception:
        return []

    examples: list[dict] = []
    seen: set[str] = set()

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
            break

    return examples


async def fetch_tatoeba_examples(term: str, limit: int = 5) -> list[dict]:
    clean_term = term.strip()
    if not clean_term:
        return []

    url = (
        "https://tatoeba.org/pt-br/api_v0/search"
        f"?from=eng&to=por&query={quote(clean_term)}"
    )
    headers = {
        "User-Agent": REVERSO_HEADERS["User-Agent"],
        "Accept": "application/json",
    }
    try:
        async with httpx.AsyncClient(
            headers=headers, timeout=8.0, follow_redirects=True
        ) as client:
            response = await client.get(url)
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


def detect_false_friend(term: str, lemma: str = "") -> str:
    """Return a Portuguese warning string if term/lemma matches a known EN->PT false friend."""
    candidates: list[str] = []
    for raw in (term, lemma):
        cleaned = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", (raw or "").strip().lower())
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)
        for tok in (raw or "").strip().lower().split():
            tok_c = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", tok)
            if tok_c and tok_c not in candidates:
                candidates.append(tok_c)

    for cand in candidates:
        if cand in FALSE_FRIENDS_EN_PT:
            return f"⚠️ Falso cognato: '{cand}' significa {FALSE_FRIENDS_EN_PT[cand]}"
        # Also check simple plural/inflected forms (e.g. taxes, pretends, realized, notices)
        for base, explanation in FALSE_FRIENDS_EN_PT.items():
            if len(base) >= 4 and (
                cand == f"{base}s"
                or cand == f"{base}es"
                or cand == f"{base}ed"
                or cand == f"{base}d"
                or cand == f"{base}ing"
                or (base.endswith("e") and cand == f"{base[:-1]}ing")
            ):
                return f"⚠️ Falso cognato: '{cand}' (de '{base}') significa {explanation}"
    return ""


async def get_collocations(term: str, lemma: str = "", limit: int = 4) -> list[str]:
    """
    Returns up to `limit` natural English collocations / dependent prepositions
    combining curated PT->EN anti-interference pairs + Datamuse bigram API.
    """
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

    # a) Curated local PT->EN anti-interference dictionary
    lookup_keys = []
    for candidate in (clean_term, clean_lemma):
        low = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", candidate.lower())
        if low and low not in lookup_keys:
            lookup_keys.append(low)
        # Also inspect individual content words if multi-word expression
        for tok in candidate.lower().split():
            tok_clean = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", tok)
            if tok_clean and len(tok_clean) >= 3 and tok_clean not in lookup_keys:
                lookup_keys.append(tok_clean)

    for key in lookup_keys:
        if key in PT_EN_COLLOCATIONS_DB:
            for item in PT_EN_COLLOCATIONS_DB[key]:
                _add(item)
                if len(results) >= safe_limit:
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
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp_before, resp_after = await asyncio.gather(
                client.get(url_before),
                client.get(url_after),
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


async def _fetch_multiword_dictionary_fallback(expression: str) -> tuple[str, str]:
    raw_words = [
        re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", w)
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
        query = await asyncio.to_thread(get_lemma, word)
        key = (query or word).lower()
        if key in seen_queries:
            continue
        seen_queries.add(key)

        w_ipa, w_def = await fetch_dictionary_info(query or word)
        if not w_ipa and not w_def and query and query.lower() != word.lower():
            w_ipa, w_def = await fetch_dictionary_info(word)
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
) -> dict:
    clean_term = " ".join(term.strip().split())
    clean_sentence = sentence.strip()
    is_multi_word = len(clean_term.split()) > 1
    safe_limit = max(1, min(int(example_limit or 5), 12))

    # Preserve exact expression for phrasal verbs / collocations instead of single-word lemmatization
    lemma = clean_term if is_multi_word else await asyncio.to_thread(get_lemma, clean_term)
    lookup_query = clean_term if is_multi_word else (lemma or clean_term)
    same_text = not clean_sentence or clean_sentence.lower() == clean_term.lower()

    if skip_translation:
        (ipa, definition), reverso_examples = await asyncio.gather(
            fetch_dictionary_info(lookup_query),
            fetch_reverso_examples(lookup_query, limit=safe_limit),
        )
        term_translation = ""
        sentence_translation = ""
    elif same_text:
        term_translation, (ipa, definition), reverso_examples = await asyncio.gather(
            asyncio.to_thread(translate_to_pt, clean_term),
            fetch_dictionary_info(lookup_query),
            fetch_reverso_examples(lookup_query, limit=safe_limit),
        )
        sentence_translation = term_translation
    else:
        (
            term_translation,
            sentence_translation,
            (ipa, definition),
            reverso_examples,
        ) = await asyncio.gather(
            asyncio.to_thread(translate_to_pt, clean_term),
            asyncio.to_thread(translate_to_pt, clean_sentence),
            fetch_dictionary_info(lookup_query),
            fetch_reverso_examples(lookup_query, limit=safe_limit),
        )

    if is_multi_word:
        # Only fall back to individual word definitions if full expression had no hit on dictionaryapi.dev
        if not ipa and not definition:
            ipa, definition = await _fetch_multiword_dictionary_fallback(clean_term)
    else:
        if (not ipa and not definition) and lookup_query.lower() != clean_term.lower():
            ipa, definition = await fetch_dictionary_info(clean_term)
        if not reverso_examples and lookup_query.lower() != clean_term.lower():
            reverso_examples = await fetch_reverso_examples(clean_term, limit=safe_limit)

    if reverso_examples:
        source = "reverso"
        examples = reverso_examples
    else:
        source = "tatoeba"
        examples = await fetch_tatoeba_examples(lookup_query, limit=safe_limit)
        if not is_multi_word and not examples and lookup_query.lower() != clean_term.lower():
            examples = await fetch_tatoeba_examples(clean_term, limit=safe_limit)

    collocations = await get_collocations(clean_term, lemma, limit=4)
    false_friend_warning = detect_false_friend(clean_term, lemma)

    return {
        "term": clean_term,
        "lemma": lemma,
        "ipa": ipa,
        "definition": definition,
        "term_translation": term_translation,
        "sentence_translation": sentence_translation,
        "source": source,
        "examples": examples,
        "collocations": collocations,
        "false_friend_warning": false_friend_warning,
    }
