import asyncio
import datetime
import hashlib
import html
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
import sqlite3
import sys
import time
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
from pydantic import BaseModel, Field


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
    ensure_dictation_sentence_audio,
    generate_compound_audio_base64,
    generate_compound_audio_bytes,
    generate_read_along_tts,
    get_audio_cache_dir,
    get_dictation_audio_cache_path,
    get_read_along_audio_path,
    normalize_speech_rate,
    normalize_voice,
    synthesize_mp3_bytes,
)
from ingest_service import (
    clean_subtitle_noise,
    extract_article_from_url,
    extract_youtube_transcript,
    extract_youtube_transcript_with_segments,
    parse_book_file,
    parse_subtitle_text,
    parse_subtitle_with_segments,
)
from nlp_service import (
    ensure_nltk_resources,
    fast_lemma_variants,
    fetch_reverso_examples,
    fetch_tatoeba_examples,
    get_collocations,
    get_lemma,
    lookup_term_context,
    translate_to_pt,
)

BASE_DIR = Path(__file__).resolve().parent
APP_DATA_DIR = Path(os.getenv("APPDATA", ".")) / "SentenceMiner"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = APP_DATA_DIR / "vocab.db"
LEGACY_DB_PATH = BASE_DIR / "vocab.db"
STATIC_DIR = Path(get_resource_path("static"))
ANKI_CONNECT_URL = "http://127.0.0.1:8765"
ANKI_DECK_NAME = "Sentence Mining"
ANKI_MODEL_NAME = "Shangrila"
ANKI_MONOLINGUAL_MODEL_NAME = "Shangrila Monolingue"
DEFAULT_CARD_MODE = "shangrila"
ANKI_LEXICAL_CACHE_TTL = 300.0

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


class ReadAlongRequest(BaseModel):
    text: str = Field(..., min_length=1)
    voice: str = DEFAULT_VOICE
    rate: str = DEFAULT_SPEECH_RATE


class ReadAlongResponse(BaseModel):
    audio_url: str
    boundaries: list[WordBoundaryItem] = Field(default_factory=list)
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
    known_words: list[str]
    known_lemmas: list[str] = Field(default_factory=list)
    mined_snippets: list[str] = Field(default_factory=list)
    common_words: list[str]
    manual_known_count: int = 0
    db_lemma_count: int = 0
    anki_lemma_count: int = 0
    anki_connected: bool = False


class KnownWordRequest(BaseModel):
    word: str = Field(..., min_length=1)


class KnownWordResponse(BaseModel):
    word: str
    status: str


class KnownWordItem(BaseModel):
    id: int
    word: str
    source: str = "manual"
    created_at: Optional[str] = None


class KnownWordsListResponse(BaseModel):
    total: int
    overall_total: int = 0
    items: list[KnownWordItem] = Field(default_factory=list)


class BulkKnownWordsRequest(BaseModel):
    words: Optional[list[str]] = None
    text: Optional[str] = None


class BulkKnownWordsResponse(BaseModel):
    added_count: int
    words_processed: int = 0
    total_known: int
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


class TranslateSnippetResponse(BaseModel):
    translation: str


class ExamplePair(BaseModel):
    en: str = Field(..., min_length=1)
    pt: str = ""


class TextCreate(BaseModel):
    title: str = ""
    content: str = Field(..., min_length=1)
    source_type: str = "text"


class TextUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None


class UrlIngestRequest(BaseModel):
    url: str = Field(..., min_length=1)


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
    deck_name: str = ANKI_DECK_NAME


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
    synced_anki: Optional[bool] = None
    target_deck: Optional[str] = None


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
    created_at: Optional[str] = None
    synced_anki: bool = False
    target_deck: str = ""
    sent_at: Optional[str] = None
    duplicate_in_anki: bool = False
    duplicate_count: int = 0
    duplicate_warning: Optional[str] = None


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
    deck_name: str = ANKI_DECK_NAME
    voice: str = DEFAULT_VOICE
    speech_rate: str = DEFAULT_SPEECH_RATE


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


