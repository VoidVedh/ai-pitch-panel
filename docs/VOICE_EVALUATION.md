# Local Speech-to-Text (STT) & Text-to-Speech (TTS) Evaluation

This document records the hardware, license, and language evaluation conducted for **AI Pitch Panel** on Apple M2 (16 GB unified memory, macOS arm64) and standard Linux CPU/Docker hosts.

## Privacy Requirement
Browser `SpeechRecognition` / `webkitSpeechRecognition` APIs send microphone audio to external vendor cloud servers (Google/Apple/Microsoft). AI Pitch Panel replaces browser speech recognition with **local server-side STT** (`POST /api/voice/transcribe`) and **local server-side TTS** (`POST /api/voice/speak`) so audio never leaves our host and is never stored on disk.

## 1. Speech-to-Text (STT) Models Evaluated

| Model | License | Disk / RAM (CPU int8) | EN / HI / MR + Code-Switching | Access / Gating | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`faster-whisper` (`small`, CTranslate2 int8)** | **MIT** | ~480 MB / ~600 MB | Good EN, HI, MR & Hinglish/Marathi-English with technical `initial_prompt` | Ungated, auto-downloads cleanly | **Selected default** (fits comfortably alongside 4.7 GB `qwen2.5:7b` + 1.2 GB `bge-m3` inside 16 GB RAM) |
| **`faster-whisper` (`medium` or `large-v3-turbo`, int8)** | **MIT** | ~1.5 GB / ~1.8 GB | Stronger HI/MR accuracy & technical code-switching | Ungated | **Configurable upgrade** via `WHISPER_MODEL=medium` or `large-v3-turbo` on hosts with >= 16–24 GB RAM |
| **`ai4bharat/indic-conformer-600m-multilingual`** | **MIT** | ~1.2–2.4 GB | Excellent native Hindi & Marathi WER (22 Indian languages) | **Gated on Hugging Face** (requires user login + accepting model terms + `HF_TOKEN`) | **Optional enterprise Indic upgrade** — requires human license acceptance on HF before enabling |

## 2. Text-to-Speech (TTS) Models Evaluated (`piper-tts` ONNX, MIT Engine)

| Language | Voice ID | Dataset License | Commercial Internal Use? | Decision |
| :--- | :--- | :--- | :--- | :--- |
| **English** | `en_US-libritts_r-medium` | **CC-BY 4.0** (OpenSLR-141) | Yes (with attribution) | **Selected default for English** |
| **Marathi** | `mr_IN-google-medium` | **CC-BY-SA 4.0** (OpenSLR-64) | Yes (with attribution/share-alike) | **Selected default for Marathi** |
| **Hindi** | `hi_IN-pratham-medium` / `hi_IN-priyamvada-medium` | **CC-BY-NC-SA 4.0** (Non-Commercial!) | **No** without separate licensing | **Disabled by default**; requires explicit `ALLOW_NONCOMMERCIAL_VOICES=1` for non-commercial eval |
| **Hindi** | `hi_IN-rohan-medium` | IITM IndicTTS custom license | Requires legal review | Not auto-enabled; default commercial Hindi uses CC-BY-SA 4.0 Devanagari (`mr_IN-google-medium`) or on-screen text |

## 3. Fallbacks (Zero Hard Failures)
- **STT fallback**: Employees can always type directly into the pitch and answer boxes if microphone permissions are unavailable or STT is busy.
- **TTS fallback**: Every shark question, follow-up, and coaching note is rendered on screen immediately; local audio playback is optional and gracefully degrades to on-screen text if muted or offline.
