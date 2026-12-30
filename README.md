# AI Pitch Panel (core version)
Needs Python 3.10+, git and Ollama.

    pip install -r requirements.txt
    ollama pull qwen2.5:7b
    ALLOWED_HOSTS=your-app-host.com uvicorn app:app --host 127.0.0.1 --port 8000

Open http://localhost:8000. ALLOWED_HOSTS takes hostnames without port, comma separated. Set MODEL to use another model.
Tests: `python -m pytest`

Keep it on localhost: there is no login yet.
