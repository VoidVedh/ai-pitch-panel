"""Phase 5: Local server-side Speech-to-Text (faster-whisper) and Text-to-Speech (piper-tts).

Privacy & security guarantees:
- Audio NEVER leaves this server to external cloud speech APIs.
- Uploaded audio bytes are processed strictly in ephemeral temp directories and deleted
  immediately in `finally:` — zero audio files are persisted on disk or in SQLite.
- Synthesized TTS audio is rendered in memory (`io.BytesIO`) and never written to disk.
- Transcripts are passed through the proven secret scanner (`redact`) before returning.
- Only license-checked open voices are enabled by default; non-commercial voices require
  explicit admin opt-in (`ALLOW_NONCOMMERCIAL_VOICES=1`).
"""

from __future__ import annotations

import io
import os
import threading
import wave
from pathlib import Path
from typing import Any

import av
import httpx
import numpy as np
from fastapi import HTTPException

from pitch_panel.db import get_db_path
from pitch_panel.security import redact

MAX_AUDIO_BYTES = int(os.getenv("MAX_AUDIO_MB", "15")) * 1024 * 1024
DEFAULT_WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
DEFAULT_STT_ENGINE = os.getenv("STT_ENGINE", "faster-whisper")

# Technical vocabulary prompt keeps engineering terms in English even during Hindi/Marathi speech.
TECH_INITIAL_PROMPTS: dict[str, str] = {
    "en": (
        "Technical software project pitch discussing API, REST, FastAPI, Express, Flask, Django, "
        "Spring Boot, Next.js, SQLite, PostgreSQL, Docker, Kubernetes, GitHub, OAuth, JWT, CSRF, "
        "HTTPS, Playwright, ChromaDB, latency, authentication, and deployment."
    ),
    "hi": (
        "यह सॉफ्टवेयर प्रोजेक्ट का technical pitch है जिसमें API, FastAPI, Express, Flask, SQLite, "
        "Docker, GitHub, OAuth, JWT, CSRF, HTTPS, Playwright, ChromaDB, login, password, database, "
        "endpoint और deployment जैसे English technical terms आते हैं।"
    ),
    "mr": (
        "हा सॉफ्टवेअर प्रोजेक्टचा technical pitch आहे ज्यामध्ये API, FastAPI, Express, Flask, SQLite, "
        "Docker, GitHub, OAuth, JWT, CSRF, HTTPS, Playwright, ChromaDB, login, password, database, "
        "endpoint आणि deployment हे English technical terms वापरले जातात."
    ),
    "mixed": (
        "Multilingual English, Hindi (हिन्दी), and Marathi (मराठी) technical software pitch keeping "
        "API, FastAPI, SQLite, Docker, GitHub, OAuth, JWT, HTTPS, login, password, endpoint, "
        "database, latency, Playwright, and ChromaDB in English."
    ),
}

# Verified Piper ONNX voice catalog (from official rhasspy/piper-voices MODEL_CARDs).
PIPER_VOICE_CATALOG: dict[str, dict[str, Any]] = {
    "en": {
        "voice_id": "en_US-libritts_r-medium",
        "path_prefix": "en/en_US/libritts_r/medium/en_US-libritts_r-medium",
        "license": "CC-BY-4.0 (OpenSLR-141)",
        "commercial_ok": True,
        "speaker_id": 0,
    },
    "mr": {
        "voice_id": "mr_IN-google-medium",
        "path_prefix": "mr/mr_IN/google/medium/mr_IN-google-medium",
        "license": "CC-BY-SA-4.0 (OpenSLR-64)",
        "commercial_ok": True,
        "speaker_id": 0,
    },
    # Note: hi_IN-pratham-medium / priyamvada-medium are CC-BY-NC-SA-4.0 (non-commercial) and
    # hi_IN-rohan-medium uses IITM IndicTTS license. By default, commercial deployments reuse
    # CC-BY-SA-4.0 Devanagari mr_IN-google-medium for Hindi unless admin opts into NC/custom voices.
    "hi": {
        "voice_id": "mr_IN-google-medium",
        "path_prefix": "mr/mr_IN/google/medium/mr_IN-google-medium",
        "license": "CC-BY-SA-4.0 (OpenSLR-64 Devanagari fallback; set ALLOW_NONCOMMERCIAL_VOICES=1 for hi_IN-pratham-medium)",
        "commercial_ok": True,
        "speaker_id": 0,
    },
    "hi_nc": {
        "voice_id": "hi_IN-pratham-medium",
        "path_prefix": "hi/hi_IN/pratham/medium/hi_IN-pratham-medium",
        "license": "CC-BY-NC-SA-4.0 (Non-Commercial; requires admin opt-in)",
        "commercial_ok": False,
        "speaker_id": None,
    },
}

