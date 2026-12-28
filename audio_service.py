import asyncio
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

import edge_tts
from fastapi import HTTPException, status

DEFAULT_VOICE = "en-US-AndrewNeural"
DEFAULT_SPEECH_RATE = "+0%"

SUPPORTED_VOICES = {
    "en-US-AndrewNeural": "🇺🇸 EUA (Andrew)",
    "en-GB-SoniaNeural": "🇬🇧 Reino Unido (Sonia)",
    "en-AU-WilliamNeural": "🇦🇺 Austrália (William)",
}

BUILTIN_VOICES_BY_LANG: dict[str, list[dict[str, str]]] = {
    "en": [
        {"id": "en-US-AndrewNeural", "label": "🇺🇸 EUA (Andrew)", "locale": "en-US", "gender": "Male"},
        {"id": "en-GB-SoniaNeural", "label": "🇬🇧 Reino Unido (Sonia)", "locale": "en-GB", "gender": "Female"},
        {"id": "en-AU-WilliamNeural", "label": "🇦🇺 Austrália (William)", "locale": "en-AU", "gender": "Male"},
        {"id": "en-US-AriaNeural", "label": "🇺🇸 EUA (Aria)", "locale": "en-US", "gender": "Female"},
    ],
    "es": [
        {"id": "es-ES-AlvaroNeural", "label": "🇪🇸 Espanha (Álvaro)", "locale": "es-ES", "gender": "Male"},
        {"id": "es-ES-ElviraNeural", "label": "🇪🇸 Espanha (Elvira)", "locale": "es-ES", "gender": "Female"},
        {"id": "es-MX-JorgeNeural", "label": "🇲🇽 México (Jorge)", "locale": "es-MX", "gender": "Male"},
        {"id": "es-AR-ElenaNeural", "label": "🇦🇷 Argentina (Elena)", "locale": "es-AR", "gender": "Female"},
    ],
    "fr": [
        {"id": "fr-FR-HenriNeural", "label": "🇫🇷 França (Henri)", "locale": "fr-FR", "gender": "Male"},
        {"id": "fr-FR-DeniseNeural", "label": "🇫🇷 França (Denise)", "locale": "fr-FR", "gender": "Female"},
        {"id": "fr-CA-AntoineNeural", "label": "🇨🇦 Canadá (Antoine)", "locale": "fr-CA", "gender": "Male"},
    ],
    "de": [
        {"id": "de-DE-ConradNeural", "label": "🇩🇪 Alemanha (Conrad)", "locale": "de-DE", "gender": "Male"},
        {"id": "de-DE-KatjaNeural", "label": "🇩🇪 Alemanha (Katja)", "locale": "de-DE", "gender": "Female"},
    ],
    "it": [
        {"id": "it-IT-DiegoNeural", "label": "🇮🇹 Itália (Diego)", "locale": "it-IT", "gender": "Male"},
        {"id": "it-IT-ElsaNeural", "label": "🇮🇹 Itália (Elsa)", "locale": "it-IT", "gender": "Female"},
    ],
    "ru": [
        {"id": "ru-RU-DmitryNeural", "label": "🇷🇺 Rússia (Dmitry)", "locale": "ru-RU", "gender": "Male"},
        {"id": "ru-RU-SvetlanaNeural", "label": "🇷🇺 Rússia (Svetlana)", "locale": "ru-RU", "gender": "Female"},
    ],
    "ko": [
        {"id": "ko-KR-InJoonNeural", "label": "🇰🇷 Coreia (InJoon)", "locale": "ko-KR", "gender": "Male"},
        {"id": "ko-KR-SunHiNeural", "label": "🇰🇷 Coreia (SunHi)", "locale": "ko-KR", "gender": "Female"},
    ],
    "nl": [
        {"id": "nl-NL-MaartenNeural", "label": "🇳🇱 Holanda (Maarten)", "locale": "nl-NL", "gender": "Male"},
        {"id": "nl-NL-ColetteNeural", "label": "🇳🇱 Holanda (Colette)", "locale": "nl-NL", "gender": "Female"},
    ],
    "pl": [
        {"id": "pl-PL-MarekNeural", "label": "🇵🇱 Polônia (Marek)", "locale": "pl-PL", "gender": "Male"},
        {"id": "pl-PL-ZofiaNeural", "label": "🇵🇱 Polônia (Zofia)", "locale": "pl-PL", "gender": "Female"},
    ],
    "ja": [
        {"id": "ja-JP-KeitaNeural", "label": "🇯🇵 Japão (Keita)", "locale": "ja-JP", "gender": "Male"},
        {"id": "ja-JP-NanamiNeural", "label": "🇯🇵 Japão (Nanami)", "locale": "ja-JP", "gender": "Female"},
    ],
    "zh": [
        {"id": "zh-CN-YunxiNeural", "label": "🇨🇳 China (Yunxi)", "locale": "zh-CN", "gender": "Male"},
        {"id": "zh-CN-XiaoxiaoNeural", "label": "🇨🇳 China (Xiaoxiao)", "locale": "zh-CN", "gender": "Female"},
    ],
    "pt": [
        {"id": "pt-BR-AntonioNeural", "label": "🇧🇷 Brasil (Antonio)", "locale": "pt-BR", "gender": "Male"},
        {"id": "pt-BR-FranciscaNeural", "label": "🇧🇷 Brasil (Francisca)", "locale": "pt-BR", "gender": "Female"},
    ],
    "tr": [
        {"id": "tr-TR-AhmetNeural", "label": "🇹🇷 Turquia (Ahmet)", "locale": "tr-TR", "gender": "Male"},
        {"id": "tr-TR-EmelNeural", "label": "🇹🇷 Turquia (Emel)", "locale": "tr-TR", "gender": "Female"},
    ],
}

