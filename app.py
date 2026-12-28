import asyncio
import base64
import datetime
import hashlib
import html
import ipaddress
import json
import mimetypes
import os
import random
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from fastapi import Body, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field


def _ensure_safe_stdio() -> None:
    """Prevent crashes when running packaged with PyInstaller --noconsole."""
    app_data_dir = Path(os.getenv("APPDATA", ".")) / "SentenceMiner"
    log_path: Optional[Path] = None
    try:
        app_data_dir.mkdir(parents=True, exist_ok=True)
        log_path = app_data_dir / "app.log"
    except Exception:
        log_path = None

    if sys.stdout is None:
        try:
            sys.stdout = (
                open(log_path, "a", encoding="utf-8")
                if log_path
                else open(os.devnull, "w", encoding="utf-8")
            )
        except Exception:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")

    if sys.stderr is None:
        try:
            sys.stderr = (
                open(log_path, "a", encoding="utf-8")
                if log_path
                else open(os.devnull, "w", encoding="utf-8")
            )
        except Exception:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")


_ensure_safe_stdio()


def get_resource_path(rel_path: str) -> str:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, rel_path)
    base_candidate = os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)
    )
    if os.path.exists(base_candidate):
        return base_candidate
    return os.path.abspath(rel_path)

from audio_service import (
    DEFAULT_SPEECH_RATE,
    DEFAULT_VOICE,
    SUPPORTED_SPEECH_RATES,
    SUPPORTED_VOICES,
    clip_music_segment_to_mp3,
    ensure_dictation_sentence_audio,
    generate_compound_audio_base64,
    generate_compound_audio_bytes,
    generate_read_along_tts,
    get_audio_cache_dir,
    get_default_voice_for_lang,
    get_dictation_audio_cache_path,
    get_read_along_audio_path,
    list_voices_for_lang,
    normalize_speech_rate,
    normalize_voice,
    synthesize_mp3_bytes,
)
from ingest_service import (
    _find_cached_music_audio,
    clean_subtitle_noise,
    download_youtube_video_audio,
    extract_article_from_url,
    extract_youtube_transcript,
    extract_youtube_transcript_with_meta,
    extract_youtube_transcript_with_segments,
    get_music_cache_dir,
    ingest_youtube_music,
    parse_book_file,
    parse_subtitle_text,
    parse_subtitle_with_segments,
)
from nlp_service import (
    IRREGULAR_VERBS_DB,
    build_irregular_default_sentence,
    detect_false_friend,
    detect_language,
    detect_separable_phrasal_verbs,
    ensure_nltk_resources,
    evaluate_paraphrase_attempt,
    extract_lexical_words,
    fast_lemma_variants,
    fetch_dictionary_info,
    fetch_reverso_examples,
    fetch_tatoeba_examples,
    find_paraphrase_target_in_sentence,
    get_collocations,
    get_false_friends_map,
    get_grammar_cloze_lexicon,
    get_irregular_accepted_answers,
    get_lemma,
    get_synonyms_with_nuance,
    lookup_term_context,
    normalize_lang_code,
    sanitize_adlibs_and_stage_cues,
    translate_to_pt,
)

BASE_DIR = Path(__file__).resolve().parent
APP_DATA_DIR = Path(os.getenv("APPDATA", ".")) / "SentenceMiner"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = APP_DATA_DIR / "vocab.db"
LEGACY_DB_PATH = BASE_DIR / "vocab.db"
STATIC_DIR = Path(get_resource_path("static"))
ANKI_CONNECT_URL = "http://127.0.0.1:8766"
ANKI_DECK_NAME = "Sentence Mining"
ANKI_MODEL_NAME = "Shangrila"
ANKI_MONOLINGUAL_MODEL_NAME = "Shangrila Monolingue"
_SM_NOTES_QUERY = f'(note:"{ANKI_MODEL_NAME}" OR note:"{ANKI_MONOLINGUAL_MODEL_NAME}")'
DEFAULT_CARD_MODE = "shangrila"
ANKI_LEXICAL_CACHE_TTL = 300.0
DEFAULT_TARGET_LANG = "en"

DEFAULT_LANG_DECKS: dict[str, str] = {
    "en": "Sentence Mining",
    "es": "Sentence Mining - Espanhol",
    "fr": "Sentence Mining - Francês",
    "de": "Sentence Mining - Alemão",
    "it": "Sentence Mining - Italiano",
    "ru": "Sentence Mining - Russo",
    "ko": "Sentence Mining - Coreano",
    "nl": "Sentence Mining - Holandês",
    "pl": "Sentence Mining - Polonês",
}


def get_default_deck_for_lang(lang: str) -> str:
    clean = normalize_lang_code(lang)
    return DEFAULT_LANG_DECKS.get(clean, f"Sentence Mining - {clean.upper()}")

UNIFIED_ANKI_CSS = """.card {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
  font-size: 20px;
  text-align: center;
  color: #f8fafc;
  background-color: #0f172a;
  line-height: 1.6;
  padding: 24px 18px;
}

.sentence-cloze {
  font-size: 22px;
  font-weight: 500;
  color: #f1f5f9;
  margin-bottom: 14px;
}

.desc-box,
.def-box {
  display: inline-block;
  max-width: 640px;
  margin: 10px auto 16px auto;
  padding: 10px 16px;
  border-radius: 10px;
  background: rgba(99, 102, 241, 0.14);
  border: 1px solid rgba(129, 140, 248, 0.35);
  color: #e0e7ff;
  font-size: 16px;
  line-height: 1.5;
}

input#typeans {
  font-family: inherit;
  font-size: 20px;
  text-align: center;
  color: #f8fafc;
  background: #1e293b;
  border: 1.5px solid #475569;
  border-radius: 10px;
  padding: 10px 14px;
  width: 85%;
  max-width: 420px;
  margin-top: 8px;
  outline: none;
}

input#typeans:focus {
  border-color: #818cf8;
  box-shadow: 0 0 0 3px rgba(129, 140, 248, 0.25);
}

#typeans {
  font-size: 20px;
}

.typeGood {
  background-color: #166534;
  color: #dcfce7;
  padding: 2px 4px;
  border-radius: 4px;
}

.typeBad {
  background-color: #991b1b;
  color: #fee2e2;
  padding: 2px 4px;
  border-radius: 4px;
}

.typeMissed {
  background-color: #334155;
  color: #cbd5e1;
  padding: 2px 4px;
  border-radius: 4px;
}

hr#answer {
  border: 0;
  border-top: 1px solid rgba(148, 163, 184, 0.28);
  margin: 18px auto;
  max-width: 560px;
}

.extra-box {
  max-width: 640px;
  margin: 14px auto 0 auto;
  padding: 14px 16px;
  border-radius: 10px;
  background: #1e293b;
  border: 1px solid #334155;
  color: #e2e8f0;
  font-size: 15px;
  text-align: left;
  line-height: 1.55;
}

.desc-box .sm-term,
.extra-box .sm-term {
  color: #c7d2fe;
  margin-bottom: 4px;
}

.desc-box .sm-meta,
.extra-box .sm-ipa-line {
  color: #a5b4fc;
  font-size: 14px;
  margin-bottom: 6px;
}

.extra-box .sm-full-sentence {
  color: #f8fafc;
  font-size: 16px;
  margin-bottom: 8px;
}

.extra-box .sm-pt-confirm {
  color: #cbd5e1;
  margin-bottom: 8px;
}

.desc-box .sm-examples,
.extra-box .sm-extra-example {
  border-top: 1px solid rgba(148, 163, 184, 0.22);
  padding-top: 8px;
  color: #cbd5e1;
  font-size: 14px;
}
"""

MONOLINGUAL_MODEL_CSS = UNIFIED_ANKI_CSS

DEFAULT_CARD_DIRECTION = "pt_to_target"


def normalize_card_direction(raw: Optional[str]) -> str:
    clean = str(raw or "").strip().lower()
    if clean in ("target_to_pt", "audio_only"):
        return clean
    return "pt_to_target"


def compute_auto_tier_info(
    known_count: int, auto_enabled: bool = True, unknown_in_sentence: int = 0
) -> dict:
    if known_count < 500:
        tier = "beginner"
        suggested = "pt_to_target"
    elif known_count < 2000:
        tier = "intermediate"
        suggested = "target_to_pt"
    else:
        tier = "advanced"
        suggested = "monolingual"

    if unknown_in_sentence >= 3:
        if suggested == "monolingual":
            suggested = "target_to_pt"
        elif suggested == "target_to_pt":
            suggested = "pt_to_target"

    return {
        "known_count": int(known_count),
        "auto_tier": tier,
        "suggested_card_mode": suggested,
        "auto_card_tier": bool(auto_enabled),
    }


SHANGRILA_CARD_FRONT = """<div class="front-prompt">{{Front}}</div>"""

SHANGRILA_CARD_BACK = """{{FrontSide}}
<hr id=answer>
<div class="back-answer">{{Back}}</div>
{{#Audio}}<div style="margin-top:12px;">{{Audio}}</div>{{/Audio}}
{{#description}}<div class="desc-box">{{description}}</div>{{/description}}"""

MONOLINGUAL_CARD_FRONT = """<div class="sentence-cloze">{{Sentence}}</div>
{{#Definition}}<div class="def-box">{{Definition}}</div>{{/Definition}}
{{type:Word}}"""

MONOLINGUAL_CARD_BACK = """{{FrontSide}}
<hr id=answer>
<div style="margin-top:12px;">{{Audio}}</div>
{{#Extra}}<div class="extra-box">{{Extra}}</div>{{/Extra}}"""

_COMMON_WORDS_CACHE: Optional[list[str]] = None
_ANKI_LEXICAL_CACHE: dict = {
    "expires_at": 0.0,
    "lemmas": set(),
    "connected": False,
}


class BookChapter(BaseModel):
    index: int
    title: str
    content: str


class MediaSegment(BaseModel):
    text: str
    start: float
    end: float


class WordBoundaryItem(BaseModel):
    text: str
    start: float
    end: float


class SentenceTimingItem(BaseModel):
    sentence_index: int
    start: float
    end: float
    text: str = ""


class ReadAlongRequest(BaseModel):
    text: str = Field(..., min_length=1)
    voice: str = DEFAULT_VOICE
    rate: str = DEFAULT_SPEECH_RATE
    sentences: list[str] = Field(default_factory=list)


class ReadAlongResponse(BaseModel):
    audio_url: str
    boundaries: list[WordBoundaryItem] = Field(default_factory=list)
    sentence_timings: list[SentenceTimingItem] = Field(default_factory=list)
    cached: bool = False


class ReadingProgressUpsert(BaseModel):
    source_hash: str = Field(..., min_length=1)
    title: str = ""
    chapter_index: int = Field(0, ge=0)
    scroll_position: float = Field(0.0, ge=0.0)


class ReadingProgressResponse(BaseModel):
    source_hash: str
    title: str = ""
    chapter_index: int = 0
    scroll_position: float = 0.0
    updated_at: Optional[str] = None
    exists: bool = True


class BookIngestResponse(BaseModel):
    id: int
    source_hash: str
    title: str
    source_type: str = "book"
    format: str
    content: str
    chapters: list[BookChapter]
    total_chapters: int
    created_at: Optional[str] = None
    mined_count: int = 0
    mined_sentences: list[str] = Field(default_factory=list)
    progress: Optional[ReadingProgressResponse] = None


class LexicalProfileResponse(BaseModel):
    lang: str = DEFAULT_TARGET_LANG
    known_words: list[str]
    known_lemmas: list[str] = Field(default_factory=list)
    mined_words: list[str] = Field(default_factory=list)
    mined_snippets: list[str] = Field(default_factory=list)
    common_words: list[str]
    manual_known_count: int = 0
    db_lemma_count: int = 0
    anki_lemma_count: int = 0
    anki_connected: bool = False
    known_count: int = 0
    auto_tier: str = "beginner"
    suggested_card_mode: str = "pt_to_target"
    false_friends: dict[str, str] = Field(default_factory=dict)


class KnownWordRequest(BaseModel):
    word: str = Field(..., min_length=1)
    lang: Optional[str] = None


class KnownWordResponse(BaseModel):
    word: str
    lang: str = DEFAULT_TARGET_LANG
    status: str


class KnownWordItem(BaseModel):
    id: int
    word: str
    lang: str = DEFAULT_TARGET_LANG
    source: str = "manual"
    created_at: Optional[str] = None


class KnownWordsListResponse(BaseModel):
    total: int
    overall_total: int = 0
    lang: str = DEFAULT_TARGET_LANG
    items: list[KnownWordItem] = Field(default_factory=list)


class BulkKnownWordsRequest(BaseModel):
    words: Optional[list[str]] = None
    text: Optional[str] = None
    lang: Optional[str] = None


class BulkKnownWordsResponse(BaseModel):
    added_count: int
    words_processed: int = 0
    total_known: int
    lang: str = DEFAULT_TARGET_LANG
    words: list[str] = Field(default_factory=list)


class SyncMatureResponse(BaseModel):
    promoted_count: int
    total_known: int
    anki_connected: bool = True


class LeechCardItem(BaseModel):
    note_id: int
    card_id: int
    term: str
    sentence: str
    translation: str
    lapses: int
    ivl: int = 0
    deck_name: str = ""
    ipa: str = ""
    definition: str = ""


class LeechesListResponse(BaseModel):
    anki_connected: bool
    total: int
    leeches: list[LeechCardItem] = Field(default_factory=list)
    detail: Optional[str] = None


class UpdateLeechRequest(BaseModel):
    note_id: int
    term: str = Field(..., min_length=1)
    new_sentence: str = Field(..., min_length=1)
    new_translation: str = Field(..., min_length=1)
    voice: str = DEFAULT_VOICE
    speech_rate: str = "-15%"
    ipa: str = ""
    definition: str = ""


class UpdateLeechResponse(BaseModel):
    ok: bool = True
    note_id: int
    audio_filename: str
    voice: str
    speech_rate: str


class StatsResponse(BaseModel):
    total_created: int
    total_sent: int
    total_pending: int
    mined_last_7_days: int
    by_source: dict[str, int]


class TranslateSnippetRequest(BaseModel):
    text: str = Field(..., min_length=1)
    lang: Optional[str] = None


class TranslateSnippetResponse(BaseModel):
    translation: str


class DetectLanguageRequest(BaseModel):
    text: str = Field(..., min_length=1)


class DetectLanguageResponse(BaseModel):
    lang: str
    confidence: float


class SettingsUpdateRequest(BaseModel):
    target_lang: Optional[str] = None
    anki_url: Optional[str] = None
    onboarding_completed: Optional[bool] = None
    lang_decks: Optional[dict[str, str]] = None
    card_direction: Optional[str] = None
    auto_card_tier: Optional[bool] = None
    quick_review_mode: Optional[bool] = None


class ExamplePair(BaseModel):
    en: str = Field(..., min_length=1)
    pt: str = ""


class TextCreate(BaseModel):
    title: str = ""
    content: str = Field(..., min_length=1)
    source_type: str = "text"
    lang: Optional[str] = None


class TextUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None


class UrlIngestRequest(BaseModel):
    url: str = Field(..., min_length=1)
    lang: Optional[str] = Field(default=None, max_length=16)
    title: Optional[str] = Field(default=None, max_length=220)


class TextResponse(BaseModel):
    id: int
    title: str
    source_type: str
    content: str
    created_at: Optional[str] = None
    mined_count: int = 0
    mined_sentences: list[str] = Field(default_factory=list)
    source_hash: str = ""
    chapters: list[BookChapter] = Field(default_factory=list)
    progress: Optional[ReadingProgressResponse] = None
    video_id: str = ""
    segments: list[MediaSegment] = Field(default_factory=list)
    media_url: str = ""
    status: str = "active"
    collection_tag: str = ""
    last_opened_at: str = ""
    last_scroll_index: int = 0
    comprehension_pct: float = 0.0
    i_plus_1_count: int = 0
    total_words: int = 0
    lang: str = DEFAULT_TARGET_LANG
    transcript_lang_mismatch: bool = False
    actual_lang: str = ""


class ItemCreate(BaseModel):
    text_id: Optional[int] = None
    term: str = Field(..., min_length=1)
    lemma: Optional[str] = None
    sentence: str = Field(..., min_length=1)
    translation: str = ""
    ipa: str = ""
    definition: str = ""
    examples: list[ExamplePair] = Field(default_factory=list)
    voice: str = DEFAULT_VOICE
    speech_rate: str = DEFAULT_SPEECH_RATE
    source_type: Optional[str] = None
    card_mode: str = DEFAULT_CARD_MODE
    card_direction: Optional[str] = None
    deck_name: str = ANKI_DECK_NAME
    custom_audio_file: str = ""
    lang: Optional[str] = None


class ItemUpdate(BaseModel):
    text_id: Optional[int] = None
    term: Optional[str] = None
    lemma: Optional[str] = None
    sentence: Optional[str] = None
    translation: Optional[str] = None
    ipa: Optional[str] = None
    definition: Optional[str] = None
    examples: Optional[list[ExamplePair]] = None
    examples_json: Optional[str] = None
    voice: Optional[str] = None
    speech_rate: Optional[str] = None
    source_type: Optional[str] = None
    card_mode: Optional[str] = None
    card_direction: Optional[str] = None
    synced_anki: Optional[bool] = None
    target_deck: Optional[str] = None
    custom_audio_file: Optional[str] = None


class ItemResponse(BaseModel):
    id: int
    text_id: Optional[int] = None
    term: str
    lemma: str = ""
    sentence: str
    translation: str
    ipa: str = ""
    definition: str = ""
    examples: list[ExamplePair] = Field(default_factory=list)
    examples_json: str = "[]"
    voice: str = DEFAULT_VOICE
    speech_rate: str = DEFAULT_SPEECH_RATE
    source_type: str = "text"
    card_mode: str = DEFAULT_CARD_MODE
    card_direction: str = DEFAULT_CARD_DIRECTION
    created_at: Optional[str] = None
    synced_anki: bool = False
    target_deck: str = ""
    sent_at: Optional[str] = None
    duplicate_in_anki: bool = False
    duplicate_count: int = 0
    duplicate_warning: Optional[str] = None
    custom_audio_file: str = ""
    lang: str = DEFAULT_TARGET_LANG


class EnsureModelsResponse(BaseModel):
    anki_connected: bool
    monolingual_model: str = ANKI_MONOLINGUAL_MODEL_NAME
    created: bool = False
    exists: bool = False
    styled_models: list[str] = Field(default_factory=list)
    detail: Optional[str] = None


class SyncStylingResponse(BaseModel):
    anki_connected: bool
    updated_models: list[str] = Field(default_factory=list)
    detail: Optional[str] = None


class ExtensionCaptureRequest(BaseModel):
    term: str = Field(..., min_length=1)
    sentence: str = Field(..., min_length=1)
    card_mode: str = DEFAULT_CARD_MODE
    source_url: str = ""
    source_title: str = ""
    translation_override: str = ""
    send_immediately: bool = False
    deck_name: str = ""
    voice: str = DEFAULT_VOICE
    speech_rate: str = DEFAULT_SPEECH_RATE
    lang: Optional[str] = None
    card_direction: Optional[str] = None


class ExtensionExamplesResponse(BaseModel):
    term: str
    source: str = "reverso"
    examples: list[ExamplePair] = Field(default_factory=list)


class ExtensionCaptureResponse(BaseModel):
    status: str = "ok"
    id: int
    term: str
    translation: str
    definition: str
    card_mode: str = DEFAULT_CARD_MODE
    sent_to_anki: bool = False
    anki_model: Optional[str] = None
    anki_note_id: Optional[int] = None
    warning: Optional[str] = None
    false_friend_warning: Optional[str] = None


class ExtensionPageScanRequest(BaseModel):
    words: list[str] = Field(default_factory=list)


class ExtensionPageScanResponse(BaseModel):
    unknown_words: list[str] = Field(default_factory=list)
    known_count: int = 0
    total_unique: int = 0
    comprehension_pct: float = 100.0


class ExtensionIngestHtmlRequest(BaseModel):
    url: str = ""
    title: str = ""
    text: str = Field(..., min_length=1)
    collection_tag: Optional[str] = None


class ExtensionIngestHtmlResponse(BaseModel):
    status: str = "ok"
    id: int
    title: str
    source_type: str = "web"
    collection_tag: str = ""
    word_count: int = 0


class ExtensionQuickLookupResponse(BaseModel):
    word: str
    lemma: str = ""
    ipa: str = ""
    definition: str = ""
    term_translation: str = ""
    false_friend_warning: Optional[str] = None
    audio_url: str = ""


class ExtensionQuickLookupPostRequest(BaseModel):
    word: str = Field(..., min_length=1, max_length=120)
    sentence: str = Field("", max_length=1000)
    lang: Optional[str] = Field(default=None, max_length=16)


class ExtensionQuickLookupPostResponse(BaseModel):
    word: str
    is_known: bool = False
    ipa: str = ""
    definition_en: str = ""
    word_translation_pt: str = ""
    sentence_translation_pt: str = ""
    false_friend_warning: Optional[str] = None


class ExtensionFolderResponse(BaseModel):
    ok: bool = True
    path: str
    opened: bool = True


class AutostartRequest(BaseModel):
    enabled: bool


class AutostartResponse(BaseModel):
    supported: bool = True
    enabled: bool = False
    command: str = ""


class AnkiLifecycleRequest(BaseModel):
    auto_manage_anki: bool


class AnkiLifecycleResponse(BaseModel):
    auto_manage_anki: bool = True
    anki_launched_by_sm: bool = False


class LookupResponse(BaseModel):
    term: str
    lemma: str
    ipa: str
    definition: str
    term_translation: str
    sentence_translation: str
    source: str
    examples: list[ExamplePair]
    collocations: list[str] = Field(default_factory=list)
    false_friend_warning: Optional[str] = None
    is_partial_fallback: bool = False
    detected_phrasal_verbs: list[dict] = Field(default_factory=list)


class CollocationsResponse(BaseModel):
    term: str
    lemma: str = ""
    collocations: list[str] = Field(default_factory=list)


class DictationItemResponse(BaseModel):
    id: int
    term: str
    sentence: str
    translation: str
    voice: str
    speech_rate: str
    card_mode: str
    audio_url: str
    cached: bool = False
    error_count: int = 0
    needs_review: bool = False


class DictationAttemptRequest(BaseModel):
    item_id: int
    score: int = Field(ge=0, le=100)
    missed_words: list[str] = Field(default_factory=list, max_length=200)


class DictationQueueResponse(BaseModel):
    total: int
    filter: str
    items: list[DictationItemResponse] = Field(default_factory=list)


class DifficultyWordStat(BaseModel):
    word: str
    count: int


class DifficultyAnalysisResponse(BaseModel):
    total_words: int
    unique_words: int
    known_occurrences: int
    unknown_unique_count: int
    reading_time_min: int
    comprehension_pct: float
    i_plus_1_count: int
    level_badge: str
    level_tier: str
    top_unknown_words: list[DifficultyWordStat] = Field(default_factory=list)
    preview_title: str = ""


class MusicImportRequest(BaseModel):
    url: str = Field(..., min_length=5)
    content_type: str = Field(default="music", max_length=16)
    lang: Optional[str] = Field(default=None, max_length=16)
    title: Optional[str] = Field(default=None, max_length=220)


class MusicLyricLine(BaseModel):
    index: int
    start: float
    end: float
    text: str


class MusicTrackResponse(BaseModel):
    id: int
    video_id: str
    youtube_url: str = ""
    title: str
    artist: str
    album: str = ""
    duration: float = 0.0
    audio_url: str
    cover_url: str = ""
    lyrics_source: str = "none"
    lyrics_lines: list[MusicLyricLine] = Field(default_factory=list)
    comprehension_pct: float = 0.0
    i_plus_1_count: int = 0
    vocal_density_wpm: float = 0.0
    total_words: int = 0
    level_badge: str = ""
    created_at: str = ""
    status: str = "active"
    collection_tag: str = ""
    last_opened_at: str = ""
    last_scroll_index: int = 0


class LibraryArchiveRequest(BaseModel):
    item_type: str = Field(..., min_length=1)
    item_id: str | int
    status: str = "archived"


class LibraryMetadataUpdateRequest(BaseModel):
    item_type: str = Field(..., min_length=1)
    item_id: str | int
    collection_tag: Optional[str] = None
    last_scroll_index: Optional[int] = None
    touch_opened: bool = False


class LibraryCleanupRequest(BaseModel):
    mode: str = Field("mastered_100", min_length=1)
    dry_run: bool = False


class DailyGoalsUpdateRequest(BaseModel):
    daily_cards_goal: int = Field(..., ge=1, le=500)
    daily_minutes_goal: int = Field(..., ge=1, le=600)


class DailyGoalHeartbeatRequest(BaseModel):
    seconds: int = Field(30, ge=1, le=120)
    activity_type: str = "reading"


class MusicClipRequest(BaseModel):
    video_id: str = Field(..., min_length=11, max_length=11)
    start: float = Field(..., ge=0.0)
    end: float = Field(..., ge=0.0)
    word: str = ""


class MusicClipResponse(BaseModel):
    clip_filename: str
    clip_url: str
    start: float
    end: float


class ReversoSearchResponse(BaseModel):
    term: str
    lemma: str = ""
    ipa: str = ""
    definition: str = ""
    term_translation: str = ""
    source: str = "reverso"
    examples: list[ExamplePair] = Field(default_factory=list)
    false_friend_warning: Optional[str] = None


class SourceItemResponse(BaseModel):
    id: int
    title: str
    source_type: str
    content: str
    created_at: str


class TranslationSessionSaveRequest(BaseModel):
    session_id: Optional[int] = None
    source_id: Optional[int] = None
    title: str = ""
    original_text: str = ""
    pt_translation: str = ""
    back_translation: str = ""
    similarity_score: float = 0.0


class TranslationSessionResponse(BaseModel):
    id: int
    source_id: Optional[int] = None
    title: str
    original_text: str
    pt_translation: str
    back_translation: str
    similarity_score: float = 0.0
    created_at: str


class DuplicateCheckResponse(BaseModel):
    exists: bool
    count: int
    lemma: str = ""


class SendAnkiRequest(BaseModel):
    deck_name: str = ANKI_DECK_NAME
    voice: Optional[str] = None
    rate: Optional[str] = None
    card_direction: Optional[str] = None


class AnkiSyncResponse(BaseModel):
    item: ItemResponse
    anki_note_id: int
    deck: str
    model: str
    voice: str
    audio_filename: str


class BatchError(BaseModel):
    id: int
    term: str
    error: str


class BatchSyncResponse(BaseModel):
    sent_count: int
    total_pending: int
    errors: list[BatchError] = Field(default_factory=list)


def migrate_legacy_db() -> None:
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        return
    for candidate in (LEGACY_DB_PATH, Path.cwd() / "vocab.db"):
        try:
            if candidate.exists() and candidate.resolve() != DB_PATH.resolve():
                shutil.copy2(candidate, DB_PATH)
                break
        except Exception:
            pass


def get_db_connection() -> sqlite3.Connection:
    migrate_legacy_db()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def normalize_source_type(source_type: Optional[str]) -> str:
    clean = (source_type or "").strip().lower()
    mapping = {
        "web": "web",
        "url": "web",
        "youtube": "youtube",
        "subtitle": "subtitle",
        "book": "book",
        "music": "music",
        "extension": "extension",
        "text": "text",
        "manual": "text",
    }
    return mapping.get(clean, "text")


def normalize_card_mode(card_mode: Optional[str]) -> str:
    clean = (card_mode or "").strip().lower()
    if clean in ("monolingue", "monolingual", "shangrila monolingue"):
        return "monolingue"
    return DEFAULT_CARD_MODE