class ReversoSearchResponse(BaseModel):
    term: str
    lemma: str = ""
    ipa: str = ""
    definition: str = ""
    term_translation: str = ""
    source: str = "reverso"
    examples: list[ExamplePair] = Field(default_factory=list)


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
            ("created_at", "TEXT DEFAULT ''"),
            ("synced_anki", "INTEGER NOT NULL DEFAULT 0"),
            ("target_deck", "TEXT NOT NULL DEFAULT ''"),
            ("sent_at", "TIMESTAMP"),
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
                word TEXT UNIQUE NOT NULL,
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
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

        conn.commit()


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
    return str(raw_value or "").strip().lower()


def _is_valid_known_word(word: str) -> bool:
    return bool(word) and bool(re.search(r"[a-zA-Z]", word))


def _collect_single_word_exact(raw_value: str, target_set: set[str]) -> None:
    clean = " ".join(str(raw_value or "").split()).strip()
    if not clean:
        return
    # Only single words (avoid flooding known_words with full mined sentences), exact match without lemmatization
    parts = clean.split()
    if len(parts) != 1:
        return
    token = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", parts[0]).strip().lower()
    if not token or not re.search(r"[a-zA-Z]", token) or not re.fullmatch(r"[a-z'-]+", token):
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


def _fetch_anki_known_words_sync(force_refresh: bool = False) -> tuple[set[str], bool]:
    now = time.monotonic()
    if not force_refresh and now < _ANKI_LEXICAL_CACHE["expires_at"]:
        return set(_ANKI_LEXICAL_CACHE["lemmas"]), bool(_ANKI_LEXICAL_CACHE["connected"])

    anki_words: set[str] = set()
    connected = False
    try:
        query = f'note:"{_escape_anki_query(ANKI_MODEL_NAME)}"'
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

    _ANKI_LEXICAL_CACHE["lemmas"] = set(anki_words)
    _ANKI_LEXICAL_CACHE["connected"] = connected
    _ANKI_LEXICAL_CACHE["expires_at"] = now + ANKI_LEXICAL_CACHE_TTL
    return anki_words, connected