_EDGE_VOICES_CACHE: list[dict] = []
_NEURAL_VOICE_ID_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}-[A-Za-z0-9]+Neural$")

SUPPORTED_SPEECH_RATES = {
    "-20%": "0.8x",
    "-15%": "0.85x",
    "+0%": "1.0x",
    "+15%": "1.15x",
}

_SPEECH_RATE_ALIASES = {
    "-20%": "-20%",
    "0.8x": "-20%",
    "0.8": "-20%",
    "-15%": "-15%",
    "0.85x": "-15%",
    "0.85": "-15%",
    "+0%": "+0%",
    "0%": "+0%",
    "1.0x": "+0%",
    "1x": "+0%",
    "1.0": "+0%",
    "+15%": "+15%",
    "15%": "+15%",
    "1.15x": "+15%",
    "1.15": "+15%",
}

_VOICE_FALLBACKS = {
    "en-US-AndrewNeural": ["en-US-AndrewNeural", "en-US-AndrewNeural", "en-US-GuyNeural", "en-US-AriaNeural"],
    "en-GB-SoniaNeural": ["en-GB-SoniaNeural", "en-GB-SoniaNeural", "en-GB-RyanNeural", "en-US-AndrewNeural"],
    "en-AU-WilliamNeural": ["en-AU-WilliamNeural", "en-AU-WilliamNeural", "en-AU-NatashaNeural", "en-US-AndrewNeural"],
}

# MPEG Layer III lookup tables for exact frame matching (pure Python, no ffmpeg required)
_BITRATES_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_BITRATES_V2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_SAMPLERATES = {
    3: [44100, 48000, 32000, 0],  # MPEG 1
    2: [22050, 24000, 16000, 0],  # MPEG 2
    0: [11025, 12000, 8000, 0],   # MPEG 2.5
}

# Fallback silent frame: MPEG-2 Layer III, 24kHz, 48kbps, mono, no CRC, no padding
# Frame length = floor(72 * 48000 / 24000) = 144 bytes; duration = 576 / 24000 = 0.024s
_DEFAULT_SILENT_FRAME = b"\xff\xf3\x64\xc4" + (b"\x00" * 140)
_DEFAULT_FRAME_DURATION = 576 / 24000


