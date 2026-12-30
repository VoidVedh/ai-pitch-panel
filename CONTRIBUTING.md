# Contributing to AI Pitch Panel

Thank you for your interest in contributing to **AI Pitch Panel**!

## Development Setup

```bash
git clone https://github.com/VoidVedh/ai-pitch-panel.git
cd ai-pitch-panel
make setup
```

Make sure local Ollama is running and has at least one chat model (`qwen2.5:3b` or `qwen2.5:7b`) plus `bge-m3` pulled:

```bash
ollama serve &
ollama pull qwen2.5:3b
ollama pull bge-m3
```

## Running Tests

Every pull request must pass all automated checks without introducing mock data or placeholders into production code (fakes are allowed strictly in unit tests):

```bash
# Fast unit, security, DB, ChromaDB, Playwright explorer, voice, report, backup & JS tests
make test

# End-to-end Playwright browser tests against real local Ollama
make test-e2e
```

## Engineering & Security Standards

1. **Never execute submitted code** (repositories or APKs).
2. **Preserve strict allowlisting & SSRF protections** — all outbound HTTP checks must go through `pitch_panel.security.resolve_and_pin_url` / `safe_http_get`.
3. **Never send project data, audio, or video to external cloud services.**
4. **Never store audio or video, never add emotion detection, and never score stuttering.**
5. **Keep delivery coaching notes strictly client-side and private to the employee.**
6. **Add a regression test** for every bug fix or new capability.

## Pull Request Process

1. Branch from `main` using a descriptive branch name (`feat/...`, `fix/...`, `docs/...`).
2. Keep commits focused and well-scoped.
3. Run `make test` locally and update relevant documentation (`README.md`, `docs/ADMIN_GUIDE.md`, or `docs/USER_GUIDE.md`).
4. Open a PR filling out the pull request template.