def build_lexical_profile_sync(force_refresh: bool = False) -> dict:
    manual_words: set[str] = set()
    db_card_words: set[str] = set()
    mined_snippets_list: list[str] = []
    seen_snippets: set[str] = set()

    with get_db_connection() as conn:
        known_rows = conn.execute("SELECT word FROM known_vocabulary").fetchall()
        item_rows = conn.execute("SELECT term, sentence FROM items").fetchall()

    for row in known_rows:
        norm = _normalize_exact_known_word(row["word"])
        if norm:
            manual_words.add(norm)

    for row in item_rows:
        # Only exact single-word terms go into known_words (NEVER full sentences)
        _collect_single_word_exact(row["term"] or "", db_card_words)
        clean_sent = " ".join((row["sentence"] or "").strip().split())
        if clean_sent:
            key = clean_sent.lower()
            if key not in seen_snippets:
                seen_snippets.add(key)
                mined_snippets_list.append(clean_sent)

    anki_words, anki_connected = _fetch_anki_known_words_sync(force_refresh=force_refresh)
    combined = sorted(manual_words | db_card_words | anki_words)
    common_words = load_common_words()

    return {
        "known_words": combined,
        "known_lemmas": combined,
        "mined_snippets": mined_snippets_list,
        "common_words": common_words,
        "manual_known_count": len(manual_words),
        "db_lemma_count": len(db_card_words),
        "anki_lemma_count": len(anki_words),
        "anki_connected": anki_connected,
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
        "created_at": row["created_at"] if "created_at" in keys else None,
        "synced_anki": bool(row["synced_anki"]),
        "target_deck": (row["target_deck"] or "") if "target_deck" in keys else "",
        "sent_at": row["sent_at"] if "sent_at" in keys else None,
        "duplicate_in_anki": duplicate_in_anki,
        "duplicate_count": duplicate_count,
        "duplicate_warning": duplicate_warning,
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

    with get_db_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO texts (title, source_type, content, video_id, segments_json, media_url)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (clean_title, source_type, clean_content, clean_video_id, segments_json, clean_media_url),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT id, title, source_type, content, created_at, video_id, segments_json, media_url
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
    clean = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", word).strip()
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
        prefix = r"\b" if re.match(r"^[A-Za-z0-9]", clean_term) else ""
        suffix = r"\b" if re.search(r"[A-Za-z0-9]$", clean_term) else ""
        pattern = re.compile(f"{prefix}({re.escape(escaped_term)}){suffix}", re.IGNORECASE)
        if pattern.search(escaped_sentence):
            return pattern.sub(lambda m: f"<b>{m.group(1)}</b>", escaped_sentence)

        # 2. Separable / inflected phrasal verb or multi-word collocation match
        #    e.g. "rule out" in "He ruled the option out" -> "He <b>ruled</b> the option <b>out</b>"
        term_words = [w for w in clean_term.split() if re.search(r"[a-zA-Z]", w)]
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

    if not (clean_ipa or clean_definition or has_distinct_lemma or formatted_examples):
        return ""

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
        prefix = r"\b" if re.match(r"^[A-Za-z0-9]", clean_term) else ""
        suffix = r"\b" if re.search(r"[A-Za-z0-9]$", clean_term) else ""
        direct_re = re.compile(
            f"{prefix}{re.escape(escaped_term)}{suffix}", re.IGNORECASE
        )
        if direct_re.search(escaped_sentence):
            return direct_re.sub(lambda _m: CLOZE_MASK_HTML, escaped_sentence)

        # 2. Multi-word / separable phrasal verb fallback with word boundaries
        term_words = [w for w in clean_term.split(" ") if re.search(r"[a-zA-Z]", w)]
        if len(term_words) >= 2:
            word_patterns = [_word_inflection_pattern(w) for w in term_words]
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

        # 3. Single-word inflected fallback (e.g. lemma "rule" vs "ruled")
        if len(term_words) == 1:
            wp = _word_inflection_pattern(term_words[0])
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
            prefix = r"\b" if re.match(r"^[A-Za-z0-9]", cand) else ""
            suffix = r"\b" if re.search(r"[A-Za-z0-9]$", cand) else ""
            exact_re = re.compile(f"{prefix}{re.escape(cand)}{suffix}", re.IGNORECASE)
            masked = exact_re.sub("[...]", masked)

            # For single-word terms/lemmas with >= 3 letters, also mask inflections
            words = [w for w in cand.split(" ") if re.search(r"[a-zA-Z]", w)]
            if len(words) == 1 and len(words[0]) >= 3:
                wp = _word_inflection_pattern(words[0])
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
            updated_models.append(target_name)

    return {
        "anki_connected": True,
        "updated_models": updated_models,
        "detail": None,
    }


def ensure_monolingual_model() -> dict:
    model_names = invoke_ankiconnect("modelNames", {}, timeout=5.0)
    if not isinstance(model_names, list):
        model_names = []

    created = False
    if ANKI_MONOLINGUAL_MODEL_NAME not in model_names:
        invoke_ankiconnect(
            "createModel",
            {
                "modelName": ANKI_MONOLINGUAL_MODEL_NAME,
                "inOrderFields": ["Sentence", "Definition", "Word", "Extra", "Audio"],
                "css": UNIFIED_ANKI_CSS,
                "cardTemplates": [
                    {
                        "Name": "Card 1: Cloze + Definition -> Word",
                        "Front": MONOLINGUAL_CARD_FRONT,
                        "Back": MONOLINGUAL_CARD_BACK,
                    }
                ],
            },
            timeout=10.0,
        )
        created = True
        model_names = list(model_names) + [ANKI_MONOLINGUAL_MODEL_NAME]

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
    payload = {
        "action": action,
        "version": 6,
        "params": params or {},
    }
    try:
        response = requests.post(ANKI_CONNECT_URL, json=payload, timeout=timeout)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"Não foi possível conectar ao AnkiConnect em {ANKI_CONNECT_URL}. "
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
    deck_name: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
) -> dict:
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, created_at,
                   synced_anki, target_deck, sent_at
            FROM items
            WHERE id = ?
            """,
            (item_id,),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Item não encontrado.")

    clean_deck = (deck_name or ANKI_DECK_NAME).strip() or ANKI_DECK_NAME
    selected_voice = normalize_voice(voice or row["voice"])
    selected_rate = normalize_speech_rate(rate or row["speech_rate"])
    card_mode = normalize_card_mode(row["card_mode"])

    translation_pt = (row["translation"] or "").strip()
    if not translation_pt:
        try:
            translation_pt = await asyncio.to_thread(translate_to_pt, row["sentence"])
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
    audio_base64 = await generate_compound_audio_base64(
        row["term"], row["sentence"], selected_voice, selected_rate
    )
    audio_filename = f"sm_{item_id}.mp3"

    await asyncio.to_thread(
        invoke_ankiconnect, "createDeck", {"deck": clean_deck}
    )

    if card_mode == "monolingue":
        await asyncio.to_thread(ensure_monolingual_model)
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
        front_text = format_anki_front_pt(translation_pt)
        back_text = format_anki_back_en(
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
        note_fields = {
            "Front": front_text,
            "Back": back_text,
            "description": description_html,
            "Audio": "",
        }
        note_tags = ["sentence-miner"]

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
                        "fields": ["Audio"],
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
                   synced_anki, target_deck, sent_at
            FROM items
            WHERE id = ?
            """,
            (item_id,),
        ).fetchone()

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
        cleaned = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", cleaned).strip().lower()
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
        query = f"note:{ANKI_MODEL_NAME} prop:ivl>=21"
        card_ids = invoke_ankiconnect("findCards", {"query": query}, timeout=4.0)
        anki_connected = True

        terms_to_promote: set[str] = set()
        if isinstance(card_ids, list) and card_ids:
            batch_size = 500
            for start in range(0, len(card_ids), batch_size):
                batch = card_ids[start : start + batch_size]
                cards_info = invoke_ankiconnect("cardsInfo", {"cards": batch}, timeout=8.0)
                if isinstance(cards_info, list):
                    for card in cards_info:
                        if not isinstance(card, dict):
                            continue
                        fields = card.get("fields") or {}
                        back_val = ""
                        desc_val = ""
                        if isinstance(fields, dict):
                            back_obj = fields.get("Back")
                            if isinstance(back_obj, dict):
                                back_val = str(back_obj.get("value") or "")
                            elif isinstance(back_obj, str):
                                back_val = back_obj
                            desc_obj = fields.get("description")
                            if isinstance(desc_obj, dict):
                                desc_val = str(desc_obj.get("value") or "")
                            elif isinstance(desc_obj, str):
                                desc_val = desc_obj
                        for term in _extract_mature_terms_from_back(back_val, desc_val):
                            terms_to_promote.add(term)

        if terms_to_promote:
            with get_db_connection() as conn:
                for term in sorted(terms_to_promote):
                    cursor = conn.execute(
                        "INSERT OR IGNORE INTO known_vocabulary (word, source) VALUES (?, 'anki_mature')",
                        (term,),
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
async def extension_examples(term: str = Query("")):
    clean_term = " ".join((term or "").strip().split())
    if not clean_term:
        return {
            "term": "",
            "source": "reverso",
            "examples": [],
        }

    is_multi_word = len(clean_term.split()) > 1
    query_terms = [clean_term]
    if not is_multi_word:
        try:
            lemma = await asyncio.to_thread(get_lemma, clean_term)
            if lemma and lemma.lower() != clean_term.lower():
                query_terms.append(lemma)
        except Exception:
            pass

    source = "reverso"
    examples: list[dict] = []

    try:
        for q in query_terms:
            examples = await fetch_reverso_examples(q, limit=5)
            if examples:
                source = "reverso"
                break
    except Exception:
        examples = []

    if not examples:
        try:
            for q in query_terms:
                examples = await fetch_tatoeba_examples(q, limit=5)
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
):
    clean_term = " ".join((q or "").strip().split())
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

    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT id, term, sentence, translation, voice, speech_rate, card_mode
            FROM items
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
            }
        )

    return {
        "total": len(queue_items),
        "filter": clean_filter,
        "items": queue_items,
    }