def init_db() -> None:
    migrate_legacy_db()
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS texts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL DEFAULT '',
                source_type TEXT NOT NULL DEFAULT 'text',
                content TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text_id INTEGER,
                term TEXT NOT NULL,
                lemma TEXT NOT NULL DEFAULT '',
                sentence TEXT NOT NULL,
                translation TEXT NOT NULL DEFAULT '',
                ipa TEXT NOT NULL DEFAULT '',
                definition TEXT NOT NULL DEFAULT '',
                examples_json TEXT NOT NULL DEFAULT '[]',
                voice TEXT NOT NULL DEFAULT 'en-US-AndrewNeural',
                speech_rate TEXT NOT NULL DEFAULT '+0%',
                source_type TEXT NOT NULL DEFAULT 'text',
                card_mode TEXT NOT NULL DEFAULT 'shangrila',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                synced_anki INTEGER NOT NULL DEFAULT 0,
                target_deck TEXT NOT NULL DEFAULT '',
                sent_at TIMESTAMP
            )
            """
        )

        existing_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(items)").fetchall()
        }
        migrations = [
            ("text_id", "INTEGER"),
            ("lemma", "TEXT NOT NULL DEFAULT ''"),
            ("ipa", "TEXT NOT NULL DEFAULT ''"),
            ("definition", "TEXT NOT NULL DEFAULT ''"),
            ("examples_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("voice", "TEXT NOT NULL DEFAULT 'en-US-AndrewNeural'"),
            ("speech_rate", "TEXT DEFAULT '+0%'"),
            ("source_type", "TEXT DEFAULT 'text'"),
            ("card_mode", "TEXT DEFAULT 'shangrila'"),
            ("card_direction", "TEXT DEFAULT 'pt_to_target'"),
            ("created_at", "TEXT DEFAULT ''"),
            ("synced_anki", "INTEGER NOT NULL DEFAULT 0"),
            ("target_deck", "TEXT NOT NULL DEFAULT ''"),
            ("sent_at", "TIMESTAMP"),
            ("lang", "TEXT DEFAULT 'en'"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                try:
                    conn.execute(f"ALTER TABLE items ADD COLUMN {col_name} {col_def}")
                except sqlite3.OperationalError:
                    pass

        existing_text_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(texts)").fetchall()
        }
        text_migrations = [
            ("source_hash", "TEXT NOT NULL DEFAULT ''"),
            ("chapters_json", "TEXT NOT NULL DEFAULT ''"),
            ("segments_json", "TEXT NOT NULL DEFAULT ''"),
            ("video_id", "TEXT NOT NULL DEFAULT ''"),
            ("media_url", "TEXT NOT NULL DEFAULT ''"),
            ("status", "TEXT DEFAULT 'active'"),
            ("collection_tag", "TEXT DEFAULT ''"),
            ("last_opened_at", "TEXT DEFAULT ''"),
            ("last_scroll_index", "INTEGER DEFAULT 0"),
            ("lang", "TEXT DEFAULT 'en'"),
        ]
        for col_name, col_def in text_migrations:
            if col_name not in existing_text_cols:
                try:
                    conn.execute(f"ALTER TABLE texts ADD COLUMN {col_name} {col_def}")
                except sqlite3.OperationalError:
                    pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reading_progress (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_hash TEXT UNIQUE,
                title TEXT NOT NULL DEFAULT '',
                chapter_index INTEGER NOT NULL DEFAULT 0,
                scroll_position REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS known_vocabulary (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                word TEXT NOT NULL,
                lang TEXT NOT NULL DEFAULT 'en',
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(word, lang)
            )
            """
        )

        existing_known_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(known_vocabulary)").fetchall()
        }
        if "source" not in existing_known_cols:
            try:
                conn.execute(
                    "ALTER TABLE known_vocabulary ADD COLUMN source TEXT DEFAULT 'manual'"
                )
            except sqlite3.OperationalError:
                pass
        if "lang" not in existing_known_cols:
            try:
                conn.execute(
                    "ALTER TABLE known_vocabulary ADD COLUMN lang TEXT DEFAULT 'en'"
                )
            except sqlite3.OperationalError:
                pass

        # Migrate legacy known_vocabulary table if it still enforces UNIQUE(word) without lang
        ddl_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='known_vocabulary'"
        ).fetchone()
        ddl_sql = (ddl_row["sql"] or "") if ddl_row else ""
        if "UNIQUE(word, lang)" not in ddl_sql and "UNIQUE (word, lang)" not in ddl_sql:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS known_vocabulary_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    word TEXT NOT NULL,
                    lang TEXT NOT NULL DEFAULT 'en',
                    source TEXT NOT NULL DEFAULT 'manual',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(word, lang)
                )
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO known_vocabulary_new (id, word, lang, source, created_at)
                SELECT id, word, COALESCE(NULLIF(lang, ''), 'en'),
                       COALESCE(NULLIF(source, ''), 'manual'), created_at
                FROM known_vocabulary
                """
            )
            conn.execute("DROP TABLE known_vocabulary")
            conn.execute("ALTER TABLE known_vocabulary_new RENAME TO known_vocabulary")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS translation_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER,
                title TEXT NOT NULL DEFAULT '',
                original_text TEXT NOT NULL DEFAULT '',
                pt_translation TEXT NOT NULL DEFAULT '',
                back_translation TEXT NOT NULL DEFAULT '',
                similarity_score REAL DEFAULT 0.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS music_tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id TEXT UNIQUE NOT NULL,
                youtube_url TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                artist TEXT NOT NULL DEFAULT '',
                album TEXT NOT NULL DEFAULT '',
                duration REAL DEFAULT 0.0,
                audio_filename TEXT NOT NULL DEFAULT '',
                cover_filename TEXT NOT NULL DEFAULT '',
                lyrics_source TEXT NOT NULL DEFAULT 'none',
                lyrics_json TEXT NOT NULL DEFAULT '[]',
                comprehension_pct REAL DEFAULT 0.0,
                i_plus_1_count INTEGER DEFAULT 0,
                vocal_density_wpm REAL DEFAULT 0.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        existing_item_cols2 = {
            row["name"] for row in conn.execute("PRAGMA table_info(items)").fetchall()
        }
        if "custom_audio_file" not in existing_item_cols2:
            try:
                conn.execute("ALTER TABLE items ADD COLUMN custom_audio_file TEXT DEFAULT ''")
            except sqlite3.OperationalError:
                pass

        existing_music_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(music_tracks)").fetchall()
        }
        music_migrations = [
            ("status", "TEXT DEFAULT 'active'"),
            ("collection_tag", "TEXT DEFAULT ''"),
            ("last_opened_at", "TEXT DEFAULT ''"),
            ("last_scroll_index", "INTEGER DEFAULT 0"),
            ("lang", "TEXT DEFAULT 'en'"),
        ]
        for col_name, col_def in music_migrations:
            if col_name not in existing_music_cols:
                try:
                    conn.execute(f"ALTER TABLE music_tracks ADD COLUMN {col_name} {col_def}")
                except sqlite3.OperationalError:
                    pass

        existing_ts_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(translation_sessions)").fetchall()
        }
        if "lang" not in existing_ts_cols:
            try:
                conn.execute("ALTER TABLE translation_sessions ADD COLUMN lang TEXT DEFAULT 'en'")
            except sqlite3.OperationalError:
                pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_goals (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                daily_cards_goal INTEGER NOT NULL DEFAULT 10,
                daily_minutes_goal INTEGER NOT NULL DEFAULT 15,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO user_goals (id, daily_cards_goal, daily_minutes_goal)
            VALUES (1, 10, 15)
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_study_log (
                study_date TEXT PRIMARY KEY,
                immersion_seconds INTEGER NOT NULL DEFAULT 0,
                cards_mined INTEGER NOT NULL DEFAULT 0,
                cards_sent INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS irregular_verb_stats (
                base_verb TEXT PRIMARY KEY,
                attempts INTEGER NOT NULL DEFAULT 0,
                correct_count INTEGER NOT NULL DEFAULT 0,
                error_count INTEGER NOT NULL DEFAULT 0,
                last_practiced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dictation_stats (
                item_id INTEGER PRIMARY KEY,
                attempts INTEGER NOT NULL DEFAULT 0,
                error_count INTEGER NOT NULL DEFAULT 0,
                last_score INTEGER NOT NULL DEFAULT 0,
                last_missed_json TEXT NOT NULL DEFAULT '[]',
                last_practiced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            )
            """
        )

        has_existing_data = (
            int(conn.execute("SELECT COUNT(*) FROM texts").fetchone()[0] or 0) > 0
            or int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] or 0) > 0
            or int(conn.execute("SELECT COUNT(*) FROM known_vocabulary").fetchone()[0] or 0) > 0
        )
        default_settings = {
            "target_lang": DEFAULT_TARGET_LANG,
            "anki_url": ANKI_CONNECT_URL,
            "onboarding_completed": "1" if has_existing_data else "0",
            "lang_decks": json.dumps(DEFAULT_LANG_DECKS, ensure_ascii=False),
        }
        for s_key, s_val in default_settings.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (s_key, s_val),
            )

        # Ensure anki_url setting is non-empty
        cur_anki_url = conn.execute(
            "SELECT value FROM settings WHERE key = 'anki_url'"
        ).fetchone()
        if cur_anki_url and not str(cur_anki_url["value"] or "").strip():
            conn.execute(
                "UPDATE settings SET value = ? WHERE key = 'anki_url'",
                (ANKI_CONNECT_URL,),
            )

        # Performance & multi-language indexes
        index_stmts = [
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_known_vocabulary_word_lang ON known_vocabulary(word, lang)",
            "CREATE INDEX IF NOT EXISTS idx_known_vocabulary_word ON known_vocabulary(word)",
            "CREATE INDEX IF NOT EXISTS idx_known_vocabulary_lang ON known_vocabulary(lang)",
            "CREATE INDEX IF NOT EXISTS idx_items_synced_anki ON items(synced_anki)",
            "CREATE INDEX IF NOT EXISTS idx_items_text_id ON items(text_id)",
            "CREATE INDEX IF NOT EXISTS idx_items_lang ON items(lang)",
            "CREATE INDEX IF NOT EXISTS idx_items_created_at ON items(created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_texts_updated ON texts(last_opened_at DESC, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_texts_status ON texts(status)",
            "CREATE INDEX IF NOT EXISTS idx_texts_lang ON texts(lang)",
            "CREATE INDEX IF NOT EXISTS idx_music_tracks_updated ON music_tracks(last_opened_at DESC, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_music_tracks_lang ON music_tracks(lang)",
        ]
        for stmt in index_stmts:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass

        conn.commit()


def get_setting(key: str, default: str = "") -> str:
    with get_db_connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    val = str(row["value"] or "")
    return val if val != "" else default


def set_setting(key: str, value: str) -> None:
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, str(value)),
        )
        conn.commit()


def get_active_lang() -> str:
    return normalize_lang_code(get_setting("target_lang", DEFAULT_TARGET_LANG))


def get_anki_url() -> str:
    raw = get_setting("anki_url", ANKI_CONNECT_URL).strip()
    return raw if raw.startswith(("http://", "https://")) else ANKI_CONNECT_URL


def get_lang_decks_map() -> dict[str, str]:
    merged = dict(DEFAULT_LANG_DECKS)
    raw = get_setting("lang_decks", "")
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    clean_k = normalize_lang_code(str(k))
                    clean_v = str(v or "").strip()
                    if clean_k and clean_v:
                        merged[clean_k] = clean_v
        except Exception:
            pass
    return merged


def get_deck_for_lang(lang: Optional[str] = None) -> str:
    target = normalize_lang_code(lang or get_active_lang())
    decks_map = get_lang_decks_map()
    return decks_map.get(target) or get_default_deck_for_lang(target)


def get_all_settings_payload() -> dict:
    active_lang = get_active_lang()
    anki_url = get_anki_url()
    onboarding = get_setting("onboarding_completed", "0") == "1"
    lang_decks = get_lang_decks_map()
    return {
        "target_lang": active_lang,
        "anki_url": anki_url,
        "onboarding_completed": onboarding,
        "lang_decks": lang_decks,
        "active_deck": get_deck_for_lang(active_lang),
        "card_direction": normalize_card_direction(
            get_setting("card_direction", DEFAULT_CARD_DIRECTION)
        ),
        "auto_card_tier": get_setting("auto_card_tier", "1") != "0",
        "quick_review_mode": get_setting("quick_review_mode", "0") == "1",
    }


def parse_examples_json(raw: Optional[str]) -> list[dict]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return []
        cleaned = []
        for entry in parsed:
            if isinstance(entry, dict):
                en = str(entry.get("en", "")).strip()
                pt = str(entry.get("pt", "")).strip()
                if en:
                    cleaned.append({"en": en, "pt": pt})
        return cleaned
    except (ValueError, TypeError):
        return []


def dump_examples_json(examples: list[ExamplePair]) -> str:
    payload = [
        {"en": ex.en.strip(), "pt": ex.pt.strip()}
        for ex in examples
        if ex.en.strip()
    ]
    return json.dumps(payload, ensure_ascii=False)


def parse_chapters_json(raw: Optional[str]) -> list[dict]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return []
        chapters = []
        for idx, entry in enumerate(parsed):
            if isinstance(entry, dict):
                content = str(entry.get("content", "")).strip()
                if not content:
                    continue
                title = str(entry.get("title", "")).strip() or f"Capítulo {idx + 1}"
                chapters.append(
                    {
                        "index": len(chapters),
                        "title": title,
                        "content": content,
                    }
                )
        return chapters
    except (ValueError, TypeError):
        return []


