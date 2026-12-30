"""Token budgeting and input chunking to prevent silent LLM context overflow."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

try:
    import tiktoken

    _ENCODING = tiktoken.get_encoding("cl100k_base")
except Exception:
    _ENCODING = None

DEFAULT_NUM_CTX = 8192
DEFAULT_RESERVED_RESPONSE = 1024
SAFETY_MULTIPLIER = 1.15  # account for tokenizer differences vs Qwen2.5 BPE


def estimate_tokens(text: str) -> int:
    """Conservatively estimate token count (handles Latin + Devanagari/Unicode safely)."""
    if not text:
        return 0
    if _ENCODING is not None:
        try:
            return int(len(_ENCODING.encode(text, disallowed_special=())) * SAFETY_MULTIPLIER) + 1
        except Exception:
            pass
    # Conservative offline fallback: non-ASCII scripts (Devanagari, CJK, etc.) tokenize denser per char
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    non_ascii_chars = len(text) - ascii_chars
    est = ascii_chars * 0.35 + non_ascii_chars * 1.5
    return max(1, int(est * SAFETY_MULTIPLIER) + 1)


# Split sentences on English punctuation, Devanagari danda (। / ॥), or newlines
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।॥\n])\s+")


def chunk_text(text: str, max_tokens: int = 1200, overlap_tokens: int = 80) -> list[str]:
    """Split long pitch or document text into sentence-aligned chunks fitting max_tokens."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if estimate_tokens(cleaned) <= max_tokens:
        return [cleaned]

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]
    # Break any single giant sentence without punctuation into word slices
    units: list[str] = []
    for sent in sentences:
        if estimate_tokens(sent) <= max_tokens:
            units.append(sent)
        else:
            words = sent.split()
            buf: list[str] = []
            for w in words:
                cand = " ".join(buf + [w])
                if buf and estimate_tokens(cand) > max_tokens:
                    units.append(" ".join(buf))
                    buf = [w]
                elif not buf and estimate_tokens(w) > max_tokens:
                    # Extreme unspaced token: slice by characters conservatively
                    step = max(16, max_tokens // 2)
                    for i in range(0, len(w), step):
                        units.append(w[i : i + step])
                else:
                    buf.append(w)
            if buf:
                units.append(" ".join(buf))

    chunks: list[str] = []
    current: list[str] = []
    for unit in units:
        candidate = " ".join(current + [unit])
        if current and estimate_tokens(candidate) > max_tokens:
            chunks.append(" ".join(current))
            # Build overlap from tail of current
            overlap: list[str] = []
            for prev in reversed(current):
                if estimate_tokens(" ".join([prev] + overlap)) <= overlap_tokens:
                    overlap.insert(0, prev)
                else:
                    break
            current = overlap + [unit]
        else:
            current.append(unit)
    if current:
        chunks.append(" ".join(current))
    return chunks


@dataclass
class CodeChunk:
    file: str
    start_line: int
    end_line: int
    text: str

    @property
    def citation(self) -> str:
        return f"{self.file}:{self.start_line}-{self.end_line}"

    def formatted(self) -> str:
        return f"### {self.citation}\n{self.text}"


def chunk_code_file(
    filename: str,
    content: str,
    max_tokens: int = 320,
    overlap_lines: int = 3,
) -> list[CodeChunk]:
    """Chunk a source file into line-numbered code blocks within max_tokens."""
    lines = content.splitlines()
    if not lines:
        return []
    chunks: list[CodeChunk] = []
    start = 0
    while start < len(lines):
        end = start
        buf: list[str] = []
        while end < len(lines):
            numbered = f"{end + 1}: {lines[end][:220]}"
            cand = "\n".join(buf + [numbered])
            if buf and estimate_tokens(cand) > max_tokens:
                break
            buf.append(numbered)
            end += 1
        if not buf:
            # Single massive line
            buf.append(f"{start + 1}: {lines[start][:220]}")
            end = start + 1
        chunks.append(
            CodeChunk(
                file=filename,
                start_line=start + 1,
                end_line=end,
                text="\n".join(buf),
            )
        )
        if end >= len(lines):
            break
        start = max(start + 1, end - overlap_lines)
    return chunks


def build_budgeted_payload(
    system_prompt: str,
    *,
    features: list[dict[str, Any]],
    code_snippets: list[str],
    already_asked: list[str],
    pitch_text: str,
    extra_fields: dict[str, Any] | None = None,
    num_ctx: int = DEFAULT_NUM_CTX,
    reserved_response: int = DEFAULT_RESERVED_RESPONSE,
) -> tuple[str, dict[str, Any]]:
    """Pack user JSON payload strictly within (num_ctx - reserved_response - system_tokens).

    System prompt is NEVER truncated. Lowest-priority context (extra code/features) is trimmed first.
    """
    sys_tokens = estimate_tokens(system_prompt)
    available = max(256, num_ctx - reserved_response - sys_tokens - 64)

    # Budget allocations (proportional to available tokens)
    pitch_budget = int(available * 0.30)
    asked_budget = int(available * 0.12)
    features_budget = int(available * 0.22)
    code_budget = available - pitch_budget - asked_budget - features_budget

    truncated = False

    # 1. Pitch text (use first chunk if oversized; caller can also iterate chunks)
    pitch_chunks = chunk_text(pitch_text, max_tokens=max(128, pitch_budget))
    packed_pitch = pitch_chunks[0] if pitch_chunks else ""
    if len(pitch_chunks) > 1:
        truncated = True

    # 2. Already asked questions (most recent first, keeping under asked_budget)
    packed_asked: list[str] = []
    for q in reversed(already_asked):
        cand = packed_asked + [q]
        if estimate_tokens(json.dumps(cand, ensure_ascii=False)) <= asked_budget:
            packed_asked.append(q)
        else:
            truncated = True
            break
    packed_asked.reverse()

    # 3. Compact features list
    packed_features: list[dict[str, Any]] = []
    for f in features:
        compact = {
            "name": f.get("name", ""),
            "status": f.get("status", "untested"),
            "evidence": f.get("evidence", ""),
        }
        if f.get("measured_status") and f.get("measured_status") != f.get("status"):
            compact["measured_status"] = f["measured_status"]
        cand = packed_features + [compact]
        if estimate_tokens(json.dumps(cand, ensure_ascii=False)) <= features_budget:
            packed_features.append(compact)
        else:
            truncated = True
            break

    # 4. Ranked code snippets up to remaining budget
    base_payload: dict[str, Any] = {
        "features": packed_features,
        "already_asked": packed_asked,
        "pitch": packed_pitch,
        "code": "",
    }
    if extra_fields:
        base_payload.update(extra_fields)

    used_so_far = estimate_tokens(json.dumps(base_payload, ensure_ascii=False))
    remaining_for_code = max(0, available - used_so_far)

    packed_code: list[str] = []
    for snip in code_snippets:
        cand_str = "\n\n".join(packed_code + [snip])
        if estimate_tokens(cand_str) <= min(code_budget + max(0, remaining_for_code - code_budget), remaining_for_code):
            packed_code.append(snip)
        else:
            truncated = True
            break

    base_payload["code"] = "\n\n".join(packed_code)
    payload_str = json.dumps(base_payload, ensure_ascii=False)

    # Final hard safety clamp so invariant ALWAYS holds
    while estimate_tokens(payload_str) + sys_tokens > (num_ctx - reserved_response) and packed_code:
        packed_code.pop()
        base_payload["code"] = "\n\n".join(packed_code)
        payload_str = json.dumps(base_payload, ensure_ascii=False)
        truncated = True

    while estimate_tokens(payload_str) + sys_tokens > (num_ctx - reserved_response) and packed_features:
        packed_features.pop()
        base_payload["features"] = packed_features
        payload_str = json.dumps(base_payload, ensure_ascii=False)
        truncated = True

    while estimate_tokens(payload_str) + sys_tokens > (num_ctx - reserved_response) and len(base_payload["pitch"]) > 100:
        base_payload["pitch"] = base_payload["pitch"][: int(len(base_payload["pitch"]) * 0.8)]
        payload_str = json.dumps(base_payload, ensure_ascii=False)
        truncated = True

    stats = {
        "num_ctx": num_ctx,
        "reserved_response": reserved_response,
        "system_tokens": sys_tokens,
        "user_tokens": estimate_tokens(payload_str),
        "total_prompt_tokens": sys_tokens + estimate_tokens(payload_str),
        "truncated": truncated,
        "pitch_chunks_total": len(pitch_chunks),
        "code_snippets_included": len(packed_code),
    }
    return payload_str, stats