@app.get("/api/dictation/audio/{item_id}")
async def get_dictation_audio(
    item_id: int,
    voice: Optional[str] = Query(None),
    rate: Optional[str] = Query(None),
):
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT id, sentence, voice, speech_rate FROM items WHERE id = ?",
            (item_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Item não encontrado para ditado.")

    sentence = str(row["sentence"] or "").strip()
    selected_voice = normalize_voice(voice or row["voice"])
    selected_rate = normalize_speech_rate(rate or row["speech_rate"])
    mp3_path = await ensure_dictation_sentence_audio(
        item_id=item_id,
        sentence=sentence,
        voice=selected_voice,
        rate=selected_rate,
    )
    safe_mp3 = _safe_resolve_under_dir(get_audio_cache_dir(), os.path.basename(mp3_path.name))
    return FileResponse(str(safe_mp3), media_type="audio/mpeg")


# --- 2. Collocations & Dependent Prepositions ---

@app.get("/api/collocations", response_model=CollocationsResponse)
async def fetch_term_collocations(
    term: str = Query(""),
    lemma: str = Query(""),
    limit: int = Query(4, ge=1, le=8),
):
    clean_term = " ".join((term or "").strip().split())
    clean_lemma = " ".join((lemma or "").strip().split())
    if not clean_term and not clean_lemma:
        return {"term": "", "lemma": "", "collocations": []}
    if not clean_lemma and len(clean_term.split()) == 1:
        try:
            clean_lemma = await asyncio.to_thread(get_lemma, clean_term)
        except Exception:
            clean_lemma = clean_term
    collocations = await get_collocations(clean_term, clean_lemma, limit=limit)
    return {
        "term": clean_term,
        "lemma": clean_lemma,
        "collocations": collocations,
    }


# --- 3. Pre-Import Difficulty & i+1 Readability Analyzer ---

_DIFFICULTY_WORD_RE = re.compile(r"[a-zA-Z]+(?:['’-][a-zA-Z]+)*")
_DIFFICULTY_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def _load_exact_known_words_from_db() -> set[str]:
    known: set[str] = set()
    with get_db_connection() as conn:
        for row in conn.execute("SELECT word FROM known_vocabulary").fetchall():
            w = str(row["word"] or "").strip().lower()
            if w:
                known.add(w)
        for row in conn.execute("SELECT term FROM items").fetchall():
            t = str(row["term"] or "").strip().lower()
            if t and " " not in t:
                t_clean = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", t)
                if t_clean and re.search(r"[a-zA-Z]", t_clean):
                    known.add(t_clean)
    return known


def _analyze_text_difficulty_metrics(
    raw_text: str,
    known_words: set[str],
    preview_title: str = "",
) -> dict:
    clean_text = (raw_text or "").strip()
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

    raw_tokens = _DIFFICULTY_WORD_RE.findall(clean_text)
    normalized_tokens: list[str] = []
    for tok in raw_tokens:
        norm = tok.replace("’", "'").strip().lower().strip("'-")
        if norm and re.search(r"[a-z]", norm):
            normalized_tokens.append(norm)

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
        s_tokens = [
            t.replace("’", "'").strip().lower().strip("'-")
            for t in _DIFFICULTY_WORD_RE.findall(s_clean)
        ]
        s_tokens = [t for t in s_tokens if t and re.search(r"[a-z]", t)]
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


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index():
    index_path = Path(get_resource_path(os.path.join("static", "index.html")))
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="static/index.html não encontrado.")
    return FileResponse(str(index_path))


