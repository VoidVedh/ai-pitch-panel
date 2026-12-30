import pytest, app
from fastapi import HTTPException

def test_blocks_unlisted_and_metadata():
    app.ALLOWED = {"169.254.169.254"}
    for u in ("http://example.com", "http://169.254.169.254"):
        with pytest.raises(HTTPException): app.check_url(u)

def test_redacts():
    assert "hunter2abc" not in app.redact('password = "hunter2abc"')

def test_two_questions_per_section(monkeypatch):
    app.DB["t"] = {"files": {}, "features": [], "questions": []}
    n = iter(range(9))
    monkeypatch.setattr(app, "ask_model", lambda *a: {"shark": "Code", "question": f"q{next(n)}"})
    for _ in range(4): app.pitch("t", app.Pitch(section="Demo", text="x"))
    assert len(app.DB["t"]["questions"]) == 2
