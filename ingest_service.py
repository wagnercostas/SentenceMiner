import hashlib
import html
import io
import os
import re
import tempfile
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import requests
import trafilatura
from bs4 import BeautifulSoup
from youtube_transcript_api import YouTubeTranscriptApi

try:
    import ebooklib
    from ebooklib import epub as ebooklib_epub
except ImportError:
    ebooklib = None
    ebooklib_epub = None


def _chunk_into_paragraphs(text: str, max_chars: int = 480) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        return ""

    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    paragraphs: list[str] = []
    current: list[str] = []
    current_len = 0

    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if current and current_len + len(sent) > max_chars:
            paragraphs.append(" ".join(current))
            current = [sent]
            current_len = len(sent)
        else:
            current.append(sent)
            current_len += len(sent) + 1

    if current:
        paragraphs.append(" ".join(current))

    return "\n\n".join(paragraphs)


def extract_article_from_url(url: str) -> tuple[str, str]:
    clean_url = url.strip()
    parsed = urlparse(clean_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Informe uma URL válida começando com http:// ou https://.")

    downloaded = trafilatura.fetch_url(clean_url)
    if not downloaded:
        raise RuntimeError(
            "Não foi possível baixar o conteúdo da URL informada. Verifique o endereço ou se o site bloqueia extração."
        )

    extracted = trafilatura.extract(
        downloaded,
        include_comments=False,
        include_tables=False,
    )
    if not extracted or not extracted.strip():
        raise RuntimeError(
            "Não foi possível extrair texto legível deste artigo."
        )

    title = ""
    try:
        metadata = trafilatura.extract_metadata(downloaded)
        if metadata and getattr(metadata, "title", None):
            title = str(metadata.title).strip()
    except Exception:
        title = ""

    if not title:
        title = parsed.netloc + (parsed.path if parsed.path != "/" else "")

    return title[:180], extracted.strip()


def extract_youtube_video_id(url: str) -> Optional[str]:
    clean = url.strip()
    if not clean:
        return None

    if re.fullmatch(r"[A-Za-z0-9_-]{11}", clean):
        return clean

    parsed = urlparse(clean)
    host = (parsed.netloc or "").lower()
    path_parts = [p for p in parsed.path.split("/") if p]

    if "youtu.be" in host and path_parts:
        candidate = path_parts[0]
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
            return candidate

    if "youtube.com" in host or "youtube-nocookie.com" in host:
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            candidate = qs["v"][0]
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
                return candidate
        if len(path_parts) >= 2 and path_parts[0] in ("embed", "shorts", "live", "v"):
            candidate = path_parts[1]
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
                return candidate

    return None


def _fetch_youtube_title(video_id: str) -> str:
    try:
        resp = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            timeout=5,
        )
        if resp.status_code == 200:
            data = resp.json()
            title = str(data.get("title") or "").strip()
            if title:
                return title[:180]
    except Exception:
        pass
    try:
        import yt_dlp

        with yt_dlp.YoutubeDL(
            {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "socket_timeout": 15}
        ) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            if isinstance(info, dict):
                title = str(info.get("title") or "").strip()
                if title:
                    return title[:180]
    except Exception:
        pass
    return f"YouTube ({video_id})"


