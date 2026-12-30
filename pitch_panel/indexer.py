"""Persistent ChromaDB code indexer using local multilingual embeddings (bge-m3)."""

from __future__ import annotations

import hashlib
import math
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

import chromadb

from pitch_panel.budget import CodeChunk, chunk_code_file
from pitch_panel.db import get_db_path
from pitch_panel.llm import embed_texts

_CHROMA_LOCK = threading.RLock()
_CLIENTS: dict[str, chromadb.PersistentClient] = {}
_FALLBACK_DIM = 256


def get_chroma_dir() -> Path:
    custom = os.getenv("CHROMA_DIR")
    if custom:
        return Path(custom)
    return get_db_path().parent / "chroma"


def _get_client() -> chromadb.PersistentClient:
    cdir = get_chroma_dir()
    cdir.mkdir(parents=True, exist_ok=True)
    key = str(cdir.resolve())
    with _CHROMA_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            client = chromadb.PersistentClient(path=key)
            _CLIENTS[key] = client
        return client


def _collection_name(project_id: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", project_id)[:48]
    return f"proj_{safe}"


def _deterministic_fallback_embed(texts: list[str]) -> list[list[float]]:
    """Deterministic unit-norm char/word hashed vector used ONLY when Ollama embeddings are offline."""
    vectors: list[list[float]] = []
    for text in texts:
        vec = [0.0] * _FALLBACK_DIM
        tokens = re.findall(r"[A-Za-z0-9_]{2,}|[\u0900-\u097f]{2,}", text.lower())
        for tok in tokens:
            h = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).hexdigest(), 16)
            vec[h % _FALLBACK_DIM] += 1.0
            # Character 3-grams for partial identifier matches
            for i in range(max(0, len(tok) - 2)):
                g = tok[i : i + 3]
                gh = int(hashlib.blake2b(g.encode("utf-8"), digest_size=4).hexdigest(), 16)
                vec[gh % _FALLBACK_DIM] += 0.3
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        vectors.append([v / norm for v in vec])
    return vectors


def _compute_embeddings(
    texts: list[str],
    embed_fn: Callable[[list[str]], list[list[float]] | None] | None = None,
) -> tuple[list[list[float]], str]:
    fn = embed_fn if embed_fn is not None else embed_texts
    vecs = None
    try:
        vecs = fn(texts)
    except Exception:
        vecs = None
    if vecs and len(vecs) == len(texts) and vecs[0]:
        return vecs, "ollama-bge-m3"
    return _deterministic_fallback_embed(texts), "fallback-hash"


def index_project_code(
    project_id: str,
    files: dict[str, str],
    *,
    embed_fn: Callable[[list[str]], list[list[float]] | None] | None = None,
    max_chunks: int = 300,
) -> dict[str, Any]:
    """Chunk and index a project's redacted source code in persistent ChromaDB."""
    chunks: list[CodeChunk] = []
    for fname in sorted(files.keys()):
        chunks.extend(chunk_code_file(fname, files[fname], max_tokens=280, overlap_lines=3))
        if len(chunks) >= max_chunks:
            break
    chunks = chunks[:max_chunks]

    col_name = _collection_name(project_id)
    with _CHROMA_LOCK:
        client = _get_client()
        try:
            client.delete_collection(col_name)
        except Exception:
            pass

        if not chunks:
            return {"indexed_chunks": 0, "embedder": "none"}

        docs = [f"{ch.file}\n{ch.text}" for ch in chunks]
        # Batch embed to keep Ollama responsive
        all_vecs: list[list[float]] = []
        embedder_used = "fallback-hash"
        batch_size = 32
        for i in range(0, len(docs), batch_size):
            batch_vecs, emb_kind = _compute_embeddings(docs[i : i + batch_size], embed_fn=embed_fn)
            all_vecs.extend(batch_vecs)
            embedder_used = emb_kind

        collection = client.create_collection(
            name=col_name,
            metadata={"hnsw:space": "cosine", "embedder": embedder_used, "dim": len(all_vecs[0])},
        )
        collection.upsert(
            ids=[f"{project_id}:{idx}" for idx in range(len(chunks))],
            documents=[ch.formatted() for ch in chunks],
            embeddings=all_vecs,
            metadatas=[
                {
                    "file": ch.file,
                    "start_line": ch.start_line,
                    "end_line": ch.end_line,
                    "citation": ch.citation,
                }
                for ch in chunks
            ],
        )
        return {"indexed_chunks": len(chunks), "embedder": embedder_used}


def query_project_code(
    project_id: str,
    query_text: str,
    *,
    top_k: int = 10,
    embed_fn: Callable[[list[str]], list[list[float]] | None] | None = None,
) -> list[dict[str, Any]]:
    """Query a project's ChromaDB collection by semantic meaning."""
    col_name = _collection_name(project_id)
    with _CHROMA_LOCK:
        client = _get_client()
        try:
            collection = client.get_collection(col_name)
        except Exception:
            return []

        count = collection.count()
        if count == 0:
            return []

        col_meta = collection.metadata or {}
        col_embedder = col_meta.get("embedder", "ollama-bge-m3")
        expected_dim = int(col_meta.get("dim", 0) or 0)

        if col_embedder == "fallback-hash":
            q_vecs = _deterministic_fallback_embed([query_text])
        else:
            q_vecs, _ = _compute_embeddings([query_text], embed_fn=embed_fn)
            if expected_dim and len(q_vecs[0]) != expected_dim:
                return []

        n_results = min(top_k, count)
        res = collection.query(query_embeddings=q_vecs, n_results=n_results)
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]

        hits: list[dict[str, Any]] = []
        for doc, meta, dist in zip(docs, metas, dists):
            # Chroma cosine distance is in [0, 2]; convert to similarity in [-1, 1]
            sim = max(0.0, 1.0 - float(dist))
            hits.append(
                {
                    "document": doc,
                    "citation": (meta or {}).get("citation", ""),
                    "file": (meta or {}).get("file", ""),
                    "similarity": sim,
                }
            )
        return hits


def delete_project_index(project_id: str) -> None:
    """Remove a project's ChromaDB collection cleanly."""
    col_name = _collection_name(project_id)
    with _CHROMA_LOCK:
        client = _get_client()
        try:
            client.delete_collection(col_name)
        except Exception:
            pass