def get_reading_progress_by_hash(source_hash: str) -> Optional[dict]:
    clean_hash = (source_hash or "").strip()
    if not clean_hash:
        return None
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT source_hash, title, chapter_index, scroll_position, updated_at
            FROM reading_progress
            WHERE source_hash = ?
            """,
            (clean_hash,),
        ).fetchone()
    if not row:
        return None
    return {
        "source_hash": row["source_hash"],
        "title": row["title"] or "",
        "chapter_index": int(row["chapter_index"] or 0),
        "scroll_position": float(row["scroll_position"] or 0.0),
        "updated_at": row["updated_at"],
        "exists": True,
    }


def load_common_words() -> list[str]:
    global _COMMON_WORDS_CACHE
    if _COMMON_WORDS_CACHE is not None:
        return _COMMON_WORDS_CACHE

    words_path = Path(get_resource_path(os.path.join("static", "common_words.json")))
    try:
        if words_path.exists():
            raw = json.loads(words_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                _COMMON_WORDS_CACHE = sorted(
                    {str(w).strip().lower() for w in raw if str(w).strip()}
                )
                return _COMMON_WORDS_CACHE
    except Exception:
        pass

    _COMMON_WORDS_CACHE = []
    return _COMMON_WORDS_CACHE


def _normalize_exact_known_word(raw_value: str) -> str:
    return str(raw_value or "").replace("’", "'").strip().lower()


def _is_valid_known_word(word: str) -> bool:
    return bool(word) and any(ch.isalpha() for ch in word)


def _collect_single_word_exact(raw_value: str, target_set: set[str]) -> None:
    clean = " ".join(str(raw_value or "").split()).strip()
    if not clean:
        return
    # Only single words (avoid flooding known_words with full mined sentences), exact match without lemmatization
    parts = clean.split()
    if len(parts) != 1:
        return
    token = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", parts[0], flags=re.UNICODE).strip("'-").lower()
    if not token or not any(ch.isalpha() for ch in token) or any(ch.isdigit() for ch in token):
        return
    target_set.add(token)


def _extract_anki_note_words(note_info: dict, target_set: set[str]) -> None:
    fields = note_info.get("fields") or {}
    if not isinstance(fields, dict):
        return

    back_html = ""
    for field_name in ("Back", "Verso", "Expression", "Word", "Term"):
        field_obj = fields.get(field_name)
        if isinstance(field_obj, dict) and field_obj.get("value"):
            back_html = str(field_obj["value"])
            break

    desc_html = ""
    desc_obj = fields.get("description")
    if isinstance(desc_obj, dict) and desc_obj.get("value"):
        desc_html = str(desc_obj["value"])
    elif isinstance(desc_obj, str):
        desc_html = desc_obj

    if not back_html and not desc_html:
        return

    combined_soup = BeautifulSoup(f"{desc_html}\n{back_html}", "html.parser")
    back_soup = BeautifulSoup(back_html, "html.parser")

    # 1. Explicit ".sm-term" or "Termo: ..." line (from description or legacy Back)
    term_div = combined_soup.select_one(".sm-term")
    if term_div:
        term_text = term_div.get_text(" ", strip=True)
        term_text = re.sub(r"^Termo:\s*", "", term_text, flags=re.IGNORECASE)
        term_text = re.sub(r"\(lema:.*?\)", "", term_text, flags=re.IGNORECASE).strip()
        _collect_single_word_exact(term_text, target_set)

    # 2. Bolded target terms (<b>word</b>) inside legacy Back sentence (exact token)
    for bold in back_soup.find_all(["b", "strong"]):
        b_text = bold.get_text(" ", strip=True)
        if b_text.lower().rstrip(":") in ("termo", "exemplos extras", "exemplos"):
            continue
        _collect_single_word_exact(b_text, target_set)

    # 3. Fallback for manual Shangrila cards whose Back field is a single word
    plain = " ".join(back_soup.get_text(" ", strip=True).split()).strip()
    if plain:
        _collect_single_word_exact(plain, target_set)


def _fetch_anki_known_words_sync(
    force_refresh: bool = False, lang: Optional[str] = None
) -> tuple[set[str], bool]:
    active_lang = normalize_lang_code(lang or get_active_lang())
    now = time.monotonic()
    if (
        not force_refresh
        and _ANKI_LEXICAL_CACHE.get("lang") == active_lang
        and now < _ANKI_LEXICAL_CACHE["expires_at"]
    ):
        return set(_ANKI_LEXICAL_CACHE["lemmas"]), bool(_ANKI_LEXICAL_CACHE["connected"])

    anki_words: set[str] = set()
    connected = False
    try:
        if active_lang == "en":
            query = f"{_SM_NOTES_QUERY} (-tag:lang::* OR tag:lang::en)"
        else:
            target_deck = get_deck_for_lang(active_lang)
            query = f'tag:lang::{active_lang} OR deck:"{_escape_anki_query(target_deck)}"'
        note_ids = invoke_ankiconnect("findNotes", {"query": query}, timeout=3.5)
        connected = True
        if isinstance(note_ids, list) and note_ids:
            batch_size = 500
            for start in range(0, len(note_ids), batch_size):
                batch = note_ids[start : start + batch_size]
                notes_info = invoke_ankiconnect("notesInfo", {"notes": batch}, timeout=6.0)
                if isinstance(notes_info, list):
                    for note in notes_info:
                        if isinstance(note, dict):
                            _extract_anki_note_words(note, anki_words)
    except Exception:
        connected = False
        anki_words = set()

    _ANKI_LEXICAL_CACHE["lang"] = active_lang
    _ANKI_LEXICAL_CACHE["lemmas"] = set(anki_words)
    _ANKI_LEXICAL_CACHE["connected"] = connected
    _ANKI_LEXICAL_CACHE["expires_at"] = now + ANKI_LEXICAL_CACHE_TTL
    return anki_words, connected


def build_lexical_profile_sync(
    force_refresh: bool = False, lang: Optional[str] = None
) -> dict:
    active_lang = normalize_lang_code(lang or get_active_lang())
    manual_words: set[str] = set()
    db_card_words: set[str] = set()
    mined_snippets_list: list[str] = []
    seen_snippets: set[str] = set()

    with get_db_connection() as conn:
        known_rows = conn.execute(
            "SELECT word FROM known_vocabulary WHERE COALESCE(NULLIF(lang, ''), 'en') = ?",
            (active_lang,),
        ).fetchall()
        item_rows = conn.execute(
            "SELECT term, sentence FROM items WHERE COALESCE(NULLIF(lang, ''), 'en') = ?",
            (active_lang,),
        ).fetchall()

    for row in known_rows:
        norm = _normalize_exact_known_word(row["word"])
        if norm:
            manual_words.add(norm)

    for row in item_rows:
        # Mined words are being studied: they never count as known
        _collect_single_word_exact(row["term"] or "", db_card_words)
        clean_sent = " ".join((row["sentence"] or "").strip().split())
        if clean_sent:
            key = clean_sent.lower()
            if key not in seen_snippets:
                seen_snippets.add(key)
                mined_snippets_list.append(clean_sent)

    anki_words, anki_connected = _fetch_anki_known_words_sync(
        force_refresh=force_refresh, lang=active_lang
    )
    known = sorted(manual_words)
    mined = sorted((db_card_words | anki_words) - manual_words)
    common_words = load_common_words() if active_lang == "en" else []
    tier_info = compute_auto_tier_info(
        len(known),
        auto_enabled=(get_setting("auto_card_tier", "1") != "0"),
    )

    return {
        "lang": active_lang,
        "known_words": known,
        "known_lemmas": known,
        "mined_words": mined,
        "mined_snippets": mined_snippets_list,
        "common_words": common_words,
        "manual_known_count": len(manual_words),
        "db_lemma_count": len(db_card_words),
        "anki_lemma_count": len(anki_words),
        "anki_connected": anki_connected,
        "known_count": tier_info["known_count"],
        "auto_tier": tier_info["auto_tier"],
        "suggested_card_mode": tier_info["suggested_card_mode"],
        "false_friends": get_false_friends_map(active_lang),
    }


def row_to_item(
    row: sqlite3.Row,
    duplicate_in_anki: bool = False,
    duplicate_count: int = 0,
    duplicate_warning: Optional[str] = None,
) -> dict:
    keys = set(row.keys())
    raw_examples = row["examples_json"] if "examples_json" in keys else "[]"
    examples = parse_examples_json(raw_examples)
    return {
        "id": row["id"],
        "text_id": row["text_id"] if "text_id" in keys else None,
        "term": row["term"],
        "lemma": (row["lemma"] or "") if "lemma" in keys else "",
        "sentence": row["sentence"],
        "translation": row["translation"] or "",
        "ipa": (row["ipa"] or "") if "ipa" in keys else "",
        "definition": (row["definition"] or "") if "definition" in keys else "",
        "examples": examples,
        "examples_json": json.dumps(examples, ensure_ascii=False),
        "voice": normalize_voice(row["voice"] if "voice" in keys else DEFAULT_VOICE),
        "speech_rate": normalize_speech_rate(
            row["speech_rate"] if "speech_rate" in keys else DEFAULT_SPEECH_RATE
        ),
        "source_type": normalize_source_type(
            row["source_type"] if "source_type" in keys else "text"
        ),
        "card_mode": normalize_card_mode(
            row["card_mode"] if "card_mode" in keys else DEFAULT_CARD_MODE
        ),
        "card_direction": normalize_card_direction(
            row["card_direction"] if ("card_direction" in keys and row["card_direction"]) else DEFAULT_CARD_DIRECTION
        ),
        "created_at": row["created_at"] if "created_at" in keys else None,
        "synced_anki": bool(row["synced_anki"]),
        "target_deck": (row["target_deck"] or "") if "target_deck" in keys else "",
        "sent_at": row["sent_at"] if "sent_at" in keys else None,
        "duplicate_in_anki": duplicate_in_anki,
        "duplicate_count": duplicate_count,
        "duplicate_warning": duplicate_warning,
        "custom_audio_file": (row["custom_audio_file"] or "") if "custom_audio_file" in keys else "",
        "lang": normalize_lang_code(row["lang"]) if ("lang" in keys and row["lang"]) else DEFAULT_TARGET_LANG,
    }


def parse_segments_json(raw: Optional[str]) -> list[dict]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return []
        result = []
        for entry in parsed:
            if isinstance(entry, dict):
                txt = str(entry.get("text", "")).strip()
                if not txt:
                    continue
                start = max(0.0, float(entry.get("start", 0.0)))
                end = max(start, float(entry.get("end", start)))
                result.append({"text": txt, "start": start, "end": end})
        return result
    except (ValueError, TypeError):
        return []


def save_text_record(
    title: str,
    source_type: str,
    content: str,
    video_id: str = "",
    segments: Optional[list[dict]] = None,
    media_url: str = "",
    lang: Optional[str] = None,
) -> dict:
    clean_content = content.strip()
    if not clean_content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O conteúdo do texto não pode ficar vazio.",
        )

    clean_title = title.strip()
    if not clean_title:
        first_line = clean_content.splitlines()[0].strip()
        clean_title = (first_line[:60] + "...") if len(first_line) > 60 else first_line

    clean_segments = segments or []
    segments_json = json.dumps(clean_segments, ensure_ascii=False) if clean_segments else ""
    clean_video_id = (video_id or "").strip()
    clean_media_url = (media_url or "").strip()
    target_lang = normalize_lang_code(lang or get_active_lang())

    with get_db_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO texts (title, source_type, content, video_id, segments_json, media_url, lang)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (clean_title, source_type, clean_content, clean_video_id, segments_json, clean_media_url, target_lang),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT id, title, source_type, content, created_at, video_id, segments_json, media_url, lang
            FROM texts
            WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()

    return {
        "id": row["id"],
        "title": row["title"],
        "source_type": row["source_type"],
        "content": row["content"],
        "created_at": row["created_at"],
        "mined_count": 0,
        "mined_sentences": [],
        "video_id": row["video_id"] or "",
        "segments": parse_segments_json(row["segments_json"]),
        "media_url": row["media_url"] or "",
        "lang": row["lang"] or target_lang,
    }


_IRREGULAR_VERB_FORMS: dict[str, tuple[str, ...]] = {
    "be": ("be", "am", "is", "are", "was", "were", "been", "being"),
    "bear": ("bear", "bears", "bore", "borne", "bearing"),
    "beat": ("beat", "beats", "beaten", "beating"),
    "begin": ("begin", "begins", "began", "begun", "beginning"),
    "blow": ("blow", "blows", "blew", "blown", "blowing"),
    "break": ("break", "breaks", "broke", "broken", "breaking"),
    "bring": ("bring", "brings", "brought", "bringing"),
    "build": ("build", "builds", "built", "building"),
    "burn": ("burn", "burns", "burned", "burnt", "burning"),
    "buy": ("buy", "buys", "bought", "buying"),
    "catch": ("catch", "catches", "caught", "catching"),
    "choose": ("choose", "chooses", "chose", "chosen", "choosing"),
    "come": ("come", "comes", "came", "coming"),
    "cut": ("cut", "cuts", "cutting"),
    "deal": ("deal", "deals", "dealt", "dealing"),
    "do": ("do", "does", "did", "done", "doing"),
    "draw": ("draw", "draws", "drew", "drawn", "drawing"),
    "drive": ("drive", "drives", "drove", "driven", "driving"),
    "eat": ("eat", "eats", "ate", "eaten", "eating"),
    "fall": ("fall", "falls", "fell", "fallen", "falling"),
    "feel": ("feel", "feels", "felt", "feeling"),
    "fight": ("fight", "fights", "fought", "fighting"),
    "find": ("find", "finds", "found", "finding"),
    "fly": ("fly", "flies", "flew", "flown", "flying"),
    "forget": ("forget", "forgets", "forgot", "forgotten", "forgetting"),
    "get": ("get", "gets", "got", "gotten", "getting"),
    "give": ("give", "gives", "gave", "given", "giving"),
    "go": ("go", "goes", "went", "gone", "going"),
    "grow": ("grow", "grows", "grew", "grown", "growing"),
    "hang": ("hang", "hangs", "hung", "hanged", "hanging"),
    "have": ("have", "has", "had", "having"),
    "hear": ("hear", "hears", "heard", "hearing"),
    "hide": ("hide", "hides", "hid", "hidden", "hiding"),
    "hit": ("hit", "hits", "hitting"),
    "hold": ("hold", "holds", "held", "holding"),
    "keep": ("keep", "keeps", "kept", "keeping"),
    "know": ("know", "knows", "knew", "known", "knowing"),
    "lay": ("lay", "lays", "laid", "laying"),
    "lead": ("lead", "leads", "led", "leading"),
    "leave": ("leave", "leaves", "left", "leaving"),
    "lend": ("lend", "lends", "lent", "lending"),
    "let": ("let", "lets", "letting"),
    "lie": ("lie", "lies", "lay", "lain", "lying"),
    "lose": ("lose", "loses", "lost", "losing"),
    "make": ("make", "makes", "made", "making"),
    "mean": ("mean", "means", "meant", "meaning"),
    "meet": ("meet", "meets", "met", "meeting"),
    "pay": ("pay", "pays", "paid", "paying"),
    "put": ("put", "puts", "putting"),
    "read": ("read", "reads", "reading"),
    "ride": ("ride", "rides", "rode", "ridden", "riding"),
    "ring": ("ring", "rings", "rang", "rung", "ringing"),
    "rise": ("rise", "rises", "rose", "risen", "rising"),
    "run": ("run", "runs", "ran", "running"),
    "say": ("say", "says", "said", "saying"),
    "see": ("see", "sees", "saw", "seen", "seeing"),
    "seek": ("seek", "seeks", "sought", "seeking"),
    "sell": ("sell", "sells", "sold", "selling"),
    "send": ("send", "sends", "sent", "sending"),
    "set": ("set", "sets", "setting"),
    "shake": ("shake", "shakes", "shook", "shaken", "shaking"),
    "show": ("show", "shows", "showed", "shown", "showing"),
    "shut": ("shut", "shuts", "shutting"),
    "sing": ("sing", "sings", "sang", "sung", "singing"),
    "sink": ("sink", "sinks", "sank", "sunk", "sinking"),
    "sit": ("sit", "sits", "sat", "sitting"),
    "sleep": ("sleep", "sleeps", "slept", "sleeping"),
    "speak": ("speak", "speaks", "spoke", "spoken", "speaking"),
    "spend": ("spend", "spends", "spent", "spending"),
    "split": ("split", "splits", "splitting"),
    "spread": ("spread", "spreads", "spreading"),
    "stand": ("stand", "stands", "stood", "standing"),
    "steal": ("steal", "steals", "stole", "stolen", "stealing"),
    "stick": ("stick", "sticks", "stuck", "sticking"),
    "strike": ("strike", "strikes", "struck", "striking"),
    "swear": ("swear", "swears", "swore", "sworn", "swearing"),
    "sweep": ("sweep", "sweeps", "swept", "sweeping"),
    "swim": ("swim", "swims", "swam", "swum", "swimming"),
    "take": ("take", "takes", "took", "taken", "taking"),
    "teach": ("teach", "teaches", "taught", "teaching"),
    "tear": ("tear", "tears", "tore", "torn", "tearing"),
    "tell": ("tell", "tells", "told", "telling"),
    "think": ("think", "thinks", "thought", "thinking"),
    "throw": ("throw", "throws", "threw", "thrown", "throwing"),
    "understand": ("understand", "understands", "understood", "understanding"),
    "wake": ("wake", "wakes", "woke", "woken", "waking"),
    "wear": ("wear", "wears", "wore", "worn", "wearing"),
    "win": ("win", "wins", "won", "winning"),
    "wind": ("wind", "winds", "wound", "winding"),
    "withdraw": ("withdraw", "withdraws", "withdrew", "withdrawn", "withdrawing"),
    "write": ("write", "writes", "wrote", "written", "writing"),
}

_IRREGULAR_LOOKUP: dict[str, tuple[str, ...]] = {}
for _base, _forms in _IRREGULAR_VERB_FORMS.items():
    for _form in _forms:
        _IRREGULAR_LOOKUP[_form] = _forms


def _word_inflection_regex(word: str) -> str:
    clean = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", word).strip()
    if not clean:
        return ""
    lower = clean.lower()

    forms: set[str] = {lower}
    if lower in _IRREGULAR_LOOKUP:
        forms.update(_IRREGULAR_LOOKUP[lower])

    # Include fast lemma bases (e.g. ruled -> rule) and regular English inflections
    bases = {lower}
    if lower.isalpha() and len(lower) >= 3:
        bases.update(fast_lemma_variants(lower))
        if lower.endswith("ed") and len(lower) > 3:
            bases.add(lower[:-2])
            bases.add(lower[:-1])
        if lower.endswith("ing") and len(lower) > 4:
            bases.add(lower[:-3])
            bases.add(lower[:-3] + "e")

    for base in bases:
        if not base.isalpha():
            continue
        forms.add(base)
        if base in _IRREGULAR_LOOKUP:
            forms.update(_IRREGULAR_LOOKUP[base])
        if len(base) >= 3:
            forms.add(base + "s")
            forms.add(base + "es")
            forms.add(base + "ed")
            forms.add(base + "ing")
            if base.endswith("e"):
                forms.add(base + "d")
                forms.add(base[:-1] + "ing")
            elif base.endswith("y") and len(base) >= 3 and base[-2] not in "aeiou":
                forms.add(base[:-1] + "ies")
                forms.add(base[:-1] + "ied")
            elif (
                len(base) >= 3
                and base[-1] not in "aeiouwxy"
                and base[-2] in "aeiou"
                and base[-3] not in "aeiou"
            ):
                forms.add(base + base[-1] + "ed")
                forms.add(base + base[-1] + "ing")

    escaped = [re.escape(html.escape(f)) for f in sorted(forms, key=len, reverse=True)]
    return r"\b(?:" + "|".join(escaped) + r")\b"


def highlight_term_html(term: str, sentence: str) -> str:
    clean_term = " ".join((term or "").strip().split())
    clean_sentence = (sentence or "").strip()
    escaped_term = html.escape(clean_term)
    escaped_sentence = html.escape(clean_sentence)

    if not escaped_term or not escaped_sentence:
        return escaped_sentence

    try:
        # 1. Exact contiguous match with word boundaries first (prevents "a" matching inside "saved" or "article")
        prefix = r"\b" if re.match(r"^\w", clean_term) else ""
        suffix = r"\b" if re.search(r"\w$", clean_term) else ""
        pattern = re.compile(f"{prefix}({re.escape(escaped_term)}){suffix}", re.IGNORECASE)
        if pattern.search(escaped_sentence):
            return pattern.sub(lambda m: f"<b>{m.group(1)}</b>", escaped_sentence)

        # 2. Separable / inflected phrasal verb or multi-word collocation match
        #    e.g. "rule out" in "He ruled the option out" -> "He <b>ruled</b> the option <b>out</b>"
        term_words = [w for w in clean_term.split() if re.search(r"[^\W\d_]", w)]
        if len(term_words) >= 2:
            word_patterns = [_word_inflection_regex(w) for w in term_words]
            if all(word_patterns):
                gap_pattern = r"(\s+(?:[^\s<>,;:.!?]+(?:\s+|$)){0,6})"
                seq_parts: list[str] = []
                for idx, wp in enumerate(word_patterns):
                    seq_parts.append(f"({wp})")
                    if idx < len(word_patterns) - 1:
                        seq_parts.append(gap_pattern)
                seq_regex = re.compile("".join(seq_parts), re.IGNORECASE)

                def _replace_separated(match: re.Match) -> str:
                    pieces: list[str] = []
                    groups = match.groups()
                    for g_idx, g_val in enumerate(groups):
                        if g_idx % 2 == 0:
                            pieces.append(f"<b>{g_val}</b>")
                        else:
                            pieces.append(g_val)
                    joined = "".join(pieces)
                    # Merge adjacent bold tokens separated only by whitespace
                    return re.sub(r"</b>(\s+)<b>", r"\1", joined)

                if seq_regex.search(escaped_sentence):
                    return seq_regex.sub(_replace_separated, escaped_sentence)

        # 3. Single-word inflected fallback (e.g. lemma "rule" in "He ruled it")
        if len(term_words) == 1:
            wp = _word_inflection_regex(term_words[0])
            if wp:
                single_re = re.compile(wp, re.IGNORECASE)
                if single_re.search(escaped_sentence):
                    return single_re.sub(lambda m: f"<b>{m.group(0)}</b>", escaped_sentence)
    except Exception:
        return escaped_sentence

    return escaped_sentence


def format_anki_front_pt(translation: str) -> str:
    return (translation or "").strip()


def format_anki_back_en(term: str, sentence: str = "") -> str:
    clean_sentence = " ".join((sentence or "").strip().split())
    clean_term = " ".join((term or "").strip().split())
    return clean_sentence or clean_term


def format_anki_description_html(
    term: str,
    sentence: str = "",
    ipa: str = "",
    definition: str = "",
    examples: Optional[list[dict]] = None,
    lemma: str = "",
) -> str:
    clean_term = " ".join((term or "").strip().split())
    clean_sentence = " ".join((sentence or "").strip().split())
    clean_ipa = (ipa or "").strip()
    clean_definition = (definition or "").strip()
    clean_lemma = " ".join((lemma or "").strip().split())
    has_distinct_lemma = bool(clean_lemma and clean_lemma.lower() != clean_term.lower())

    formatted_examples: list[str] = []
    for ex in examples or []:
        en_raw = str(ex.get("en", "")).strip()
        pt_raw = str(ex.get("pt", "")).strip()
        if not en_raw and not pt_raw:
            continue
        en_html = highlight_term_html(clean_term, en_raw) if en_raw else ""
        pt_html = html.escape(pt_raw)
        block = f"<li>{en_html}"
        if pt_html:
            block += f"<br><span style='opacity:0.85;'>{pt_html}</span>"
        block += "</li>"
        formatted_examples.append(block)

    # The term line is always kept: it is how a mature card is matched back to its word
    sections: list[str] = []

    if clean_term and (clean_term.lower() != clean_sentence.lower() or has_distinct_lemma):
        term_line = f"<strong>Termo:</strong> {html.escape(clean_term)}"
        if has_distinct_lemma:
            term_line += f" <small>(lema: {html.escape(clean_lemma)})</small>"
        sections.append(f"<div class='sm-term'>{term_line}</div>")

    meta_bits: list[str] = []
    if clean_ipa:
        meta_bits.append(f"<span class='sm-ipa'>{html.escape(clean_ipa)}</span>")
    if clean_definition:
        meta_bits.append(f"<span class='sm-def'>{html.escape(clean_definition)}</span>")
    if meta_bits:
        sections.append(
            f"<div class='sm-meta'><small>{' — '.join(meta_bits)}</small></div>"
        )

    if formatted_examples:
        sections.append(
            "<div class='sm-examples' style='margin-top:8px;'>"
            "<strong>Exemplos:</strong>"
            f"<ul>{''.join(formatted_examples)}</ul>"
            "</div>"
        )

    return "".join(sections)


CLOZE_MASK_HTML = '<b style="color:#818cf8;">[...]</b>'


def format_monolingual_sentence_cloze(term: str, sentence: str) -> str:
    clean_term = " ".join((term or "").strip().split())
    clean_sentence = " ".join((sentence or "").strip().split())
    escaped_sentence = html.escape(clean_sentence)
    escaped_term = html.escape(clean_term)
    if not escaped_sentence:
        return ""
    if not escaped_term:
        return escaped_sentence

    try:
        # 1. Exact word-boundary replacement (prevents cutting substrings inside words)
        prefix = r"\b" if re.match(r"^\w", clean_term) else ""
        suffix = r"\b" if re.search(r"\w$", clean_term) else ""
        direct_re = re.compile(
            f"{prefix}{re.escape(escaped_term)}{suffix}", re.IGNORECASE
        )
        if direct_re.search(escaped_sentence):
            return direct_re.sub(lambda _m: CLOZE_MASK_HTML, escaped_sentence)

        # 2. Multi-word / separable phrasal verb fallback with word boundaries
        term_words = [w for w in clean_term.split(" ") if re.search(r"[^\W\d_]", w)]
        if len(term_words) >= 2:
            word_patterns = [_word_inflection_regex(w) for w in term_words]
            if all(word_patterns):
                gap = r"(\s+(?:[^\s<>,;:.!?]+(?:\s+|$)){0,6})"
                seq_pattern = gap.join(f"({p})" for p in word_patterns)
                seq_re = re.compile(seq_pattern, re.IGNORECASE)
                if seq_re.search(escaped_sentence):
                    def _replace_seq(match: re.Match) -> str:
                        parts: list[str] = []
                        for idx, grp in enumerate(match.groups()):
                            if grp is None:
                                continue
                            parts.append(CLOZE_MASK_HTML if idx % 2 == 0 else grp)
                        rebuilt = "".join(parts)
                        return re.sub(
                            rf"{re.escape(CLOZE_MASK_HTML)}(\s+){re.escape(CLOZE_MASK_HTML)}",
                            CLOZE_MASK_HTML,
                            rebuilt,
                        )
                    return seq_re.sub(_replace_seq, escaped_sentence)

            # Words too far apart for the gap above: mask each one (same as the UI preview)
            each_re = re.compile(
                r"\b(?:" + "|".join(re.escape(html.escape(w)) for w in term_words) + r")\b",
                re.IGNORECASE,
            )
            if each_re.search(escaped_sentence):
                return each_re.sub(lambda _m: CLOZE_MASK_HTML, escaped_sentence)

        # 3. Single-word inflected fallback (e.g. lemma "rule" vs "ruled")
        if len(term_words) == 1:
            wp = _word_inflection_regex(term_words[0])
            if wp:
                single_re = re.compile(wp, re.IGNORECASE)
                if single_re.search(escaped_sentence):
                    return single_re.sub(lambda _m: CLOZE_MASK_HTML, escaped_sentence)
    except Exception:
        return escaped_sentence

    return escaped_sentence


def mask_spoiler_in_definition(definition: str, term: str, lemma: str = "") -> str:
    text = (definition or "").strip()
    if not text:
        return ""

    candidates: list[str] = []
    for raw in (term, lemma):
        clean = " ".join((raw or "").strip().split())
        if clean and clean.lower() not in {c.lower() for c in candidates}:
            candidates.append(clean)

    # Sort longer phrases first so multi-word terms mask before individual tokens
    candidates.sort(key=len, reverse=True)
    masked = text

    for cand in candidates:
        try:
            prefix = r"\b" if re.match(r"^\w", cand) else ""
            suffix = r"\b" if re.search(r"\w$", cand) else ""
            exact_re = re.compile(f"{prefix}{re.escape(cand)}{suffix}", re.IGNORECASE)
            masked = exact_re.sub("[...]", masked)

            # For single-word terms/lemmas with >= 3 letters, also mask inflections
            words = [w for w in cand.split(" ") if re.search(r"[^\W\d_]", w)]
            if len(words) == 1 and len(words[0]) >= 3:
                wp = _word_inflection_regex(words[0])
                if wp:
                    masked = re.compile(wp, re.IGNORECASE).sub("[...]", masked)
        except Exception:
            continue

    return masked


def format_monolingual_definition_html(
    definition: str, term: str, lemma: str = ""
) -> str:
    clean_def = " ".join((definition or "").strip().split())
    if not clean_def:
        return ""

    pos_prefix = ""
    body = clean_def
    pos_match = re.match(r"^\(([a-zA-Z][a-zA-Z\s./-]{0,24})\)\s+(.*)$", clean_def)
    if pos_match:
        pos_prefix = pos_match.group(1).strip()
        body = pos_match.group(2).strip()

    masked_body = mask_spoiler_in_definition(body, term, lemma)
    escaped_body = html.escape(masked_body)
    if pos_prefix:
        return f"<i>({html.escape(pos_prefix)})</i> {escaped_body}"
    return escaped_body


def format_monolingual_word(term: str) -> str:
    return " ".join((term or "").strip().split())


def format_monolingual_extra_html(
    term: str,
    sentence: str,
    ipa: str = "",
    translation: str = "",
    examples: Optional[list[dict]] = None,
) -> str:
    clean_term = " ".join((term or "").strip().split())
    clean_sentence = " ".join((sentence or "").strip().split())
    clean_ipa = (ipa or "").strip()
    clean_translation = (translation or "").strip()

    sections: list[str] = []
    if clean_ipa:
        sections.append(f"<div class='sm-ipa-line'>{html.escape(clean_ipa)}</div>")

    if clean_sentence:
        highlighted = highlight_term_html(clean_term, clean_sentence)
        sections.append(f"<div class='sm-full-sentence'>{highlighted}</div>")

    if clean_translation:
        sections.append(
            f"<div class='sm-pt-confirm'><strong>PT:</strong> {html.escape(clean_translation)}</div>"
        )

    for ex in examples or []:
        en_raw = str(ex.get("en", "")).strip()
        pt_raw = str(ex.get("pt", "")).strip()
        if not en_raw and not pt_raw:
            continue
        en_html = highlight_term_html(clean_term, en_raw) if en_raw else ""
        pt_html = html.escape(pt_raw)
        ex_block = f"<div class='sm-extra-example'><strong>Exemplo:</strong> {en_html}"
        if pt_html:
            ex_block += f"<br><span style='opacity:0.85;'>{pt_html}</span>"
        ex_block += "</div>"
        sections.append(ex_block)
        break

    return "".join(sections)


def sync_anki_models_styling_sync(existing_models: Optional[list[str]] = None) -> dict:
    model_names = (
        existing_models
        if existing_models is not None
        else invoke_ankiconnect("modelNames", {}, timeout=5.0)
    )
    if not isinstance(model_names, list):
        model_names = []

    updated_models: list[str] = []
    for target_name in (ANKI_MODEL_NAME, ANKI_MONOLINGUAL_MODEL_NAME):
        if target_name in model_names:
            invoke_ankiconnect(
                "updateModelStyling",
                {"model": {"name": target_name, "css": UNIFIED_ANKI_CSS}},
                timeout=8.0,
            )
            try:
                if target_name == ANKI_MODEL_NAME:
                    existing_tpls = invoke_ankiconnect(
                        "modelTemplates", {"modelName": ANKI_MODEL_NAME}, timeout=5.0
                    )
                    tpl_name = (
                        next(iter(existing_tpls.keys()))
                        if isinstance(existing_tpls, dict) and existing_tpls
                        else "Card 1"
                    )
                    invoke_ankiconnect(
                        "updateModelTemplates",
                        {
                            "model": {
                                "name": ANKI_MODEL_NAME,
                                "templates": {
                                    tpl_name: {
                                        "Front": SHANGRILA_CARD_FRONT,
                                        "Back": SHANGRILA_CARD_BACK,
                                    }
                                },
                            }
                        },
                        timeout=8.0,
                    )
                elif target_name == ANKI_MONOLINGUAL_MODEL_NAME:
                    invoke_ankiconnect(
                        "updateModelTemplates",
                        {
                            "model": {
                                "name": ANKI_MONOLINGUAL_MODEL_NAME,
                                "templates": {
                                    "Card 1: Cloze + Definition -> Word": {
                                        "Front": MONOLINGUAL_CARD_FRONT,
                                        "Back": MONOLINGUAL_CARD_BACK,
                                    }
                                },
                            }
                        },
                        timeout=8.0,
                    )
            except Exception:
                pass
            updated_models.append(target_name)

    return {
        "anki_connected": True,
        "updated_models": updated_models,
        "detail": None,
    }


def ensure_anki_models() -> dict:
    model_names = invoke_ankiconnect("modelNames", {}, timeout=5.0)
    model_names = list(model_names) if isinstance(model_names, list) else []

    created = False
    for model_name, fields, template_name, front, back in (
        (
            ANKI_MODEL_NAME,
            ["Front", "Back", "description", "Audio"],
            "Card 1",
            SHANGRILA_CARD_FRONT,
            SHANGRILA_CARD_BACK,
        ),
        (
            ANKI_MONOLINGUAL_MODEL_NAME,
            ["Sentence", "Definition", "Word", "Extra", "Audio"],
            "Card 1: Cloze + Definition -> Word",
            MONOLINGUAL_CARD_FRONT,
            MONOLINGUAL_CARD_BACK,
        ),
    ):
        if model_name in model_names:
            continue
        invoke_ankiconnect(
            "createModel",
            {
                "modelName": model_name,
                "inOrderFields": fields,
                "css": UNIFIED_ANKI_CSS,
                "cardTemplates": [{"Name": template_name, "Front": front, "Back": back}],
            },
            timeout=10.0,
        )
        created = True
        model_names.append(model_name)

    styling_res = sync_anki_models_styling_sync(existing_models=model_names)
    return {
        "anki_connected": True,
        "monolingual_model": ANKI_MONOLINGUAL_MODEL_NAME,
        "created": created,
        "exists": True,
        "styled_models": styling_res.get("updated_models", []),
        "detail": None,
    }


def invoke_ankiconnect(
    action: str, params: Optional[dict] = None, timeout: float = 10.0
):
    anki_url = get_anki_url()
    payload = {
        "action": action,
        "version": 6,
        "params": params or {},
    }
    try:
        response = requests.post(anki_url, json=payload, timeout=timeout)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"Não foi possível conectar ao AnkiConnect em {anki_url}. "
                f"Verifique se o Anki está aberto com o add-on AnkiConnect ativo. ({exc})"
            ),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Resposta inválida recebida do AnkiConnect.",
        ) from exc

    if data.get("error"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Erro do AnkiConnect ({action}): {data['error']}",
        )
    return data.get("result")


def _escape_anki_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def check_anki_duplicate_sync(term: str, deck: str, lemma: Optional[str] = None) -> dict:
    clean_term = term.strip()
    clean_deck = (deck or ANKI_DECK_NAME).strip() or ANKI_DECK_NAME
    resolved_lemma = (lemma or "").strip() or get_lemma(clean_term)

    if not clean_term:
        return {"exists": False, "count": 0, "lemma": resolved_lemma}

    note_ids: set[int] = set()
    queries = [f'"deck:{_escape_anki_query(clean_deck)}" "{_escape_anki_query(clean_term)}"']
    if resolved_lemma and resolved_lemma.lower() != clean_term.lower():
        queries.append(
            f'"deck:{_escape_anki_query(clean_deck)}" "{_escape_anki_query(resolved_lemma)}"'
        )

    try:
        for query in queries:
            result = invoke_ankiconnect("findNotes", {"query": query}, timeout=3.0)
            if isinstance(result, list):
                for nid in result:
                    note_ids.add(int(nid))
    except Exception:
        return {"exists": False, "count": 0, "lemma": resolved_lemma}

    return {
        "exists": len(note_ids) > 0,
        "count": len(note_ids),
        "lemma": resolved_lemma,
    }


async def _send_single_item_to_anki(
    item_id: int,
    deck_name: Optional[str] = None,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
    card_direction: Optional[str] = None,
) -> dict:
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, card_direction,
                   created_at, synced_anki, target_deck, sent_at, custom_audio_file,
                   COALESCE(NULLIF(lang, ''), 'en') AS lang
            FROM items
            WHERE id = ?
            """,
            (item_id,),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Item não encontrado.")

    item_lang = normalize_lang_code(row["lang"] if "lang" in row.keys() else get_active_lang())
    default_lang_deck = get_deck_for_lang(item_lang)
    clean_deck = (deck_name or "").strip() or default_lang_deck
    selected_voice = normalize_voice(voice or row["voice"], lang=item_lang)
    selected_rate = normalize_speech_rate(rate or row["speech_rate"])
    card_mode = normalize_card_mode(row["card_mode"])

    translation_pt = (row["translation"] or "").strip()
    if not translation_pt:
        try:
            translation_pt = await asyncio.to_thread(translate_to_pt, row["sentence"], item_lang)
        except Exception:
            translation_pt = ""
        if not translation_pt and card_mode != "monolingue":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "A frente do card (Português) está vazia e não foi possível "
                    "traduzir automaticamente. Preencha o campo em português antes de enviar."
                ),
            )

    examples = parse_examples_json(row["examples_json"])
    custom_audio_name = str(row["custom_audio_file"] or "").strip() if "custom_audio_file" in row.keys() else ""
    audio_base64 = ""
    if custom_audio_name and re.fullmatch(r"clip_[A-Za-z0-9_-]{11}_[a-f0-9]{8,32}\.mp3", custom_audio_name):
        try:
            clip_path = _safe_resolve_under_dir(get_music_cache_dir(), custom_audio_name)
            if clip_path.exists() and clip_path.stat().st_size > 0:
                audio_base64 = base64.b64encode(clip_path.read_bytes()).decode("ascii")
        except Exception:
            audio_base64 = ""
    if not audio_base64:
        audio_base64 = await generate_compound_audio_base64(
            row["term"], row["sentence"], selected_voice, selected_rate
        )
    audio_filename = f"sm_{item_id}.mp3"

    await asyncio.to_thread(
        invoke_ankiconnect, "createDeck", {"deck": clean_deck}
    )

    await asyncio.to_thread(ensure_anki_models)

    if card_mode == "monolingue":
        target_model = ANKI_MONOLINGUAL_MODEL_NAME
        sentence_cloze = format_monolingual_sentence_cloze(
            term=row["term"],
            sentence=row["sentence"],
        )
        definition_html = format_monolingual_definition_html(
            definition=row["definition"],
            term=row["term"],
            lemma=row["lemma"],
        )
        word_text = format_monolingual_word(row["term"])
        extra_html = format_monolingual_extra_html(
            term=row["term"],
            sentence=row["sentence"],
            ipa=row["ipa"],
            translation=translation_pt,
            examples=examples,
        )
        note_fields = {
            "Sentence": sentence_cloze,
            "Definition": definition_html,
            "Word": word_text,
            "Extra": extra_html,
            "Audio": "",
        }
        note_tags = ["sentence-miner", "monolingue"]
    else:
        target_model = ANKI_MODEL_NAME
        card_direction = normalize_card_direction(
            card_direction
            if (card_direction and str(card_direction).strip())
            else (
                row["card_direction"]
                if ("card_direction" in row.keys() and row["card_direction"])
                else get_setting("card_direction", DEFAULT_CARD_DIRECTION)
            )
        )
        pt_text = format_anki_front_pt(translation_pt)
        target_text = format_anki_back_en(
            term=row["term"],
            sentence=row["sentence"],
        )
        description_html = format_anki_description_html(
            term=row["term"],
            sentence=row["sentence"],
            ipa=row["ipa"],
            definition=row["definition"],
            examples=examples,
            lemma=row["lemma"],
        )
        if card_direction == "audio_only":
            note_fields = {
                "Front": "",
                "Back": f"{target_text}<br><br>{pt_text}" if pt_text else target_text,
                "description": description_html,
                "Audio": "",
            }
            audio_target_fields = ["Front"]
        elif card_direction == "target_to_pt":
            note_fields = {
                "Front": target_text,
                "Back": pt_text,
                "description": description_html,
                "Audio": "",
            }
            audio_target_fields = ["Front"]
        else:
            note_fields = {
                "Front": pt_text,
                "Back": target_text,
                "description": description_html,
                "Audio": "",
            }
            audio_target_fields = ["Audio"]
        note_tags = ["sentence-miner", f"dir::{card_direction}"]

    if normalize_source_type(row["source_type"]) == "music" and "source::music" not in note_tags:
        note_tags.append("source::music")
    lang_tag = f"lang::{item_lang}"
    if lang_tag not in note_tags:
        note_tags.append(lang_tag)

    note_id = await asyncio.to_thread(
        invoke_ankiconnect,
        "addNote",
        {
            "note": {
                "deckName": clean_deck,
                "modelName": target_model,
                "fields": note_fields,
                "audio": [
                    {
                        "data": audio_base64,
                        "filename": audio_filename,
                        "fields": audio_target_fields if card_mode != "monolingue" else ["Audio"],
                    }
                ],
                "options": {
                    "allowDuplicate": False,
                },
                "tags": note_tags,
            }
        },
    )

    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE items
            SET translation = ?,
                voice = ?,
                speech_rate = ?,
                synced_anki = 1,
                target_deck = ?,
                sent_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (translation_pt, selected_voice, selected_rate, clean_deck, item_id),
        )
        conn.commit()
        updated = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, created_at,
                   synced_anki, target_deck, sent_at, custom_audio_file,
                   COALESCE(NULLIF(lang, ''), 'en') AS lang
            FROM items
            WHERE id = ?
            """,
            (item_id,),
        ).fetchone()

    _record_daily_card_activity(sent_delta=1)

    return {
        "item": row_to_item(updated),
        "anki_note_id": note_id,
        "deck": clean_deck,
        "model": target_model,
        "voice": selected_voice,
        "audio_filename": audio_filename,
    }


def _extract_mature_terms_from_back(back_html: str, description_html: str = "") -> list[str]:
    if not back_html and not description_html:
        return []

    extracted: list[str] = []
    seen: set[str] = set()

    def _add_candidate(raw_text: str) -> None:
        cleaned = " ".join(str(raw_text or "").split()).strip()
        cleaned = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", cleaned).strip().lower()
        if not cleaned or not _is_valid_known_word(cleaned):
            return
        # Avoid promoting full long sentences if fallback grabbed a full sentence
        if len(cleaned.split()) > 4:
            return
        if cleaned not in seen:
            seen.add(cleaned)
            extracted.append(cleaned)

    soup = BeautifulSoup(back_html or "", "html.parser")
    desc_soup = BeautifulSoup(description_html or "", "html.parser")

    # 1. Explicit ".sm-term" (Termo: ...) from description or legacy Back
    term_div = desc_soup.select_one(".sm-term") or soup.select_one(".sm-term")
    if term_div:
        term_text = term_div.get_text(" ", strip=True)
        term_text = re.sub(r"^Termo:\s*", "", term_text, flags=re.IGNORECASE)
        term_text = re.sub(r"\(lema:.*?\)", "", term_text, flags=re.IGNORECASE).strip()
        _add_candidate(term_text)

    # 2. First line / .sm-sentence <b>...</b> tags (legacy Back)
    sentence_div = soup.select_one(".sm-sentence")
    first_block = sentence_div if sentence_div else soup
    bold_tags = first_block.find_all("b")
    if bold_tags:
        bold_pieces = [b.get_text(" ", strip=True) for b in bold_tags]
        bold_pieces = [p for p in bold_pieces if p]
        if len(bold_pieces) == 1:
            _add_candidate(bold_pieces[0])
        elif 1 < len(bold_pieces) <= 3:
            for piece in bold_pieces:
                _add_candidate(piece)

    # 3. Fallback: main term before line break / <hr> / IPA / em-dash
    if not extracted and back_html:
        first_chunk = re.split(r"<br\s*/?>|<hr\b|</div\s*>|</p\s*>", back_html, maxsplit=1, flags=re.IGNORECASE)[0]
        first_plain = BeautifulSoup(first_chunk, "html.parser").get_text(" ", strip=True)
        first_plain = re.split(r"\s+[—–-]\s+|/[^/]+/|\[[^\]]+\]", first_plain, maxsplit=1)[0]
        _add_candidate(first_plain)

    return extracted


def sync_mature_anki_words_sync() -> dict:
    promoted_count = 0
    anki_connected = False

    try:
        note_ids = invoke_ankiconnect(
            "findNotes", {"query": f"{_SM_NOTES_QUERY} prop:ivl>=21"}, timeout=4.0
        )
        anki_connected = True

        terms_to_promote: set[tuple[str, str]] = set()
        if isinstance(note_ids, list) and note_ids:
            batch_size = 500
            for start in range(0, len(note_ids), batch_size):
                batch = note_ids[start : start + batch_size]
                notes_info = invoke_ankiconnect("notesInfo", {"notes": batch}, timeout=8.0)
                for note in notes_info if isinstance(notes_info, list) else []:
                    if not isinstance(note, dict):
                        continue
                    fields = note.get("fields") or {}
                    tags = note.get("tags") or []
                    lang = normalize_lang_code(
                        next((t[6:] for t in tags if str(t).startswith("lang::")), "en")
                    )

                    def _field(name: str) -> str:
                        return str((fields.get(name) or {}).get("value") or "")

                    # The target language sits in Word (monolingual) or Front (dir::target_to_pt)
                    target_html = _field("Word") or _field(
                        "Front" if "dir::target_to_pt" in tags else "Back"
                    )
                    for term in _extract_mature_terms_from_back(target_html, _field("description")):
                        terms_to_promote.add((term, lang))

        if terms_to_promote:
            with get_db_connection() as conn:
                for term, lang in sorted(terms_to_promote):
                    cursor = conn.execute(
                        "INSERT OR IGNORE INTO known_vocabulary (word, lang, source) VALUES (?, ?, 'anki_mature')",
                        (term, lang),
                    )
                    if cursor.rowcount and cursor.rowcount > 0:
                        promoted_count += 1
                conn.commit()
    except Exception:
        anki_connected = False

    with get_db_connection() as conn:
        total_known = int(
            conn.execute("SELECT COUNT(*) FROM known_vocabulary").fetchone()[0] or 0
        )

    return {
        "promoted_count": promoted_count,
        "total_known": total_known,
        "anki_connected": anki_connected,
    }


def _parse_leech_card_fields(card: dict) -> dict:
    fields = card.get("fields") or {}
    front_raw = ""
    back_raw = ""
    desc_raw = ""
    if isinstance(fields, dict):
        f_obj = fields.get("Front")
        b_obj = fields.get("Back")
        d_obj = fields.get("description")
        front_raw = str(f_obj.get("value", "") if isinstance(f_obj, dict) else (f_obj or ""))
        back_raw = str(b_obj.get("value", "") if isinstance(b_obj, dict) else (b_obj or ""))
        desc_raw = str(d_obj.get("value", "") if isinstance(d_obj, dict) else (d_obj or ""))

    # Clean Front (PT)
    front_html_lines = re.sub(r"<br\s*/?>", "\n", front_raw, flags=re.IGNORECASE)
    front_text = BeautifulSoup(front_html_lines, "html.parser").get_text().strip()

    # Clean Back (EN sentence) & description (term, IPA, definition)
    soup = BeautifulSoup(back_raw, "html.parser")
    desc_soup = BeautifulSoup(desc_raw, "html.parser")
    sentence_div = soup.select_one(".sm-sentence")
    if sentence_div:
        sentence_text = " ".join(sentence_div.get_text(" ", strip=True).split()).strip()
    else:
        first_chunk = re.split(r"<br\s*/?>|<hr\b", back_raw, maxsplit=1, flags=re.IGNORECASE)[0]
        sentence_text = " ".join(
            BeautifulSoup(first_chunk, "html.parser").get_text(" ", strip=True).split()
        ).strip()

    # Extract term (prefer description .sm-term, fallback to legacy Back .sm-term / <b>)
    term_text = ""
    term_div = desc_soup.select_one(".sm-term") or soup.select_one(".sm-term")
    if term_div:
        t = term_div.get_text(" ", strip=True)
        t = re.sub(r"^Termo:\s*", "", t, flags=re.IGNORECASE)
        t = re.sub(r"\(lema:.*?\)", "", t, flags=re.IGNORECASE).strip()
        if t:
            term_text = t

    if not term_text:
        search_root = sentence_div if sentence_div else soup
        bolds = [b.get_text(" ", strip=True) for b in search_root.find_all("b")]
        bolds = [b for b in bolds if b]
        if bolds:
            term_text = " ".join(bolds).strip()

    if not term_text:
        term_text = sentence_text

    # Extract optional IPA and definition (prefer description, fallback to legacy Back <small>)
    ipa_text = ""
    def_text = ""
    ipa_el = desc_soup.select_one(".sm-ipa")
    def_el = desc_soup.select_one(".sm-def")
    if ipa_el:
        ipa_text = " ".join(ipa_el.get_text(" ", strip=True).split()).strip()
    if def_el:
        def_text = " ".join(def_el.get_text(" ", strip=True).split()).strip()

    if not ipa_text and not def_text:
        meta_search = desc_soup.find_all("small") + soup.find_all("small")
        for sm in meta_search:
            sm_txt = " ".join(sm.get_text(" ", strip=True).split()).strip()
            if not sm_txt or sm_txt.lower().startswith("(lema:"):
                continue
            if " — " in sm_txt:
                parts = sm_txt.split(" — ", 1)
                ipa_text = parts[0].strip()
                def_text = parts[1].strip()
            elif sm_txt.startswith("/") or sm_txt.startswith("["):
                ipa_text = sm_txt
            else:
                def_text = sm_txt
            break

    return {
        "note_id": int(card.get("note") or 0),
        "card_id": int(card.get("cardId") or 0),
        "term": term_text or "Sem termo",
        "sentence": sentence_text or term_text,
        "translation": front_text,
        "lapses": int(card.get("lapses") or 0),
        "ivl": int(card.get("interval", card.get("ivl", 0)) or 0),
        "deck_name": str(card.get("deckName") or ""),
        "ipa": ipa_text,
        "definition": def_text,
    }


def fetch_anki_leeches_sync() -> dict:
    try:
        query = f"note:{ANKI_MODEL_NAME} prop:lapses>=3"
        card_ids = invoke_ankiconnect("findCards", {"query": query}, timeout=4.0)
        if not isinstance(card_ids, list) or not card_ids:
            return {"anki_connected": True, "total": 0, "leeches": [], "detail": None}

        by_note: dict[int, dict] = {}
        batch_size = 500
        for start in range(0, len(card_ids), batch_size):
            batch = card_ids[start : start + batch_size]
            cards_info = invoke_ankiconnect("cardsInfo", {"cards": batch}, timeout=8.0)
            if not isinstance(cards_info, list):
                continue
            for card in cards_info:
                if not isinstance(card, dict):
                    continue
                parsed = _parse_leech_card_fields(card)
                nid = parsed["note_id"]
                if nid <= 0:
                    continue
                if nid not in by_note or parsed["lapses"] > by_note[nid]["lapses"]:
                    by_note[nid] = parsed

        leeches = sorted(
            by_note.values(),
            key=lambda x: (-x["lapses"], x["note_id"]),
        )
        return {
            "anki_connected": True,
            "total": len(leeches),
            "leeches": leeches,
            "detail": None,
        }
    except Exception as exc:
        return {
            "anki_connected": False,
            "total": 0,
            "leeches": [],
            "detail": (
                "AnkiConnect indisponível. Abra o Anki Desktop com o add-on AnkiConnect ativo para importar leeches."
                if isinstance(exc, HTTPException)
                else str(exc)
            ),
        }


async def _background_sync_mature_anki() -> None:
    try:
        await asyncio.to_thread(sync_mature_anki_words_sync)
    except Exception:
        pass
    try:
        await asyncio.to_thread(sync_anki_models_styling_sync)
    except Exception:
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    await asyncio.to_thread(ensure_nltk_resources)
    asyncio.create_task(_background_sync_mature_anki())
    yield


app = FastAPI(title="Sentence Miner", lifespan=lifespan)

SM_CLIENT_HEADER = "X-SM-Client"
SM_CLIENT_VALUE = "SentenceMiner"
ALLOWED_LOCAL_ORIGIN = "http://127.0.0.1:8000"
ALLOWED_CORS_ORIGIN_REGEX = (
    r"^(chrome-extension|edge-extension)://[a-z]{32}$|^http://(127\.0\.0\.1|localhost):8000$"
)
_YOUTUBE_ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_external_url(raw_url: str, require_youtube: bool = False) -> str:
    """
    SSRF guard: allows strictly http/https URLs whose hostname does not resolve
    to loopback, private, link-local, multicast, reserved, or unspecified IPs.
    """
    clean_url = (raw_url or "").strip()
    if not clean_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL obrigatória.",
        )

    parsed = urlparse(clean_url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Apenas URLs com esquema http:// ou https:// são permitidas.",
        )

    if parsed.username or parsed.password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URLs com credenciais embutidas não são permitidas.",
        )

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL inválida: host ausente.",
        )

    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Acesso bloqueado: hosts locais ou internos não são permitidos.",
        )

    if require_youtube and hostname not in _YOUTUBE_ALLOWED_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe uma URL válida do YouTube (youtube.com ou youtu.be).",
        )

    # Reject literal private/loopback/link-local IPs immediately
    try:
        literal_ip = ipaddress.ip_address(hostname)
        if _is_disallowed_ip(literal_ip):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Acesso bloqueado: endereços IP privados, loopback ou link-local não são permitidos.",
            )
        return clean_url
    except ValueError:
        pass

    # Resolve DNS and verify every returned IP address
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Não foi possível resolver o host '{hostname}'.",
        ) from exc

    if not addr_infos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Nenhum endereço IP válido retornado para '{hostname}'.",
        )

    for info in addr_infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        try:
            resolved_ip = ipaddress.ip_address(ip_str)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Endereço IP resolvido inválido.",
            )
        if _is_disallowed_ip(resolved_ip):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Acesso bloqueado: o host resolve para um endereço de rede privada, loopback ou link-local.",
            )

    return clean_url


def _safe_resolve_under_dir(base_dir: Path, raw_filename: str) -> Path:
    """
    Path-traversal guard: extracts basename, rejects traversal tokens, and
    verifies the resolved path resides strictly within base_dir.
    """
    if not raw_filename or "\x00" in raw_filename:
        raise HTTPException(status_code=400, detail="Nome de arquivo inválido.")
    safe_name = os.path.basename(raw_filename)
    if (
        not safe_name
        or safe_name in (".", "..")
        or safe_name != raw_filename
        or "/" in raw_filename
        or "\\" in raw_filename
    ):
        raise HTTPException(status_code=400, detail="Caminho de arquivo inválido.")

    base_resolved = base_dir.resolve()
    candidate = (base_resolved / safe_name).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise HTTPException(status_code=403, detail="Acesso fora do diretório permitido bloqueado.")
    return candidate


def _get_allowed_app_base_dirs() -> list[Path]:
    bases = [BASE_DIR.resolve()]
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bases.append(Path(meipass).resolve())
        bases.append(Path(sys.executable).resolve().parent)
    return bases


def _require_local_ui_origin(request: Request) -> None:
    """
    Restricts OS-interacting endpoints (open-folder, autostart) strictly to
    requests originating from the local interface at http://127.0.0.1:8000.
    """
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    referer = (request.headers.get("referer") or "").strip()

    if request.method.upper() != "GET":
        if origin != ALLOWED_LOCAL_ORIGIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Operação de sistema permitida apenas pela interface local (http://127.0.0.1:8000).",
            )
        return

    # On GET, browsers omit Origin for same-origin requests; accept Origin == local
    # OR Referer from http://127.0.0.1:8000/ (or explicit X-SM-Client from 127.0.0.1:8000)
    if origin:
        if origin != ALLOWED_LOCAL_ORIGIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Consulta de sistema permitida apenas pela interface local (http://127.0.0.1:8000).",
            )
        return

    if referer.startswith(f"{ALLOWED_LOCAL_ORIGIN}/") or referer == ALLOWED_LOCAL_ORIGIN:
        return

    host = (request.headers.get("host") or "").strip().lower()
    if host == "127.0.0.1:8000" and request.headers.get(SM_CLIENT_HEADER) == SM_CLIENT_VALUE:
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Consulta de sistema permitida apenas pela interface local (http://127.0.0.1:8000).",
    )


@app.middleware("http")
async def enforce_sm_client_header(request: Request, call_next):
    if request.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
        client_hdr = (request.headers.get(SM_CLIENT_HEADER) or "").strip()
        if client_hdr != SM_CLIENT_VALUE:
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "detail": "Cabeçalho de segurança 'X-SM-Client: SentenceMiner' obrigatório."
                },
            )
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=ALLOWED_CORS_ORIGIN_REGEX,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", SM_CLIENT_HEADER, "Accept"],
)


@app.get("/api/extension/examples", response_model=ExtensionExamplesResponse)
@app.get("/api/reverso/examples", response_model=ExtensionExamplesResponse)
async def extension_examples(
    term: str = Query(""),
    lang: Optional[str] = Query(default=None),
):
    clean_term = " ".join((term or "").strip().split())
    active_lang = normalize_lang_code(lang or get_active_lang())
    if not clean_term:
        return {
            "term": "",
            "source": "reverso",
            "examples": [],
        }

    is_multi_word = len(clean_term.split()) > 1
    query_terms = [clean_term]
    if clean_term.lower() != clean_term:
        query_terms.append(clean_term.lower())
    if not is_multi_word:
        try:
            lemma = await asyncio.to_thread(get_lemma, clean_term, active_lang)
            if lemma and lemma.lower() not in {t.lower() for t in query_terms}:
                query_terms.append(lemma)
        except Exception:
            pass

    source = "reverso"
    examples: list[dict] = []

    try:
        for q in query_terms:
            examples = await fetch_reverso_examples(q, limit=5, source_lang=active_lang)
            if examples:
                source = "reverso"
                break
    except Exception:
        examples = []

    if not examples:
        try:
            for q in query_terms:
                examples = await fetch_tatoeba_examples(q, limit=5, source_lang=active_lang)
                if examples:
                    source = "tatoeba"
                    break
        except Exception:
            examples = []

    cleaned_examples = [
        {
            "en": str(ex.get("en", "")).strip(),
            "pt": str(ex.get("pt", "")).strip(),
        }
        for ex in examples[:5]
        if isinstance(ex, dict) and str(ex.get("en", "")).strip()
    ]

    return {
        "term": clean_term,
        "source": source,
        "examples": cleaned_examples,
    }


@app.get("/api/reverso/search", response_model=ReversoSearchResponse)
async def reverso_direct_search(
    q: str = Query(""),
    limit: int = Query(8, ge=1, le=12),
    lang: Optional[str] = Query(default=None),
):
    clean_term = " ".join((q or "").strip().split())
    active_lang = normalize_lang_code(lang or get_active_lang())
    if not clean_term:
        return {
            "term": "",
            "lemma": "",
            "ipa": "",
            "definition": "",
            "term_translation": "",
            "source": "reverso",
            "examples": [],
        }

    try:
        data = await lookup_term_context(
            clean_term,
            "",
            skip_translation=False,
            example_limit=limit,
            source_lang=active_lang,
        )
        raw_examples = data.get("examples") or []
        cleaned_examples = [
            {
                "en": str(ex.get("en", "")).strip(),
                "pt": str(ex.get("pt", "")).strip(),
            }
            for ex in raw_examples[:limit]
            if isinstance(ex, dict) and str(ex.get("en", "")).strip()
        ]
        return {
            "term": clean_term,
            "lemma": str(data.get("lemma") or clean_term).strip(),
            "ipa": str(data.get("ipa") or "").strip(),
            "definition": str(data.get("definition") or "").strip(),
            "term_translation": str(data.get("term_translation") or "").strip(),
            "source": str(data.get("source") or "reverso").strip() or "reverso",
            "examples": cleaned_examples,
            "false_friend_warning": data.get("false_friend_warning") or detect_false_friend(clean_term, str(data.get("lemma") or ""), source_lang=active_lang) or None,
        }
    except Exception:
        return {
            "term": clean_term,
            "lemma": clean_term,
            "ipa": "",
            "definition": "",
            "term_translation": "",
            "source": "reverso",
            "examples": [],
            "false_friend_warning": detect_false_friend(clean_term, source_lang=active_lang) or None,
        }


@app.get("/api/sources", response_model=list[SourceItemResponse])
def list_sources():
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, title, source_type, content, created_at
            FROM texts
            ORDER BY id DESC
            """
        ).fetchall()

    return [
        {
            "id": row["id"],
            "title": row["title"] or f"Texto #{row['id']}",
            "source_type": row["source_type"] or "text",
            "content": row["content"] or "",
            "created_at": row["created_at"] or "",
        }
        for row in rows
    ]