@app.get("/api/voices")
def list_voices():
    return [{"id": k, "label": v} for k, v in SUPPORTED_VOICES.items()]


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
        return await asyncio.to_thread(ensure_monolingual_model)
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
    try:
        title, content, video_id, segments = await asyncio.to_thread(
            extract_youtube_transcript_with_segments, safe_url
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Erro ao importar transcrição do YouTube: {exc}",
        ) from exc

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
        source_type="youtube",
        content=cleaned_content,
        video_id=video_id,
        segments=cleaned_segments,
    )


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
async def get_lexical_profile(refresh: bool = Query(False)):
    return await asyncio.to_thread(build_lexical_profile_sync, refresh)


@app.get("/api/known-words", response_model=KnownWordsListResponse)
def list_known_words(
    q: str = Query(""),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    clean_q = _normalize_exact_known_word(q)
    with get_db_connection() as conn:
        overall_total = int(
            conn.execute("SELECT COUNT(*) FROM known_vocabulary").fetchone()[0] or 0
        )
        if clean_q:
            like_pattern = f"%{clean_q}%"
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM known_vocabulary WHERE word LIKE ?",
                    (like_pattern,),
                ).fetchone()[0]
                or 0
            )
            rows = conn.execute(
                """
                SELECT id, word, COALESCE(NULLIF(source, ''), 'manual') AS source, created_at
                FROM known_vocabulary
                WHERE word LIKE ?
                ORDER BY (word = ?) DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (like_pattern, clean_q, limit, offset),
            ).fetchall()
        else:
            total = overall_total
            rows = conn.execute(
                """
                SELECT id, word, COALESCE(NULLIF(source, ''), 'manual') AS source, created_at
                FROM known_vocabulary
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()

    return {
        "total": total,
        "overall_total": overall_total,
        "items": [
            {
                "id": row["id"],
                "word": row["word"],
                "source": row["source"] or "manual",
                "created_at": row["created_at"],
            }
            for row in rows
        ],
    }


_BULK_WORD_TOKEN_RE = re.compile(r"[a-zA-ZÀ-ÿ]+(?:['’-][a-zA-ZÀ-ÿ]+)*")


def _extract_exact_bulk_words(
    words: Optional[list[str]] = None,
    text: Optional[str] = None,
) -> list[str]:
    normalized_words: list[str] = []
    seen: set[str] = set()

    def _add_raw_token(tok: str) -> None:
        clean = str(tok or "").replace("’", "'").strip().lower()
        clean = re.sub(r"^[^a-zA-ZÀ-ÿ'-]+|[^a-zA-ZÀ-ÿ'-]+$", "", clean).strip("'-")
        if not clean or not re.search(r"[a-zA-ZÀ-ÿ]", clean):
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
def add_known_words_bulk(payload: BulkKnownWordsRequest):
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
                "INSERT OR IGNORE INTO known_vocabulary (word, source) VALUES (?, 'bulk_selection')",
                (word,),
            )
            if cursor.rowcount and cursor.rowcount > 0:
                added_count += 1
        conn.commit()
        total_known = int(
            conn.execute("SELECT COUNT(*) FROM known_vocabulary").fetchone()[0] or 0
        )

    return {
        "added_count": added_count,
        "words_processed": len(normalized_words),
        "total_known": total_known,
        "words": normalized_words,
    }


