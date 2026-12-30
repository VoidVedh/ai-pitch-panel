"""Ollama client with strict Pydantic output validation, single retry, and embeddings."""

from __future__ import annotations

import json
import os
from typing import Any, Literal, TypeVar

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_MODEL = os.getenv("MODEL", "qwen2.5:7b")
DEFAULT_EMBED_MODEL = os.getenv("EMBED_MODEL", "bge-m3")

SharkName = Literal["Market", "Code", "UI/UX", "Logic", "Security"]
T = TypeVar("T", bound=BaseModel)


class SharkQuestionResponse(BaseModel):
    """Strict schema for shark moderator question output."""

    model_config = ConfigDict(extra="forbid")

    shark: SharkName | None = None
    claim: str = ""
    evidence: str = ""
    question: str = ""
    better_answer: str = ""

    @model_validator(mode="after")
    def validate_required_when_shark_present(self) -> "SharkQuestionResponse":
        self.claim = (self.claim or "").strip()
        self.evidence = (self.evidence or "").strip()
        self.question = (self.question or "").strip()
        self.better_answer = (self.better_answer or "").strip()
        if self.shark is not None:
            missing = [
                name
                for name in ("claim", "evidence", "question", "better_answer")
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(
                    f"When 'shark' is set ({self.shark}), non-empty fields are required: {', '.join(missing)}"
                )
        return self


class ExtractedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str = Field(..., min_length=2)
    english_terms: list[str] = Field(default_factory=list)
    category: Literal["feature", "security", "performance", "ux", "market", "architecture", "other"] = "feature"


class ClaimExtractionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detected_language: Literal["en", "hi", "mr", "mixed"] = "en"
    claims: list[ExtractedClaim] = Field(default_factory=list)


def _post_ollama_chat(
    messages: list[dict[str, str]],
    *,
    model: str,
    ollama_url: str,
    num_ctx: int,
    num_predict: int = 320,
    json_schema: dict[str, Any] | None = None,
    timeout: float = 180.0,
) -> str:
    del json_schema  # Use fast format="json" on Ollama; enforce strict Pydantic schema + retry in Python.
    url = f"{ollama_url.rstrip('/')}/api/chat"
    payload: dict[str, Any] = {
        "model": model,
        "stream": False,
        "keep_alive": "10m",
        "format": "json",
        "options": {"num_ctx": num_ctx, "num_predict": num_predict, "temperature": 0.2, "repeat_penalty": 1.1},
        "messages": messages,
    }
    try:
        r = httpx.post(url, json=payload, timeout=timeout)
        r.raise_for_status()
        body = r.json()
        content = body["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("Ollama message content is not a string")
        return content
    except httpx.HTTPError as exc:
        raise HTTPException(
            503,
            f"Could not reach local Ollama model '{model}'. Check that Ollama is running and the model is pulled.",
        ) from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            502,
            f"Ollama returned an unreadable response envelope: {exc}",
        ) from exc


def call_ollama_structured(
    system: str,
    user: str,
    schema: type[T],
    *,
    model: str | None = None,
    ollama_url: str | None = None,
    num_ctx: int | None = None,
    num_predict: int = 320,
    max_retries: int = 1,
    transport_fn=None,
) -> T:
    """Call Ollama, validate output against strict Pydantic schema, retry once on error, or fail clearly."""
    active_model = model or os.getenv("MODEL", DEFAULT_MODEL)
    active_url = ollama_url or os.getenv("OLLAMA_URL", OLLAMA_URL)
    active_ctx = num_ctx if num_ctx is not None else int(os.getenv("NUM_CTX", "4096"))
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    json_schema = schema.model_json_schema()
    last_error = ""

    for attempt in range(max_retries + 1):
        if transport_fn is not None:
            raw_content = transport_fn(messages, json_schema=json_schema, num_ctx=active_ctx)
        else:
            raw_content = _post_ollama_chat(
                messages,
                model=active_model,
                ollama_url=active_url,
                num_ctx=active_ctx,
                num_predict=num_predict,
                json_schema=json_schema,
            )

        try:
            parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
            return schema.model_validate(parsed)
        except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as exc:
            last_error = str(exc)
            if attempt < max_retries:
                messages.append({"role": "assistant", "content": str(raw_content)[:1500]})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous JSON response failed strict schema validation: "
                            f"{last_error[:600]}. "
                            "Reply ONLY with a single valid JSON object matching the exact required schema and keys."
                        ),
                    }
                )
            else:
                raise HTTPException(
                    502,
                    f"AI model output failed schema validation after {max_retries + 1} attempts. "
                    f"Please try again. Details: {last_error[:300]}",
                ) from exc

    raise HTTPException(502, f"AI model validation failed: {last_error[:300]}")


def embed_texts(
    texts: list[str],
    *,
    embed_model: str | None = None,
    ollama_url: str | None = None,
    timeout: float = 60.0,
) -> list[list[float]] | None:
    """Compute dense multilingual embeddings via Ollama /api/embed (returns None if unavailable)."""
    if not texts:
        return []
    active_model = embed_model or os.getenv("EMBED_MODEL", DEFAULT_EMBED_MODEL)
    active_url = ollama_url or os.getenv("OLLAMA_URL", OLLAMA_URL)
    url = f"{active_url.rstrip('/')}/api/embed"
    try:
        r = httpx.post(url, json={"model": active_model, "input": texts, "keep_alive": "30s"}, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        embeddings = data.get("embeddings")
        if isinstance(embeddings, list) and len(embeddings) == len(texts):
            return embeddings
        return None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None