@app.get("/api/translation-sessions", response_model=list[TranslationSessionResponse])
def list_translation_sessions(limit: int = Query(25, ge=1, le=100)):
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, source_id, title, original_text, pt_translation,
                   back_translation, similarity_score, created_at
            FROM translation_sessions
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [
        {
            "id": row["id"],
            "source_id": row["source_id"],
            "title": row["title"] or "",
            "original_text": row["original_text"] or "",
            "pt_translation": row["pt_translation"] or "",
            "back_translation": row["back_translation"] or "",
            "similarity_score": float(row["similarity_score"] or 0.0),
            "created_at": str(row["created_at"] or ""),
        }
        for row in rows
    ]


@app.post("/api/translation-sessions", response_model=TranslationSessionResponse)
def save_translation_session(payload: TranslationSessionSaveRequest):
    clean_title = (payload.title or "").strip() or "Prática Bilíngue"
    orig_text = (payload.original_text or "").strip()
    pt_text = (payload.pt_translation or "").strip()
    back_text = (payload.back_translation or "").strip()
    score = max(0.0, min(100.0, float(payload.similarity_score or 0.0)))

    with get_db_connection() as conn:
        if payload.session_id:
            existing = conn.execute(
                "SELECT id FROM translation_sessions WHERE id = ?",
                (payload.session_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE translation_sessions
                    SET source_id = ?, title = ?, original_text = ?,
                        pt_translation = ?, back_translation = ?,
                        similarity_score = ?
                    WHERE id = ?
                    """,
                    (
                        payload.source_id,
                        clean_title,
                        orig_text,
                        pt_text,
                        back_text,
                        score,
                        payload.session_id,
                    ),
                )
                conn.commit()
                row = conn.execute(
                    """
                    SELECT id, source_id, title, original_text, pt_translation,
                           back_translation, similarity_score, created_at
                    FROM translation_sessions
                    WHERE id = ?
                    """,
                    (payload.session_id,),
                ).fetchone()
                return {
                    "id": row["id"],
                    "source_id": row["source_id"],
                    "title": row["title"] or "",
                    "original_text": row["original_text"] or "",
                    "pt_translation": row["pt_translation"] or "",
                    "back_translation": row["back_translation"] or "",
                    "similarity_score": float(row["similarity_score"] or 0.0),
                    "created_at": str(row["created_at"] or ""),
                }

        cursor = conn.execute(
            """
            INSERT INTO translation_sessions (
                source_id, title, original_text, pt_translation,
                back_translation, similarity_score
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                payload.source_id,
                clean_title,
                orig_text,
                pt_text,
                back_text,
                score,
            ),
        )
        conn.commit()
        new_id = int(cursor.lastrowid)
        row = conn.execute(
            """
            SELECT id, source_id, title, original_text, pt_translation,
                   back_translation, similarity_score, created_at
            FROM translation_sessions
            WHERE id = ?
            """,
            (new_id,),
        ).fetchone()

    return {
        "id": row["id"],
        "source_id": row["source_id"],
        "title": row["title"] or "",
        "original_text": row["original_text"] or "",
        "pt_translation": row["pt_translation"] or "",
        "back_translation": row["back_translation"] or "",
        "similarity_score": float(row["similarity_score"] or 0.0),
        "created_at": str(row["created_at"] or ""),
    }


@app.delete("/api/translation-sessions/{session_id}")
def delete_translation_session(session_id: int):
    with get_db_connection() as conn:
        conn.execute("DELETE FROM translation_sessions WHERE id = ?", (session_id,))
        conn.commit()
    return {"ok": True, "id": session_id}


# --- 1. Dictation Mode (Audio Cloze / Transcription Drill) ---

@app.get("/api/dictation/queue", response_model=DictationQueueResponse)
def get_dictation_queue(
    limit: int = Query(20, ge=1, le=100),
    filter: str = Query("all"),
):
    clean_filter = (filter or "all").strip().lower()
    where_clause = "LENGTH(TRIM(sentence)) >= 4"
    order_clause = "ORDER BY synced_anki ASC, id DESC"

    if clean_filter == "recent":
        order_clause = "ORDER BY id DESC"
    elif clean_filter == "monolingue":
        where_clause += " AND LOWER(COALESCE(card_mode, 'shangrila')) = 'monolingue'"
        order_clause = "ORDER BY id DESC"
    elif clean_filter == "shangrila":
        where_clause += " AND LOWER(COALESCE(card_mode, 'shangrila')) != 'monolingue'"
        order_clause = "ORDER BY id DESC"
    else:
        clean_filter = "all"

    if clean_filter != "recent":
        # Sentences missed on the last attempt come back first until typed 100% right
        order_clause = order_clause.replace(
            "ORDER BY ", "ORDER BY needs_review DESC, CASE WHEN needs_review THEN error_count END DESC, "
        )

    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT id, term, sentence, translation, voice, speech_rate, card_mode,
                   COALESCE(d.error_count, 0) AS error_count,
                   COALESCE(d.last_score < 100, 0) AS needs_review
            FROM items
            LEFT JOIN dictation_stats d ON d.item_id = items.id
            WHERE {where_clause}
            {order_clause}
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    queue_items = []
    for row in rows:
        item_id = int(row["id"])
        sentence = str(row["sentence"] or "").strip()
        voice = normalize_voice(row["voice"])
        rate = normalize_speech_rate(row["speech_rate"])
        cache_path = get_dictation_audio_cache_path(item_id, sentence, voice, rate)
        cached = cache_path.exists() and cache_path.stat().st_size > 0
        queue_items.append(
            {
                "id": item_id,
                "term": str(row["term"] or "").strip(),
                "sentence": sentence,
                "translation": str(row["translation"] or "").strip(),
                "voice": voice,
                "speech_rate": rate,
                "card_mode": normalize_card_mode(row["card_mode"]),
                "audio_url": f"/api/dictation/audio/{item_id}",
                "cached": cached,
                "error_count": int(row["error_count"]),
                "needs_review": bool(row["needs_review"]),
            }
        )

    return {
        "total": len(queue_items),
        "filter": clean_filter,
        "items": queue_items,
    }


@app.post("/api/dictation/attempt")
def record_dictation_attempt(payload: DictationAttemptRequest):
    is_error = int(payload.score < 100)
    missed = [w.strip()[:80] for w in payload.missed_words if w.strip()]
    with get_db_connection() as conn:
        if not conn.execute("SELECT 1 FROM items WHERE id = ?", (payload.item_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Item não encontrado para ditado.")
        conn.execute(
            """
            INSERT INTO dictation_stats (item_id, attempts, error_count, last_score, last_missed_json)
            VALUES (?, 1, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                attempts = attempts + 1,
                error_count = error_count + excluded.error_count,
                last_score = excluded.last_score,
                last_missed_json = excluded.last_missed_json,
                last_practiced_at = CURRENT_TIMESTAMP
            """,
            (payload.item_id, is_error, payload.score, json.dumps(missed, ensure_ascii=False)),
        )
        conn.commit()
        row = conn.execute(
            "SELECT attempts, error_count FROM dictation_stats WHERE item_id = ?", (payload.item_id,)
        ).fetchone()
    return {
        "ok": True,
        "attempts": row["attempts"],
        "error_count": row["error_count"],
        "needs_review": bool(is_error),
    }


@app.get("/api/dictation/audio/{item_id}")
async def get_dictation_audio(
    item_id: int,
    voice: Optional[str] = Query(None),
    rate: Optional[str] = Query(None),
):
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT id, sentence, voice, speech_rate, COALESCE(NULLIF(lang, ''), 'en') AS lang FROM items WHERE id = ?",
            (item_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Item não encontrado para ditado.")

    sentence = str(row["sentence"] or "").strip()
    item_lang = normalize_lang_code(row["lang"])
    selected_voice = normalize_voice(voice or row["voice"], lang=item_lang)
    selected_rate = normalize_speech_rate(rate or row["speech_rate"])
    mp3_path = await ensure_dictation_sentence_audio(
        item_id=item_id,
        sentence=sentence,
        voice=selected_voice,
        rate=selected_rate,
        lang=item_lang,
    )
    safe_mp3 = _safe_resolve_under_dir(get_audio_cache_dir(), os.path.basename(mp3_path.name))
    return FileResponse(str(safe_mp3), media_type="audio/mpeg")


# --- 2. Collocations & Dependent Prepositions ---

@app.get("/api/collocations", response_model=CollocationsResponse)
async def fetch_term_collocations(
    term: str = Query(""),
    lemma: str = Query(""),
    limit: int = Query(4, ge=1, le=8),
    lang: Optional[str] = Query(None),
):
    clean_term = " ".join((term or "").strip().split())
    clean_lemma = " ".join((lemma or "").strip().split())
    if not clean_term and not clean_lemma:
        return {"term": "", "lemma": "", "collocations": []}
    eff_lang = normalize_lang_code(lang or get_active_lang())
    if not clean_lemma and len(clean_term.split()) == 1:
        try:
            clean_lemma = await asyncio.to_thread(get_lemma, clean_term, eff_lang)
        except Exception:
            clean_lemma = clean_term
    collocations = await get_collocations(clean_term, clean_lemma, limit=limit, source_lang=eff_lang)
    return {
        "term": clean_term,
        "lemma": clean_lemma,
        "collocations": collocations,
    }


# --- Active Production Block 1: Synonyms & Nuance, Paraphrase, Speech Transcribe, Leech Clinic ---


class SynonymNuanceItem(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    word: str
    register_label: str = Field(default="Neutro / Falado", alias="register")
    definition: str = ""
    example: str = ""


class SynonymsResponse(BaseModel):
    term: str
    lemma: str = ""
    synonyms: list[SynonymNuanceItem] = Field(default_factory=list)


class ParaphraseExerciseItem(BaseModel):
    id: str
    source_item_id: Optional[int] = None
    original_sentence: str
    source_word: str
    target_synonym: str
    target_register: str = "Neutro / Falado"
    target_definition: str = ""
    translation_pt: str = ""
    source_label: str = "vocab.db"


class ParaphraseQueueResponse(BaseModel):
    total: int
    items: list[ParaphraseExerciseItem] = Field(default_factory=list)


class ParaphraseCheckRequest(BaseModel):
    original_sentence: str
    source_word: str = ""
    target_synonym: str
    user_rewrite: str


class ParaphraseDiffToken(BaseModel):
    text: str
    status: str


class ParaphraseCheckResponse(BaseModel):
    passed: bool
    score: int
    target_used: bool
    matched_form: str = ""
    source_replaced: bool
    preservation_pct: int
    reference_sentence: str
    feedback: str
    diff_tokens: list[ParaphraseDiffToken] = Field(default_factory=list)


class LeechRescueExampleItem(BaseModel):
    en: str
    pt: str
    audio_url: str


class LeechRescueResponse(BaseModel):
    term: str
    source: str = "reverso"
    examples: list[LeechRescueExampleItem] = Field(default_factory=list)


_FALLBACK_PARAPHRASE_SENTENCES: list[tuple[str, str]] = [
    ("She rejected the job offer because the commute was too long.", "Ela recusou a oferta de emprego porque o trajeto era longo demais."),
    ("They decided to cancel the outdoor concert due to heavy rain.", "Eles decidiram cancelar o show ao ar livre por causa da chuva forte."),
    ("Please do not postpone your dentist appointment again.", "Por favor, não adie sua consulta ao dentista novamente."),
    ("We need to investigate the issue before releasing the update.", "Precisamos investigar o problema antes de lançar a atualização."),
    ("I cannot tolerate this constant noise late at night.", "Não consigo tolerar esse barulho constante tarde da noite."),
    ("Let us finish the presentation before lunch.", "Vamos terminar a apresentação antes do almoço."),
    ("She discovered a clever way to reduce monthly expenses.", "Ela descobriu uma maneira inteligente de reduzir despesas mensais."),
    ("Daily reading will quickly improve your comprehension.", "A leitura diária vai melhorar rapidamente a sua compreensão."),
]


@app.get("/api/synonyms/{term:path}", response_model=SynonymsResponse)
async def api_get_synonyms(
    term: str,
    limit: int = Query(4, ge=1, le=6),
    lang: Optional[str] = Query(default=None),
):
    clean_term = " ".join((term or "").strip().split())
    if not clean_term:
        return {"term": "", "lemma": "", "synonyms": []}
    active_lang = normalize_lang_code(lang or get_active_lang())
    return await get_synonyms_with_nuance(clean_term, limit=limit, source_lang=active_lang)


@app.get("/api/exercises/paraphrase/queue", response_model=ParaphraseQueueResponse)
async def api_get_paraphrase_queue(limit: int = Query(15, ge=1, le=40)):
    exercises: list[dict] = []
    seen_sentences: set[str] = set()

    with get_db_connection() as conn:
        item_rows = conn.execute(
            """
            SELECT id, term, sentence, translation
            FROM items
            WHERE sentence IS NOT NULL AND TRIM(sentence) != ''
            ORDER BY id DESC
            LIMIT 160
            """
        ).fetchall()
        text_rows = conn.execute(
            """
            SELECT id, title, content
            FROM texts
            WHERE content IS NOT NULL AND TRIM(content) != ''
            ORDER BY id DESC
            LIMIT 25
            """
        ).fetchall()

    # 1. Prioritize user's real mined sentences from vocab.db
    for row in item_rows:
        if len(exercises) >= limit:
            break
        sent = " ".join(str(row["sentence"] or "").strip().split())
        if len(sent) < 16 or len(sent) > 220:
            continue
        key = sent.lower()
        if key in seen_sentences:
            continue
        match = await asyncio.to_thread(find_paraphrase_target_in_sentence, sent)
        if not match:
            continue
        seen_sentences.add(key)
        exercises.append(
            {
                "id": f"item-{row['id']}",
                "source_item_id": int(row["id"]),
                "original_sentence": sent,
                "source_word": match["source_word"],
                "target_synonym": match["target_synonym"],
                "target_register": match["target_register"],
                "target_definition": match["target_definition"],
                "translation_pt": str(row["translation"] or "").strip(),
                "source_label": "Card Minerado",
            }
        )

    # 2. Supplement with clean sentences from the user's saved library texts
    if len(exercises) < limit:
        for t_row in text_rows:
            if len(exercises) >= limit:
                break
            content = str(t_row["content"] or "")
            raw_sents = re.split(r"(?<=[.!?])\s+|\n+", content)
            for s in raw_sents:
                if len(exercises) >= limit:
                    break
                sent = " ".join(s.strip().split())
                word_cnt = len(re.findall(r"[a-zA-Z]+", sent))
                if word_cnt < 5 or word_cnt > 22 or len(sent) > 190:
                    continue
                key = sent.lower()
                if key in seen_sentences:
                    continue
                match = await asyncio.to_thread(find_paraphrase_target_in_sentence, sent)
                if not match:
                    continue
                seen_sentences.add(key)
                exercises.append(
                    {
                        "id": f"text-{t_row['id']}-{len(exercises)}",
                        "source_item_id": None,
                        "original_sentence": sent,
                        "source_word": match["source_word"],
                        "target_synonym": match["target_synonym"],
                        "target_register": match["target_register"],
                        "target_definition": match["target_definition"],
                        "translation_pt": "",
                        "source_label": str(t_row["title"] or "Biblioteca")[:42],
                    }
                )

    # 3. Guarantee ready-to-practice exercises even on a brand-new database
    if not exercises:
        for idx, (sent, pt) in enumerate(_FALLBACK_PARAPHRASE_SENTENCES[:limit]):
            match = await asyncio.to_thread(find_paraphrase_target_in_sentence, sent)
            if not match:
                continue
            exercises.append(
                {
                    "id": f"starter-{idx}",
                    "source_item_id": None,
                    "original_sentence": sent,
                    "source_word": match["source_word"],
                    "target_synonym": match["target_synonym"],
                    "target_register": match["target_register"],
                    "target_definition": match["target_definition"],
                    "translation_pt": pt,
                    "source_label": "Exemplo Inicial",
                }
            )

    return {"total": len(exercises), "items": exercises[:limit]}


@app.post("/api/exercises/paraphrase/check", response_model=ParaphraseCheckResponse)
async def api_check_paraphrase(payload: ParaphraseCheckRequest):
    return await asyncio.to_thread(
        evaluate_paraphrase_attempt,
        payload.original_sentence,
        payload.source_word,
        payload.target_synonym,
        payload.user_rewrite,
    )


_FASTER_WHISPER_MODEL = None
_FASTER_WHISPER_UNAVAILABLE = False


@app.post("/api/speech/transcribe")
async def api_speech_transcribe(
    file: UploadFile = File(...),
    language: str = Query("en"),
):
    """Optional local faster-whisper fallback when browser Web Speech API is unavailable."""
    global _FASTER_WHISPER_MODEL, _FASTER_WHISPER_UNAVAILABLE
    if _FASTER_WHISPER_UNAVAILABLE:
        return {
            "available": False,
            "transcript": "",
            "detail": "faster-whisper não está instalado localmente. Use a Web Speech API do navegador (Chrome/Edge).",
        }

    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        _FASTER_WHISPER_UNAVAILABLE = True
        return {
            "available": False,
            "transcript": "",
            "detail": "faster-whisper não está instalado localmente. Use a Web Speech API do navegador (Chrome/Edge).",
        }

    raw_bytes = await file.read()
    if not raw_bytes or len(raw_bytes) > 15 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Arquivo de áudio vazio ou excede o limite de 15 MB.",
        )

    suffix = os.path.splitext(os.path.basename(file.filename or "speech.webm"))[1] or ".webm"
    if not re.fullmatch(r"\.[a-zA-Z0-9]{1,6}", suffix):
        suffix = ".webm"

    def _run_whisper(audio_bytes: bytes, ext: str, lang_code: str) -> str:
        global _FASTER_WHISPER_MODEL
        if _FASTER_WHISPER_MODEL is None:
            _FASTER_WHISPER_MODEL = WhisperModel("tiny.en", device="cpu", compute_type="int8")
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
                tf.write(audio_bytes)
                tmp_path = tf.name
            segments, _info = _FASTER_WHISPER_MODEL.transcribe(
                tmp_path,
                language=(lang_code or "en")[:2],
                vad_filter=True,
            )
            return " ".join(str(seg.text or "").strip() for seg in segments).strip()
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    try:
        transcript = await asyncio.to_thread(_run_whisper, raw_bytes, suffix, language)
        return {"available": True, "transcript": transcript, "detail": None}
    except Exception as exc:
        return {
            "available": False,
            "transcript": "",
            "detail": f"Falha na transcrição local: {exc}",
        }


@app.get("/api/leeches/rescue/{term:path}", response_model=LeechRescueResponse)
async def api_rescue_leech_examples(
    term: str,
    exclude_sentence: str = Query(""),
    voice: str = Query(DEFAULT_VOICE),
):
    clean_term = " ".join((term or "").strip().split())
    if not clean_term:
        return {"term": "", "source": "reverso", "examples": []}

    selected_voice = normalize_voice(voice)
    exclude_norm = " ".join((exclude_sentence or "").strip().lower().split())

    is_multi = len(clean_term.split()) > 1
    lemma = clean_term if is_multi else await asyncio.to_thread(get_lemma, clean_term)
    query_term = clean_term if is_multi else (lemma or clean_term)

    raw_examples = await fetch_reverso_examples(clean_term, limit=12)
    source = "reverso"
    if not raw_examples and query_term.lower() != clean_term.lower():
        raw_examples = await fetch_reverso_examples(query_term, limit=12)
    if not raw_examples:
        source = "tatoeba"
        raw_examples = await fetch_tatoeba_examples(clean_term, limit=12)
        if not raw_examples and query_term.lower() != clean_term.lower():
            raw_examples = await fetch_tatoeba_examples(query_term, limit=12)

    term_low = clean_term.lower()
    lemma_low = (lemma or clean_term).lower()
    term_parts = [p for p in re.findall(r"[a-zA-Z'-]+", term_low) if p]

    scored: list[tuple[tuple[int, int], dict]] = []
    seen: set[str] = set()
    for ex in raw_examples:
        en = " ".join(str(ex.get("en") or "").strip().split())
        pt = " ".join(str(ex.get("pt") or "").strip().split())
        if not en:
            continue
        en_low = en.lower()
        if en_low == exclude_norm or en_low in seen:
            continue
        seen.add(en_low)

        words = re.findall(r"[a-zA-Z]+(?:['’-][a-zA-Z]+)*", en)
        wc = len(words)
        # Prefer sentences containing exact term (or all parts of a phrasal verb) and short/transparent (5-15 words)
        has_exact = bool(re.search(rf"\b{re.escape(term_low)}\b", en_low))
        has_lemma = bool(re.search(rf"\b{re.escape(lemma_low)}\b", en_low))
        has_parts = all(p in en_low for p in term_parts) if term_parts else False

        match_rank = 0 if has_exact else (1 if has_lemma else (2 if has_parts else 3))
        ideal_dist = abs(wc - 9) + (15 if wc < 4 or wc > 20 else 0)
        scored.append(((match_rank, ideal_dist), {"en": en, "pt": pt}))

    scored.sort(key=lambda pair: pair[0])
    top_3 = [
        {
            "en": item["en"],
            "pt": item["pt"],
            "audio_url": f"/api/tts?text={urllib.parse.quote(item['en'])}&voice={urllib.parse.quote(selected_voice)}",
        }
        for _rank, item in scored[:3]
    ]

    return {
        "term": clean_term,
        "source": source,
        "examples": top_3,
    }


# =============================================================================
# Block 2: Separable Phrasal Verbs, Irregular Verbs Trainer, Cloze Lexicon, Micro-Stories
# =============================================================================


class IrregularVerbRecordRequest(BaseModel):
    base_verb: str
    correct: bool


@app.get("/api/phrasal-verbs/detect")
def api_detect_separable_phrasal_verbs(sentence: str = Query("")):
    clean = " ".join((sentence or "").strip().split())
    if not clean:
        return {"sentence": "", "matches": []}
    return {"sentence": clean, "matches": detect_separable_phrasal_verbs(clean)}


@app.get("/api/grammar/cloze-lexicon")
def api_get_grammar_cloze_lexicon():
    return get_grammar_cloze_lexicon()


def _extract_user_sentences_for_irregulars(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Collect real English sentences from items, texts, and music_tracks for irregular verb context matching."""
    pool: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add(sent: str, label: str) -> None:
        clean = " ".join((sent or "").strip().split())
        wc = len(re.findall(r"[a-zA-Z]+", clean))
        if wc < 4 or wc > 24 or len(clean) > 190:
            return
        low = clean.lower()
        if low in seen:
            return
        seen.add(low)
        pool.append((clean, label))

    for row in conn.execute(
        "SELECT sentence FROM items WHERE sentence IS NOT NULL AND TRIM(sentence) != '' ORDER BY id DESC LIMIT 180"
    ).fetchall():
        _add(str(row["sentence"] or ""), "Card Minerado")

    for row in conn.execute(
        "SELECT title, content FROM texts WHERE content IS NOT NULL AND TRIM(content) != '' ORDER BY id DESC LIMIT 20"
    ).fetchall():
        title_lbl = str(row["title"] or "Biblioteca")[:36]
        for s in re.split(r"(?<=[.!?])\s+|\n+", str(row["content"] or ""))[:40]:
            _add(s, title_lbl)

    for row in conn.execute(
        "SELECT title, lyrics_json FROM music_tracks WHERE lyrics_json IS NOT NULL AND lyrics_json != '' ORDER BY id DESC LIMIT 12"
    ).fetchall():
        song_lbl = f"🎵 {str(row['title'] or 'Música')[:32]}"
        try:
            lines = json.loads(row["lyrics_json"] or "[]")
            if isinstance(lines, list):
                for ln in lines[:40]:
                    if isinstance(ln, dict) and ln.get("text"):
                        _add(str(ln["text"]), song_lbl)
        except Exception:
            pass

    return pool


@app.get("/api/exercises/irregular-verbs")
def api_get_irregular_verbs_exercise(
    filter: str = Query("all"),
    limit: int = Query(30, ge=1, le=165),
):
    clean_filter = (filter or "all").strip().lower()
    if clean_filter not in ("all", "in_my_texts", "most_missed"):
        clean_filter = "all"

    with get_db_connection() as conn:
        stat_rows = conn.execute(
            "SELECT base_verb, attempts, correct_count, error_count FROM irregular_verb_stats"
        ).fetchall()
        stats_map = {
            str(r["base_verb"]).lower(): {
                "attempts": int(r["attempts"] or 0),
                "correct_count": int(r["correct_count"] or 0),
                "error_count": int(r["error_count"] or 0),
            }
            for r in stat_rows
        }
        user_sentences = _extract_user_sentences_for_irregulars(conn)

    # Index user sentences by token for O(1) lookup of irregular past/participle occurrences
    token_to_sentences: dict[str, list[tuple[str, str]]] = {}
    for sent, lbl in user_sentences:
        toks = {t.lower() for t in re.findall(r"[a-zA-Z]+", sent)}
        for t in toks:
            bucket = token_to_sentences.setdefault(t, [])
            if len(bucket) < 3:
                bucket.append((sent, lbl))

    perfect_aux_re = re.compile(r"\b(?:have|has|had|'ve|'d|been|was|were|is|are|be)\s+(?:not\s+|never\s+|already\s+|just\s+|ever\s+|always\s+)?", re.I)

    enriched: list[dict] = []
    in_texts_count = 0
    missed_count = 0

    for entry in IRREGULAR_VERBS_DB:
        base = entry["base"]
        past_forms = get_irregular_accepted_answers(entry["past"])
        part_forms = get_irregular_accepted_answers(entry["participle"])
        st = stats_map.get(base, {"attempts": 0, "correct_count": 0, "error_count": 0})
        if st["error_count"] > 0:
            missed_count += 1

        # Search for real user sentence containing past or participle form (preferring distinctive non-base forms)
        matched_sent = ""
        matched_label = ""
        matched_tense = "past"
        matched_form_used = ""

        # Check participle forms first if distinctive, then past forms, then base
        search_order: list[tuple[str, str]] = []
        for f in sorted(part_forms):
            if f != base:
                search_order.append((f, "participle"))
        for f in sorted(past_forms):
            if f != base:
                search_order.append((f, "past"))
        if base in past_forms:
            search_order.append((base, "past"))

        for form_tok, cand_tense in search_order:
            hits = token_to_sentences.get(form_tok)
            if not hits:
                continue
            for sent, lbl in hits:
                # If form is shared between past & participle, infer tense from auxiliary verb before it
                inferred_tense = cand_tense
                if form_tok in past_forms and form_tok in part_forms:
                    if re.search(rf"(?:have|has|had|'ve|'d|was|were|been)\s+(?:\w+\s+){{0,2}}{re.escape(form_tok)}\b", sent, re.I):
                        inferred_tense = "participle"
                    else:
                        inferred_tense = "past"
                matched_sent = sent
                matched_label = lbl
                matched_tense = inferred_tense
                matched_form_used = form_tok
                break
            if matched_sent:
                break

        in_user_texts = bool(matched_sent)
        if in_user_texts:
            in_texts_count += 1

        if matched_sent and matched_form_used:
            blank_sentence = re.sub(
                rf"\b{re.escape(matched_form_used)}\b",
                "[ ___ ]",
                matched_sent,
                count=1,
                flags=re.IGNORECASE,
            )
            full_sentence = matched_sent
            translation_pt = ""
            expected_answer = entry["participle"] if matched_tense == "participle" else entry["past"]
            context_source = matched_label
        else:
            # Alternate smoothly between Past Simple and Past Participle across the bank
            matched_tense = "participle" if (len(enriched) % 2 == 1 and entry["participle"] != entry["past"]) else "past"
            blank_sentence, translation_pt = build_irregular_default_sentence(entry, matched_tense)
            primary_form = (entry["participle"] if matched_tense == "participle" else entry["past"]).split("/")[0]
            full_sentence = blank_sentence.replace("[ ___ ]", primary_form)
            expected_answer = entry["participle"] if matched_tense == "participle" else entry["past"]
            context_source = "Banco Natural"

        enriched.append(
            {
                "base": base,
                "past": entry["past"],
                "participle": entry["participle"],
                "pt": entry["pt"],
                "freq": entry["freq"],
                "attempts": st["attempts"],
                "correct_count": st["correct_count"],
                "error_count": st["error_count"],
                "in_user_texts": in_user_texts,
                "context_tense": matched_tense,
                "context_tense_label": "Past Participle" if matched_tense == "participle" else "Past Simple",
                "blank_sentence": blank_sentence,
                "full_sentence": full_sentence,
                "expected_answer": expected_answer,
                "translation_pt": translation_pt,
                "context_source": context_source,
            }
        )

    if clean_filter == "in_my_texts":
        filtered = [e for e in enriched if e["in_user_texts"]]
    elif clean_filter == "most_missed":
        filtered = sorted(
            [e for e in enriched if e["error_count"] > 0],
            key=lambda e: (-e["error_count"], e["correct_count"]),
        )
    else:
        # Prioritize user's missed verbs, then verbs seen in texts, then core -> common -> advanced
        freq_rank = {"core": 0, "common": 1, "advanced": 2}
        filtered = sorted(
            enriched,
            key=lambda e: (
                0 if e["error_count"] > 0 else 1,
                0 if e["in_user_texts"] else 1,
                freq_rank.get(e["freq"], 2),
            ),
        )

    return {
        "total_catalog": len(IRREGULAR_VERBS_DB),
        "in_texts_count": in_texts_count,
        "missed_count": missed_count,
        "filter": clean_filter,
        "total": len(filtered[:limit]),
        "items": filtered[:limit],
    }


@app.post("/api/exercises/irregular-verbs/record")
def api_record_irregular_verb_attempt(payload: IrregularVerbRecordRequest):
    base = re.sub(r"[^a-zA-Z]", "", (payload.base_verb or "").strip()).lower()
    if not base:
        raise HTTPException(status_code=400, detail="Verbo base inválido.")

    corr_inc = 1 if payload.correct else 0
    err_inc = 0 if payload.correct else 1
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO irregular_verb_stats (base_verb, attempts, correct_count, error_count, last_practiced_at)
            VALUES (?, 1, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(base_verb) DO UPDATE SET
                attempts = irregular_verb_stats.attempts + 1,
                correct_count = irregular_verb_stats.correct_count + excluded.correct_count,
                error_count = irregular_verb_stats.error_count + excluded.error_count,
                last_practiced_at = CURRENT_TIMESTAMP
            """,
            (base, corr_inc, err_inc),
        )
        row = conn.execute(
            "SELECT base_verb, attempts, correct_count, error_count FROM irregular_verb_stats WHERE base_verb = ?",
            (base,),
        ).fetchone()
        conn.commit()

    return {
        "status": "ok",
        "base_verb": base,
        "attempts": int(row["attempts"]),
        "correct_count": int(row["correct_count"]),
        "error_count": int(row["error_count"]),
    }


_MICRO_STORY_STARTERS: list[dict[str, str]] = [
    {"term": "resilient", "sentence": "Despite the unexpected setback, the team stayed resilient and delivered on time.", "pt": "Apesar do contratempo inesperado, a equipe permaneceu resiliente e entregou no prazo."},
    {"term": "glance", "sentence": "She took a quick glance at the departures board before rushing to the gate.", "pt": "Ela deu uma olhada rápida no painel de partidas antes de correr para o portão."},
    {"term": "figure out", "sentence": "It took us half an hour to figure out why the audio cable wasn't working.", "pt": "Levamos meia hora para descobrir por que o cabo de áudio não estava funcionando."},
    {"term": "turn down", "sentence": "He decided to turn down the invitation so he could finish his study routine.", "pt": "Ele decidiu recusar o convite para poder terminar sua rotina de estudos."},
    {"term": "crucial", "sentence": "Consistent daily exposure plays a crucial role in building natural fluency.", "pt": "A exposição diária consistente tem um papel crucial na construção da fluência natural."},
    {"term": "postpone", "sentence": "Because of the storm, the organizers had to postpone the outdoor workshop.", "pt": "Por causa da tempestade, os organizadores tiveram que adiar o workshop ao ar livre."},
    {"term": "obstacle", "sentence": "Every obstacle we faced along the way ended up teaching us a useful lesson.", "pt": "Cada obstáculo que enfrentamos pelo caminho acabou nos ensinando uma lição útil."},
    {"term": "clarify", "sentence": "Could you clarify the second point before we move on to the next topic?", "pt": "Você poderia esclarecer o segundo ponto antes de passarmos ao próximo tópico?"},
]

_STORY_TRANSITIONS: list[tuple[str, str]] = [
    ("Alex", "Earlier this morning, "),
    ("Maya", "That reminds me — "),
    ("Alex", "And right after that, "),
    ("Maya", "Funny enough, "),
    ("Alex", "Later in the afternoon, "),
    ("Maya", "Honestly, "),
    ("Alex", "Before wrapping up the day, "),
    ("Maya", "In the end, "),
    ("Alex", "Looking back now, "),
    ("Maya", "Next time, "),
]


@app.get("/api/exercises/micro-story")
async def api_generate_micro_story(count: int = Query(10, ge=4, le=12)):
    target_count = max(4, min(int(count or 10), 12))
    candidates: list[dict[str, str]] = []
    seen_terms: set[str] = set()

    with get_db_connection() as conn:
        item_rows = conn.execute(
            """
            SELECT term, sentence, translation
            FROM items
            WHERE term IS NOT NULL AND TRIM(term) != ''
            ORDER BY id DESC
            LIMIT 60
            """
        ).fetchall()
        for r in item_rows:
            t = " ".join(str(r["term"] or "").strip().split())
            t_low = t.lower()
            if not t or len(t_low) < 2 or len(t.split()) > 3 or t_low in seen_terms:
                continue
            if not re.search(r"[a-zA-Z]", t):
                continue
            seen_terms.add(t_low)
            candidates.append(
                {
                    "term": t,
                    "original_sentence": " ".join(str(r["sentence"] or "").strip().split()),
                    "original_pt": str(r["translation"] or "").strip(),
                    "origin": "recent_card",
                }
            )
            if len(candidates) >= target_count:
                break

        if len(candidates) < min(8, target_count):
            kw_rows = conn.execute(
                """
                SELECT word FROM known_vocabulary
                WHERE LENGTH(word) >= 4
                ORDER BY id DESC
                LIMIT 40
                """
            ).fetchall()
            for r in kw_rows:
                w = str(r["word"] or "").strip()
                w_low = w.lower()
                if not w or w_low in seen_terms or not re.fullmatch(r"[a-zA-Z'-]+", w):
                    continue
                seen_terms.add(w_low)
                candidates.append(
                    {
                        "term": w,
                        "original_sentence": "",
                        "original_pt": "",
                        "origin": "known_vocab",
                    }
                )
                if len(candidates) >= target_count:
                    break

    if len(candidates) < 4:
        for st in _MICRO_STORY_STARTERS:
            if st["term"].lower() not in seen_terms:
                seen_terms.add(st["term"].lower())
                candidates.append(
                    {
                        "term": st["term"],
                        "original_sentence": "",
                        "original_pt": st["pt"],
                        "fallback_sentence": st["sentence"],
                        "origin": "starter",
                    }
                )
            if len(candidates) >= min(8, target_count):
                break

    async def _fetch_fresh_context(cand: dict[str, str]) -> dict:
        term = cand["term"]
        orig_low = (cand.get("original_sentence") or "").lower()
        chosen_en = ""
        chosen_pt = ""
        source_used = "fallback"

        if cand.get("fallback_sentence"):
            chosen_en = cand["fallback_sentence"]
            chosen_pt = cand.get("original_pt") or ""
            source_used = "starter"
        else:
            try:
                examples = await asyncio.wait_for(fetch_reverso_examples(term, limit=6), timeout=4.5)
            except Exception:
                examples = []
            if not examples:
                try:
                    examples = await asyncio.wait_for(fetch_tatoeba_examples(term, limit=6), timeout=3.5)
                except Exception:
                    examples = []
            for ex in examples:
                en = " ".join(str(ex.get("en") or "").strip().split())
                pt = " ".join(str(ex.get("pt") or "").strip().split())
                wc = len(re.findall(r"[a-zA-Z]+", en))
                if not en or en.lower() == orig_low or wc < 5 or wc > 24:
                    continue
                if re.search(rf"\b{re.escape(term)}\b", en, re.I):
                    chosen_en = en
                    chosen_pt = pt
                    source_used = "reverso"
                    break

        # Clean articulated fallback outside original mined sentence if Reverso was offline/no match
        if not chosen_en:
            chosen_en = f'During the conversation, everyone paused to discuss the real impact of {term} on the final plan.'
            chosen_pt = cand.get("original_pt") or f"Contexto articulado para praticar '{term}'."
            source_used = "articulated"

        match_obj = re.search(rf"\b({re.escape(term)})\b", chosen_en, re.I)
        if match_obj:
            matched_answer = match_obj.group(1)
            before = chosen_en[: match_obj.start()]
            after = chosen_en[match_obj.end() :]
        else:
            matched_answer = term
            before = chosen_en + " ("
            after = ")"

        return {
            "term": term,
            "answer": matched_answer,
            "before": before,
            "after": after,
            "full_sentence": chosen_en,
            "translation_pt": chosen_pt,
            "source": source_used,
            "origin": cand.get("origin", "recent_card"),
        }

    built = await asyncio.gather(*[_fetch_fresh_context(c) for c in candidates[:target_count]])

    blanks: list[dict] = []
    word_bank: list[str] = []
    for idx, item in enumerate(built):
        speaker, lead_in = _STORY_TRANSITIONS[idx % len(_STORY_TRANSITIONS)]
        blanks.append(
            {
                "num": idx + 1,
                "speaker": speaker,
                "lead_in": lead_in,
                "answer": item["answer"],
                "original_term": item["term"],
                "before": item["before"],
                "after": item["after"],
                "full_sentence": item["full_sentence"],
                "translation_pt": item["translation_pt"],
                "source": item["source"],
            }
        )
        word_bank.append(item["answer"])

    shuffled_bank = list(word_bank)
    random.shuffle(shuffled_bank)
    if len(shuffled_bank) > 2 and shuffled_bank == word_bank:
        shuffled_bank = shuffled_bank[1:] + shuffled_bank[:1]

    return {
        "title": f"Desafio Micro-História ({len(blanks)} Palavras Recentes)",
        "total": len(blanks),
        "word_bank": shuffled_bank,
        "blanks": blanks,
    }


# --- 3. Pre-Import Difficulty & i+1 Readability Analyzer ---

_DIFFICULTY_WORD_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)
_DIFFICULTY_SENT_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")


def _load_exact_known_words_from_db(lang: Optional[str] = None) -> set[str]:
    active_lang = normalize_lang_code(lang or get_active_lang())
    known: set[str] = set()
    with get_db_connection() as conn:
        for row in conn.execute(
            "SELECT word FROM known_vocabulary WHERE COALESCE(NULLIF(lang, ''), 'en') = ?",
            (active_lang,),
        ).fetchall():
            w = _normalize_exact_known_word(row["word"])
            if w:
                known.add(w)
    return known


def _analyze_text_difficulty_metrics(
    raw_text: str,
    known_words: set[str],
    preview_title: str = "",
    mode: str = "text",
    lang: str = "en",
) -> dict:
    clean_text = sanitize_adlibs_and_stage_cues(raw_text or "", mode=mode, lang=lang)
    if not clean_text:
        return {
            "total_words": 0,
            "unique_words": 0,
            "known_occurrences": 0,
            "unknown_unique_count": 0,
            "reading_time_min": 0,
            "comprehension_pct": 0.0,
            "i_plus_1_count": 0,
            "level_badge": "🔴 Sem texto suficiente para análise",
            "level_tier": "dense",
            "top_unknown_words": [],
            "preview_title": preview_title,
        }

    normalized_tokens = extract_lexical_words(clean_text, mode=mode, lang=lang)

    total_words = len(normalized_tokens)
    if total_words == 0:
        return {
            "total_words": 0,
            "unique_words": 0,
            "known_occurrences": 0,
            "unknown_unique_count": 0,
            "reading_time_min": 0,
            "comprehension_pct": 0.0,
            "i_plus_1_count": 0,
            "level_badge": "🔴 Sem palavras em inglês detectadas",
            "level_tier": "dense",
            "top_unknown_words": [],
            "preview_title": preview_title,
        }

    unique_words_set = set(normalized_tokens)
    known_occurrences = 0
    unknown_counts: dict[str, int] = {}

    for w in normalized_tokens:
        if w in known_words:
            known_occurrences += 1
        else:
            unknown_counts[w] = unknown_counts.get(w, 0) + 1

    comprehension_pct = round((known_occurrences / total_words) * 100.0, 1)
    reading_time_min = max(1, int(round(total_words / 200.0)))

    # Count i+1 sentences: sentences containing exactly 1 unique unknown word
    i_plus_1_count = 0
    for sent in _DIFFICULTY_SENT_SPLIT_RE.split(clean_text):
        s_clean = sent.strip()
        if not s_clean:
            continue
        s_tokens = extract_lexical_words(s_clean, mode=mode, lang=lang)
        if len(s_tokens) < 3:
            continue
        s_unknown_unique = {t for t in s_tokens if t not in known_words}
        if len(s_unknown_unique) == 1:
            i_plus_1_count += 1

    if comprehension_pct >= 95.0:
        level_badge = "🟢 Confortável (Consolidar fluência)"
        level_tier = "comfortable"
    elif comprehension_pct >= 88.0:
        level_badge = "🔥 Zona Ideal i+1 (Recomendado)"
        level_tier = "ideal"
    elif comprehension_pct >= 78.0:
        level_badge = "🟡 Desafiador (Foco intensivo)"
        level_tier = "challenging"
    else:
        level_badge = "🔴 Muito denso (Alta carga de vocabulário novo)"
        level_tier = "dense"

    sorted_unknown = sorted(
        unknown_counts.items(),
        key=lambda kv: (-kv[1], kv[0]),
    )[:8]

    return {
        "total_words": total_words,
        "unique_words": len(unique_words_set),
        "known_occurrences": known_occurrences,
        "unknown_unique_count": len(unknown_counts),
        "reading_time_min": reading_time_min,
        "comprehension_pct": comprehension_pct,
        "i_plus_1_count": i_plus_1_count,
        "level_badge": level_badge,
        "level_tier": level_tier,
        "top_unknown_words": [{"word": w, "count": c} for w, c in sorted_unknown],
        "preview_title": preview_title,
    }


@app.post("/api/analyze-difficulty", response_model=DifficultyAnalysisResponse)
async def analyze_difficulty(request: Request):
    content_type = (request.headers.get("content-type") or "").lower()
    source_type = "text"
    raw_content = ""
    raw_url = ""
    preview_title = ""

    if "multipart/form-data" in content_type:
        form = await request.form()
        source_type = str(form.get("source_type") or "file").strip().lower()
        raw_content = str(form.get("content") or "")
        raw_url = str(form.get("url") or "").strip()
        uploaded = form.get("file")
        if uploaded is not None and hasattr(uploaded, "read"):
            filename = os.path.basename(str(getattr(uploaded, "filename", "") or "arquivo").strip()) or "arquivo"
            preview_title = filename
            file_bytes = await uploaded.read()
            ext = Path(filename).suffix.lower()
            if ext in (".epub", ".md", ".markdown"):
                book_data = await asyncio.to_thread(parse_book_file, file_bytes, filename)
                chapters = book_data.get("chapters") or []
                raw_content = "\n\n".join(
                    str(ch.get("content") or "") for ch in chapters if ch.get("content")
                )
                preview_title = str(book_data.get("title") or filename)
            elif ext in (".srt", ".vtt"):
                sub_title, sub_text = await asyncio.to_thread(
                    parse_subtitle_text, file_bytes, filename
                )
                preview_title = sub_title or filename
                raw_content = sub_text or ""
            else:
                raw_content = file_bytes.decode("utf-8", errors="ignore")
    else:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Payload JSON inválido.")
        source_type = str(body.get("source_type") or "text").strip().lower()
        raw_content = str(body.get("content") or "")
        raw_url = str(body.get("url") or "").strip()

        if source_type == "url" and raw_url:
            validated_url = validate_external_url(raw_url, require_youtube=False)
            title, extracted = await asyncio.to_thread(extract_article_from_url, validated_url)
            preview_title = title or validated_url
            raw_content = extracted or ""
        elif source_type == "youtube" and raw_url:
            validated_url = validate_external_url(raw_url, require_youtube=True)
            title, extracted = await asyncio.to_thread(extract_youtube_transcript, validated_url)
            preview_title = title or "YouTube"
            raw_content = extracted or ""
        elif source_type == "subtitle" and raw_content:
            _t, sub_text = await asyncio.to_thread(
                parse_subtitle_text, raw_content.encode("utf-8", errors="ignore"), "legenda.srt"
            )
            raw_content = sub_text or ""

    known_words = _load_exact_known_words_from_db()
    return _analyze_text_difficulty_metrics(raw_content, known_words, preview_title=preview_title)


# --- 4. YouTube Music Study Module (/api/music/*) ---

_MUSIC_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_MUSIC_CLIP_FILE_RE = re.compile(r"^clip_[A-Za-z0-9_-]{11}_[a-f0-9]{8,32}\.mp3$")


def _validate_music_video_id(video_id: str) -> str:
    clean = os.path.basename((video_id or "").strip())
    if clean != (video_id or "").strip() or not _MUSIC_VIDEO_ID_RE.fullmatch(clean):
        raise HTTPException(status_code=400, detail="Identificador de vídeo do YouTube inválido.")
    return clean


def _compute_music_lyrics_metrics(
    lyrics_lines: list[dict],
    duration: float,
    known_words: set[str],
) -> dict:
    joined_text = "\n".join(str(line.get("text") or "").strip() for line in lyrics_lines if line.get("text"))
    metrics = _analyze_text_difficulty_metrics(joined_text, known_words, mode="music")
    total_words = int(metrics.get("total_words") or 0)
    duration_min = (float(duration) / 60.0) if duration and duration > 5 else 0.0
    vocal_density = round(total_words / duration_min, 1) if duration_min > 0 else 0.0

    # Verse-level i+1 count (verses with >= 2 lexical words and exactly 1 unknown word)
    verse_i_plus_1 = 0
    for line in lyrics_lines:
        txt = str(line.get("text") or "").strip()
        if not txt:
            continue
        toks = extract_lexical_words(txt, mode="music")
        if len(toks) < 2:
            continue
        unknown_u = {t for t in toks if t not in known_words}
        if len(unknown_u) == 1:
            verse_i_plus_1 += 1

    return {
        "comprehension_pct": float(metrics.get("comprehension_pct") or 0.0),
        "i_plus_1_count": verse_i_plus_1,
        "vocal_density_wpm": vocal_density,
        "total_words": total_words,
        "level_badge": str(metrics.get("level_badge") or ""),
    }


def _music_row_to_response(row: sqlite3.Row, known_words: set[str], include_lines: bool = True) -> dict:
    video_id = str(row["video_id"])
    try:
        parsed_lines = json.loads(row["lyrics_json"] or "[]")
        if not isinstance(parsed_lines, list):
            parsed_lines = []
    except Exception:
        parsed_lines = []

    duration = float(row["duration"] or 0.0)
    live_metrics = _compute_music_lyrics_metrics(parsed_lines, duration, known_words)
    cover_filename = str(row["cover_filename"] or "").strip()
    row_keys = set(row.keys())
    return {
        "id": int(row["id"]),
        "video_id": video_id,
        "youtube_url": str(row["youtube_url"] or ""),
        "title": str(row["title"] or ""),
        "artist": str(row["artist"] or ""),
        "album": str(row["album"] or ""),
        "duration": duration,
        "audio_url": f"/api/music/audio/{video_id}",
        "cover_url": f"/api/music/cover/{video_id}" if cover_filename else "",
        "lyrics_source": str(row["lyrics_source"] or "none"),
        "lyrics_lines": parsed_lines if include_lines else [],
        "comprehension_pct": live_metrics["comprehension_pct"],
        "i_plus_1_count": live_metrics["i_plus_1_count"],
        "vocal_density_wpm": live_metrics["vocal_density_wpm"],
        "total_words": live_metrics["total_words"],
        "level_badge": live_metrics["level_badge"],
        "created_at": str(row["created_at"] or ""),
        "status": str(row["status"] or "active") if "status" in row_keys else "active",
        "collection_tag": str(row["collection_tag"] or "") if "collection_tag" in row_keys else "",
        "last_opened_at": str(row["last_opened_at"] or "") if "last_opened_at" in row_keys else "",
        "last_scroll_index": int(row["last_scroll_index"] or 0) if "last_scroll_index" in row_keys else 0,
    }


@app.post("/api/music/import")
async def api_import_youtube_music(payload: MusicImportRequest):
    safe_url = validate_external_url(payload.url, require_youtube=True)
    active_lang = normalize_lang_code(payload.lang or get_active_lang())
    req_type = str(payload.content_type or "music").strip().lower()

    if req_type == "video":
        try:
            title, content, video_id, segments = await asyncio.to_thread(
                extract_youtube_transcript_with_segments, safe_url, active_lang
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Erro ao importar legendas do vídeo: {exc}",
            ) from exc

        dl_title, media_url = await asyncio.to_thread(download_youtube_video_audio, video_id)
        final_title = (
            dl_title
            or (title if title and not title.startswith("YouTube (") else "")
            or (payload.title or "").strip()
            or title
        )

        cleaned_content = clean_subtitle_noise(content)
        cleaned_segments = [
            {
                "text": clean_subtitle_noise(seg["text"]),
                "start": seg["start"],
                "end": seg["end"],
            }
            for seg in segments
            if clean_subtitle_noise(seg["text"])
        ]
        saved = save_text_record(
            title=final_title,
            source_type="youtube",
            content=cleaned_content,
            video_id=video_id,
            segments=cleaned_segments,
            media_url=media_url,
            lang=active_lang,
        )
        return {
            "content_type": "video",
            "id": saved["id"],
            "title": saved["title"],
            "video_id": saved["video_id"],
            "media_url": saved.get("media_url") or media_url,
            "lang": active_lang,
            "source_type": "youtube",
        }

    try:
        ingested = await asyncio.to_thread(ingest_youtube_music, safe_url, active_lang)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Erro ao importar música do YouTube: {exc}",
        ) from exc

    known_words = _load_exact_known_words_from_db(active_lang)
    lyrics_lines = ingested.get("lyrics_lines") or []
    duration = float(ingested.get("duration") or 0.0)
    metrics = _compute_music_lyrics_metrics(lyrics_lines, duration, known_words)
    lyrics_json = json.dumps(lyrics_lines, ensure_ascii=False)

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO music_tracks (
                video_id, youtube_url, title, artist, album, duration,
                audio_filename, cover_filename, lyrics_source, lyrics_json,
                comprehension_pct, i_plus_1_count, vocal_density_wpm, lang
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                youtube_url = excluded.youtube_url,
                title = excluded.title,
                artist = excluded.artist,
                album = excluded.album,
                duration = excluded.duration,
                audio_filename = excluded.audio_filename,
                cover_filename = excluded.cover_filename,
                lyrics_source = excluded.lyrics_source,
                lyrics_json = excluded.lyrics_json,
                comprehension_pct = excluded.comprehension_pct,
                i_plus_1_count = excluded.i_plus_1_count,
                vocal_density_wpm = excluded.vocal_density_wpm,
                lang = excluded.lang
            """,
            (
                ingested["video_id"],
                ingested["youtube_url"],
                ingested["title"],
                ingested["artist"],
                ingested["album"],
                duration,
                ingested["audio_filename"],
                ingested["cover_filename"],
                ingested["lyrics_source"],
                lyrics_json,
                metrics["comprehension_pct"],
                metrics["i_plus_1_count"],
                metrics["vocal_density_wpm"],
                active_lang,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM music_tracks WHERE video_id = ?",
            (ingested["video_id"],),
        ).fetchone()

    resp = _music_row_to_response(row, known_words, include_lines=True)
    if isinstance(resp, dict):
        resp["content_type"] = "music"
    return resp


@app.get("/api/music/library", response_model=list[MusicTrackResponse])
def api_music_library(lang: Optional[str] = None):
    target_lang = normalize_lang_code(lang) if lang else get_active_lang()
    known_words = _load_exact_known_words_from_db(target_lang)
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM music_tracks WHERE COALESCE(NULLIF(lang, ''), 'en') = ? ORDER BY id DESC",
            (target_lang,),
        ).fetchall()
    return [_music_row_to_response(r, known_words, include_lines=False) for r in rows]


@app.get("/api/music/track/{video_id}", response_model=MusicTrackResponse)
def api_get_music_track(video_id: str):
    clean_vid = _validate_music_video_id(video_id)
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM music_tracks WHERE video_id = ?",
            (clean_vid,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Música não encontrada na biblioteca.")
        conn.execute(
            "UPDATE music_tracks SET last_opened_at = ? WHERE video_id = ?",
            (now_iso, clean_vid),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM music_tracks WHERE video_id = ?",
            (clean_vid,),
        ).fetchone()
    track_lang = normalize_lang_code(row["lang"] if "lang" in row.keys() and row["lang"] else get_active_lang())
    known_words = _load_exact_known_words_from_db(track_lang)
    return _music_row_to_response(row, known_words, include_lines=True)


SAMPLE_TEXTS_BY_LANG = {
    "en": {
        "title": "Morning Coffee & Daily Immersion",
        "content": (
            "Every morning before opening my laptop, I brew a cup of coffee and read one short story in English.\n\n"
            "When a sentence feels slightly challenging, I look up only the missing word instead of translating everything word for word.\n\n"
            "Over a few weeks, familiar phrases start sounding natural, and reading becomes a relaxing daily habit."
        ),
    },
    "es": {
        "title": "Café de la mañana e inmersión diaria",
        "content": (
            "Cada mañana, antes de empezar el día, preparo una taza de café y leo una historia breve en español.\n\n"
            "Cuando encuentro una expresión nueva, busco solo la palabra que me falta en lugar de traducir toda la frase.\n\n"
            "Con el paso de los días, el idioma empieza a sonar natural y la lectura se vuelve un hábito sencillo."
        ),
    },
    "fr": {
        "title": "Café du matin et immersion quotidienne",
        "content": (
            "Chaque matin, avant d'ouvrir mon ordinateur, je prépare un café et je lis un court récit en français.\n\n"
            "Quand une phrase me semble nouvelle, je regarde seulement le mot inconnu sans tout traduire mot à mot.\n\n"
            "Au fil des semaines, les expressions deviennent familières et la lecture devient un moment agréable."
        ),
    },
    "de": {
        "title": "Morgenkaffee und tägliches Lesen",
        "content": (
            "Jeden Morgen vor der Arbeit koche ich mir eine Tasse Kaffee und lese einen kurzen Text auf Deutsch.\n\n"
            "Wenn ein Satz neu klingt, schlage ich nur das fehlende Wort nach, statt alles wörtlich zu übersetzen.\n\n"
            "Nach ein paar Wochen wirken viele Wendungen vertraut und das Lesen macht immer mehr Spaß."
        ),
    },
    "it": {
        "title": "Caffè del mattino e lettura quotidiana",
        "content": (
            "Ogni mattina, prima di iniziare la giornata, preparo un caffè e leggo un breve racconto in italiano.\n\n"
            "Quando una frase contiene una parola nuova, controllo solo quel termine invece di tradurre tutto.\n\n"
            "Col passare del tempo, le espressioni diventano familiari e leggere diventa un piacere naturale."
        ),
    },
    "ru": {
        "title": "Утренний кофе и чтение каждый день",
        "content": (
            "Каждое утро перед работой я завариваю чашку кофе и читаю короткий рассказ на русском языке.\n\n"
            "Если в предложении встречается незнакомое слово, я смотрю только его значение, а не перевожу весь текст.\n\n"
            "Через несколько недель знакомые выражения начинают звучать естественно, и чтение приносит удовольствие."
        ),
    },
    "ko": {
        "title": "아침 커피와 매일의 읽기 연습",
        "content": (
            "매일 아침 일을 시작하기 전에 따뜻한 커피를 한 잔 마시며 짧은 한국어 글을 읽습니다.\n\n"
            "문장에서 모르는 단어가 나오면 전체를 번역하지 않고 그 단어의 뜻만 가볍게 확인합니다.\n\n"
            "몇 주가 지나면 익숙한 표현이 자연스럽게 들리고 읽기가 즐거운 습관이 됩니다."
        ),
    },
    "nl": {
        "title": "Ochtendkoffie en dagelijks lezen",
        "content": (
            "Elke ochtend voordat ik mijn laptop open, zet ik een kop koffie en lees ik een kort verhaal in het Nederlands.\n\n"
            "Als een zin nieuw aanvoelt, zoek ik alleen het ontbrekende woord op in plaats van alles te vertalen.\n\n"
            "Na een paar weken klinken bekende uitdrukkingen natuurlijk en wordt lezen een ontspannen gewoonte."
        ),
    },
    "pl": {
        "title": "Poranna kawa i codzienne czytanie",
        "content": (
            "Każdego ranka przed pracą parzę filiżankę kawy i czytam krótki tekst po polsku.\n\n"
            "Gdy trafiam na nowe zdanie, sprawdzam tylko brakujące słowo, zamiast tłumaczyć wszystko słowo po słowie.\n\n"
            "Po kilku tygodniach znane zwroty brzmią naturalnie, a czytanie staje się przyjemnym nawykiem."
        ),
    },
    "pt": {
        "title": "Café da manhã e imersão diária",
        "content": (
            "Todas as manhãs, antes de abrir o computador, preparo uma xícara de café e leio um texto curto.\n\n"
            "Quando encontro uma frase diferente, consulto apenas a palavra desconhecida em vez de traduzir tudo.\n\n"
            "Com o passar das semanas, as expressões ficam familiares e a leitura vira um hábito leve."
        ),
    },
}


@app.get("/api/sample-text")
def api_get_sample_text(lang: Optional[str] = None):
    target_lang = normalize_lang_code(lang) if lang else get_active_lang()
    sample = SAMPLE_TEXTS_BY_LANG.get(target_lang) or SAMPLE_TEXTS_BY_LANG["en"]
    return {
        "lang": target_lang,
        "title": sample["title"],
        "content": sample["content"],
    }


@app.delete("/api/music/track/{video_id}")
def api_delete_music_track(video_id: str):
    clean_vid = _validate_music_video_id(video_id)
    with get_db_connection() as conn:
        deleted, resolved_vid, deleted_files = _delete_music_track_and_files(conn, clean_vid)
        conn.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Música não encontrada na biblioteca.")
    return {"ok": True, "video_id": resolved_vid, "deleted_files": deleted_files}


@app.get("/api/music/audio/{video_id}")
def api_serve_music_audio(video_id: str):
    clean_vid = _validate_music_video_id(video_id)
    music_dir = get_music_cache_dir()
    audio_filename = ""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT audio_filename FROM music_tracks WHERE video_id = ?",
            (clean_vid,),
        ).fetchone()
        if row and row["audio_filename"]:
            audio_filename = str(row["audio_filename"]).strip()

    if audio_filename:
        audio_path = _safe_resolve_under_dir(music_dir, os.path.basename(audio_filename))
    else:
        found = _find_cached_music_audio(music_dir, clean_vid)
        if not found:
            raise HTTPException(status_code=404, detail="Áudio da música não encontrado.")
        audio_path = _safe_resolve_under_dir(music_dir, os.path.basename(found.name))

    if not audio_path.exists():
        raise HTTPException(status_code=404, detail="Arquivo de áudio da música não encontrado.")

    ext = audio_path.suffix.lower()
    mime_map = {
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".webm": "audio/webm",
        ".opus": "audio/ogg",
        ".ogg": "audio/ogg",
    }
    media_type = mime_map.get(ext) or mimetypes.guess_type(str(audio_path))[0] or "audio/mpeg"
    # Starlette FileResponse natively handles HTTP Range requests (206 Partial Content)
    return FileResponse(str(audio_path), media_type=media_type)


@app.get("/api/music/cover/{video_id}")
def api_serve_music_cover(video_id: str):
    clean_vid = _validate_music_video_id(video_id)
    music_dir = get_music_cache_dir()
    cover_path = _safe_resolve_under_dir(music_dir, f"{clean_vid}.jpg")
    if not cover_path.exists():
        raise HTTPException(status_code=404, detail="Capa do álbum não encontrada.")
    return FileResponse(str(cover_path), media_type="image/jpeg")


@app.post("/api/music/clip-audio", response_model=MusicClipResponse)
async def api_clip_music_audio(payload: MusicClipRequest):
    clean_vid = _validate_music_video_id(payload.video_id)
    music_dir = get_music_cache_dir()
    audio_filename = ""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT audio_filename FROM music_tracks WHERE video_id = ?",
            (clean_vid,),
        ).fetchone()
        if row and row["audio_filename"]:
            audio_filename = str(row["audio_filename"]).strip()

    if audio_filename:
        source_path = _safe_resolve_under_dir(music_dir, os.path.basename(audio_filename))
    else:
        found = _find_cached_music_audio(music_dir, clean_vid)
        if not found:
            raise HTTPException(status_code=404, detail="Áudio da música não encontrado em cache.")
        source_path = _safe_resolve_under_dir(music_dir, os.path.basename(found.name))

    clip_path = await asyncio.to_thread(
        clip_music_segment_to_mp3,
        source_path,
        music_dir,
        clean_vid,
        payload.start,
        payload.end,
        0.3,
    )
    safe_clip = _safe_resolve_under_dir(music_dir, os.path.basename(clip_path.name))
    return {
        "clip_filename": safe_clip.name,
        "clip_url": f"/api/music/clip/{safe_clip.name}",
        "start": max(0.0, round(payload.start - 0.3, 2)),
        "end": round(max(payload.end, payload.start + 0.6) + 0.3, 2),
    }


@app.get("/api/music/clip/{clip_filename}")
def api_serve_music_clip(clip_filename: str):
    clean_name = os.path.basename(clip_filename or "")
    if clean_name != (clip_filename or "") or not _MUSIC_CLIP_FILE_RE.fullmatch(clean_name):
        raise HTTPException(status_code=400, detail="Nome de recorte de áudio inválido.")
    clip_path = _safe_resolve_under_dir(get_music_cache_dir(), clean_name)
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="Recorte de áudio não encontrado.")
    return FileResponse(str(clip_path), media_type="audio/mpeg")


# --- Library Management, Physical Cleanup & Daily Goals ---


def _normalize_library_item_type(raw_type: str) -> str:
    clean = (raw_type or "").strip().lower()
    if clean in ("music", "musica", "música", "track"):
        return "music"
    if clean in ("text", "texts", "manual", "web", "youtube", "subtitle", "book", "document"):
        return "text"
    raise HTTPException(status_code=400, detail="Tipo de item da biblioteca inválido.")


def _safe_unlink_file(base_dir: Path, filename: str, deleted_list: list[str]) -> None:
    clean = os.path.basename((filename or "").strip())
    if not clean or clean in (".", ".."):
        return
    try:
        target = _safe_resolve_under_dir(base_dir, clean)
        if target.is_file():
            target.unlink(missing_ok=True)
            deleted_list.append(clean)
    except Exception:
        pass


def _delete_music_track_and_files(
    conn: sqlite3.Connection, identifier: str | int
) -> tuple[bool, str, list[str]]:
    raw = str(identifier).strip()
    row = None
    if raw.isdigit():
        row = conn.execute(
            "SELECT id, video_id, audio_filename, cover_filename FROM music_tracks WHERE id = ?",
            (int(raw),),
        ).fetchone()
    if row is None:
        clean_vid = _validate_music_video_id(raw)
        row = conn.execute(
            "SELECT id, video_id, audio_filename, cover_filename FROM music_tracks WHERE video_id = ?",
            (clean_vid,),
        ).fetchone()
    if not row:
        return False, raw, []

    vid = str(row["video_id"])
    deleted_files: list[str] = []
    music_dir = get_music_cache_dir()

    # Remove DB record only (preserve known_vocabulary and items history intact)
    conn.execute("DELETE FROM music_tracks WHERE id = ?", (int(row["id"]),))

    # Collect physical files to delete safely inside music_cache
    candidates = set()
    if row["audio_filename"]:
        candidates.add(os.path.basename(str(row["audio_filename"]).strip()))
    if row["cover_filename"]:
        candidates.add(os.path.basename(str(row["cover_filename"]).strip()))
    for ext in (".mp3", ".m4a", ".webm", ".opus", ".ogg", ".mp4", ".jpg", ".jpeg", ".png", ".webp"):
        candidates.add(f"{vid}{ext}")

    # Also collect any clip files generated for this video_id
    try:
        for entry in music_dir.glob(f"clip_{vid}_*.mp3"):
            if entry.is_file():
                candidates.add(entry.name)
    except Exception:
        pass

    for fname in sorted(candidates):
        _safe_unlink_file(music_dir, fname, deleted_files)

    return True, vid, deleted_files


def _delete_text_and_files(
    conn: sqlite3.Connection, text_id: int
) -> tuple[bool, int, list[str]]:
    row = conn.execute(
        "SELECT id, source_hash, media_url FROM texts WHERE id = ?",
        (text_id,),
    ).fetchone()
    if not row:
        return False, text_id, []

    deleted_files: list[str] = []
    source_hash = str(row["source_hash"] or "").strip()
    media_url = str(row["media_url"] or "").strip()

    # Delete text and its reading_progress; preserve known_vocabulary and items intact
    conn.execute("DELETE FROM texts WHERE id = ?", (text_id,))
    if source_hash:
        conn.execute("DELETE FROM reading_progress WHERE source_hash = ?", (source_hash,))

    if media_url.startswith("/api/media/"):
        media_fname = os.path.basename(media_url.split("/api/media/", 1)[1].split("?", 1)[0])
        _safe_unlink_file(get_audio_cache_dir(), media_fname, deleted_files)

    return True, text_id, deleted_files


def _parse_sqlite_ts_utc(raw_ts: str) -> Optional[datetime.datetime]:
    s = (raw_ts or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(s[:19], fmt)
            return dt.replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        return None


class ReprocessLangRequest(BaseModel):
    target_lang: str = Field(..., min_length=2, max_length=16)


@app.post("/api/library/item/{item_type}/{item_id}/reprocess-lang")
def api_reprocess_library_item_lang(item_type: str, item_id: str, payload: ReprocessLangRequest):
    norm_type = _normalize_library_item_type(item_type)
    new_lang = normalize_lang_code(payload.target_lang)
    with get_db_connection() as conn:
        if norm_type == "music":
            row = conn.execute("SELECT video_id FROM music_tracks WHERE video_id = ?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Música não encontrada.")
            conn.execute("UPDATE music_tracks SET lang = ? WHERE video_id = ?", (new_lang, item_id))
            conn.execute("UPDATE items SET lang = ? WHERE source_type = 'music' AND synced_anki = 0 AND custom_audio_file LIKE ?", (new_lang, f"%{item_id}%"))
        else:
            if not str(item_id).strip().isdigit():
                raise HTTPException(status_code=400, detail="ID de texto inválido.")
            tid = int(item_id)
            row = conn.execute("SELECT id FROM texts WHERE id = ?", (tid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Texto não encontrado.")
            conn.execute("UPDATE texts SET lang = ? WHERE id = ?", (new_lang, tid))
            conn.execute("UPDATE items SET lang = ? WHERE text_id = ? AND synced_anki = 0", (new_lang, tid))
        conn.commit()
    return {"ok": True, "item_type": norm_type, "item_id": item_id, "lang": new_lang}


@app.delete("/api/library/item/{item_type}/{item_id}")
def api_delete_library_item(item_type: str, item_id: str):
    norm_type = _normalize_library_item_type(item_type)
    with get_db_connection() as conn:
        if norm_type == "music":
            deleted, resolved_id, deleted_files = _delete_music_track_and_files(conn, item_id)
        else:
            if not str(item_id).strip().isdigit():
                raise HTTPException(status_code=400, detail="ID de texto inválido.")
            deleted, resolved_id, deleted_files = _delete_text_and_files(conn, int(item_id))
        conn.commit()

    if not deleted:
        raise HTTPException(status_code=404, detail="Item não encontrado na biblioteca.")

    return {
        "ok": True,
        "item_type": norm_type,
        "item_id": resolved_id,
        "deleted_files": deleted_files,
    }


@app.post("/api/library/archive")
def api_archive_library_item(payload: LibraryArchiveRequest):
    norm_type = _normalize_library_item_type(payload.item_type)
    new_status = (payload.status or "archived").strip().lower()
    if new_status not in ("active", "archived"):
        raise HTTPException(status_code=400, detail="Status inválido. Use 'active' ou 'archived'.")

    raw_id = str(payload.item_id).strip()
    with get_db_connection() as conn:
        if norm_type == "music":
            if raw_id.isdigit():
                cur = conn.execute(
                    "UPDATE music_tracks SET status = ? WHERE id = ?",
                    (new_status, int(raw_id)),
                )
            else:
                clean_vid = _validate_music_video_id(raw_id)
                cur = conn.execute(
                    "UPDATE music_tracks SET status = ? WHERE video_id = ?",
                    (new_status, clean_vid),
                )
        else:
            if not raw_id.isdigit():
                raise HTTPException(status_code=400, detail="ID de texto inválido.")
            cur = conn.execute(
                "UPDATE texts SET status = ? WHERE id = ?",
                (new_status, int(raw_id)),
            )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Item não encontrado na biblioteca.")

    return {
        "ok": True,
        "item_type": norm_type,
        "item_id": raw_id,
        "status": new_status,
    }


@app.post("/api/library/metadata")
@app.patch("/api/library/metadata")
def api_update_library_metadata(payload: LibraryMetadataUpdateRequest):
    norm_type = _normalize_library_item_type(payload.item_type)
    raw_id = str(payload.item_id).strip()
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    updates: list[str] = []
    params: list[object] = []

    if payload.collection_tag is not None:
        clean_tag = " ".join(payload.collection_tag.strip().split())[:60]
        updates.append("collection_tag = ?")
        params.append(clean_tag)
    if payload.last_scroll_index is not None:
        safe_idx = max(0, int(payload.last_scroll_index))
        updates.append("last_scroll_index = ?")
        params.append(safe_idx)
        updates.append("last_opened_at = ?")
        params.append(now_iso)
    elif payload.touch_opened:
        updates.append("last_opened_at = ?")
        params.append(now_iso)

    if not updates:
        return {"ok": True, "item_type": norm_type, "item_id": raw_id}

    table = "music_tracks" if norm_type == "music" else "texts"
    with get_db_connection() as conn:
        if norm_type == "music" and not raw_id.isdigit():
            clean_vid = _validate_music_video_id(raw_id)
            where_sql = "video_id = ?"
            params.append(clean_vid)
        else:
            if not raw_id.isdigit():
                raise HTTPException(status_code=400, detail="ID inválido.")
            where_sql = "id = ?"
            params.append(int(raw_id))

        cur = conn.execute(
            f"UPDATE {table} SET {', '.join(updates)} WHERE {where_sql}",
            tuple(params),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Item não encontrado na biblioteca.")

    return {
        "ok": True,
        "item_type": norm_type,
        "item_id": raw_id,
        "collection_tag": payload.collection_tag.strip()[:60] if payload.collection_tag is not None else None,
        "last_scroll_index": max(0, int(payload.last_scroll_index)) if payload.last_scroll_index is not None else None,
    }


@app.post("/api/library/cleanup")
def api_cleanup_library(payload: LibraryCleanupRequest):
    mode = (payload.mode or "").strip().lower()
    if mode not in ("mastered_100", "stale_30d"):
        raise HTTPException(
            status_code=400,
            detail="Modo de limpeza inválido. Use 'mastered_100' ou 'stale_30d'.",
        )

    known_words = _load_exact_known_words_from_db()
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)

    matched_text_ids: list[int] = []
    matched_music_vids: list[str] = []
    preview_titles: list[str] = []

    with get_db_connection() as conn:
        text_rows = conn.execute(
            "SELECT id, title, content, created_at, last_opened_at FROM texts"
        ).fetchall()
        music_rows = conn.execute(
            "SELECT id, video_id, title, lyrics_json, duration, created_at, last_opened_at FROM music_tracks"
        ).fetchall()

        for r in text_rows:
            if mode == "mastered_100":
                metrics = _analyze_text_difficulty_metrics(str(r["content"] or ""), known_words)
                if int(metrics.get("total_words") or 0) > 0 and float(metrics.get("comprehension_pct") or 0.0) >= 99.95:
                    matched_text_ids.append(int(r["id"]))
                    preview_titles.append(str(r["title"] or f"Texto #{r['id']}"))
            else:
                ref_ts = _parse_sqlite_ts_utc(str(r["last_opened_at"] or "") or str(r["created_at"] or ""))
                if ref_ts is not None and ref_ts < cutoff:
                    matched_text_ids.append(int(r["id"]))
                    preview_titles.append(str(r["title"] or f"Texto #{r['id']}"))

        for r in music_rows:
            if mode == "mastered_100":
                try:
                    lines = json.loads(r["lyrics_json"] or "[]")
                    if not isinstance(lines, list):
                        lines = []
                except Exception:
                    lines = []
                metrics = _compute_music_lyrics_metrics(lines, float(r["duration"] or 0.0), known_words)
                if int(metrics.get("total_words") or 0) > 0 and float(metrics.get("comprehension_pct") or 0.0) >= 99.95:
                    matched_music_vids.append(str(r["video_id"]))
                    preview_titles.append(f"🎵 {r['title'] or r['video_id']}")
            else:
                ref_ts = _parse_sqlite_ts_utc(str(r["last_opened_at"] or "") or str(r["created_at"] or ""))
                if ref_ts is not None and ref_ts < cutoff:
                    matched_music_vids.append(str(r["video_id"]))
                    preview_titles.append(f"🎵 {r['title'] or r['video_id']}")

        deleted_files: list[str] = []
        if not payload.dry_run:
            for tid in matched_text_ids:
                _ok, _id, f_list = _delete_text_and_files(conn, tid)
                deleted_files.extend(f_list)
            for vid in matched_music_vids:
                _ok, _vid, f_list = _delete_music_track_and_files(conn, vid)
                deleted_files.extend(f_list)
            conn.commit()

    return {
        "ok": True,
        "mode": mode,
        "dry_run": bool(payload.dry_run),
        "deleted_texts": len(matched_text_ids),
        "deleted_music": len(matched_music_vids),
        "total_deleted": len(matched_text_ids) + len(matched_music_vids),
        "preview_titles": preview_titles[:20],
        "deleted_files": deleted_files,
    }


def _record_daily_card_activity(created_delta: int = 0, sent_delta: int = 0) -> None:
    if created_delta <= 0 and sent_delta <= 0:
        return
    today_str = datetime.date.today().isoformat()
    try:
        with get_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO daily_study_log (study_date, immersion_seconds, cards_mined, cards_sent, updated_at)
                VALUES (?, 0, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(study_date) DO UPDATE SET
                    cards_mined = daily_study_log.cards_mined + excluded.cards_mined,
                    cards_sent = daily_study_log.cards_sent + excluded.cards_sent,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (today_str, max(0, int(created_delta)), max(0, int(sent_delta))),
            )
            conn.commit()
    except Exception:
        pass


def _build_daily_goals_summary() -> dict:
    today = datetime.date.today()
    dates_14 = [(today - datetime.timedelta(days=offset)) for offset in range(13, -1, -1)]
    start_date_str = dates_14[0].isoformat()

    with get_db_connection() as conn:
        goal_row = conn.execute(
            "SELECT daily_cards_goal, daily_minutes_goal FROM user_goals WHERE id = 1"
        ).fetchone()
        cards_goal = int(goal_row["daily_cards_goal"]) if goal_row else 10
        minutes_goal = int(goal_row["daily_minutes_goal"]) if goal_row else 15

        log_rows = conn.execute(
            """
            SELECT study_date, immersion_seconds, cards_mined, cards_sent
            FROM daily_study_log
            WHERE study_date >= ?
            """,
            (start_date_str,),
        ).fetchall()
        log_map = {str(r["study_date"]): r for r in log_rows}

        created_rows = conn.execute(
            """
            SELECT DATE(created_at, 'localtime') AS d, COUNT(*) AS cnt
            FROM items
            WHERE created_at IS NOT NULL AND created_at != ''
              AND DATE(created_at, 'localtime') >= ?
            GROUP BY d
            """,
            (start_date_str,),
        ).fetchall()
        created_map = {str(r["d"]): int(r["cnt"] or 0) for r in created_rows if r["d"]}

        sent_rows = conn.execute(
            """
            SELECT DATE(sent_at, 'localtime') AS d, COUNT(*) AS cnt
            FROM items
            WHERE synced_anki = 1 AND sent_at IS NOT NULL AND sent_at != ''
              AND DATE(sent_at, 'localtime') >= ?
            GROUP BY d
            """,
            (start_date_str,),
        ).fetchall()
        sent_map = {str(r["d"]): int(r["cnt"] or 0) for r in sent_rows if r["d"]}

    history_14d: list[dict] = []
    for d_obj in dates_14:
        d_str = d_obj.isoformat()
        log_r = log_map.get(d_str)
        immersion_sec = int(log_r["immersion_seconds"] or 0) if log_r else 0
        log_created = int(log_r["cards_mined"] or 0) if log_r else 0
        log_sent = int(log_r["cards_sent"] or 0) if log_r else 0

        cards_created = max(log_created, created_map.get(d_str, 0))
        cards_sent = max(log_sent, sent_map.get(d_str, 0))
        cards_count = max(cards_created, cards_sent)
        immersion_minutes = int(round(immersion_sec / 60.0))

        cards_met = cards_count >= cards_goal
        minutes_met = immersion_minutes >= minutes_goal
        goal_met = cards_met and minutes_met
        any_activity = cards_count > 0 or immersion_sec >= 30

        history_14d.append(
            {
                "date": d_str,
                "label": d_obj.strftime("%d/%m"),
                "weekday": ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"][d_obj.weekday()],
                "cards_count": cards_count,
                "cards_created": cards_created,
                "cards_sent": cards_sent,
                "immersion_seconds": immersion_sec,
                "immersion_minutes": immersion_minutes,
                "cards_met": cards_met,
                "minutes_met": minutes_met,
                "goal_met": goal_met,
                "any_activity": any_activity,
                "is_today": d_obj == today,
            }
        )

    # Calculate current consistency streak (days with any study activity or goal met, ending today or yesterday)
    streak_days = 0
    for idx in range(len(history_14d) - 1, -1, -1):
        entry = history_14d[idx]
        if entry["goal_met"] or entry["any_activity"]:
            streak_days += 1
        elif entry["is_today"]:
            continue
        else:
            break

    today_entry = history_14d[-1]
    return {
        "daily_cards_goal": cards_goal,
        "daily_minutes_goal": minutes_goal,
        "today": today_entry,
        "streak_days": streak_days,
        "history_14d": history_14d,
    }


@app.get("/api/goals")
def api_get_daily_goals():
    return _build_daily_goals_summary()


@app.put("/api/goals")
@app.post("/api/goals")
def api_update_daily_goals(payload: DailyGoalsUpdateRequest):
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO user_goals (id, daily_cards_goal, daily_minutes_goal, updated_at)
            VALUES (1, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(id) DO UPDATE SET
                daily_cards_goal = excluded.daily_cards_goal,
                daily_minutes_goal = excluded.daily_minutes_goal,
                updated_at = CURRENT_TIMESTAMP
            """,
            (int(payload.daily_cards_goal), int(payload.daily_minutes_goal)),
        )
        conn.commit()
    return _build_daily_goals_summary()


@app.post("/api/goals/heartbeat")
def api_daily_goals_heartbeat(payload: DailyGoalHeartbeatRequest):
    today_str = datetime.date.today().isoformat()
    delta = max(1, min(120, int(payload.seconds)))
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO daily_study_log (study_date, immersion_seconds, cards_mined, cards_sent, updated_at)
            VALUES (?, ?, 0, 0, CURRENT_TIMESTAMP)
            ON CONFLICT(study_date) DO UPDATE SET
                immersion_seconds = daily_study_log.immersion_seconds + excluded.immersion_seconds,
                updated_at = CURRENT_TIMESTAMP
            """,
            (today_str, delta),
        )
        conn.commit()
    summary = _build_daily_goals_summary()
    return {
        "ok": True,
        "today": summary["today"],
        "daily_cards_goal": summary["daily_cards_goal"],
        "daily_minutes_goal": summary["daily_minutes_goal"],
        "streak_days": summary["streak_days"],
    }


@app.post("/api/extension/page-scan", response_model=ExtensionPageScanResponse)
def api_extension_page_scan(
    payload: ExtensionPageScanRequest,
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang())
    known_words = _load_exact_known_words_from_db(lang=active_lang)
    unique_tokens: list[str] = []
    seen: set[str] = set()

    for raw in (payload.words or [])[:15000]:
        cleaned = (
            str(raw or "")
            .replace("’", "'")
            .strip()
            .lower()
            .strip("'-")
        )
        if not cleaned or not any(ch.isalpha() for ch in cleaned):
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            unique_tokens.append(cleaned)

    unknown_words = [w for w in unique_tokens if w not in known_words]
    total_unique = len(unique_tokens)
    known_count = total_unique - len(unknown_words)
    comprehension_pct = (
        round((known_count / total_unique) * 100.0, 1) if total_unique > 0 else 100.0
    )

    return {
        "unknown_words": unknown_words,
        "known_count": known_count,
        "total_unique": total_unique,
        "comprehension_pct": comprehension_pct,
    }


@app.post(
    "/api/extension/ingest-html",
    response_model=ExtensionIngestHtmlResponse,
    status_code=status.HTTP_201_CREATED,
)
def api_extension_ingest_html(payload: ExtensionIngestHtmlRequest):
    raw_text = str(payload.text or "").replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = [
        " ".join(block.split()).strip()
        for block in re.split(r"\n{2,}", raw_text)
        if block.strip()
    ]
    cleaned_text = "\n\n".join(paragraphs).strip()
    if not cleaned_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O texto extraído da página está vazio.",
        )

    clean_title = " ".join((payload.title or "").strip().split())[:160]
    if not clean_title and payload.url:
        try:
            parsed = urllib.parse.urlparse(payload.url.strip())
            clean_title = (parsed.netloc or payload.url.strip())[:120]
        except Exception:
            clean_title = payload.url.strip()[:120]

    saved = save_text_record(
        title=clean_title,
        source_type="web",
        content=cleaned_text,
    )
    clean_tag = " ".join((payload.collection_tag or "").strip().split())[:60]
    if clean_tag:
        with get_db_connection() as conn:
            conn.execute(
                "UPDATE texts SET collection_tag = ? WHERE id = ?",
                (clean_tag, int(saved["id"])),
            )
            conn.commit()

    word_count = len(_DIFFICULTY_WORD_RE.findall(cleaned_text))
    return {
        "status": "ok",
        "id": int(saved["id"]),
        "title": str(saved["title"] or clean_title),
        "source_type": "web",
        "collection_tag": clean_tag,
        "word_count": word_count,
    }


@app.get("/api/extension/status-summary")
def api_extension_status_summary(lang: Optional[str] = Query(default=None)):
    active_lang = normalize_lang_code(lang or get_active_lang())
    goals = _build_daily_goals_summary()
    today = goals["today"]

    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, term, lemma, sentence, translation, definition, ipa
            FROM items
            WHERE COALESCE(NULLIF(lang, ''), 'en') = ?
              AND created_at IS NOT NULL AND created_at != ''
              AND DATE(created_at, 'localtime') = DATE('now', 'localtime')
            ORDER BY id DESC
            LIMIT 3
            """,
            (active_lang,),
        ).fetchall()

    recent_today_cards = [
        {
            "id": int(r["id"]),
            "word": str(r["term"] or ""),
            "sentence": str(r["sentence"] or ""),
            "translation_pt": str(r["translation"] or ""),
            "definition_en": str(r["definition"] or ""),
            "ipa": str(r["ipa"] or ""),
            "false_friend_warning": detect_false_friend(
                str(r["term"] or ""), str(r["lemma"] or ""), source_lang=active_lang
            )
            or None,
        }
        for r in rows
    ]

    return {
        "status": "ok",
        "daily_cards_done": int(today.get("cards_count") or 0),
        "daily_cards_goal": int(goals.get("daily_cards_goal") or 10),
        "daily_minutes_done": int(today.get("immersion_minutes") or 0),
        "daily_minutes_goal": int(goals.get("daily_minutes_goal") or 15),
        "streak_days": int(goals.get("streak_days") or 0),
        "recent_today_cards": recent_today_cards,
    }


@app.get("/api/extension/quick-lookup", response_model=ExtensionQuickLookupResponse)
async def api_extension_quick_lookup(
    word: str = Query(""),
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang())
    clean_word = " ".join((word or "").strip().split())
    if not clean_word:
        return {
            "word": "",
            "lemma": "",
            "ipa": "",
            "definition": "",
            "term_translation": "",
            "false_friend_warning": None,
            "audio_url": "",
        }

    is_multi = len(clean_word.split()) > 1
    lemma = clean_word if is_multi else await asyncio.to_thread(get_lemma, clean_word, active_lang)
    lookup_query = clean_word if is_multi else (lemma or clean_word)
    false_friend = detect_false_friend(clean_word, lemma, source_lang=active_lang) or None

    (ipa, definition), term_pt = await asyncio.gather(
        fetch_dictionary_info(lookup_query, source_lang=active_lang),
        asyncio.to_thread(translate_to_pt, clean_word, active_lang),
    )
    if (not ipa and not definition) and lookup_query.lower() != clean_word.lower():
        ipa, definition = await fetch_dictionary_info(clean_word, source_lang=active_lang)

    encoded_w = urllib.parse.quote(clean_word)
    lang_voice = get_default_voice_for_lang(active_lang)
    return {
        "word": clean_word,
        "lemma": lemma,
        "ipa": ipa,
        "definition": definition,
        "term_translation": term_pt,
        "false_friend_warning": false_friend,
        "audio_url": f"/api/tts?text={encoded_w}&voice={lang_voice}",
    }


from collections import OrderedDict as _OrderedDict

_QUICK_LOOKUP_WORD_LRU: _OrderedDict[str, dict] = _OrderedDict()
_QUICK_LOOKUP_SENTENCE_LRU: _OrderedDict[str, str] = _OrderedDict()
_QUICK_LOOKUP_LRU_MAX = 512


def _lru_get(cache: _OrderedDict, key: str):
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    return None


def _lru_put(cache: _OrderedDict, key: str, value) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > _QUICK_LOOKUP_LRU_MAX:
        cache.popitem(last=False)


@app.post("/api/extension/quick-lookup", response_model=ExtensionQuickLookupPostResponse)
async def api_extension_quick_lookup_post(
    payload: ExtensionQuickLookupPostRequest,
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(payload.lang or lang or get_active_lang())
    raw_word = " ".join((payload.word or "").replace("’", "'").strip().split())[:120]
    clean_word = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", raw_word, flags=re.UNICODE).strip()
    clean_sentence = " ".join((payload.sentence or "").strip().split())[:1000]

    if not clean_word:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O campo 'word' é obrigatório.",
        )

    norm_word = clean_word.lower()
    known_words = _load_exact_known_words_from_db(lang=active_lang)
    is_known = norm_word in known_words

    word_cache_key = f"{active_lang}::{norm_word}"
    word_cached = _lru_get(_QUICK_LOOKUP_WORD_LRU, word_cache_key)
    sent_key = f"{active_lang}::{clean_sentence.lower()}" if clean_sentence else ""
    sent_cached = _lru_get(_QUICK_LOOKUP_SENTENCE_LRU, sent_key) if sent_key else ""

    async def _resolve_word_info() -> dict:
        if word_cached is not None:
            return word_cached
        is_multi = len(clean_word.split()) > 1
        lemma = clean_word if is_multi else await asyncio.to_thread(get_lemma, clean_word, active_lang)
        lookup_query = clean_word if is_multi else (lemma or clean_word)
        (ipa, definition_en), word_pt = await asyncio.gather(
            fetch_dictionary_info(lookup_query, source_lang=active_lang),
            asyncio.to_thread(translate_to_pt, clean_word, active_lang),
        )
        if (not ipa and not definition_en) and lookup_query.lower() != clean_word.lower():
            ipa, definition_en = await fetch_dictionary_info(clean_word, source_lang=active_lang)
        false_friend = detect_false_friend(clean_word, lemma, source_lang=active_lang) or None
        info = {
            "ipa": ipa or "",
            "definition_en": definition_en or "",
            "word_translation_pt": word_pt or "",
            "false_friend_warning": false_friend,
        }
        _lru_put(_QUICK_LOOKUP_WORD_LRU, word_cache_key, info)
        return info

    async def _resolve_sentence_pt() -> str:
        if not sent_key:
            return ""
        if sent_cached is not None:
            return sent_cached
        if clean_sentence.lower() == norm_word and word_cached is not None:
            return str(word_cached.get("word_translation_pt") or "")
        tr = await asyncio.to_thread(translate_to_pt, clean_sentence, active_lang)
        tr_clean = (tr or "").strip()
        _lru_put(_QUICK_LOOKUP_SENTENCE_LRU, sent_key, tr_clean)
        return tr_clean

    word_info, sentence_pt = await asyncio.gather(
        _resolve_word_info(),
        _resolve_sentence_pt(),
    )

    if sent_key == norm_word and not sentence_pt:
        sentence_pt = str(word_info.get("word_translation_pt") or "")

    return {
        "word": norm_word,
        "is_known": is_known,
        "ipa": str(word_info.get("ipa") or ""),
        "definition_en": str(word_info.get("definition_en") or ""),
        "word_translation_pt": str(word_info.get("word_translation_pt") or ""),
        "sentence_translation_pt": sentence_pt,
        "false_friend_warning": word_info.get("false_friend_warning") or None,
    }


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index():
    index_path = Path(get_resource_path(os.path.join("static", "index.html")))
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="static/index.html não encontrado.")
    return FileResponse(str(index_path))


