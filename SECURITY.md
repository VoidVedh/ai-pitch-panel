# Security Policy

## Threat Model & Built-In Controls

AI Pitch Panel treats every submitted repository, live web page, uploaded APK, speech transcript, and LLM output as **untrusted input**.

| Threat | Defense Implemented |
| :--- | :--- |
| **Arbitrary code execution from repos / APKs** | Shallow `git clone` with `core.symlinks=false`, `core.hooksPath=/dev/null`, `submodule.recurse=false`; AST/regex static route parsing only; `.apk` inspected via safe ZIP/manifest parser without host execution. |
| **SSRF & DNS rebinding** | Strict `ALLOWED_HOSTS` allowlist, single DNS resolution with IP pinning (`Host` + TLS `sni_hostname`), IPv4-mapped/6to4/Teredo IPv6 unwrapping, and unconditional blocking of all cloud metadata networks (`169.254.0.0/16`, `100.64.0.0/10`, `fd00:ec2::/32`, `metadata.google.internal`). Playwright enforces the same allowlist on all sub-requests. |
| **Side-effectful probing** | Zero routes are probed automatically. Side-effectful GET paths (`/logout`, `/delete`, `/reset`, etc.) are flagged and require explicit opt-in; destructive HTTP methods (`DELETE`, `PUT`, `PATCH`) are aborted in Playwright. |
| **Exposed secrets in repos or logs** | `detect-secrets` + `gitleaks` redact secrets before storage or LLM calls without damaging normal code. Structured JSON access logs (`pitch_panel/logging_config.py`) never log bodies, query strings, passwords, tokens, or pitch text. |
| **Account & session security** | Argon2id password hashing, SHA-256 hashed session tokens in `HttpOnly` / `SameSite=Lax` / `Secure` cookies, constant-time CSRF tokens on mutations, sliding-window rate limits, private project ownership isolation, and Fernet authenticated encryption for GitHub PATs and test credentials. |
| **Biometric & voice privacy** | 100% local Faster-Whisper STT & Piper ONNX TTS with zero stored audio/video; opt-in local MediaPipe FaceLandmarker with `outputFaceBlendshapes: false` (no emotion detection); stuttering is never scored; private delivery notes stay strictly client-side. |

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

1. Use GitHub's **Private Vulnerability Reporting** (Security Advisories) on this repository, or email the maintainer directly with reproduction steps, affected component, and impact.
2. You will receive an acknowledgement within 72 hours and a remediation timeline once triaged.
3. Please allow reasonable time for a fix and release before public disclosure.