def get_default_voice_for_lang(lang: str = "en") -> str:
    clean_lang = (lang or "en").strip().lower().split("-")[0]
    entries = BUILTIN_VOICES_BY_LANG.get(clean_lang)
    if entries:
        return entries[0]["id"]
    return DEFAULT_VOICE


def normalize_voice(voice: Optional[str], lang: str = "en") -> str:
    clean = (voice or "").strip()
    clean_lang = (lang or "en").strip().lower().split("-")[0] or "en"
    if (clean in SUPPORTED_VOICES or _NEURAL_VOICE_ID_RE.fullmatch(clean)) and clean.lower().startswith(f"{clean_lang}-"):
        return clean
    return get_default_voice_for_lang(clean_lang)


async def list_voices_for_lang(lang: str = "en") -> dict:
    global _EDGE_VOICES_CACHE
    clean_lang = (lang or "en").strip().lower().split("-")[0] or "en"
    builtin = list(BUILTIN_VOICES_BY_LANG.get(clean_lang, []))
    seen_ids = {v["id"] for v in builtin}
    voices = list(builtin)

    if not _EDGE_VOICES_CACHE:
        try:
            raw_list = await asyncio.wait_for(edge_tts.list_voices(), timeout=5.0)
            if isinstance(raw_list, list):
                _EDGE_VOICES_CACHE = raw_list
        except Exception:
            pass

    prefix = f"{clean_lang}-"
    for entry in _EDGE_VOICES_CACHE:
        short_name = str(entry.get("ShortName") or "").strip()
        locale = str(entry.get("Locale") or "").strip()
        if not short_name or short_name in seen_ids:
            continue
        if not locale.lower().startswith(prefix):
            continue
        seen_ids.add(short_name)
        friendly = str(entry.get("FriendlyName") or short_name)
        gender = str(entry.get("Gender") or "")
        voices.append(
            {
                "id": short_name,
                "label": f"{locale} ({short_name.split('-')[-1].replace('Neural', '')})",
                "locale": locale,
                "gender": gender,
                "friendly_name": friendly,
            }
        )
        if len(voices) >= 16:
            break

    default_voice = voices[0]["id"] if voices else get_default_voice_for_lang(clean_lang)
    return {
        "lang": clean_lang,
        "default_voice": default_voice,
        "voices": voices,
    }


def normalize_speech_rate(rate: Optional[str]) -> str:
    clean = (rate or "").strip().lower()
    if clean in _SPEECH_RATE_ALIASES:
        return _SPEECH_RATE_ALIASES[clean]
    return DEFAULT_SPEECH_RATE


def _build_matching_silence_mp3(sample_mp3: bytes, duration_seconds: float = 1.0) -> bytes:
    """
    Constructs ~duration_seconds of valid silent MP3 frames matching the exact
    MPEG version, bitrate, sample rate, and channel mode of sample_mp3.
    """
    data_len = len(sample_mp3)
    i = 0
    while i + 4 <= data_len:
        b0 = sample_mp3[i]
        b1 = sample_mp3[i + 1]
        if b0 == 0xFF and (b1 & 0xE0) == 0xE0:
            version_bits = (b1 >> 3) & 0x03
            layer_bits = (b1 >> 1) & 0x03
            b2 = sample_mp3[i + 2]
            b3 = sample_mp3[i + 3]
            bitrate_idx = (b2 >> 4) & 0x0F
            sr_idx = (b2 >> 2) & 0x03

            # Layer III is layer_bits == 1, valid version_bits in (0, 2, 3)
            if version_bits in _SAMPLERATES and layer_bits == 1 and 1 <= bitrate_idx <= 14 and sr_idx <= 2:
                sample_rate = _SAMPLERATES[version_bits][sr_idx]
                bitrate_kbps = (
                    _BITRATES_V1_L3[bitrate_idx]
                    if version_bits == 3
                    else _BITRATES_V2_L3[bitrate_idx]
                )
                samples_per_frame = 1152 if version_bits == 3 else 576
                coef = 144 if version_bits == 3 else 72
                frame_len = (coef * bitrate_kbps * 1000) // sample_rate
                if frame_len >= 4:
                    # Force protection_bit=1 (no CRC) and padding_bit=0 for a clean silent frame
                    hdr = bytes([0xFF, (b1 | 0x01), (b2 & 0xFD), b3])
                    silent_frame = hdr + (b"\x00" * (frame_len - 4))
                    frame_duration = samples_per_frame / sample_rate
                    repeat = max(1, int(round(duration_seconds / frame_duration)))
                    return silent_frame * repeat
        i += 1

    repeat = max(1, int(round(duration_seconds / _DEFAULT_FRAME_DURATION)))
    return _DEFAULT_SILENT_FRAME * repeat