@app.post("/api/known-words", response_model=KnownWordResponse)
def add_known_word(payload: KnownWordRequest):
    normalized = _normalize_exact_known_word(payload.word)
    normalized = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", normalized).strip().lower()
    if not _is_valid_known_word(normalized):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O campo 'word' deve conter pelo menos um caractere alfabético.",
        )

    with get_db_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO known_vocabulary (word, source) VALUES (?, 'manual')",
            (normalized,),
        )
        conn.commit()

    return {"word": normalized, "status": "added"}


@app.delete("/api/known-words/{word}", response_model=KnownWordResponse)
def delete_known_word(word: str):
    normalized = _normalize_exact_known_word(word)
    normalized = re.sub(r"^[^a-zA-Z'-]+|[^a-zA-Z'-]+$", "", normalized).strip().lower()
    if not _is_valid_known_word(normalized):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe uma palavra válida contendo letras para remover.",
        )

    with get_db_connection() as conn:
        conn.execute("DELETE FROM known_vocabulary WHERE word = ?", (normalized,))
        conn.commit()

    if isinstance(_ANKI_LEXICAL_CACHE.get("lemmas"), set):
        _ANKI_LEXICAL_CACHE["lemmas"].discard(normalized)

    return {"word": normalized, "status": "removed"}


@app.get("/api/stats", response_model=StatsResponse)
def get_study_stats():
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
            """
        ).fetchone()

        source_rows = conn.execute(
            """
            SELECT
                COALESCE(NULLIF(i.source_type, ''), t.source_type, 'text') AS raw_source,
                COUNT(*) AS cnt
            FROM items i
            LEFT JOIN texts t ON t.id = i.text_id
            GROUP BY raw_source
            """
        ).fetchall()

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

    return {
        "total_created": int(totals["total_created"] or 0),
        "total_sent": int(totals["total_sent"] or 0),
        "total_pending": int(totals["total_pending"] or 0),
        "mined_last_7_days": int(totals["mined_last_7_days"] or 0),
        "by_source": by_source,
    }


@app.post("/api/texts", response_model=TextResponse, status_code=status.HTTP_201_CREATED)
def create_manual_text(payload: TextCreate):
    source_type = normalize_source_type(payload.source_type)
    return save_text_record(
        title=payload.title,
        source_type=source_type,
        content=payload.content,
    )


@app.get("/api/texts", response_model=list[TextResponse])
def list_texts():
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.id, t.title, t.source_type, t.content, t.created_at,
                   COUNT(i.id) AS mined_count
            FROM texts t
            LEFT JOIN items i ON i.text_id = t.id
            GROUP BY t.id
            ORDER BY t.id DESC
            """
        ).fetchall()

    return [
        {
            "id": row["id"],
            "title": row["title"],
            "source_type": row["source_type"],
            "content": row["content"],
            "created_at": row["created_at"],
            "mined_count": row["mined_count"],
            "mined_sentences": [],
        }
        for row in rows
    ]