@app.get("/api/voices")
async def list_voices(lang: Optional[str] = Query(default=None)):
    active_lang = normalize_lang_code(lang or get_active_lang())
    data = await list_voices_for_lang(active_lang)
    return data["voices"]


@app.get("/api/decks", response_model=list[str])
async def list_anki_decks():
    try:
        decks = await asyncio.to_thread(invoke_ankiconnect, "deckNames", {}, 5.0)
        if isinstance(decks, list):
            cleaned = [str(d).strip() for d in decks if str(d).strip()]
            if cleaned:
                return cleaned
    except Exception:
        pass
    return [ANKI_DECK_NAME]


@app.get("/api/anki/check-duplicate", response_model=DuplicateCheckResponse)
async def check_anki_duplicate(
    term: str = Query(..., min_length=1),
    deck: str = Query(ANKI_DECK_NAME),
):
    return await asyncio.to_thread(check_anki_duplicate_sync, term, deck)


@app.post("/api/anki/ensure-models", response_model=EnsureModelsResponse)
async def api_ensure_anki_models():
    try:
        return await asyncio.to_thread(ensure_anki_models)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_502_BAD_GATEWAY:
            return {
                "anki_connected": False,
                "monolingual_model": ANKI_MONOLINGUAL_MODEL_NAME,
                "created": False,
                "exists": False,
                "styled_models": [],
                "detail": str(exc.detail),
            }
        raise