def _voice_candidates_for_lang(selected_voice: str, lang: Optional[str] = None) -> list[str]:
    clean_lang = (lang or "").strip().lower().split("-")[0]
    if not clean_lang and "-" in selected_voice:
        clean_lang = selected_voice.split("-", 1)[0].strip().lower()
    clean_lang = clean_lang or "en"
    if clean_lang == "en":
        return _VOICE_FALLBACKS.get(selected_voice, [selected_voice, DEFAULT_VOICE])
    lang_voices = [v["id"] for v in BUILTIN_VOICES_BY_LANG.get(clean_lang, [])]
    candidates = [selected_voice]
    for vid in lang_voices:
        if vid not in candidates:
            candidates.append(vid)
    return candidates


async def synthesize_mp3_bytes(
    text: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
    lang: Optional[str] = None,
) -> bytes:
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Texto vazio para geração de áudio TTS.",
        )

    eff_lang = (lang or "").strip().lower().split("-")[0]
    if not eff_lang and voice and "-" in str(voice):
        eff_lang = str(voice).strip().split("-", 1)[0].lower()
    eff_lang = eff_lang or "en"
    selected_voice = normalize_voice(voice, lang=eff_lang)
    selected_rate = normalize_speech_rate(rate)
    tts_digest = hashlib.sha256(
        f"{clean_text}|{eff_lang}|{selected_voice}|{selected_rate}".encode("utf-8")
    ).hexdigest()[:24]
    cached_tts_path = get_audio_cache_dir() / f"tts_{tts_digest}.mp3"
    if cached_tts_path.exists() and cached_tts_path.stat().st_size > 0:
        try:
            return cached_tts_path.read_bytes()
        except OSError:
            pass
    candidates = _voice_candidates_for_lang(selected_voice, eff_lang)

    last_error: Optional[Exception] = None
    for idx, candidate_voice in enumerate(candidates):
        buffer = io.BytesIO()
        try:
            communicate = edge_tts.Communicate(
                clean_text, voice=candidate_voice, rate=selected_rate
            )
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    buffer.write(chunk["data"])
            audio_bytes = buffer.getvalue()
            if audio_bytes:
                try:
                    cached_tts_path.write_bytes(audio_bytes)
                except OSError:
                    pass
                return audio_bytes
        except Exception as exc:
            last_error = exc
        if idx < len(candidates) - 1:
            await asyncio.sleep(0.4)

    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Falha ao gerar áudio TTS com edge-tts: {last_error or 'nenhum dado de áudio retornado'}",
    )


async def generate_compound_audio_bytes(
    term: str,
    sentence: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
    lang: Optional[str] = None,
) -> bytes:
    clean_term = term.strip()
    clean_sentence = sentence.strip()
    eff_lang = (lang or "").strip().lower().split("-")[0]
    if not eff_lang and voice and "-" in str(voice):
        eff_lang = str(voice).strip().split("-", 1)[0].lower()
    eff_lang = eff_lang or "en"
    selected_voice = normalize_voice(voice, lang=eff_lang)
    selected_rate = normalize_speech_rate(rate)

    if not clean_sentence:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sentença vazia para geração de áudio.",
        )

    if clean_term and clean_term.lower() != clean_sentence.lower():
        term_mp3, sentence_mp3 = await asyncio.gather(
            synthesize_mp3_bytes(clean_term, selected_voice, selected_rate, lang=eff_lang),
            synthesize_mp3_bytes(clean_sentence, selected_voice, selected_rate, lang=eff_lang),
        )
        silence_mp3 = _build_matching_silence_mp3(term_mp3, duration_seconds=1.0)
        return term_mp3 + silence_mp3 + sentence_mp3

    return await synthesize_mp3_bytes(clean_sentence, selected_voice, selected_rate, lang=eff_lang)


