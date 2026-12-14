import hashlib
import html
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
    return f"YouTube ({video_id})"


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


def extract_youtube_transcript_with_segments(
    url: str,
) -> tuple[str, str, str, list[dict]]:
    video_id = extract_youtube_video_id(url)
    if not video_id:
        raise ValueError("URL do YouTube inválida. Informe um link válido de vídeo.")

    en_codes = ["en", "en-US", "en-GB", "en-AU", "en-CA"]

    # Support both youtube-transcript-api v1.x (instance methods) and v0.x (class methods)
    if hasattr(YouTubeTranscriptApi, "list_transcripts"):
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
    else:
        api = YouTubeTranscriptApi()
        transcript_list = api.list(video_id)

    selected = None
    try:
        selected = transcript_list.find_manually_created_transcript(en_codes)
    except Exception:
        pass

    if selected is None:
        try:
            selected = transcript_list.find_generated_transcript(en_codes)
        except Exception:
            pass

    if selected is None:
        for tr in transcript_list:
            lang_code = getattr(tr, "language_code", "") or ""
            if lang_code.lower().startswith("en"):
                selected = tr
                break

    if selected is None:
        raise RuntimeError(
            "Nenhuma legenda/transcrição em inglês encontrada para este vídeo."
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
    return title, content, video_id, segments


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