_PIPER_HF_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

_STT_LOCK = threading.Lock()
_WHISPER_INSTANCE: Any = None
_WHISPER_LOADED_NAME: str = ""

_TTS_LOCK = threading.Lock()
_PIPER_VOICES: dict[str, Any] = {}


def normalize_lang_code(lang: str | None) -> str:
    raw = (lang or "en").strip().lower()
    if raw.startswith("hi"):
        return "hi"
    if raw.startswith("mr"):
        return "mr"
    if raw in ("mixed", "auto", "hinglish"):
        return "mixed"
    return "en"


def get_voices_dir() -> Path:
    custom = os.getenv("VOICES_DIR")
    d = Path(custom) if custom else (get_db_path().parent / "voices")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get_whisper_model():
    global _WHISPER_INSTANCE, _WHISPER_LOADED_NAME
    model_name = os.getenv("WHISPER_MODEL", DEFAULT_WHISPER_MODEL)
    with _STT_LOCK:
        if _WHISPER_INSTANCE is not None and _WHISPER_LOADED_NAME == model_name:
            return _WHISPER_INSTANCE
        from faster_whisper import WhisperModel

        custom_dir = os.getenv("WHISPER_DIR")
        download_root = str(Path(custom_dir) if custom_dir else (get_db_path().parent / "whisper_models"))
        Path(download_root).mkdir(parents=True, exist_ok=True)
        _WHISPER_INSTANCE = WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
            download_root=download_root,
        )
        _WHISPER_LOADED_NAME = model_name
        return _WHISPER_INSTANCE


def _decode_audio_to_16k_mono(audio_bytes: bytes) -> np.ndarray:
    """Decode webm/ogg/wav/mp4/mp3 bytes purely in memory to 16 kHz mono float32 PCM (av 14–19+ safe)."""
    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    chunks: list[np.ndarray] = []
    with av.open(io.BytesIO(audio_bytes), mode="r") as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            raise HTTPException(400, "Uploaded clip contains no audio track.")
        for frame in container.decode(audio_streams[0]):
            for resampled in resampler.resample(frame):
                arr = resampled.to_ndarray()
                chunks.append(arr.reshape(-1).astype(np.float32))
        for flushed in resampler.resample(None):
            arr = flushed.to_ndarray()
            chunks.append(arr.reshape(-1).astype(np.float32))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks, axis=0)