async def generate_compound_audio_base64(
    term: str,
    sentence: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
) -> str:
    audio_bytes = await generate_compound_audio_bytes(term, sentence, voice, rate)
    return base64.b64encode(audio_bytes).decode("ascii")


AUDIO_CACHE_MAX_BYTES = int(os.getenv("SM_AUDIO_CACHE_MAX_BYTES", str(500 * 1024 * 1024)))


def get_audio_cache_dir() -> Path:
    cache_dir = Path(os.getenv("APPDATA", ".")) / "SentenceMiner" / "audio_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def prune_audio_cache_lru(
    max_bytes: int = AUDIO_CACHE_MAX_BYTES,
    exclude_paths: Optional[set[Path]] = None,
) -> int:
    """Prune oldest files in audio_cache by mtime when total size exceeds max_bytes."""
    if max_bytes <= 0:
        return 0
    cache_dir = get_audio_cache_dir()
    excluded = {p.resolve() for p in (exclude_paths or set()) if p}
    files: list[tuple[float, int, Path]] = []
    total_size = 0
    try:
        for p in cache_dir.iterdir():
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
        try:
            if fpath.resolve() in excluded:
                continue
            fpath.unlink()
            total_size -= fsize
            removed += 1
        except OSError:
            continue
    return removed


def get_read_along_audio_path(audio_hash: str) -> Path:
    return get_audio_cache_dir() / f"read_along_{audio_hash}.mp3"


def _measure_mp3_bytes_duration(mp3_bytes: bytes) -> float:
    if not mp3_bytes:
        return 0.0
    try:
        from mutagen.mp3 import MP3
        info = MP3(io.BytesIO(mp3_bytes)).info
        dur = float(getattr(info, "length", 0.0) or 0.0)
        if dur > 0:
            return dur
    except Exception:
        pass
    return 0.0


async def _synthesize_segment_with_boundaries(
    seg_text: str,
    candidate_voice: str,
    selected_rate: str,
) -> tuple[bytes, list[dict]]:
    buffer = io.BytesIO()
    boundaries: list[dict] = []
    try:
        communicate = edge_tts.Communicate(
            seg_text,
            voice=candidate_voice,
            rate=selected_rate,
            boundary="WordBoundary",
        )
    except TypeError:
        communicate = edge_tts.Communicate(
            seg_text,
            voice=candidate_voice,
            rate=selected_rate,
        )

    async for chunk in communicate.stream():
        c_type = chunk.get("type")
        if c_type == "audio":
            buffer.write(chunk["data"])
        elif c_type == "WordBoundary":
            word_text = str(chunk.get("text") or "").strip()
            offset_ticks = float(chunk.get("offset") or 0)
            duration_ticks = float(chunk.get("duration") or 0)
            if word_text:
                start_sec = round(offset_ticks / 10_000_000.0, 4)
                end_sec = round((offset_ticks + duration_ticks) / 10_000_000.0, 4)
                boundaries.append(
                    {
                        "text": word_text,
                        "start": start_sec,
                        "end": max(start_sec, end_sec),
                    }
                )
    return buffer.getvalue(), boundaries


