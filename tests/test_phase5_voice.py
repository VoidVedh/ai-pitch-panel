"""Phase 5 tests: real local server STT (faster-whisper), real local TTS (piper-tts),
English/Hindi/Marathi/mixed support, license checks, zero audio storage, and fallbacks."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
from pitch_panel.auth import RATE_LIMITER
from pitch_panel.db import init_db
from pitch_panel.voice import (
    PIPER_VOICE_CATALOG,
    _select_voice_entry,
    get_voice_status,
    normalize_lang_code,
    synthesize_speech_wav,
    transcribe_audio_bytes,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def p5_env(tmp_path, monkeypatch):
    db_file = tmp_path / "phase5.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    # Cache downloaded models in shared workspace data/ so repeated runs stay fast
    shared_voices = ROOT / "data" / "voices"
    shared_voices.mkdir(parents=True, exist_ok=True)
    shared_whisper = ROOT / "data" / "whisper_models"
    shared_whisper.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VOICES_DIR", str(shared_voices))
    monkeypatch.setenv("WHISPER_DIR", str(shared_whisper))
    RATE_LIMITER.reset()
    init_db(db_file)
    return tmp_path


def test_language_normalization_and_license_defaults(p5_env, monkeypatch):
    assert normalize_lang_code("en-IN") == "en"
    assert normalize_lang_code("hi-IN") == "hi"
    assert normalize_lang_code("mr-IN") == "mr"
    assert normalize_lang_code("mixed") == "mixed"

    # By default, non-commercial voices are NOT enabled
    monkeypatch.delenv("ALLOW_NONCOMMERCIAL_VOICES", raising=False)
    for lang in ("en-IN", "hi-IN", "mr-IN", "mixed"):
        entry = _select_voice_entry(lang)
        assert entry["commercial_ok"] is True

    # Opting into ALLOW_NONCOMMERCIAL_VOICES=1 unlocks the NC Hindi voice explicitly
    monkeypatch.setenv("ALLOW_NONCOMMERCIAL_VOICES", "1")
    assert _select_voice_entry("hi-IN")["voice_id"] == PIPER_VOICE_CATALOG["hi_nc"]["voice_id"]

    # Confirm frontend app.js does NOT call browser cloud SpeechRecognition
    app_js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "webkitSpeechRecognition" not in app_js
    assert "window.SpeechRecognition" not in app_js
    assert "/api/voice/transcribe" in app_js
    assert "/api/voice/speak" in app_js


def test_voice_api_security_csrf_and_offline_fallback(p5_env, monkeypatch):
    client = TestClient(app.app)
    reg = client.post(
        "/api/auth/register",
        json={"email": "voice@company.com", "display_name": "Voice Dev", "password": "VoiceStrongPass123!"},
    ).json()
    csrf = reg["csrf_token"]

    status_resp = client.get("/api/voice/status")
    assert status_resp.status_code == 200
    st = status_resp.json()
    assert st["stt"]["local_only"] is True
    assert st["stt"]["audio_stored"] is False
    assert st["tts"]["local_only"] is True
    assert "indic-conformer" in st["stt"]["indic_conformer_note"].lower()

    # Missing CSRF rejected
    assert client.post("/api/voice/speak", json={"text": "hello", "language": "en-IN"}).status_code == 403

    # Empty audio rejected cleanly
    empty_resp = client.post(
        "/api/voice/transcribe",
        headers={"X-CSRF-Token": csrf},
        files={"audio": ("empty.wav", b"", "audio/wav")},
        data={"language": "en-IN"},
    )
    assert empty_resp.status_code == 400

    # Offline TTS fallback returns clean 503 with fallback hint (no 500 crash)
    monkeypatch.setenv("VOICES_DIR", str(p5_env / "empty_voices"))
    monkeypatch.setenv("DISABLE_VOICE_DOWNLOAD", "1")
    from pitch_panel import voice as voice_mod
    voice_mod._PIPER_VOICES.clear()
    off = client.post(
        "/api/voice/speak",
        headers={"X-CSRF-Token": csrf},
        json={"text": "Fallback check", "language": "en-IN"},
    )
    assert off.status_code == 503
    assert "on-screen text" in off.json()["detail"].lower()


def test_real_local_piper_tts_and_faster_whisper_stt_roundtrip(p5_env):
    """Real end-to-end local voice test: Piper ONNX TTS -> WAV bytes -> Faster-Whisper local STT."""
    client = TestClient(app.app)
    reg = client.post(
        "/api/auth/register",
        json={"email": "rt@company.com", "display_name": "Roundtrip Dev", "password": "RoundtripPass123!"},
    ).json()
    csrf = reg["csrf_token"]

    # 1. Real English local Piper TTS (CC-BY-4.0)
    en_resp = client.post(
        "/api/voice/speak",
        headers={"X-CSRF-Token": csrf},
        json={"text": "Our FastAPI service uses SQLite and HTTPS for security.", "language": "en-IN"},
    )
    assert en_resp.status_code == 200, en_resp.text
    assert en_resp.headers["content-type"].startswith("audio/wav")
    assert en_resp.content[:4] == b"RIFF"
    assert len(en_resp.content) > 4000

    # 2. Real Marathi/Devanagari local Piper TTS (CC-BY-SA-4.0)
    mr_resp = client.post(
        "/api/voice/speak",
        headers={"X-CSRF-Token": csrf},
        json={"text": "आमचा प्रकल्प सुरक्षित आहे आणि API वेगाने काम करते.", "language": "mr-IN"},
    )
    assert mr_resp.status_code == 200, mr_resp.text
    assert mr_resp.content[:4] == b"RIFF"
    assert len(mr_resp.content) > 4000

    # 3. Real Faster-Whisper local server STT on the synthesized English WAV
    stt_resp = client.post(
        "/api/voice/transcribe",
        headers={"X-CSRF-Token": csrf},
        files={"audio": ("pitch.wav", en_resp.content, "audio/wav")},
        data={"language": "en-IN"},
    )
    assert stt_resp.status_code == 200, stt_resp.text
    stt_data = stt_resp.json()
    assert stt_data["audio_stored"] is False
    transcript_lower = stt_data["text"].lower()
    # Verify real speech recognition recovered technical terms locally!
    assert any(term in transcript_lower for term in ("fastapi", "fast api", "sqlite", "sql", "https", "security")), stt_data

    # 4. Verify ZERO user audio files were stored in the data directory!
    saved_wavs = list(p5_env.rglob("*.wav")) + list(p5_env.rglob("*.webm"))
    assert saved_wavs == []