def download_youtube_video_audio(video_id: str) -> tuple[str, str]:
    """
    Downloads the audio track of a YouTube video into audio_cache as media_<hash>.<ext>
    so serve_paired_media (/api/media/<filename>) can stream it locally even when
    YouTube embedding is disabled. Returns (real_title, media_url).
    """
    if not video_id or not _VIDEO_ID_STRICT_RE.fullmatch(video_id):
        return "", ""
    from audio_service import get_audio_cache_dir

    cache_dir = get_audio_cache_dir()
    vid_hash = hashlib.sha1(f"yt_video::{video_id}".encode("utf-8")).hexdigest()[:16]
    stem = f"media_{vid_hash}"
    existing = None
    for ext in ("m4a", "mp3", "mp4", "wav"):
        cand = cache_dir / f"{stem}.{ext}"
        if cand.exists() and cand.stat().st_size > 0:
            existing = cand
            break

    real_title = ""
    try:
        import yt_dlp

        ydl_opts = {
            "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best",
            "outtmpl": str(cache_dir / f"{stem}.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 20,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}",
                download=(existing is None),
            )
            if isinstance(info, dict):
                real_title = str(info.get("title") or "").strip()[:180]
    except Exception:
        pass

    if existing is None:
        for ext in ("m4a", "mp3", "mp4", "wav"):
            cand = cache_dir / f"{stem}.{ext}"
            if cand.exists() and cand.stat().st_size > 0:
                existing = cand
                break

    media_url = f"/api/media/{existing.name}" if existing is not None else ""
    return real_title, media_url


def _merge_timed_cues(raw_cues: list[dict], max_chars: int = 180) -> list[dict]:
    """
    Merge raw caption cues into clean, natural sentence/clause segments with
    exact hidden start/end timestamps (never embedding timestamps in text).
    """
    segments: list[dict] = []
    buf_texts: list[str] = []
    buf_start: Optional[float] = None
    buf_end: float = 0.0
    buf_len = 0

    def flush() -> None:
        nonlocal buf_start, buf_end, buf_len
        if buf_texts and buf_start is not None:
            merged_text = " ".join(buf_texts)
            merged_text = re.sub(r"\s{2,}", " ", merged_text).strip()
            if merged_text:
                segments.append(
                    {
                        "text": merged_text,
                        "start": round(max(0.0, float(buf_start)), 3),
                        "end": round(max(float(buf_start) + 0.2, float(buf_end)), 3),
                    }
                )
        buf_texts.clear()
        buf_start = None
        buf_end = 0.0
        buf_len = 0

    for cue in raw_cues:
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        start = max(0.0, float(cue.get("start", 0.0)))
        end = max(start + 0.15, float(cue.get("end", start + 1.5)))

        # Flush if there is a notable pause (> 1.6s) or buffer would grow too long
        if buf_texts and (
            (start - buf_end > 1.6)
            or (buf_len + len(text) > max_chars)
        ):
            flush()

        if buf_start is None:
            buf_start = start
        buf_texts.append(text)
        buf_end = max(buf_end, end)
        buf_len += len(text) + 1

        # End segment cleanly on sentence-ending punctuation
        if re.search(r"[.!?][\"'”’)\]]*$", text):
            flush()

    flush()
    return segments


def _segments_to_paragraphs(segments: list[dict], max_chars: int = 480) -> str:
    paragraphs: list[str] = []
    current: list[str] = []
    current_len = 0

    for seg in segments:
        txt = str(seg.get("text") or "").strip()
        if not txt:
            continue
        if current and current_len + len(txt) > max_chars:
            paragraphs.append(" ".join(current))
            current = [txt]
            current_len = len(txt)
        else:
            current.append(txt)
            current_len += len(txt) + 1

    if current:
        paragraphs.append(" ".join(current))
    return "\n\n".join(paragraphs)


_LANG_REGION_CODES: dict[str, list[str]] = {
    "en": ["en", "en-US", "en-GB", "en-AU", "en-CA"],
    "de": ["de", "de-DE", "de-AT", "de-CH"],
    "es": ["es", "es-ES", "es-MX", "es-419", "es-AR"],
    "fr": ["fr", "fr-FR", "fr-CA"],
    "it": ["it", "it-IT"],
    "pt": ["pt", "pt-BR", "pt-PT"],
    "ru": ["ru", "ru-RU"],
    "ko": ["ko", "ko-KR"],
    "ja": ["ja", "ja-JP"],
    "zh": ["zh", "zh-Hans", "zh-Hant", "zh-CN", "zh-TW"],
    "nl": ["nl", "nl-NL", "nl-BE"],
    "pl": ["pl", "pl-PL"],
    "tr": ["tr", "tr-TR"],
}


def _prioritized_lang_codes(target_lang: str = "en") -> list[str]:
    clean = str(target_lang or "en").strip().lower().split("-")[0] or "en"
    base = list(_LANG_REGION_CODES.get(clean, [clean, f"{clean}-{clean.upper()}"]))
    if clean not in base:
        base.insert(0, clean)
    return base


def extract_youtube_transcript_with_meta(
    url: str,
    target_lang: str = "en",
) -> dict:
    video_id = extract_youtube_video_id(url)
    if not video_id:
        raise ValueError("URL do YouTube inválida. Informe um link válido de vídeo.")

    clean_lang = str(target_lang or "en").strip().lower().split("-")[0] or "en"
    lang_codes = _prioritized_lang_codes(clean_lang)

    # Support both youtube-transcript-api v1.x (instance methods) and v0.x (class methods)
    if hasattr(YouTubeTranscriptApi, "list_transcripts"):
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
    else:
        api = YouTubeTranscriptApi()
        transcript_list = api.list(video_id)

    selected = None
    transcript_lang_mismatch = False
    actual_lang = clean_lang
    try:
        selected = transcript_list.find_manually_created_transcript(lang_codes)
    except Exception:
        pass

    if selected is None:
        try:
            selected = transcript_list.find_generated_transcript(lang_codes)
        except Exception:
            pass

    if selected is None:
        for tr in transcript_list:
            lang_code = getattr(tr, "language_code", "") or ""
            if lang_code.lower().split("-")[0] == clean_lang:
                selected = tr
                break

    if selected is None and clean_lang != "en":
        # Fall back explicitly and flag mismatch so UI warns the user
        for tr in transcript_list:
            selected = tr
            actual_lang = (getattr(tr, "language_code", "") or "en").lower().split("-")[0]
            transcript_lang_mismatch = actual_lang != clean_lang
            break

    if selected is None:
        raise RuntimeError(
            f"Nenhuma legenda/transcrição em '{clean_lang}' encontrada para este vídeo."
        )

    fetched = selected.fetch()
    raw_cues: list[dict] = []
    for snippet in fetched:
        raw_text = snippet.text if hasattr(snippet, "text") else snippet.get("text", "")
        raw_start = snippet.start if hasattr(snippet, "start") else snippet.get("start", 0.0)
        raw_dur = (
            snippet.duration
            if hasattr(snippet, "duration")
            else snippet.get("duration", 1.5)
        )
        cleaned = html.unescape(str(raw_text))
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = clean_subtitle_noise(cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            continue
        start_sec = max(0.0, float(raw_start or 0.0))
        dur_sec = max(0.15, float(raw_dur or 1.5))
        raw_cues.append(
            {
                "text": cleaned,
                "start": start_sec,
                "end": start_sec + dur_sec,
            }
        )

    if not raw_cues:
        raise RuntimeError("A transcrição retornada para este vídeo está vazia.")

    segments = _merge_timed_cues(raw_cues, max_chars=180)
    content = _segments_to_paragraphs(segments, max_chars=480)
    title = _fetch_youtube_title(video_id)
    return {
        "title": title,
        "content": content,
        "video_id": video_id,
        "segments": segments,
        "transcript_lang_mismatch": transcript_lang_mismatch,
        "actual_lang": actual_lang,
    }


def extract_youtube_transcript_with_segments(
    url: str,
    target_lang: str = "en",
) -> tuple[str, str, str, list[dict]]:
    res = extract_youtube_transcript_with_meta(url, target_lang=target_lang)
    return res["title"], res["content"], res["video_id"], res["segments"]


def extract_youtube_transcript(url: str) -> tuple[str, str]:
    title, content, _video_id, _segments = extract_youtube_transcript_with_segments(url)
    return title, content


_TIMESTAMP_RE = re.compile(
    r"^\s*(?:(?P<sh>\d{1,2}):)?(?P<sm>\d{2}):(?P<ss>\d{2})[.,](?P<sms>\d{3})\s*-->\s*"
    r"(?:(?P<eh>\d{1,2}):)?(?P<em>\d{2}):(?P<es>\d{2})[.,](?P<ems>\d{3})"
)
_CAPTION_BRACKET_RE = re.compile(r"\[.*?\]")
_CAPTION_SOUND_PAREN_RE = re.compile(
    r"\(\s*(?:applause|music|laughter|laughing|cheering|clapping|sighs|groans|"
    r"inaudible|crosstalk|cheering and applause|sound effects?|background noise)\s*\)",
    re.IGNORECASE,
)
_MUSIC_SYMBOLS_RE = re.compile(r"[♪♫]+")


def _parse_ts_match(match: re.Match) -> tuple[float, float]:
    sh = int(match.group("sh") or 0)
    sm = int(match.group("sm") or 0)
    ss = int(match.group("ss") or 0)
    sms = int(match.group("sms") or 0)
    eh = int(match.group("eh") or 0)
    em = int(match.group("em") or 0)
    es = int(match.group("es") or 0)
    ems = int(match.group("ems") or 0)
    start = sh * 3600 + sm * 60 + ss + sms / 1000.0
    end = eh * 3600 + em * 60 + es + ems / 1000.0
    return round(start, 3), round(max(start + 0.15, end), 3)


def clean_subtitle_noise(text: str) -> str:
    """
    Remove apenas marcações de closed caption ([Applause], [Music], etc.),
    efeitos sonoros conhecidos entre parênteses e símbolos musicais (♪, ♫).
    Deve ser usada APENAS para YouTube e legendas (.srt/.vtt).
    """
    if not text:
        return ""

    paragraphs = text.split("\n\n")
    cleaned_paragraphs: list[str] = []
    for para in paragraphs:
        cleaned = _CAPTION_BRACKET_RE.sub(" ", para)
        cleaned = _CAPTION_SOUND_PAREN_RE.sub(" ", cleaned)
        cleaned = _MUSIC_SYMBOLS_RE.sub(" ", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        if cleaned:
            cleaned_paragraphs.append(cleaned)

    return "\n\n".join(cleaned_paragraphs)


def parse_subtitle_with_segments(
    raw_bytes: bytes, filename: str = "legenda"
) -> tuple[str, str, list[dict]]:
    try:
        raw_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw_text = raw_bytes.decode("latin-1", errors="replace")

    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    raw_cues: list[dict] = []
    skip_block = False
    current_start: Optional[float] = None
    current_end: float = 0.0
    current_lines: list[str] = []

    def flush_cue() -> None:
        nonlocal current_start, current_end
        if current_lines:
            joined = " ".join(current_lines).strip()
            if joined:
                if not raw_cues or raw_cues[-1]["text"].lower() != joined.lower():
                    start_val = current_start if current_start is not None else 0.0
                    end_val = max(start_val + 0.2, current_end)
                    raw_cues.append(
                        {"text": joined, "start": start_val, "end": end_val}
                    )
        current_lines.clear()
        current_start = None
        current_end = 0.0

    for line in lines:
        stripped = line.strip()

        if not stripped:
            flush_cue()
            skip_block = False
            continue

        upper = stripped.upper()
        if upper.startswith("WEBVTT"):
            continue
        if upper.startswith(("NOTE", "STYLE", "REGION")):
            flush_cue()
            skip_block = True
            continue
        if skip_block:
            continue
        if re.match(r"^(Kind|Language)\s*:", stripped, re.IGNORECASE):
            continue
        if re.fullmatch(r"\d+", stripped) and current_start is None:
            continue

        ts_match = _TIMESTAMP_RE.match(stripped)
        if ts_match:
            flush_cue()
            current_start, current_end = _parse_ts_match(ts_match)
            continue

        # Clean HTML / WebVTT / ASS formatting tags and caption noise
        cleaned = re.sub(r"\{\\[^}]+\}", "", stripped)
        cleaned = re.sub(r"<[^>]+>", "", cleaned)
        cleaned = html.unescape(cleaned)
        cleaned = clean_subtitle_noise(cleaned)
        cleaned = " ".join(cleaned.split()).strip()
        if not cleaned:
            continue

        if current_lines and current_lines[-1].lower() == cleaned.lower():
            continue
        current_lines.append(cleaned)

    flush_cue()

    if not raw_cues:
        raise ValueError("Não foi encontrado texto de falas válido no arquivo de legenda.")

    segments = _merge_timed_cues(raw_cues, max_chars=180)
    content = _segments_to_paragraphs(segments, max_chars=480)
    stem = Path(filename or "Legenda").stem.strip() or "Legenda"
    return stem[:180], content, segments


def parse_subtitle_text(raw_bytes: bytes, filename: str = "legenda") -> tuple[str, str]:
    title, content, _segments = parse_subtitle_with_segments(raw_bytes, filename)
    return title, content


def _extract_epub_toc_titles(toc_items, mapping: dict[str, str]) -> None:
    if not toc_items:
        return
    for entry in toc_items:
        if isinstance(entry, (list, tuple)):
            if len(entry) == 2 and not isinstance(entry[0], (list, tuple)):
                section, children = entry
                href = getattr(section, "href", None)
                title = getattr(section, "title", None)
                if href and title:
                    clean_href = unquote(str(href)).split("#")[0].lstrip("/")
                    clean_title = " ".join(str(title).split()).strip()
                    if clean_href and clean_title:
                        mapping.setdefault(clean_href, clean_title)
                        mapping.setdefault(Path(clean_href).name, clean_title)
                _extract_epub_toc_titles(children, mapping)
            else:
                _extract_epub_toc_titles(entry, mapping)
        else:
            href = getattr(entry, "href", None)
            title = getattr(entry, "title", None)
            if href and title:
                clean_href = unquote(str(href)).split("#")[0].lstrip("/")
                clean_title = " ".join(str(title).split()).strip()
                if clean_href and clean_title:
                    mapping.setdefault(clean_href, clean_title)
                    mapping.setdefault(Path(clean_href).name, clean_title)


def _html_to_clean_chapter(raw_html: str) -> tuple[str, str]:
    soup = BeautifulSoup(raw_html, "html.parser")

    doc_title = ""
    if soup.title and soup.title.string:
        doc_title = " ".join(soup.title.string.split()).strip()

    for tag in soup(["script", "style", "nav", "noscript", "svg", "head"]):
        tag.decompose()

    root = soup.body or soup
    heading_title = ""
    for h_tag in root.find_all(["h1", "h2", "h3"], limit=3):
        candidate = " ".join(h_tag.get_text(" ", strip=True).split()).strip()
        if candidate and len(candidate) <= 180:
            heading_title = candidate
            break

    block_tags = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre"}
    paragraphs: list[str] = []

    for el in root.find_all(list(block_tags)):
        # Skip outer container if it contains nested block tags we will also visit
        if el.find(list(block_tags)):
            continue
        text = " ".join(el.get_text(" ", strip=True).split()).strip()
        if text:
            paragraphs.append(text)

    if not paragraphs:
        raw_lines = [
            " ".join(line.split()).strip()
            for line in root.get_text("\n").splitlines()
        ]
        paragraphs = [line for line in raw_lines if line]

    content = "\n\n".join(paragraphs).strip()
    inferred_title = heading_title or (
        doc_title
        if doc_title and doc_title.lower() not in ("untitled", "unknown", "index", "book")
        else ""
    )
    return inferred_title, content


def parse_epub_book(raw_bytes: bytes, filename: str = "livro.epub") -> dict:
    try:
        import ebooklib
        from ebooklib import epub
    except ImportError as exc:
        raise RuntimeError(
            "Biblioteca 'ebooklib' não instalada. Instale com: pip install ebooklib"
        ) from exc

    source_hash = hashlib.sha256(raw_bytes).hexdigest()
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".epub", delete=False) as tmp:
            tmp.write(raw_bytes)
            tmp_path = tmp.name

        try:
            book = epub.read_epub(tmp_path, options={"ignore_ncx": False})
        except TypeError:
            book = epub.read_epub(tmp_path)
    except Exception as exc:
        raise ValueError(f"Não foi possível ler o arquivo EPUB: {exc}") from exc
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    book_title = ""
    try:
        dc_titles = book.get_metadata("DC", "title")
        if dc_titles and dc_titles[0] and dc_titles[0][0]:
            book_title = " ".join(str(dc_titles[0][0]).split()).strip()
    except Exception:
        book_title = ""

    if not book_title:
        book_title = Path(filename or "Livro").stem.strip() or "Livro EPUB"

    toc_titles: dict[str, str] = {}
    try:
        _extract_epub_toc_titles(book.toc, toc_titles)
    except Exception:
        pass

    ordered_items = []
    seen_ids: set[str] = set()

    for spine_entry in getattr(book, "spine", []) or []:
        item_id = spine_entry[0] if isinstance(spine_entry, (list, tuple)) else spine_entry
        if not item_id or item_id in seen_ids:
            continue
        item = book.get_item_with_id(item_id)
        if item is not None and item.get_type() == ebooklib.ITEM_DOCUMENT:
            ordered_items.append(item)
            seen_ids.add(item_id)

    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        item_id = item.get_id()
        if item_id not in seen_ids:
            ordered_items.append(item)
            seen_ids.add(item_id)

    chapters: list[dict] = []
    for item in ordered_items:
        try:
            raw_html = item.get_content().decode("utf-8", errors="replace")
        except Exception:
            continue

        inferred_title, content = _html_to_clean_chapter(raw_html)
        if not content or len(re.findall(r"[A-Za-zÀ-ÿ]{2,}", content)) < 3:
            continue

        item_name = unquote(str(item.get_name() or "")).lstrip("/")
        toc_title = toc_titles.get(item_name) or toc_titles.get(Path(item_name).name) or ""
        chapter_title = (toc_title or inferred_title or f"Capítulo {len(chapters) + 1}")[:180]

        chapters.append(
            {
                "index": len(chapters),
                "title": chapter_title,
                "content": content,
            }
        )

    if not chapters:
        raise ValueError("Não foi possível extrair capítulos com texto legível deste EPUB.")

    return {
        "source_hash": source_hash,
        "title": book_title[:180],
        "format": "epub",
        "chapters": chapters,
        "total_chapters": len(chapters),
    }


def _clean_markdown_content(md_text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", md_text, flags=re.DOTALL)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    lines = text.split("\n")
    cleaned_blocks: list[str] = []
    current_para: list[str] = []
    in_code_block = False

    def flush_para() -> None:
        if current_para:
            joined = " ".join(current_para)
            joined = re.sub(r"\s{2,}", " ", joined).strip()
            if joined:
                cleaned_blocks.append(joined)
            current_para.clear()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            flush_para()
            continue
        if in_code_block:
            continue
        if not stripped or re.fullmatch(r"[-*_]{3,}", stripped):
            flush_para()
            continue

        # Strip heading markers, list bullets, blockquotes, links and inline emphasis
        cleaned = re.sub(r"^#{1,6}\s+", "", stripped)
        cleaned = re.sub(r"^>\s*", "", cleaned)
        cleaned = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", cleaned)
        cleaned = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", cleaned)
        cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
        cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
        cleaned = re.sub(r"(\*\*|__|~~)(.*?)\1", r"\2", cleaned)
        cleaned = re.sub(r"(\*|_)(.*?)\1", r"\2", cleaned)
        cleaned = re.sub(r"<[^>]+>", "", cleaned)
        cleaned = html.unescape(cleaned).strip()

        if cleaned:
            current_para.append(cleaned)

    flush_para()
    return "\n\n".join(cleaned_blocks).strip()


def parse_markdown_book(raw_bytes: bytes, filename: str = "livro.md") -> dict:
    source_hash = hashlib.sha256(raw_bytes).hexdigest()
    try:
        raw_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw_text = raw_bytes.decode("latin-1", errors="replace")

    raw_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    # Strip optional YAML frontmatter
    raw_text = re.sub(r"\A---\s*\n.*?\n---\s*\n", "", raw_text, flags=re.DOTALL)

    stem = Path(filename or "Documento").stem.strip() or "Documento Markdown"
    lines = raw_text.split("\n")

    # Find headings outside fenced code blocks
    h1_positions: list[tuple[int, str]] = []
    h2_positions: list[tuple[int, str]] = []
    in_code = False
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m1 = re.match(r"^#\s+(.+)$", stripped)
        if m1:
            h1_positions.append((idx, m1.group(1).strip()))
            continue
        m2 = re.match(r"^##\s+(.+)$", stripped)
        if m2:
            h2_positions.append((idx, m2.group(1).strip()))

    book_title = h1_positions[0][1] if len(h1_positions) == 1 else stem
    split_markers: list[tuple[int, str]] = []
    if len(h1_positions) >= 2:
        split_markers = h1_positions
    elif len(h1_positions) == 1 and len(h2_positions) >= 2:
        split_markers = h2_positions
    elif len(h1_positions) == 0 and len(h2_positions) >= 2:
        split_markers = h2_positions

    chapters: list[dict] = []
    if split_markers:
        first_idx = split_markers[0][0]
        intro_lines = lines[:first_idx]
        # Exclude lone top-level H1 title line from intro body
        if len(h1_positions) == 1 and h1_positions[0][0] < first_idx:
            intro_lines = [
                ln for i, ln in enumerate(intro_lines) if i != h1_positions[0][0]
            ]
        intro_text = _clean_markdown_content("\n".join(intro_lines))
        if intro_text and len(intro_text) >= 20:
            chapters.append(
                {
                    "index": 0,
                    "title": "Introdução",
                    "content": intro_text,
                }
            )

        for i, (line_idx, heading_title) in enumerate(split_markers):
            next_idx = split_markers[i + 1][0] if i + 1 < len(split_markers) else len(lines)
            section_body = _clean_markdown_content("\n".join(lines[line_idx + 1 : next_idx]))
            if not section_body:
                continue
            clean_heading = re.sub(r"(\*\*|__|\*|_|`)", "", heading_title).strip()
            chapters.append(
                {
                    "index": len(chapters),
                    "title": (clean_heading or f"Capítulo {len(chapters) + 1}")[:180],
                    "content": section_body,
                }
            )
    else:
        body_lines = lines
        if len(h1_positions) == 1:
            body_lines = [
                ln for i, ln in enumerate(lines) if i != h1_positions[0][0]
            ]
        content = _clean_markdown_content("\n".join(body_lines))
        if content:
            chapters.append(
                {
                    "index": 0,
                    "title": book_title[:180],
                    "content": content,
                }
            )

    if not chapters:
        raise ValueError("Não foi encontrado texto legível no arquivo Markdown.")

    return {
        "source_hash": source_hash,
        "title": book_title[:180],
        "format": "md",
        "chapters": chapters,
        "total_chapters": len(chapters),
    }


def parse_book_file(raw_bytes: bytes, filename: str) -> dict:
    lower_name = (filename or "").lower()
    if lower_name.endswith(".epub"):
        return parse_epub_book(raw_bytes, filename)
    if lower_name.endswith((".md", ".markdown")):
        return parse_markdown_book(raw_bytes, filename)
    raise ValueError("Envie um arquivo no formato .epub ou .md.")


# --- YouTube Music Study Module (yt-dlp + syncedlyrics + LRC parser) ---

_MUSIC_NOISE_BRACKET_RE = re.compile(
    r"\s*[\(\[]"
    r"(?:official\s*(?:music\s*)?(?:video|audio|lyric(?:s)?\s*video|visualizer)?|"
    r"lyric(?:s)?(?:\s*video)?|audio|hd|hq|4k|remastered(?:\s*\d{4})?|"
    r"explicit|clean|live(?:\s+at[^)\]]*)?|mv|m/v|feat\.?[^)\]]*|ft\.?[^)\]]*|"
    r"featuring[^)\]]*|prod\.?[^)\]]*|version[^)\]]*|radio\s*edit|acoustic)"
    r"[\)\]]",
    re.IGNORECASE,
)
_MUSIC_FEAT_INLINE_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$",
    re.IGNORECASE,
)
_MUSIC_ARTIST_SUFFIX_RE = re.compile(
    r"(?:\s*-\s*Topic$|\s*VEVO$|\s+Official$)",
    re.IGNORECASE,
)
_LRC_TIME_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_VIDEO_ID_STRICT_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


MUSIC_CACHE_MAX_BYTES = int(os.getenv("SM_MUSIC_CACHE_MAX_BYTES", str(1024 * 1024 * 1024)))


def get_music_cache_dir() -> Path:
    cache_dir = Path(os.getenv("APPDATA", ".")) / "SentenceMiner" / "music_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def prune_music_cache_lru(
    max_bytes: int = MUSIC_CACHE_MAX_BYTES,
    exclude_video_id: str = "",
) -> int:
    """Prune oldest files in music_cache by mtime when total size exceeds max_bytes."""
    if max_bytes <= 0:
        return 0
    music_dir = get_music_cache_dir()
    files: list[tuple[float, int, Path]] = []
    total_size = 0
    try:
        for p in music_dir.iterdir():
            if not p.is_file():
                continue
            try:
                st = p.stat()
                total_size += st.st_size
                files.append((st.st_mtime, st.st_size, p))
            except OSError:
                continue
    except OSError:
        return 0

    if total_size <= max_bytes:
        return 0

    files.sort(key=lambda item: item[0])
    removed = 0
    for _mtime, fsize, fpath in files:
        if total_size <= max_bytes:
            break
        if exclude_video_id and exclude_video_id in fpath.name:
            continue
        try:
            fpath.unlink()
            total_size -= fsize
            removed += 1
        except OSError:
            continue
    return removed


def clean_music_metadata(
    raw_title: str,
    raw_artist: str = "",
    raw_track: str = "",
) -> tuple[str, str]:
    """
    Cleans YouTube video titles and channel names to produce clean track title
    and artist names suitable for syncedlyrics (.lrc) lookups and display.
    """
    artist = (raw_artist or "").strip()
    artist = _MUSIC_ARTIST_SUFFIX_RE.sub("", artist).strip()

    title_source = (raw_track or "").strip() or (raw_title or "").strip()
    title_source = _MUSIC_NOISE_BRACKET_RE.sub("", title_source).strip()

    # Split "Artist - Title" if yt-dlp didn't supply a dedicated `track` field
    if not raw_track and re.search(r"\s[-–—]\s", title_source):
        parts = re.split(r"\s[-–—]\s", title_source, maxsplit=1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            left_artist = _MUSIC_ARTIST_SUFFIX_RE.sub("", parts[0].strip()).strip()
            right_title = parts[1].strip()
            if left_artist:
                artist = left_artist
            title_source = right_title

    clean_title = _MUSIC_NOISE_BRACKET_RE.sub("", title_source)
    clean_title = _MUSIC_FEAT_INLINE_RE.sub("", clean_title)
    clean_title = re.sub(r"\s*\|\s*.*$", "", clean_title)
    clean_title = " ".join(clean_title.strip(" -–—\"'").split())

    clean_artist = _MUSIC_FEAT_INLINE_RE.sub("", artist)
    clean_artist = _MUSIC_ARTIST_SUFFIX_RE.sub("", clean_artist)
    clean_artist = " ".join(clean_artist.strip(" -–—\"'").split())

    return (clean_title or (raw_title or "Untitled Track").strip(), clean_artist or "Unknown Artist")


def parse_lrc_lyrics(lrc_text: str, duration: float = 0.0) -> list[dict]:
    """
    Parses standard .lrc synchronized lyrics into structured timestamped verses:
    [{"index": 0, "start": 12.4, "end": 16.1, "text": "..."}]
    """
    if not lrc_text or not lrc_text.strip():
        return []

    raw_entries: list[tuple[float, str]] = []
    for raw_line in lrc_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        matches = list(_LRC_TIME_TAG_RE.finditer(line))
        if not matches:
            continue

        lyric_text = _LRC_TIME_TAG_RE.sub("", line).strip()
        lyric_text = clean_subtitle_noise(lyric_text)
        if not lyric_text:
            continue

        for m in matches:
            minutes = int(m.group(1))
            seconds = int(m.group(2))
            frac_raw = m.group(3) or "0"
            if len(frac_raw) == 1:
                frac = int(frac_raw) / 10.0
            elif len(frac_raw) == 2:
                frac = int(frac_raw) / 100.0
            else:
                frac = int(frac_raw[:3]) / 1000.0
            start_sec = round(minutes * 60 + seconds + frac, 2)
            raw_entries.append((start_sec, lyric_text))

    if not raw_entries:
        return []

    raw_entries.sort(key=lambda item: item[0])

    # Deduplicate consecutive identical timestamps/lines
    deduped: list[tuple[float, str]] = []
    for start_sec, text in raw_entries:
        if deduped and abs(deduped[-1][0] - start_sec) < 0.05 and deduped[-1][1].lower() == text.lower():
            continue
        deduped.append((start_sec, text))

    structured: list[dict] = []
    total = len(deduped)
    for idx, (start_sec, text) in enumerate(deduped):
        if idx + 1 < total:
            next_start = deduped[idx + 1][0]
            end_sec = max(start_sec + 0.6, min(next_start, start_sec + 18.0))
        else:
            if duration and duration > start_sec + 0.5:
                end_sec = min(float(duration), start_sec + 8.0)
            else:
                end_sec = start_sec + 5.0
        structured.append(
            {
                "index": idx,
                "start": round(start_sec, 2),
                "end": round(end_sec, 2),
                "text": text,
            }
        )
    return structured


def _find_cached_music_audio(music_dir: Path, video_id: str) -> Optional[Path]:
    for ext in (".m4a", ".mp3", ".webm", ".opus", ".ogg", ".mp4"):
        cand = music_dir / f"{video_id}{ext}"
        if cand.exists() and cand.stat().st_size > 0:
            return cand
    return None


def _download_cover_image(thumbnail_url: str, target_jpg: Path) -> bool:
    if not thumbnail_url:
        return False
    try:
        resp = requests.get(
            thumbnail_url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=12,
        )
        if resp.status_code != 200 or not resp.content:
            return False
        try:
            from PIL import Image

            img = Image.open(io.BytesIO(resp.content)).convert("RGB")
            img.thumbnail((640, 640))
            img.save(target_jpg, format="JPEG", quality=88)
            return True
        except Exception:
            target_jpg.write_bytes(resp.content)
            return True
    except Exception:
        return False


def ingest_youtube_music(youtube_url: str, target_lang: str = "en") -> dict:
    """
    Downloads YouTube/YouTube Music audio, cover art, metadata, and fetches
    synchronized .lrc lyrics (via syncedlyrics, with fallback to YouTube captions).
    """
    video_id = extract_youtube_video_id(youtube_url)
    if not video_id or not _VIDEO_ID_STRICT_RE.fullmatch(video_id):
        raise ValueError("Link do YouTube inválido. Use uma URL válida do YouTube ou YouTube Music.")

    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("Biblioteca 'yt-dlp' não instalada no ambiente.") from exc

    music_dir = get_music_cache_dir()
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    existing_audio = _find_cached_music_audio(music_dir, video_id)

    ydl_opts = {
        "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best",
        "outtmpl": str(music_dir / f"{video_id}.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "nocheckcertificate": False,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(canonical_url, download=(existing_audio is None))
    except Exception as exc:
        raise RuntimeError(f"Não foi possível baixar o áudio/metadados via yt-dlp: {exc}") from exc

    if not isinstance(info, dict):
        raise RuntimeError("yt-dlp não retornou metadados válidos para esta música.")

    audio_path = _find_cached_music_audio(music_dir, video_id)
    if audio_path is None:
        # Retry download explicitly if format template produced a different filename
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([canonical_url])
        except Exception as exc:
            raise RuntimeError(f"Falha ao baixar o arquivo de áudio da música: {exc}") from exc
        audio_path = _find_cached_music_audio(music_dir, video_id)

    if audio_path is None:
        raise RuntimeError("Áudio da música não foi encontrado após o download.")

    raw_title = str(info.get("title") or "").strip()
    raw_track = str(info.get("track") or "").strip()
    raw_artist = str(
        info.get("artist")
        or info.get("creator")
        or info.get("uploader")
        or info.get("channel")
        or ""
    ).strip()
    album = str(info.get("album") or "").strip()
    duration = float(info.get("duration") or 0.0)
    thumbnail_url = str(info.get("thumbnail") or "").strip()
    if not thumbnail_url:
        thumbs = info.get("thumbnails") or []
        if isinstance(thumbs, list) and thumbs:
            thumbnail_url = str(thumbs[-1].get("url") or "").strip()

    clean_title, clean_artist = clean_music_metadata(
        raw_title=raw_title,
        raw_artist=raw_artist,
        raw_track=raw_track,
    )

    cover_path = music_dir / f"{video_id}.jpg"
    has_cover = cover_path.exists() and cover_path.stat().st_size > 0
    if not has_cover and thumbnail_url:
        has_cover = _download_cover_image(thumbnail_url, cover_path)

    # Search synchronized LRC lyrics via syncedlyrics
    lyrics_lines: list[dict] = []
    lyrics_source = "none"
    try:
        import syncedlyrics

        queries = []
        if clean_title and clean_artist and clean_artist.lower() != "unknown artist":
            queries.append(f"{clean_title} {clean_artist}")
        if clean_title:
            queries.append(clean_title)

        for q in queries:
            try:
                lrc_raw = syncedlyrics.search(q, synced_only=True)
            except TypeError:
                lrc_raw = syncedlyrics.search(q)
            except Exception:
                lrc_raw = None

            if lrc_raw:
                parsed = parse_lrc_lyrics(lrc_raw, duration=duration)
                if parsed:
                    lyrics_lines = parsed
                    lyrics_source = "syncedlyrics"
                    break
    except Exception:
        lyrics_lines = []

    # Smart fallback: YouTube captions via youtube-transcript-api
    if not lyrics_lines:
        try:
            _yt_title, _yt_text, _vid, segments = extract_youtube_transcript_with_segments(
                canonical_url,
                target_lang=target_lang,
            )
            fallback_lines: list[dict] = []
            for idx, seg in enumerate(segments or []):
                txt = clean_subtitle_noise(str(seg.get("text") or ""))
                if not txt:
                    continue
                s = round(float(seg.get("start") or 0.0), 2)
                e = round(float(seg.get("end") or (s + 4.0)), 2)
                fallback_lines.append(
                    {
                        "index": len(fallback_lines),
                        "start": s,
                        "end": max(s + 0.5, e),
                        "text": txt,
                    }
                )
            if fallback_lines:
                lyrics_lines = fallback_lines
                lyrics_source = "youtube_captions"
        except Exception:
            pass

    prune_music_cache_lru(exclude_video_id=video_id)
    return {
        "video_id": video_id,
        "youtube_url": canonical_url,
        "title": clean_title,
        "raw_title": raw_title,
        "artist": clean_artist,
        "album": album,
        "duration": round(duration, 2),
        "audio_filename": audio_path.name,
        "cover_filename": cover_path.name if has_cover else "",
        "lyrics_source": lyrics_source,
        "lyrics_lines": lyrics_lines,
    }