async def generate_read_along_tts(
    text: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
    sentences: Optional[list[str]] = None,
) -> dict:
    clean_text = " ".join(str(text or "").split()).strip()
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Texto vazio para leitura guiada TTS.",
        )

    clean_sentences = [
        " ".join(str(s or "").split()).strip()
        for s in (sentences or [])
        if " ".join(str(s or "").split()).strip()
    ]
    if not clean_sentences:
        clean_sentences = [
            s.strip()
            for s in re.split(r"(?<=[.!?。！？])\s+", clean_text)
            if s.strip()
        ] or [clean_text]

    eff_lang = ""
    if voice and "-" in str(voice):
        eff_lang = str(voice).strip().split("-", 1)[0].lower()
    eff_lang = eff_lang or "en"
    selected_voice = normalize_voice(voice, lang=eff_lang)
    selected_rate = normalize_speech_rate(rate)
    sent_sig = "\n".join(clean_sentences)
    cache_hash = hashlib.sha256(
        f"v2|{selected_voice}|{selected_rate}|{clean_text}|{sent_sig}".encode("utf-8")
    ).hexdigest()[:24]

    cache_dir = get_audio_cache_dir()
    mp3_path = cache_dir / f"read_along_{cache_hash}.mp3"
    meta_path = cache_dir / f"read_along_{cache_hash}.json"

    if mp3_path.exists() and mp3_path.stat().st_size > 0 and meta_path.exists():
        try:
            cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(cached_meta, dict) and isinstance(cached_meta.get("boundaries"), list):
                return {
                    "hash": cache_hash,
                    "audio_url": f"/api/tts/read-along-audio/{cache_hash}",
                    "boundaries": cached_meta["boundaries"],
                    "sentence_timings": cached_meta.get("sentence_timings") or [],
                    "cached": True,
                }
        except Exception:
            pass

    candidates = _voice_candidates_for_lang(selected_voice, eff_lang)
    last_error: Optional[Exception] = None

    for idx, candidate_voice in enumerate(candidates):
        full_buffer = io.BytesIO()
        all_boundaries: list[dict] = []
        sentence_timings: list[dict] = []
        cum_sec = 0.0
        try:
            for s_idx, s_text in enumerate(clean_sentences):
                seg_bytes, seg_bounds = await _synthesize_segment_with_boundaries(
                    s_text, candidate_voice, selected_rate
                )
                if not seg_bytes:
                    raise RuntimeError("Segmento de áudio vazio retornado pelo edge-tts.")
                full_buffer.write(seg_bytes)
                seg_dur = _measure_mp3_bytes_duration(seg_bytes)
                if seg_dur <= 0 and seg_bounds:
                    seg_dur = max(float(b.get("end") or 0.0) for b in seg_bounds)
                if seg_dur <= 0:
                    seg_dur = max(0.5, len(s_text) * 0.08)

                seg_start = round(cum_sec, 4)
                seg_end = round(cum_sec + seg_dur, 4)
                sentence_timings.append(
                    {
                        "sentence_index": s_idx,
                        "start": seg_start,
                        "end": seg_end,
                        "text": s_text,
                    }
                )
                for b in seg_bounds:
                    b_start = round(cum_sec + float(b["start"]), 4)
                    b_end = round(cum_sec + float(b["end"]), 4)
                    all_boundaries.append(
                        {
                            "text": b["text"],
                            "start": b_start,
                            "end": max(b_start, b_end),
                        }
                    )
                cum_sec += seg_dur

            audio_bytes = full_buffer.getvalue()
            if audio_bytes:
                mp3_path.write_bytes(audio_bytes)
                meta_path.write_text(
                    json.dumps(
                        {
                            "boundaries": all_boundaries,
                            "sentence_timings": sentence_timings,
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                prune_audio_cache_lru(exclude_paths={mp3_path, meta_path})
                return {
                    "hash": cache_hash,
                    "audio_url": f"/api/tts/read-along-audio/{cache_hash}",
                    "boundaries": all_boundaries,
                    "sentence_timings": sentence_timings,
                    "cached": False,
                }
        except Exception as exc:
            last_error = exc

        if idx < len(candidates) - 1:
            await asyncio.sleep(0.4)

    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Falha ao gerar leitura guiada com edge-tts: {last_error or 'nenhum áudio retornado'}",
    )


def get_dictation_audio_cache_path(
    item_id: int,
    sentence: str,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_SPEECH_RATE,
    lang: str = "en",
) -> Path:
    eff_lang = (lang or "").strip().lower().split("-")[0] or "en"
    selected_voice = normalize_voice(voice, lang=eff_lang)
    selected_rate = normalize_speech_rate(rate)
    clean_sentence = " ".join(str(sentence or "").strip().split())
    digest = hashlib.sha256(
        f"dictation|{item_id}|{eff_lang}|{selected_voice}|{selected_rate}|{clean_sentence}".encode("utf-8")
    ).hexdigest()[:16]
    return get_audio_cache_dir() / f"dictation_{item_id}_{digest}.mp3"


async def ensure_dictation_sentence_audio(
    item_id: int,
    sentence: str,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_SPEECH_RATE,
    lang: str = "en",
) -> Path:
    """
    Generates or reuses an MP3 containing ONLY the full sentence (no isolated
    term prefix, no pause) for spoiler-free audio dictation practice.
    """
    clean_sentence = " ".join(str(sentence or "").strip().split())
    if not clean_sentence:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Frase vazia para gerar áudio de ditado.",
        )

    eff_lang = (lang or "").strip().lower().split("-")[0] or "en"
    selected_voice = normalize_voice(voice, lang=eff_lang)
    selected_rate = normalize_speech_rate(rate)
    mp3_path = get_dictation_audio_cache_path(
        item_id, clean_sentence, selected_voice, selected_rate, lang=eff_lang
    )
    if mp3_path.exists() and mp3_path.stat().st_size > 0:
        return mp3_path

    audio_bytes = await synthesize_mp3_bytes(
        clean_sentence, voice=selected_voice, rate=selected_rate, lang=eff_lang
    )
    mp3_path.write_bytes(audio_bytes)
    prune_audio_cache_lru(exclude_paths={mp3_path})
    return mp3_path


def get_ffmpeg_executable() -> str:
    """Returns a usable ffmpeg binary path (bundled imageio-ffmpeg first, fallback to system PATH)."""
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return sys_ffmpeg
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="FFmpeg não encontrado (instale imageio-ffmpeg ou adicione ffmpeg ao PATH).",
    )