@app.post("/api/anki/sync-styling", response_model=SyncStylingResponse)
async def api_sync_anki_styling():
    try:
        return await asyncio.to_thread(sync_anki_models_styling_sync)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_502_BAD_GATEWAY:
            return {
                "anki_connected": False,
                "updated_models": [],
                "detail": str(exc.detail),
            }
        raise


@app.post("/api/anki/sync-mature", response_model=SyncMatureResponse)
async def sync_mature_anki_words():
    return await asyncio.to_thread(sync_mature_anki_words_sync)


@app.get("/api/anki/leeches", response_model=LeechesListResponse)
async def list_anki_leeches():
    return await asyncio.to_thread(fetch_anki_leeches_sync)


@app.post("/api/anki/update-leech", response_model=UpdateLeechResponse)
async def update_anki_leech(payload: UpdateLeechRequest):
    clean_term = " ".join(payload.term.strip().split())
    clean_sentence = " ".join(payload.new_sentence.strip().split())
    clean_translation = payload.new_translation.strip()
    if not clean_term or not clean_sentence or not clean_translation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Termo, nova frase e nova tradução são obrigatórios.",
        )

    selected_voice = normalize_voice(payload.voice)
    selected_rate = normalize_speech_rate(payload.speech_rate)

    # 1. Generate compound neural audio and upload via storeMediaFile
    audio_base64 = await generate_compound_audio_base64(
        clean_term, clean_sentence, selected_voice, selected_rate
    )
    audio_filename = f"sm_leech_{payload.note_id}_{int(time.time())}.mp3"

    await asyncio.to_thread(
        invoke_ankiconnect,
        "storeMediaFile",
        {"filename": audio_filename, "data": audio_base64},
        15.0,
    )

    # 2. Update existing Shangrila note fields without losing review history
    front_text = format_anki_front_pt(clean_translation)
    back_text = format_anki_back_en(
        term=clean_term,
        sentence=clean_sentence,
    )
    description_html = format_anki_description_html(
        term=clean_term,
        sentence=clean_sentence,
        ipa=payload.ipa,
        definition=payload.definition,
        examples=[],
    )

    await asyncio.to_thread(
        invoke_ankiconnect,
        "updateNoteFields",
        {
            "note": {
                "id": payload.note_id,
                "fields": {
                    "Front": front_text,
                    "Back": back_text,
                    "description": description_html,
                    "Audio": f"[sound:{audio_filename}]",
                },
            }
        },
        15.0,
    )

    # 3. Tag note as leech-refreshed
    await asyncio.to_thread(
        invoke_ankiconnect,
        "addTags",
        {"notes": [payload.note_id], "tags": "leech-refreshed"},
        10.0,
    )

    return {
        "ok": True,
        "note_id": payload.note_id,
        "audio_filename": audio_filename,
        "voice": selected_voice,
        "speech_rate": selected_rate,
    }