@app.get("/api/texts/{text_id}", response_model=TextResponse)
def get_text_detail(text_id: int):
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT id, title, source_type, content, created_at, source_hash,
                   chapters_json, video_id, segments_json, media_url
            FROM texts
            WHERE id = ?
            """,
            (text_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Texto não encontrado.")

        sentence_rows = conn.execute(
            """
            SELECT DISTINCT sentence
            FROM items
            WHERE text_id = ?
            """,
            (text_id,),
        ).fetchall()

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
        cursor = conn.execute("DELETE FROM texts WHERE id = ?", (text_id,))
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Texto não encontrado.")
    return {"ok": True, "deleted_id": text_id}


# --- Linguistic Lookup & Audio ---


@app.get("/api/lookup", response_model=LookupResponse)
async def lookup_context(
    term: str = Query(..., min_length=1),
    sentence: str = Query(""),
):
    if not term.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O parâmetro 'term' não pode ficar vazio.",
        )
    return await lookup_term_context(term, sentence)


@app.post("/api/translate-snippet", response_model=TranslateSnippetResponse)
async def translate_snippet(payload: TranslateSnippetRequest):
    clean_text = " ".join(payload.text.strip().split())
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O campo 'text' não pode ficar vazio.",
        )
    translated = await asyncio.to_thread(translate_to_pt, clean_text)
    return {"translation": translated}


@app.post("/api/tts/read-along", response_model=ReadAlongResponse)
async def create_read_along_tts(payload: ReadAlongRequest):
    return await generate_read_along_tts(
        text=payload.text,
        voice=payload.voice,
        rate=payload.rate,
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
    voice: str = Query(DEFAULT_VOICE),
    rate: str = Query(DEFAULT_SPEECH_RATE),
):
    audio_bytes = await synthesize_mp3_bytes(text, voice, rate)
    return Response(content=audio_bytes, media_type="audio/mpeg")


@app.get("/api/preview-compound-audio")
async def preview_compound_audio(
    term: str = Query(..., min_length=1),
    sentence: str = Query(..., min_length=1),
    voice: str = Query(DEFAULT_VOICE),
    rate: str = Query(DEFAULT_SPEECH_RATE),
):
    audio_bytes = await generate_compound_audio_bytes(term, sentence, voice, rate)
    return Response(content=audio_bytes, media_type="audio/mpeg")


@app.get("/api/items/{item_id}/preview-audio")
async def preview_item_audio(
    item_id: int,
    voice: Optional[str] = Query(default=None),
    rate: Optional[str] = Query(default=None),
):
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT term, sentence, voice, speech_rate FROM items WHERE id = ?",
            (item_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Item não encontrado.")

    selected_voice = normalize_voice(voice or row["voice"])
    selected_rate = normalize_speech_rate(rate or row["speech_rate"])
    audio_bytes = await generate_compound_audio_bytes(
        row["term"], row["sentence"], selected_voice, selected_rate
    )
    return Response(content=audio_bytes, media_type="audio/mpeg")


# --- Items CRUD & Anki Sync ---


@app.get("/api/items", response_model=list[ItemResponse])
def list_items():
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, created_at,
                   synced_anki, target_deck, sent_at
            FROM items
            ORDER BY id DESC
            """
        ).fetchall()
    return [row_to_item(row) for row in rows]