def clip_music_segment_to_mp3(
    source_audio_path: Path,
    music_dir: Path,
    video_id: str,
    start: float,
    end: float,
    pad_sec: float = 0.3,
) -> Path:
    """
    Clips a short MP3 excerpt from a local song file with +/- pad_sec margin
    using ffmpeg, cached inside music_dir for instant reuse in Anki cards.
    """
    if not source_audio_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Arquivo de áudio da música não encontrado em cache.",
        )

    clip_start = max(0.0, float(start) - pad_sec)
    raw_end = float(end) if float(end) > float(start) else float(start) + 4.0
    clip_end = max(clip_start + 0.6, raw_end + pad_sec)
    if clip_end - clip_start > 25.0:
        clip_end = clip_start + 25.0

    digest = hashlib.sha256(
        f"{video_id}|{clip_start:.3f}|{clip_end:.3f}".encode("utf-8")
    ).hexdigest()[:14]
    out_path = music_dir / f"clip_{video_id}_{digest}.mp3"
    if out_path.exists() and out_path.stat().st_size > 0:
        return out_path

    ffmpeg_exe = get_ffmpeg_executable()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-ss",
        f"{clip_start:.3f}",
        "-to",
        f"{clip_end:.3f}",
        "-i",
        str(source_audio_path),
        "-vn",
        "-acodec",
        "libmp3lame",
        "-ab",
        "128k",
        "-ar",
        "44100",
        str(out_path),
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=creationflags,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao recortar áudio da música com ffmpeg: {exc}",
        ) from exc

    if proc.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Falha ao recortar trecho MP3 da música: {(proc.stderr or '')[-240:]}",
        )
    return out_path