# --- Content Ingestion & Text Library ---


@app.post("/api/ingest/url", response_model=TextResponse, status_code=status.HTTP_201_CREATED)
async def ingest_url(payload: UrlIngestRequest):
    safe_url = validate_external_url(payload.url, require_youtube=False)
    try:
        title, content = await asyncio.to_thread(extract_article_from_url, safe_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Erro ao extrair artigo da URL: {exc}",
        ) from exc

    return save_text_record(title=title, source_type="web", content=content)


@app.post("/api/ingest/youtube", response_model=TextResponse, status_code=status.HTTP_201_CREATED)
async def ingest_youtube(payload: UrlIngestRequest):
    safe_url = validate_external_url(payload.url, require_youtube=True)
    active_lang = normalize_lang_code(payload.lang or get_active_lang())
    try:
        meta = await asyncio.to_thread(
            extract_youtube_transcript_with_meta, safe_url, active_lang
        )
        title = meta["title"]
        content = meta["content"]
        video_id = meta["video_id"]
        segments = meta["segments"]
        mismatch = bool(meta.get("transcript_lang_mismatch"))
        actual_lang = str(meta.get("actual_lang") or active_lang)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Erro ao importar transcrição do YouTube: {exc}",
        ) from exc

    dl_title, media_url = await asyncio.to_thread(download_youtube_video_audio, video_id)
    final_title = (
        dl_title
        or (title if title and not title.startswith("YouTube (") else "")
        or (payload.title or "").strip()
        or title
    )
    cleaned_content = clean_subtitle_noise(content)
    cleaned_segments = [
        {
            "text": clean_subtitle_noise(seg["text"]),
            "start": seg["start"],
            "end": seg["end"],
        }
        for seg in segments
        if clean_subtitle_noise(seg["text"])
    ]
    saved = save_text_record(
        title=final_title,
        source_type="youtube",
        content=cleaned_content,
        video_id=video_id,
        segments=cleaned_segments,
        media_url=media_url,
        lang=active_lang,
    )
    saved["transcript_lang_mismatch"] = mismatch
    saved["actual_lang"] = actual_lang
    return saved


_ALLOWED_MEDIA_EXTS = {".mp3", ".wav", ".m4a", ".mp4"}


@app.post("/api/ingest/subtitle", response_model=TextResponse, status_code=status.HTTP_201_CREATED)
async def ingest_subtitle(
    file: UploadFile = File(...),
    media_file: Optional[UploadFile] = File(default=None),
):
    filename = os.path.basename(file.filename or "legenda.srt") or "legenda.srt"
    if not filename.lower().endswith((".srt", ".vtt")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Envie um arquivo de legenda no formato .srt ou .vtt.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O arquivo enviado está vazio.",
        )

    try:
        title, content, segments = parse_subtitle_with_segments(raw_bytes, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    media_url = ""
    if media_file and media_file.filename:
        safe_media_orig = os.path.basename(media_file.filename)
        ext = Path(safe_media_orig).suffix.lower()
        if ext not in _ALLOWED_MEDIA_EXTS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mídia local suportada apenas nos formatos .mp3, .wav, .m4a ou .mp4.",
            )
        media_bytes = await media_file.read()
        if media_bytes:
            media_hash = hashlib.sha256(media_bytes).hexdigest()[:20]
            stored_name = f"media_{media_hash}{ext}"
            stored_path = _safe_resolve_under_dir(get_audio_cache_dir(), stored_name)
            if not stored_path.exists():
                stored_path.write_bytes(media_bytes)
            media_url = f"/api/media/{stored_name}"

    cleaned_content = clean_subtitle_noise(content)
    cleaned_segments = [
        {
            "text": clean_subtitle_noise(seg["text"]),
            "start": seg["start"],
            "end": seg["end"],
        }
        for seg in segments
        if clean_subtitle_noise(seg["text"])
    ]
    return save_text_record(
        title=title,
        source_type="subtitle",
        content=cleaned_content,
        segments=cleaned_segments,
        media_url=media_url,
    )


@app.post("/api/ingest/book", response_model=BookIngestResponse, status_code=status.HTTP_201_CREATED)
async def ingest_book(file: UploadFile = File(...)):
    filename = os.path.basename(file.filename or "livro.epub") or "livro.epub"
    if not filename.lower().endswith((".epub", ".md", ".markdown")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Envie um arquivo no formato .epub ou .md.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O arquivo enviado está vazio.",
        )

    try:
        parsed = await asyncio.to_thread(parse_book_file, raw_bytes, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Não foi possível processar o livro: {exc}",
        ) from exc

    source_hash = parsed["source_hash"]
    chapters = parsed["chapters"]
    chapters_json = json.dumps(chapters, ensure_ascii=False)
    first_content = chapters[0]["content"]

    with get_db_connection() as conn:
        existing = conn.execute(
            """
            SELECT id, title, source_type, content, created_at, source_hash, chapters_json
            FROM texts
            WHERE source_hash = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (source_hash,),
        ).fetchone()

        if existing:
            text_id = existing["id"]
            conn.execute(
                """
                UPDATE texts
                SET title = ?, content = ?, chapters_json = ?
                WHERE id = ?
                """,
                (parsed["title"], first_content, chapters_json, text_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, title, source_type, content, created_at FROM texts WHERE id = ?",
                (text_id,),
            ).fetchone()
        else:
            cursor = conn.execute(
                """
                INSERT INTO texts (title, source_type, content, source_hash, chapters_json)
                VALUES (?, 'book', ?, ?, ?)
                """,
                (parsed["title"], first_content, source_hash, chapters_json),
            )
            conn.commit()
            text_id = cursor.lastrowid
            row = conn.execute(
                "SELECT id, title, source_type, content, created_at FROM texts WHERE id = ?",
                (text_id,),
            ).fetchone()

        sentence_rows = conn.execute(
            "SELECT DISTINCT sentence FROM items WHERE text_id = ?",
            (text_id,),
        ).fetchall()

    mined_sentences = [r["sentence"] for r in sentence_rows if r["sentence"]]
    progress = get_reading_progress_by_hash(source_hash)

    return {
        "id": row["id"],
        "source_hash": source_hash,
        "title": row["title"],
        "source_type": "book",
        "format": parsed["format"],
        "content": first_content,
        "chapters": chapters,
        "total_chapters": len(chapters),
        "created_at": row["created_at"],
        "mined_count": len(mined_sentences),
        "mined_sentences": mined_sentences,
        "progress": progress,
    }


@app.get("/api/reading-progress/{source_hash}", response_model=ReadingProgressResponse)
def get_reading_progress(source_hash: str):
    existing = get_reading_progress_by_hash(source_hash)
    if existing:
        return existing
    return {
        "source_hash": source_hash.strip(),
        "title": "",
        "chapter_index": 0,
        "scroll_position": 0.0,
        "updated_at": None,
        "exists": False,
    }


@app.post("/api/reading-progress", response_model=ReadingProgressResponse)
def save_reading_progress(payload: ReadingProgressUpsert):
    clean_hash = payload.source_hash.strip()
    if not clean_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O campo 'source_hash' é obrigatório.",
        )

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    clean_title = payload.title.strip()[:180]
    chapter_index = max(0, int(payload.chapter_index))
    scroll_position = max(0.0, float(payload.scroll_position))

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO reading_progress (source_hash, title, chapter_index, scroll_position, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_hash) DO UPDATE SET
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE reading_progress.title END,
                chapter_index = excluded.chapter_index,
                scroll_position = excluded.scroll_position,
                updated_at = excluded.updated_at
            """,
            (clean_hash, clean_title, chapter_index, scroll_position, now_iso),
        )
        conn.commit()

    saved = get_reading_progress_by_hash(clean_hash)
    assert saved is not None
    return saved


@app.get("/api/lexical-profile", response_model=LexicalProfileResponse)
async def get_lexical_profile(
    refresh: bool = Query(False),
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang())
    return await asyncio.to_thread(build_lexical_profile_sync, refresh, active_lang)


@app.get("/api/known-words", response_model=KnownWordsListResponse)
@app.get("/api/vocab", response_model=KnownWordsListResponse)
def list_known_words(
    q: str = Query(""),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang())
    clean_q = _normalize_exact_known_word(q)
    with get_db_connection() as conn:
        overall_total = int(
            conn.execute(
                "SELECT COUNT(*) FROM known_vocabulary WHERE COALESCE(NULLIF(lang, ''), 'en') = ?",
                (active_lang,),
            ).fetchone()[0]
            or 0
        )
        if clean_q:
            like_pattern = f"%{clean_q}%"
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM known_vocabulary WHERE COALESCE(NULLIF(lang, ''), 'en') = ? AND word LIKE ?",
                    (active_lang, like_pattern),
                ).fetchone()[0]
                or 0
            )
            rows = conn.execute(
                """
                SELECT id, word, COALESCE(NULLIF(lang, ''), 'en') AS lang,
                       COALESCE(NULLIF(source, ''), 'manual') AS source, created_at
                FROM known_vocabulary
                WHERE COALESCE(NULLIF(lang, ''), 'en') = ? AND word LIKE ?
                ORDER BY (word = ?) DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (active_lang, like_pattern, clean_q, limit, offset),
            ).fetchall()
        else:
            total = overall_total
            rows = conn.execute(
                """
                SELECT id, word, COALESCE(NULLIF(lang, ''), 'en') AS lang,
                       COALESCE(NULLIF(source, ''), 'manual') AS source, created_at
                FROM known_vocabulary
                WHERE COALESCE(NULLIF(lang, ''), 'en') = ?
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (active_lang, limit, offset),
            ).fetchall()

    return {
        "total": total,
        "overall_total": overall_total,
        "lang": active_lang,
        "items": [
            {
                "id": row["id"],
                "word": row["word"],
                "lang": row["lang"] or active_lang,
                "source": row["source"] or "manual",
                "created_at": row["created_at"],
            }
            for row in rows
        ],
    }


_BULK_WORD_TOKEN_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)


def _extract_exact_bulk_words(
    words: Optional[list[str]] = None,
    text: Optional[str] = None,
) -> list[str]:
    normalized_words: list[str] = []
    seen: set[str] = set()

    def _add_raw_token(tok: str) -> None:
        clean = str(tok or "").replace("’", "'").strip().lower()
        clean = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", clean, flags=re.UNICODE).strip("'-")
        if not clean or not any(ch.isalpha() for ch in clean) or any(ch.isdigit() for ch in clean):
            return
        if clean not in seen:
            seen.add(clean)
            normalized_words.append(clean)

    if text and text.strip():
        for match in _BULK_WORD_TOKEN_RE.findall(text):
            _add_raw_token(match)

    if words:
        for raw in words:
            raw_str = str(raw or "").strip()
            if not raw_str:
                continue
            tokens = _BULK_WORD_TOKEN_RE.findall(raw_str)
            if tokens:
                for tok in tokens:
                    _add_raw_token(tok)
            else:
                _add_raw_token(raw_str)

    return normalized_words


@app.post("/api/known-words/bulk", response_model=BulkKnownWordsResponse)
@app.post("/api/words/known/batch", response_model=BulkKnownWordsResponse)
@app.post("/api/vocab/bulk", response_model=BulkKnownWordsResponse)
def add_known_words_bulk(
    payload: BulkKnownWordsRequest,
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(payload.lang or lang or get_active_lang())
    normalized_words = _extract_exact_bulk_words(words=payload.words, text=payload.text)

    if not normalized_words:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nenhuma palavra válida contendo letras foi informada.",
        )

    added_count = 0
    with get_db_connection() as conn:
        for word in normalized_words:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO known_vocabulary (word, lang, source) VALUES (?, ?, 'bulk_selection')",
                (word, active_lang),
            )
            if cursor.rowcount and cursor.rowcount > 0:
                added_count += 1
        conn.commit()
        total_known = int(
            conn.execute(
                "SELECT COUNT(*) FROM known_vocabulary WHERE COALESCE(NULLIF(lang, ''), 'en') = ?",
                (active_lang,),
            ).fetchone()[0]
            or 0
        )

    return {
        "added_count": added_count,
        "words_processed": len(normalized_words),
        "total_known": total_known,
        "lang": active_lang,
        "words": normalized_words,
    }


@app.post("/api/known-words", response_model=KnownWordResponse)
@app.post("/api/words/known", response_model=KnownWordResponse)
@app.post("/api/vocab", response_model=KnownWordResponse)
def add_known_word(
    payload: KnownWordRequest,
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(payload.lang or lang or get_active_lang())
    normalized = _normalize_exact_known_word(payload.word)
    normalized = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", normalized, flags=re.UNICODE).strip("'-").lower()
    if not _is_valid_known_word(normalized):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O campo 'word' deve conter pelo menos um caractere alfabético.",
        )

    with get_db_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO known_vocabulary (word, lang, source) VALUES (?, ?, 'manual')",
            (normalized, active_lang),
        )
        conn.commit()

    return {"word": normalized, "lang": active_lang, "status": "added"}


@app.delete("/api/known-words/{word}", response_model=KnownWordResponse)
@app.delete("/api/vocab/{word}", response_model=KnownWordResponse)
def delete_known_word(
    word: str,
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang())
    normalized = _normalize_exact_known_word(word)
    normalized = re.sub(r"^[^\w'-]+|[^\w'-]+$", "", normalized, flags=re.UNICODE).strip("'-").lower()
    if not _is_valid_known_word(normalized):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe uma palavra válida contendo letras para remover.",
        )

    with get_db_connection() as conn:
        conn.execute(
            "DELETE FROM known_vocabulary WHERE word = ? AND COALESCE(NULLIF(lang, ''), 'en') = ?",
            (normalized, active_lang),
        )
        conn.commit()

    return {"word": normalized, "lang": active_lang, "status": "removed"}


