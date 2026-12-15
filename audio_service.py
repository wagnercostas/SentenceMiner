import asyncio
import base64
import hashlib
import io
import json
import os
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


def normalize_voice(voice: Optional[str]) -> str:
    clean = (voice or "").strip()
    if clean in SUPPORTED_VOICES:
        return clean
    return DEFAULT_VOICE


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


async def synthesize_mp3_bytes(
    text: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
) -> bytes:
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Texto vazio para geração de áudio TTS.",
        )

    selected_voice = normalize_voice(voice)
    selected_rate = normalize_speech_rate(rate)
    candidates = _VOICE_FALLBACKS.get(selected_voice, [selected_voice, DEFAULT_VOICE])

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
) -> bytes:
    clean_term = term.strip()
    clean_sentence = sentence.strip()
    selected_voice = normalize_voice(voice)
    selected_rate = normalize_speech_rate(rate)

    if not clean_sentence:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sentença vazia para geração de áudio.",
        )

    if clean_term and clean_term.lower() != clean_sentence.lower():
        term_mp3, sentence_mp3 = await asyncio.gather(
            synthesize_mp3_bytes(clean_term, selected_voice, selected_rate),
            synthesize_mp3_bytes(clean_sentence, selected_voice, selected_rate),
        )
        silence_mp3 = _build_matching_silence_mp3(term_mp3, duration_seconds=1.0)
        return term_mp3 + silence_mp3 + sentence_mp3

    return await synthesize_mp3_bytes(clean_sentence, selected_voice, selected_rate)


async def generate_compound_audio_base64(
    term: str,
    sentence: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
) -> str:
    audio_bytes = await generate_compound_audio_bytes(term, sentence, voice, rate)
    return base64.b64encode(audio_bytes).decode("ascii")


def get_audio_cache_dir() -> Path:
    cache_dir = Path(os.getenv("APPDATA", ".")) / "SentenceMiner" / "audio_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def get_read_along_audio_path(audio_hash: str) -> Path:
    return get_audio_cache_dir() / f"read_along_{audio_hash}.mp3"


async def generate_read_along_tts(
    text: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
) -> dict:
    clean_text = " ".join(str(text or "").split()).strip()
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Texto vazio para leitura guiada TTS.",
        )

    selected_voice = normalize_voice(voice)
    selected_rate = normalize_speech_rate(rate)
    cache_hash = hashlib.sha256(
        f"{selected_voice}|{selected_rate}|{clean_text}".encode("utf-8")
    ).hexdigest()[:24]

    cache_dir = get_audio_cache_dir()
    mp3_path = cache_dir / f"read_along_{cache_hash}.mp3"
    meta_path = cache_dir / f"read_along_{cache_hash}.json"

    if mp3_path.exists() and mp3_path.stat().st_size > 0 and meta_path.exists():
        try:
            cached_boundaries = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(cached_boundaries, list):
                return {
                    "hash": cache_hash,
                    "audio_url": f"/api/tts/read-along-audio/{cache_hash}",
                    "boundaries": cached_boundaries,
                    "cached": True,
                }
        except Exception:
            pass

    candidates = _VOICE_FALLBACKS.get(selected_voice, [selected_voice, DEFAULT_VOICE])
    last_error: Optional[Exception] = None

    for idx, candidate_voice in enumerate(candidates):
        buffer = io.BytesIO()
        boundaries: list[dict] = []
        try:
            try:
                communicate = edge_tts.Communicate(
                    clean_text,
                    voice=candidate_voice,
                    rate=selected_rate,
                    boundary="WordBoundary",
                )
            except TypeError:
                communicate = edge_tts.Communicate(
                    clean_text,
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

            audio_bytes = buffer.getvalue()
            if audio_bytes:
                mp3_path.write_bytes(audio_bytes)
                meta_path.write_text(
                    json.dumps(boundaries, ensure_ascii=False), encoding="utf-8"
                )
                return {
                    "hash": cache_hash,
                    "audio_url": f"/api/tts/read-along-audio/{cache_hash}",
                    "boundaries": boundaries,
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
) -> Path:
    selected_voice = normalize_voice(voice)
    selected_rate = normalize_speech_rate(rate)
    clean_sentence = " ".join(str(sentence or "").strip().split())
    digest = hashlib.sha256(
        f"dictation|{item_id}|{selected_voice}|{selected_rate}|{clean_sentence}".encode("utf-8")
    ).hexdigest()[:16]
    return get_audio_cache_dir() / f"dictation_{item_id}_{digest}.mp3"


async def ensure_dictation_sentence_audio(
    item_id: int,
    sentence: str,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_SPEECH_RATE,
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

    selected_voice = normalize_voice(voice)
    selected_rate = normalize_speech_rate(rate)
    mp3_path = get_dictation_audio_cache_path(
        item_id, clean_sentence, selected_voice, selected_rate
    )
    if mp3_path.exists() and mp3_path.stat().st_size > 0:
        return mp3_path

    audio_bytes = await synthesize_mp3_bytes(
        clean_sentence, voice=selected_voice, rate=selected_rate
    )
    mp3_path.write_bytes(audio_bytes)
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