def transcribe_audio_bytes(
    audio_bytes: bytes,
    *,
    filename: str = "recording.webm",
    language: str = "en-IN",
) -> dict[str, Any]:
    """Transcribe uploaded audio purely in memory on our local server; zero audio stored on disk."""
    del filename
    if not audio_bytes:
        raise HTTPException(400, "No audio data received.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(413, f"Audio clip exceeds {MAX_AUDIO_BYTES // (1024 * 1024)} MB limit.")

    norm_lang = normalize_lang_code(language)
    whisper_lang = None if norm_lang == "mixed" else norm_lang
    prompt = TECH_INITIAL_PROMPTS.get(norm_lang, TECH_INITIAL_PROMPTS["en"])

    try:
        audio_pcm = _decode_audio_to_16k_mono(audio_bytes)
        if audio_pcm.size == 0:
            raise HTTPException(400, "Audio clip is empty.")
        model = _get_whisper_model()
        segments, info = model.transcribe(
            audio_pcm,
            language=whisper_lang,
            initial_prompt=prompt,
            beam_size=3,
            vad_filter=True,
            condition_on_previous_text=True,
        )
        pieces = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
        raw_text = " ".join(pieces).strip()
        clean_text = redact(raw_text) if raw_text else ""
        return {
            "text": clean_text,
            "detected_language": getattr(info, "language", norm_lang) or norm_lang,
            "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
            "duration_seconds": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "engine": f"faster-whisper ({os.getenv('WHISPER_MODEL', DEFAULT_WHISPER_MODEL)}, local int8)",
            "audio_stored": False,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            502,
            f"Local speech-to-text failed ({type(exc).__name__}). You can type your pitch directly instead.",
        ) from exc


def _select_voice_entry(lang: str) -> dict[str, Any]:
    norm = normalize_lang_code(lang)
    if norm == "hi" and os.getenv("ALLOW_NONCOMMERCIAL_VOICES", "").lower() in ("1", "true", "yes"):
        return PIPER_VOICE_CATALOG["hi_nc"]
    if norm == "mixed":
        return PIPER_VOICE_CATALOG["en"]
    return PIPER_VOICE_CATALOG.get(norm, PIPER_VOICE_CATALOG["en"])


def _ensure_piper_voice_files(entry: dict[str, Any]) -> tuple[Path, Path]:
    vdir = get_voices_dir()
    vid = entry["voice_id"]
    onnx_path = vdir / f"{vid}.onnx"
    cfg_path = vdir / f"{vid}.onnx.json"
    if onnx_path.is_file() and cfg_path.is_file():
        return onnx_path, cfg_path

    if os.getenv("DISABLE_VOICE_DOWNLOAD", "").lower() in ("1", "true", "yes"):
        raise FileNotFoundError(f"Voice model '{vid}' is not cached locally and downloads are disabled.")

    prefix = entry["path_prefix"]
    for ext, dest in ((".onnx", onnx_path), (".onnx.json", cfg_path)):
        url = f"{_PIPER_HF_BASE}/{prefix}{ext}"
        tmp_dest = dest.with_suffix(dest.suffix + ".part")
        with httpx.stream("GET", url, follow_redirects=True, timeout=90.0) as r:
            r.raise_for_status()
            with open(tmp_dest, "wb") as out:
                for chunk in r.iter_bytes(chunk_size=65536):
                    out.write(chunk)
        tmp_dest.replace(dest)
    return onnx_path, cfg_path


def _get_piper_voice(entry: dict[str, Any]):
    vid = entry["voice_id"]
    with _TTS_LOCK:
        voice = _PIPER_VOICES.get(vid)
        if voice is not None:
            return voice
        onnx_path, cfg_path = _ensure_piper_voice_files(entry)
        from piper_tts import PiperVoice

        voice = PiperVoice.load(str(onnx_path), config_path=str(cfg_path))
        _PIPER_VOICES[vid] = voice
        return voice


def synthesize_speech_wav(text: str, *, language: str = "en-IN") -> dict[str, Any]:
    """Synthesize speech purely in memory via local Piper ONNX TTS; never writes audio files to disk."""
    clean = (text or "").strip()[:1200]
    if not clean:
        raise HTTPException(400, "Text is required for speech synthesis.")

    # Auto-switch voice to Devanagari if text contains Devanagari characters
    has_devanagari = any("\u0900" <= ch <= "\u097f" for ch in clean)
    effective_lang = language
    if has_devanagari and normalize_lang_code(language) in ("en", "mixed"):
        effective_lang = "mr"

    entry = _select_voice_entry(effective_lang)
    try:
        voice = _get_piper_voice(entry)
        from piper_tts.config import SynthesisConfig

        syn_cfg = SynthesisConfig(speaker_id=entry.get("speaker_id")) if entry.get("speaker_id") is not None else None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            voice.synthesize_wav(clean, wf, syn_config=syn_cfg)
        wav_bytes = buf.getvalue()
        return {
            "wav_bytes": wav_bytes,
            "voice_id": entry["voice_id"],
            "license": entry["license"],
            "engine": "piper-tts (local ONNX)",
            "audio_stored": False,
        }
    except Exception as exc:
        raise HTTPException(
            503,
            f"Local TTS voice unavailable ({exc}); display on-screen text as fallback.",
        ) from exc


def get_voice_status() -> dict[str, Any]:
    vdir = get_voices_dir()
    cached_voices = sorted(p.stem for p in vdir.glob("*.onnx"))
    return {
        "stt": {
            "engine": "faster-whisper",
            "model": os.getenv("WHISPER_MODEL", DEFAULT_WHISPER_MODEL),
            "license": "MIT",
            "local_only": True,
            "audio_stored": False,
            "supported_languages": ["en-IN", "hi-IN", "mr-IN", "mixed"],
            "indic_conformer_note": (
                "ai4bharat/indic-conformer-600m-multilingual (MIT) is evaluated in docs/VOICE_EVALUATION.md; "
                "requires Hugging Face login & license acceptance (HF_TOKEN) because the HF repo is gated."
            ),
        },
        "tts": {
            "engine": "piper-tts",
            "license": "MIT engine; CC-BY-4.0 / CC-BY-SA-4.0 default voices",
            "local_only": True,
            "audio_stored": False,
            "cached_voices": cached_voices,
            "default_voices": {
                k: {"voice_id": v["voice_id"], "license": v["license"], "commercial_ok": v["commercial_ok"]}
                for k, v in PIPER_VOICE_CATALOG.items()
                if k in ("en", "hi", "mr")
            },
            "fallback": "On-screen text is always shown if TTS is muted or unavailable.",
        },
    }