def _get_app_meta_value(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
    if not row or row["value"] is None:
        return default
    return str(row["value"])


def _set_app_meta_value(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO app_meta (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, str(value)),
    )


def _get_app_meta_int(conn: sqlite3.Connection, key: str) -> int:
    raw = _get_app_meta_value(conn, key, "0")
    try:
        return max(0, int(raw))
    except (ValueError, TypeError):
        return 0


def _get_app_meta_dict(conn: sqlite3.Connection, key: str) -> dict:
    raw = _get_app_meta_value(conn, key, "{}")
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


@app.delete("/api/cards/sent/clear")
def clear_sent_cards_history():
    """Remove only local queue records with synced_anki = 1 ('sent').

    NEVER calls AnkiConnect (deleteNotes), NEVER removes known_vocabulary words,
    and NEVER decrements historical stats or daily goals.
    """
    cutoff_prune = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()

    with get_db_connection() as conn:
        sent_rows = conn.execute(
            """
            SELECT
                i.id,
                COALESCE(NULLIF(i.source_type, ''), t.source_type, 'text') AS raw_source,
                CASE
                    WHEN i.created_at IS NOT NULL AND i.created_at != ''
                    THEN DATE(i.created_at, 'localtime')
                    ELSE ''
                END AS created_day,
                CASE
                    WHEN i.sent_at IS NOT NULL AND i.sent_at != ''
                    THEN DATE(i.sent_at, 'localtime')
                    ELSE ''
                END AS sent_day,
                CASE
                    WHEN COALESCE(NULLIF(i.created_at, ''), i.sent_at) IS NOT NULL
                         AND COALESCE(NULLIF(i.created_at, ''), i.sent_at) != ''
                    THEN DATE(COALESCE(NULLIF(i.created_at, ''), i.sent_at), 'localtime')
                    ELSE DATE('now', 'localtime')
                END AS activity_day
            FROM items i
            LEFT JOIN texts t ON t.id = i.text_id
            WHERE i.synced_anki = 1
            """
        ).fetchall()

        cleared_count = len(sent_rows)
        if cleared_count == 0:
            return {"status": "ok", "cleared": 0}

        # Preserve daily_study_log totals before removing sent rows so /api/goals
        # and 14-day consistency history NEVER drop.
        all_created_by_day = conn.execute(
            """
            SELECT DATE(created_at, 'localtime') AS d, COUNT(*) AS cnt
            FROM items
            WHERE created_at IS NOT NULL AND created_at != ''
            GROUP BY d
            """
        ).fetchall()
        for r in all_created_by_day:
            d_str = str(r["d"] or "").strip()
            cnt = int(r["cnt"] or 0)
            if d_str and cnt > 0:
                conn.execute(
                    """
                    INSERT INTO daily_study_log (study_date, immersion_seconds, cards_mined, cards_sent, updated_at)
                    VALUES (?, 0, ?, 0, CURRENT_TIMESTAMP)
                    ON CONFLICT(study_date) DO UPDATE SET
                        cards_mined = MAX(daily_study_log.cards_mined, excluded.cards_mined),
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (d_str, cnt),
                )

        all_sent_by_day = conn.execute(
            """
            SELECT DATE(sent_at, 'localtime') AS d, COUNT(*) AS cnt
            FROM items
            WHERE synced_anki = 1 AND sent_at IS NOT NULL AND sent_at != ''
            GROUP BY d
            """
        ).fetchall()
        for r in all_sent_by_day:
            d_str = str(r["d"] or "").strip()
            cnt = int(r["cnt"] or 0)
            if d_str and cnt > 0:
                conn.execute(
                    """
                    INSERT INTO daily_study_log (study_date, immersion_seconds, cards_mined, cards_sent, updated_at)
                    VALUES (?, 0, 0, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(study_date) DO UPDATE SET
                        cards_sent = MAX(daily_study_log.cards_sent, excluded.cards_sent),
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (d_str, cnt),
                )

        # Preserve cumulative /api/stats offsets (total_created, total_sent, 7-day mined, by_source)
        prev_cleared_total = _get_app_meta_int(conn, "cleared_sent_total")
        prev_by_source = _get_app_meta_dict(conn, "cleared_sent_by_source")
        prev_by_day = _get_app_meta_dict(conn, "cleared_sent_dates")

        for r in sent_rows:
            norm_src = normalize_source_type(r["raw_source"])
            prev_by_source[norm_src] = int(prev_by_source.get(norm_src, 0) or 0) + 1
            act_day = str(r["activity_day"] or "").strip()
            if act_day:
                prev_by_day[act_day] = int(prev_by_day.get(act_day, 0) or 0) + 1

        # Prune date buckets older than 30 days to keep app_meta compact
        pruned_by_day = {
            k: int(v)
            for k, v in prev_by_day.items()
            if isinstance(k, str) and k >= cutoff_prune and int(v or 0) > 0
        }

        _set_app_meta_value(conn, "cleared_sent_total", str(prev_cleared_total + cleared_count))
        _set_app_meta_value(
            conn, "cleared_sent_by_source", json.dumps(prev_by_source, ensure_ascii=False)
        )
        _set_app_meta_value(
            conn, "cleared_sent_dates", json.dumps(pruned_by_day, ensure_ascii=False)
        )

        # Delete ONLY local queue items with synced_anki = 1 ('sent')
        conn.execute("DELETE FROM items WHERE synced_anki = 1")
        conn.commit()

    return {"status": "ok", "cleared": cleared_count}


@app.get("/api/stats", response_model=StatsResponse)
def get_study_stats(lang: Optional[str] = Query(default=None)):
    active_lang = normalize_lang_code(lang or get_active_lang())
    cutoff_7d = (datetime.date.today() - datetime.timedelta(days=6)).isoformat()
    with get_db_connection() as conn:
        totals = conn.execute(
            """
            SELECT
                COUNT(*) AS total_created,
                SUM(CASE WHEN synced_anki = 1 THEN 1 ELSE 0 END) AS total_sent,
                SUM(CASE WHEN synced_anki = 0 THEN 1 ELSE 0 END) AS total_pending,
                SUM(
                    CASE
                        WHEN COALESCE(NULLIF(created_at, ''), sent_at) >= datetime('now', '-7 days')
                        THEN 1 ELSE 0
                    END
                ) AS mined_last_7_days
            FROM items
            WHERE COALESCE(NULLIF(lang, ''), 'en') = ?
            """,
            (active_lang,),
        ).fetchone()

        source_rows = conn.execute(
            """
            SELECT
                COALESCE(NULLIF(i.source_type, ''), t.source_type, 'text') AS raw_source,
                COUNT(*) AS cnt
            FROM items i
            LEFT JOIN texts t ON t.id = i.text_id
            WHERE COALESCE(NULLIF(i.lang, ''), 'en') = ?
            GROUP BY raw_source
            """,
            (active_lang,),
        ).fetchall()

        cleared_total = _get_app_meta_int(conn, "cleared_sent_total") if active_lang == "en" else 0
        cleared_by_source = _get_app_meta_dict(conn, "cleared_sent_by_source") if active_lang == "en" else {}
        cleared_by_day = _get_app_meta_dict(conn, "cleared_sent_dates") if active_lang == "en" else {}

    by_source = {
        "web": 0,
        "youtube": 0,
        "subtitle": 0,
        "book": 0,
        "extension": 0,
        "text": 0,
    }
    for row in source_rows:
        norm = normalize_source_type(row["raw_source"])
        by_source[norm] = by_source.get(norm, 0) + int(row["cnt"] or 0)
    for raw_k, raw_v in cleared_by_source.items():
        norm = normalize_source_type(str(raw_k))
        by_source[norm] = by_source.get(norm, 0) + int(raw_v or 0)

    cleared_7d = sum(
        int(cnt or 0)
        for day_str, cnt in cleared_by_day.items()
        if isinstance(day_str, str) and day_str >= cutoff_7d
    )

    return {
        "total_created": int(totals["total_created"] or 0) + cleared_total,
        "total_sent": int(totals["total_sent"] or 0) + cleared_total,
        "total_pending": int(totals["total_pending"] or 0),
        "mined_last_7_days": int(totals["mined_last_7_days"] or 0) + cleared_7d,
        "by_source": by_source,
    }


@app.post("/api/texts", response_model=TextResponse, status_code=status.HTTP_201_CREATED)
def create_manual_text(payload: TextCreate):
    source_type = normalize_source_type(payload.source_type)
    active_lang = normalize_lang_code(payload.lang or get_active_lang())
    return save_text_record(
        title=payload.title,
        source_type=source_type,
        content=payload.content,
        lang=active_lang,
    )


@app.get("/api/texts", response_model=list[TextResponse])
@app.get("/api/library", response_model=list[TextResponse])
def list_texts(lang: Optional[str] = Query(default=None)):
    active_lang = normalize_lang_code(lang or get_active_lang())
    known_words = _load_exact_known_words_from_db(lang=active_lang)
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.id, t.title, t.source_type, t.content, t.created_at,
                   COALESCE(t.status, 'active') AS status,
                   COALESCE(t.collection_tag, '') AS collection_tag,
                   COALESCE(t.last_opened_at, '') AS last_opened_at,
                   COALESCE(t.last_scroll_index, 0) AS last_scroll_index,
                   COALESCE(NULLIF(t.lang, ''), 'en') AS lang,
                   COUNT(i.id) AS mined_count
            FROM texts t
            LEFT JOIN items i ON i.text_id = t.id
            WHERE COALESCE(NULLIF(t.lang, ''), 'en') = ?
            GROUP BY t.id
            ORDER BY t.id DESC
            """,
            (active_lang,),
        ).fetchall()

    results = []
    for row in rows:
        content_str = str(row["content"] or "")
        metrics = _analyze_text_difficulty_metrics(content_str, known_words)
        results.append(
            {
                "id": row["id"],
                "title": row["title"],
                "source_type": row["source_type"],
                "content": row["content"],
                "created_at": row["created_at"],
                "mined_count": row["mined_count"],
                "mined_sentences": [],
                "status": str(row["status"] or "active"),
                "collection_tag": str(row["collection_tag"] or ""),
                "last_opened_at": str(row["last_opened_at"] or ""),
                "last_scroll_index": int(row["last_scroll_index"] or 0),
                "comprehension_pct": float(metrics.get("comprehension_pct") or 0.0),
                "i_plus_1_count": int(metrics.get("i_plus_1_count") or 0),
                "total_words": int(metrics.get("total_words") or 0),
                "lang": str(row["lang"] or active_lang),
            }
        )
    return results


@app.get("/api/texts/{text_id}", response_model=TextResponse)
@app.get("/api/library/item/{text_id}", response_model=TextResponse)
def get_text_detail(text_id: int):
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT id, title, source_type, content, created_at, source_hash,
                   chapters_json, video_id, segments_json, media_url,
                   COALESCE(status, 'active') AS status,
                   COALESCE(collection_tag, '') AS collection_tag,
                   COALESCE(last_opened_at, '') AS last_opened_at,
                   COALESCE(last_scroll_index, 0) AS last_scroll_index
            FROM texts
            WHERE id = ?
            """,
            (text_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Texto não encontrado.")

        conn.execute(
            "UPDATE texts SET last_opened_at = ? WHERE id = ?",
            (now_iso, text_id),
        )
        conn.commit()

        sentence_rows = conn.execute(
            """
            SELECT DISTINCT sentence
            FROM items
            WHERE text_id = ?
            """,
            (text_id,),
        ).fetchall()

    content_str = str(row["content"] or "")
    known_words = _load_exact_known_words_from_db()
    metrics = _analyze_text_difficulty_metrics(content_str, known_words)
    mined_sentences = [r["sentence"] for r in sentence_rows if r["sentence"]]
    source_hash = (row["source_hash"] or "").strip()
    chapters = parse_chapters_json(row["chapters_json"])
    progress = get_reading_progress_by_hash(source_hash) if source_hash else None
    segments = parse_segments_json(row["segments_json"])

    return {
        "id": row["id"],
        "title": row["title"],
        "source_type": row["source_type"],
        "content": row["content"],
        "created_at": row["created_at"],
        "mined_count": len(mined_sentences),
        "mined_sentences": mined_sentences,
        "source_hash": source_hash,
        "chapters": chapters,
        "progress": progress,
        "video_id": row["video_id"] or "",
        "segments": segments,
        "media_url": row["media_url"] or "",
        "status": str(row["status"] or "active"),
        "collection_tag": str(row["collection_tag"] or ""),
        "last_opened_at": now_iso,
        "last_scroll_index": int(row["last_scroll_index"] or 0),
        "comprehension_pct": float(metrics.get("comprehension_pct") or 0.0),
        "i_plus_1_count": int(metrics.get("i_plus_1_count") or 0),
        "total_words": int(metrics.get("total_words") or 0),
    }


@app.put("/api/texts/{text_id}", response_model=TextResponse)
def update_text(text_id: int, payload: TextUpdate):
    with get_db_connection() as conn:
        existing = conn.execute(
            "SELECT id, title, source_type, content, created_at FROM texts WHERE id = ?",
            (text_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Texto não encontrado.")

        title = payload.title.strip() if payload.title is not None else existing["title"]
        content = payload.content.strip() if payload.content is not None else existing["content"]
        if not content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="O conteúdo do texto não pode ficar vazio.",
            )

        conn.execute(
            "UPDATE texts SET title = ?, content = ? WHERE id = ?",
            (title, content, text_id),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT id, title, source_type, content, created_at FROM texts WHERE id = ?",
            (text_id,),
        ).fetchone()
        sentence_rows = conn.execute(
            "SELECT DISTINCT sentence FROM items WHERE text_id = ?",
            (text_id,),
        ).fetchall()

    mined_sentences = [r["sentence"] for r in sentence_rows if r["sentence"]]
    return {
        "id": updated["id"],
        "title": updated["title"],
        "source_type": updated["source_type"],
        "content": updated["content"],
        "created_at": updated["created_at"],
        "mined_count": len(mined_sentences),
        "mined_sentences": mined_sentences,
    }


@app.delete("/api/texts/{text_id}")
def delete_text(text_id: int):
    with get_db_connection() as conn:
        deleted, resolved_id, deleted_files = _delete_text_and_files(conn, text_id)
        conn.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Texto não encontrado.")
    return {"ok": True, "deleted_id": resolved_id, "deleted_files": deleted_files}


# --- Linguistic Lookup & Audio ---


@app.get("/api/lookup", response_model=LookupResponse)
async def lookup_context(
    term: str = Query(..., min_length=1),
    sentence: str = Query(""),
    lang: Optional[str] = Query(default=None),
):
    if not term.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O parâmetro 'term' não pode ficar vazio.",
        )
    active_lang = normalize_lang_code(lang or get_active_lang())
    return await lookup_term_context(term, sentence, source_lang=active_lang)


@app.post("/api/translate-snippet", response_model=TranslateSnippetResponse)
async def translate_snippet(
    payload: TranslateSnippetRequest,
    lang: Optional[str] = Query(default=None),
):
    clean_text = " ".join(payload.text.strip().split())
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O campo 'text' não pode ficar vazio.",
        )
    active_lang = normalize_lang_code(payload.lang or lang or get_active_lang())
    translated = await asyncio.to_thread(translate_to_pt, clean_text, active_lang)
    return {"translation": translated}


@app.post("/api/detect-language", response_model=DetectLanguageResponse)
def api_detect_language(payload: DetectLanguageRequest):
    return detect_language(payload.text)


@app.get("/api/settings")
def api_get_settings():
    return get_all_settings_payload()


@app.post("/api/settings")
@app.put("/api/settings")
def api_update_settings(payload: SettingsUpdateRequest):
    deck_to_ensure: Optional[str] = None
    if payload.target_lang is not None and payload.target_lang.strip():
        new_lang = normalize_lang_code(payload.target_lang)
        set_setting("target_lang", new_lang)
        _ANKI_LEXICAL_CACHE["expires_at"] = 0.0
        _ANKI_LEXICAL_CACHE["lang"] = ""
        deck_to_ensure = get_deck_for_lang(new_lang)

    if payload.anki_url is not None and payload.anki_url.strip():
        clean_url = payload.anki_url.strip().rstrip("/")
        if not clean_url.startswith(("http://", "https://")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="anki_url deve iniciar com http:// ou https://",
            )
        set_setting("anki_url", clean_url)

    if payload.onboarding_completed is not None:
        set_setting("onboarding_completed", "1" if payload.onboarding_completed else "0")

    if payload.card_direction is not None:
        set_setting("card_direction", normalize_card_direction(payload.card_direction))

    if payload.auto_card_tier is not None:
        set_setting("auto_card_tier", "1" if payload.auto_card_tier else "0")

    if payload.quick_review_mode is not None:
        set_setting("quick_review_mode", "1" if payload.quick_review_mode else "0")

    if payload.lang_decks is not None:
        current_map = get_lang_decks_map()
        for k, v in payload.lang_decks.items():
            clean_k = normalize_lang_code(str(k))
            clean_v = str(v or "").strip()
            if clean_k and clean_v:
                current_map[clean_k] = clean_v
        set_setting("lang_decks", json.dumps(current_map, ensure_ascii=False))
        if deck_to_ensure is None:
            deck_to_ensure = get_deck_for_lang(get_active_lang())

    if deck_to_ensure:
        try:
            invoke_ankiconnect("createDeck", {"deck": deck_to_ensure}, timeout=2.0)
        except Exception:
            pass

    return get_all_settings_payload()


@app.post("/api/tts/read-along", response_model=ReadAlongResponse)
async def create_read_along_tts(payload: ReadAlongRequest):
    return await generate_read_along_tts(
        text=payload.text,
        voice=payload.voice,
        rate=payload.rate,
        sentences=payload.sentences,
    )


@app.get("/api/tts/read-along-audio/{audio_hash}")
def serve_read_along_audio(audio_hash: str):
    clean_hash = os.path.basename(audio_hash or "")
    if clean_hash != (audio_hash or "") or not re.fullmatch(r"[a-f0-9]{8,64}", clean_hash):
        raise HTTPException(status_code=400, detail="Hash de áudio inválido.")
    raw_mp3_path = get_read_along_audio_path(clean_hash)
    mp3_path = _safe_resolve_under_dir(get_audio_cache_dir(), os.path.basename(raw_mp3_path.name))
    if not mp3_path.exists():
        raise HTTPException(status_code=404, detail="Áudio de leitura guiada não encontrado.")
    return FileResponse(str(mp3_path), media_type="audio/mpeg")


@app.get("/api/media/{media_filename}")
def serve_paired_media(media_filename: str):
    clean_name = os.path.basename(media_filename or "")
    if clean_name != (media_filename or "") or not re.fullmatch(
        r"media_[a-f0-9]{8,40}\.(?:mp3|wav|m4a|mp4)", clean_name
    ):
        raise HTTPException(status_code=400, detail="Nome de mídia inválido.")
    media_path = _safe_resolve_under_dir(get_audio_cache_dir(), clean_name)
    if not media_path.exists():
        raise HTTPException(status_code=404, detail="Arquivo de mídia não encontrado.")
    guessed_type, _ = mimetypes.guess_type(str(media_path))
    return FileResponse(str(media_path), media_type=guessed_type or "application/octet-stream")


@app.get("/api/tts")
async def preview_tts(
    text: str = Query(..., min_length=1),
    voice: str = Query(""),
    rate: str = Query(DEFAULT_SPEECH_RATE),
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang()) if lang else ""
    eff_lang = active_lang or get_active_lang()
    safe_voice = normalize_voice(voice, lang=eff_lang)
    audio_bytes = await synthesize_mp3_bytes(text, safe_voice, rate, lang=eff_lang)
    return Response(content=audio_bytes, media_type="audio/mpeg")


@app.get("/api/preview-compound-audio")
async def preview_compound_audio(
    term: str = Query(..., min_length=1),
    sentence: str = Query(..., min_length=1),
    voice: str = Query(""),
    rate: str = Query(DEFAULT_SPEECH_RATE),
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang()) if lang else get_active_lang()
    safe_voice = normalize_voice(voice, lang=active_lang)
    audio_bytes = await generate_compound_audio_bytes(term, sentence, safe_voice, rate, lang=active_lang)
    return Response(content=audio_bytes, media_type="audio/mpeg")


@app.get("/api/items/{item_id}/preview-audio")
async def preview_item_audio(
    item_id: int,
    voice: Optional[str] = Query(default=None),
    rate: Optional[str] = Query(default=None),
):
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT term, sentence, voice, speech_rate, custom_audio_file, lang FROM items WHERE id = ?",
            (item_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Item não encontrado.")

    custom_audio_name = str(row["custom_audio_file"] or "").strip()
    if custom_audio_name and _MUSIC_CLIP_FILE_RE.fullmatch(custom_audio_name):
        try:
            clip_path = _safe_resolve_under_dir(get_music_cache_dir(), custom_audio_name)
            if clip_path.exists() and clip_path.stat().st_size > 0:
                return FileResponse(str(clip_path), media_type="audio/mpeg")
        except Exception:
            pass

    item_lang = normalize_lang_code(row["lang"] if "lang" in row.keys() and row["lang"] else get_active_lang())
    selected_voice = normalize_voice(voice or row["voice"], lang=item_lang)
    selected_rate = normalize_speech_rate(rate or row["speech_rate"])
    audio_bytes = await generate_compound_audio_bytes(
        row["term"], row["sentence"], selected_voice, selected_rate, lang=item_lang
    )
    return Response(content=audio_bytes, media_type="audio/mpeg")


# --- Items CRUD & Anki Sync ---


@app.get("/api/items", response_model=list[ItemResponse])
@app.get("/api/cards", response_model=list[ItemResponse])
def list_items(lang: Optional[str] = Query(default=None)):
    active_lang = normalize_lang_code(lang or get_active_lang())
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, created_at,
                   synced_anki, target_deck, sent_at, custom_audio_file,
                   COALESCE(NULLIF(lang, ''), 'en') AS lang
            FROM items
            WHERE COALESCE(NULLIF(lang, ''), 'en') = ?
            ORDER BY id DESC
            """,
            (active_lang,),
        ).fetchall()
    return [row_to_item(row) for row in rows]


@app.post("/api/items", response_model=ItemResponse, status_code=status.HTTP_201_CREATED)
async def create_item(payload: ItemCreate):
    active_lang = normalize_lang_code(payload.lang or get_active_lang())
    term = " ".join(payload.term.strip().split())
    sentence = payload.sentence.strip()
    translation = payload.translation.strip()
    ipa = payload.ipa.strip()
    definition = payload.definition.strip()
    voice = normalize_voice(payload.voice, lang=active_lang)
    speech_rate = normalize_speech_rate(payload.speech_rate)
    card_mode = normalize_card_mode(payload.card_mode)
    card_direction = normalize_card_direction(
        payload.card_direction or get_setting("card_direction", DEFAULT_CARD_DIRECTION)
    )
    examples_json = dump_examples_json(payload.examples)

    if not term or not sentence:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Os campos 'term' e 'sentence' não podem ficar vazios.",
        )

    lemma = (
        payload.lemma.strip()
        if payload.lemma and payload.lemma.strip()
        else (term if len(term.split()) > 1 else await asyncio.to_thread(get_lemma, term, active_lang))
    )

    with get_db_connection() as conn:
        resolved_source = payload.source_type
        if not resolved_source and payload.text_id is not None:
            text_row = conn.execute(
                "SELECT source_type FROM texts WHERE id = ?",
                (payload.text_id,),
            ).fetchone()
            if text_row:
                resolved_source = text_row["source_type"]
        source_type = normalize_source_type(resolved_source)

        custom_audio_file = os.path.basename((payload.custom_audio_file or "").strip())
        if custom_audio_file and not _MUSIC_CLIP_FILE_RE.fullmatch(custom_audio_file):
            custom_audio_file = ""

        card_direction = normalize_card_direction(
            payload.card_direction or get_setting("card_direction", DEFAULT_CARD_DIRECTION)
        )
        cursor = conn.execute(
            """
            INSERT INTO items (
                text_id, term, lemma, sentence, translation, ipa, definition,
                examples_json, voice, speech_rate, source_type, card_mode, card_direction, created_at,
                synced_anki, target_deck, custom_audio_file, lang
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 0, '', ?, ?)
            """,
            (
                payload.text_id,
                term,
                lemma,
                sentence,
                translation,
                ipa,
                definition,
                examples_json,
                voice,
                speech_rate,
                source_type,
                card_mode,
                card_direction,
                custom_audio_file,
                active_lang,
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, card_direction, created_at,
                   synced_anki, target_deck, sent_at, custom_audio_file,
                   COALESCE(NULLIF(lang, ''), 'en') AS lang
            FROM items
            WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()

    _record_daily_card_activity(created_delta=1)

    target_deck = (
        payload.deck_name.strip()
        if payload.deck_name and payload.deck_name.strip() and payload.deck_name.strip() != ANKI_DECK_NAME
        else get_deck_for_lang(active_lang)
    )
    dup = await asyncio.to_thread(
        check_anki_duplicate_sync, term, target_deck, lemma
    )
    warning = (
        f"Possível duplicata encontrada no baralho '{target_deck}' ({dup['count']} nota(s))."
        if dup["exists"]
        else None
    )
    return row_to_item(
        row,
        duplicate_in_anki=dup["exists"],
        duplicate_count=dup["count"],
        duplicate_warning=warning,
    )


async def _update_item_record(item_id: int, payload: ItemUpdate) -> dict:
    with get_db_connection() as conn:
        existing = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, card_direction, created_at,
                   synced_anki, target_deck, sent_at
            FROM items
            WHERE id = ?
            """,
            (item_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Item não encontrado.")

        text_id = payload.text_id if payload.text_id is not None else existing["text_id"]
        term = (
            " ".join(payload.term.strip().split())
            if payload.term is not None
            else existing["term"]
        )
        if payload.lemma is not None:
            lemma = payload.lemma.strip()
        elif payload.term is not None:
            lemma = (
                term
                if len(term.split()) > 1
                else await asyncio.to_thread(get_lemma, term)
            )
        else:
            lemma = existing["lemma"] or ""

        sentence = (
            payload.sentence.strip()
            if payload.sentence is not None
            else existing["sentence"]
        )
        translation = (
            payload.translation.strip()
            if payload.translation is not None
            else existing["translation"]
        )
        ipa = payload.ipa.strip() if payload.ipa is not None else (existing["ipa"] or "")
        definition = (
            payload.definition.strip()
            if payload.definition is not None
            else (existing["definition"] or "")
        )
        if payload.examples is not None:
            examples_json = dump_examples_json(payload.examples)
        elif payload.examples_json is not None:
            parsed_examples = parse_examples_json(payload.examples_json)
            examples_json = json.dumps(parsed_examples, ensure_ascii=False)
        else:
            examples_json = existing["examples_json"]
        voice = (
            normalize_voice(payload.voice)
            if payload.voice is not None
            else normalize_voice(existing["voice"])
        )
        speech_rate = (
            normalize_speech_rate(payload.speech_rate)
            if payload.speech_rate is not None
            else normalize_speech_rate(existing["speech_rate"])
        )
        source_type = (
            normalize_source_type(payload.source_type)
            if payload.source_type is not None
            else normalize_source_type(existing["source_type"])
        )
        card_mode = (
            normalize_card_mode(payload.card_mode)
            if payload.card_mode is not None
            else normalize_card_mode(existing["card_mode"])
        )
        card_direction = (
            normalize_card_direction(payload.card_direction)
            if payload.card_direction is not None
            else normalize_card_direction(
                existing["card_direction"] if "card_direction" in existing.keys() else DEFAULT_CARD_DIRECTION
            )
        )
        synced_anki = (
            int(payload.synced_anki)
            if payload.synced_anki is not None
            else int(existing["synced_anki"])
        )
        target_deck = (
            payload.target_deck.strip()
            if payload.target_deck is not None
            else (existing["target_deck"] or "")
        )
        sent_at = None if payload.synced_anki is False else existing["sent_at"]

        if not term or not sentence:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Os campos 'term' e 'sentence' não podem ficar vazios.",
            )

        conn.execute(
            """
            UPDATE items
            SET text_id = ?, term = ?, lemma = ?, sentence = ?, translation = ?,
                ipa = ?, definition = ?, examples_json = ?, voice = ?,
                speech_rate = ?, source_type = ?, card_mode = ?, card_direction = ?, synced_anki = ?,
                target_deck = ?, sent_at = ?
            WHERE id = ?
            """,
            (
                text_id,
                term,
                lemma,
                sentence,
                translation,
                ipa,
                definition,
                examples_json,
                voice,
                speech_rate,
                source_type,
                card_mode,
                card_direction,
                synced_anki,
                target_deck,
                sent_at,
                item_id,
            ),
        )
        conn.commit()
        updated = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, card_direction, created_at,
                   synced_anki, target_deck, sent_at, custom_audio_file,
                   COALESCE(NULLIF(lang, ''), 'en') AS lang
            FROM items
            WHERE id = ?
            """,
            (item_id,),
        ).fetchone()
    return row_to_item(updated)


@app.put("/api/items/{item_id}", response_model=ItemResponse)
async def update_item(item_id: int, payload: ItemUpdate):
    return await _update_item_record(item_id, payload)


@app.patch("/api/items/{item_id}", response_model=ItemResponse)
async def patch_item(item_id: int, payload: ItemUpdate):
    return await _update_item_record(item_id, payload)


@app.delete("/api/items/{item_id}")
def delete_item(item_id: int):
    with get_db_connection() as conn:
        cursor = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Item não encontrado.")
    return {"ok": True, "deleted_id": item_id}


@app.post("/api/items/send-batch", response_model=BatchSyncResponse)
async def send_batch_to_anki(
    payload: Optional[SendAnkiRequest] = Body(default=None),
    lang: Optional[str] = Query(default=None),
):
    active_lang = normalize_lang_code(lang or get_active_lang())
    explicit_deck = (
        payload.deck_name.strip()
        if payload and payload.deck_name and payload.deck_name.strip()
        else None
    )
    override_voice = payload.voice if payload and payload.voice else None
    override_rate = payload.rate if payload and payload.rate else None

    with get_db_connection() as conn:
        pending_rows = conn.execute(
            """
            SELECT id, term, voice, speech_rate, COALESCE(NULLIF(lang, ''), 'en') AS lang
            FROM items
            WHERE synced_anki = 0 AND COALESCE(NULLIF(lang, ''), 'en') = ?
            ORDER BY id ASC
            """,
            (active_lang,),
        ).fetchall()

    sent_count = 0
    errors: list[dict] = []

    for row in pending_rows:
        try:
            row_lang = normalize_lang_code(row["lang"])
            target_deck = explicit_deck or get_deck_for_lang(row_lang)
            card_voice = normalize_voice(row["voice"] or override_voice, lang=row_lang)
            card_rate = normalize_speech_rate(row["speech_rate"] or override_rate)
            await _send_single_item_to_anki(row["id"], target_deck, card_voice, card_rate)
            sent_count += 1
        except HTTPException as exc:
            errors.append(
                {"id": row["id"], "term": row["term"], "error": str(exc.detail)}
            )
        except Exception as exc:
            errors.append(
                {"id": row["id"], "term": row["term"], "error": str(exc)}
            )

    return {
        "sent_count": sent_count,
        "total_pending": len(pending_rows),
        "errors": errors,
    }


@app.post("/api/items/{item_id}/send-anki", response_model=AnkiSyncResponse)
async def send_item_to_anki(
    item_id: int,
    payload: Optional[SendAnkiRequest] = Body(default=None),
):
    deck_name = (
        payload.deck_name.strip()
        if payload and payload.deck_name and payload.deck_name.strip()
        else None
    )
    voice = payload.voice if payload and payload.voice else None
    rate = payload.rate if payload and payload.rate else None
    card_direction = payload.card_direction if payload and payload.card_direction else None
    return await _send_single_item_to_anki(item_id, deck_name, voice, rate, card_direction=card_direction)


# --- Browser Extension Clipper Integration ---


def resolve_extension_dir() -> Path:
    candidates = [
        Path(get_resource_path("extension")),
        BASE_DIR / "extension",
        Path(sys.executable).resolve().parent / "extension",
        Path(sys.executable).resolve().parent / "_internal" / "extension",
        Path.cwd() / "extension",
    ]
    for cand in candidates:
        try:
            resolved = cand.resolve()
            if resolved.is_dir() and (resolved / "manifest.json").is_file():
                return resolved
        except Exception:
            continue
    allowed_bases = _get_allowed_app_base_dirs()
    for cand in candidates:
        try:
            resolved = cand.resolve()
            if resolved.is_dir() and any(resolved.is_relative_to(b) for b in allowed_bases):
                return resolved
        except Exception:
            continue
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Pasta 'extension/' não encontrada no diretório do Sentence Miner.",
    )


@app.get("/api/extension/health")
def extension_health():
    settings = get_all_settings_payload()
    return {
        "status": "ok",
        "app": "Sentence Miner",
        "models": [ANKI_MODEL_NAME, ANKI_MONOLINGUAL_MODEL_NAME],
        "target_lang": settings["target_lang"],
        "active_deck": settings["active_deck"],
    }


@app.get("/api/extension/state")
def extension_state():
    settings = get_all_settings_payload()
    known_words = sorted(_load_exact_known_words_from_db(settings["target_lang"]))
    tier_info = compute_auto_tier_info(
        len(known_words),
        auto_enabled=settings.get("auto_card_tier", True),
    )
    return {
        "status": "ok",
        "app": "Sentence Miner",
        "target_lang": settings["target_lang"],
        "active_deck": settings["active_deck"],
        "anki_url": settings["anki_url"],
        "onboarding_completed": settings["onboarding_completed"],
        "lang_decks": settings["lang_decks"],
        "card_direction": settings["card_direction"],
        "auto_card_tier": settings.get("auto_card_tier", True),
        "quick_review_mode": settings.get("quick_review_mode", False),
        "known_count": tier_info["known_count"],
        "auto_tier": tier_info["auto_tier"],
        "suggested_card_mode": tier_info["suggested_card_mode"],
        "false_friends": get_false_friends_map(settings["target_lang"]),
        "known_words": known_words,
        "models": [ANKI_MODEL_NAME, ANKI_MONOLINGUAL_MODEL_NAME],
    }


@app.post(
    "/api/extension/open-folder",
    response_model=ExtensionFolderResponse,
    dependencies=[Depends(_require_local_ui_origin)],
)
@app.post(
    "/api/system/open-extension-folder",
    response_model=ExtensionFolderResponse,
    dependencies=[Depends(_require_local_ui_origin)],
)
def open_extension_folder():
    ext_dir = resolve_extension_dir()
    allowed_bases = _get_allowed_app_base_dirs()
    if not any(ext_dir.is_relative_to(b) for b in allowed_bases):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Diretório da extensão fora do diretório base permitido.",
        )
    opened = False
    try:
        if hasattr(os, "startfile"):
            os.startfile(str(ext_dir))  # type: ignore[attr-defined]
            opened = True
    except Exception:
        opened = False
    return {
        "ok": True,
        "path": str(ext_dir),
        "opened": opened,
    }


@app.post("/api/extension/capture", response_model=ExtensionCaptureResponse)
async def extension_capture(payload: ExtensionCaptureRequest):
    clean_term = " ".join(payload.term.strip().split())
    clean_sentence = " ".join(payload.sentence.strip().split())
    if not clean_term or not clean_sentence:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Os campos 'term' e 'sentence' são obrigatórios.",
        )

    active_lang = normalize_lang_code(payload.lang or get_active_lang())
    card_mode = normalize_card_mode(payload.card_mode)
    card_direction = normalize_card_direction(
        payload.card_direction or get_setting("card_direction", DEFAULT_CARD_DIRECTION)
    )
    selected_voice = normalize_voice(payload.voice, lang=active_lang)
    selected_rate = normalize_speech_rate(payload.speech_rate)
    clean_deck = (payload.deck_name or "").strip() or get_deck_for_lang(active_lang)
    translation_override = (payload.translation_override or "").strip()

    # a) Run full linguistic enrichment pipeline (lemma, IPA, dictionaryapi.dev, PT translation, example)
    lemma = clean_term
    ipa = ""
    definition = ""
    translation = translation_override
    examples_list: list[dict] = []

    try:
        lookup_data = await lookup_term_context(
            clean_term,
            clean_sentence,
            skip_translation=bool(translation_override),
            source_lang=active_lang,
        )
        lemma = (lookup_data.get("lemma") or clean_term).strip()
        ipa = (lookup_data.get("ipa") or "").strip()
        definition = (lookup_data.get("definition") or "").strip()
        if not translation:
            translation = (
                (lookup_data.get("sentence_translation") or "").strip()
                or (lookup_data.get("term_translation") or "").strip()
            )
        raw_examples = lookup_data.get("examples") or []
        for ex in raw_examples:
            if not isinstance(ex, dict):
                continue
            en_text = str(ex.get("en", "")).strip()
            if not en_text or en_text.lower() == clean_sentence.lower():
                continue
            examples_list.append(
                {
                    "en": en_text,
                    "pt": str(ex.get("pt", "")).strip(),
                }
            )
            if len(examples_list) >= 1:
                break
    except Exception:
        lemma = (
            clean_term
            if len(clean_term.split()) > 1
            else await asyncio.to_thread(get_lemma, clean_term, active_lang)
        )

    if not translation:
        try:
            translation = await asyncio.to_thread(translate_to_pt, clean_sentence, active_lang)
        except Exception:
            translation = ""

    examples_json = json.dumps(examples_list, ensure_ascii=False)

    # b) Persist item into Pending queue in vocab.db with source_type = 'extension'
    with get_db_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO items (
                text_id, term, lemma, sentence, translation, ipa, definition,
                examples_json, voice, speech_rate, source_type, card_mode, card_direction, created_at,
                synced_anki, target_deck, lang
            )
            VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'extension', ?, ?, CURRENT_TIMESTAMP, 0, '', ?)
            """,
            (
                clean_term,
                lemma,
                clean_sentence,
                translation,
                ipa,
                definition,
                examples_json,
                selected_voice,
                selected_rate,
                card_mode,
                card_direction,
                active_lang,
            ),
        )
        conn.commit()
        item_id = int(cursor.lastrowid)

    _record_daily_card_activity(created_delta=1)

    # c) Optionally synthesize neural audio & send directly to AnkiConnect
    sent_to_anki = False
    anki_model: Optional[str] = None
    anki_note_id: Optional[int] = None
    warning: Optional[str] = None

    if payload.send_immediately:
        try:
            sync_res = await _send_single_item_to_anki(
                item_id=item_id,
                deck_name=clean_deck,
                voice=selected_voice,
                rate=selected_rate,
            )
            sent_to_anki = True
            anki_model = str(sync_res.get("model") or "")
            anki_note_id = int(sync_res.get("anki_note_id") or 0)
            if sync_res.get("item") and sync_res["item"].get("translation"):
                translation = sync_res["item"]["translation"]
        except HTTPException as exc:
            warning = f"Card salvo na fila de Pendentes, mas o envio direto ao Anki falhou: {exc.detail}"
        except Exception as exc:
            warning = f"Card salvo na fila de Pendentes, mas o envio direto ao Anki falhou: {exc}"

    return {
        "status": "ok",
        "id": item_id,
        "term": clean_term,
        "translation": translation,
        "definition": definition,
        "card_mode": card_mode,
        "sent_to_anki": sent_to_anki,
        "anki_model": anki_model,
        "anki_note_id": anki_note_id,
        "warning": warning,
        "false_friend_warning": detect_false_friend(clean_term, lemma, source_lang=active_lang) or None,
    }


# --- Windows Autostart (Registry HKCU\Software\Microsoft\Windows\CurrentVersion\Run) ---

AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "SentenceMiner"


def get_autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}" --minimized'

    packaged_exe = BASE_DIR / "dist" / "SentenceMiner" / "SentenceMiner.exe"
    if packaged_exe.is_file():
        return f'"{packaged_exe.resolve()}" --minimized'

    py_exe = Path(sys.executable).resolve()
    pythonw = py_exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.is_file() else py_exe
    desktop_script = (BASE_DIR / "desktop.py").resolve()
    return f'"{runner}" "{desktop_script}" --minimized'


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ
        ) as key:
            val, _reg_type = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return bool(str(val or "").strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def get_autostart_state() -> dict:
    if sys.platform != "win32":
        return {"supported": False, "enabled": False, "command": ""}
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ
        ) as key:
            val, _reg_type = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            cmd = str(val or "").strip()
            return {"supported": True, "enabled": bool(cmd), "command": cmd}
    except FileNotFoundError:
        return {"supported": True, "enabled": False, "command": ""}
    except Exception:
        return {"supported": True, "enabled": False, "command": ""}


def set_autostart_enabled(enabled: bool) -> dict:
    if sys.platform != "win32":
        return {"supported": False, "enabled": False, "command": ""}
    try:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            AUTOSTART_REG_PATH,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_READ,
        ) as key:
            if enabled:
                cmd = get_autostart_command()
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return {"supported": True, "enabled": True, "command": cmd}
            try:
                winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
            except FileNotFoundError:
                pass
            return {"supported": True, "enabled": False, "command": ""}
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Falha ao atualizar inicialização com o Windows: {exc}",
        ) from exc


@app.get(
    "/api/system/autostart",
    response_model=AutostartResponse,
    dependencies=[Depends(_require_local_ui_origin)],
)
def api_get_autostart():
    return get_autostart_state()


@app.post(
    "/api/system/autostart",
    response_model=AutostartResponse,
    dependencies=[Depends(_require_local_ui_origin)],
)
def api_set_autostart(payload: AutostartRequest):
    return set_autostart_enabled(payload.enabled)


CONFIG_FILE_PATH = APP_DATA_DIR / "config.json"
anki_launched_by_sm: bool = False


def _load_app_config() -> dict:
    try:
        if CONFIG_FILE_PATH.exists():
            data = json.loads(CONFIG_FILE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_app_config(data: dict) -> None:
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def get_auto_manage_anki() -> bool:
    cfg = _load_app_config()
    if "auto_manage_anki" not in cfg:
        return True
    return bool(cfg["auto_manage_anki"])


def set_auto_manage_anki(enabled: bool) -> dict:
    cfg = _load_app_config()
    cfg["auto_manage_anki"] = bool(enabled)
    _save_app_config(cfg)
    return {
        "auto_manage_anki": bool(enabled),
        "anki_launched_by_sm": bool(anki_launched_by_sm),
    }


def set_anki_launched_by_sm(launched: bool) -> None:
    global anki_launched_by_sm
    anki_launched_by_sm = bool(launched)


@app.get(
    "/api/system/anki-lifecycle",
    response_model=AnkiLifecycleResponse,
    dependencies=[Depends(_require_local_ui_origin)],
)
def api_get_anki_lifecycle():
    return {
        "auto_manage_anki": get_auto_manage_anki(),
        "anki_launched_by_sm": bool(anki_launched_by_sm),
    }


@app.post(
    "/api/system/anki-lifecycle",
    response_model=AnkiLifecycleResponse,
    dependencies=[Depends(_require_local_ui_origin)],
)
def api_set_anki_lifecycle(payload: AnkiLifecycleRequest):
    return set_auto_manage_anki(payload.auto_manage_anki)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