@app.post("/api/items", response_model=ItemResponse, status_code=status.HTTP_201_CREATED)
async def create_item(payload: ItemCreate):
    term = " ".join(payload.term.strip().split())
    sentence = payload.sentence.strip()
    translation = payload.translation.strip()
    ipa = payload.ipa.strip()
    definition = payload.definition.strip()
    voice = normalize_voice(payload.voice)
    speech_rate = normalize_speech_rate(payload.speech_rate)
    card_mode = normalize_card_mode(payload.card_mode)
    examples_json = dump_examples_json(payload.examples)

    if not term or not sentence:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Os campos 'term' e 'sentence' não podem ficar vazios.",
        )

    lemma = (
        payload.lemma.strip()
        if payload.lemma and payload.lemma.strip()
        else (term if len(term.split()) > 1 else await asyncio.to_thread(get_lemma, term))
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

        cursor = conn.execute(
            """
            INSERT INTO items (
                text_id, term, lemma, sentence, translation, ipa, definition,
                examples_json, voice, speech_rate, source_type, card_mode, created_at,
                synced_anki, target_deck
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 0, '')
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
            ),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT id, text_id, term, lemma, sentence, translation, ipa, definition,
                   examples_json, voice, speech_rate, source_type, card_mode, created_at,
                   synced_anki, target_deck, sent_at
            FROM items
            WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()

    dup = await asyncio.to_thread(
        check_anki_duplicate_sync, term, payload.deck_name, lemma
    )
    warning = (
        f"Possível duplicata encontrada no baralho '{payload.deck_name}' ({dup['count']} nota(s))."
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
                   examples_json, voice, speech_rate, source_type, card_mode, created_at,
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
                speech_rate = ?, source_type = ?, card_mode = ?, synced_anki = ?,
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
                   examples_json, voice, speech_rate, source_type, card_mode, created_at,
                   synced_anki, target_deck, sent_at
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
):
    deck_name = (
        payload.deck_name.strip()
        if payload and payload.deck_name and payload.deck_name.strip()
        else ANKI_DECK_NAME
    )
    override_voice = payload.voice if payload and payload.voice else None
    override_rate = payload.rate if payload and payload.rate else None

    with get_db_connection() as conn:
        pending_rows = conn.execute(
            """
            SELECT id, term, voice, speech_rate
            FROM items
            WHERE synced_anki = 0
            ORDER BY id ASC
            """
        ).fetchall()

    sent_count = 0
    errors: list[dict] = []

    for row in pending_rows:
        try:
            card_voice = normalize_voice(row["voice"] or override_voice)
            card_rate = normalize_speech_rate(row["speech_rate"] or override_rate)
            await _send_single_item_to_anki(row["id"], deck_name, card_voice, card_rate)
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
        else ANKI_DECK_NAME
    )
    voice = payload.voice if payload and payload.voice else None
    rate = payload.rate if payload and payload.rate else None
    return await _send_single_item_to_anki(item_id, deck_name, voice, rate)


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
    return {
        "status": "ok",
        "app": "Sentence Miner",
        "models": [ANKI_MODEL_NAME, ANKI_MONOLINGUAL_MODEL_NAME],
    }


@app.post(
    "/api/extension/open-folder",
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

    card_mode = normalize_card_mode(payload.card_mode)
    selected_voice = normalize_voice(payload.voice)
    selected_rate = normalize_speech_rate(payload.speech_rate)
    clean_deck = (payload.deck_name or ANKI_DECK_NAME).strip() or ANKI_DECK_NAME
    translation_override = (payload.translation_override or "").strip()

    # a) Run full linguistic enrichment pipeline (NLTK lemma, IPA, dictionaryapi.dev, PT translation, example)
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
            else await asyncio.to_thread(get_lemma, clean_term)
        )

    if not translation:
        try:
            translation = await asyncio.to_thread(translate_to_pt, clean_sentence)
        except Exception:
            translation = ""

    examples_json = json.dumps(examples_list, ensure_ascii=False)

    # b) Persist item into Pending queue in vocab.db with source_type = 'extension'
    with get_db_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO items (
                text_id, term, lemma, sentence, translation, ipa, definition,
                examples_json, voice, speech_rate, source_type, card_mode, created_at,
                synced_anki, target_deck
            )
            VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'extension', ?, CURRENT_TIMESTAMP, 0, '')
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
            ),
        )
        conn.commit()
        item_id = int(cursor.lastrowid)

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


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
