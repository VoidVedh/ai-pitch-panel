"""Explicit-approval-only safe route probing using DNS-pinned HTTP requests."""

from __future__ import annotations

import re
from typing import Any, Iterable

import httpx

from pitch_panel.security import safe_http_get

_DYNAMIC_RE = re.compile(r"[{:<*]")


def can_probe_feature(feature: dict[str, Any]) -> bool:
    """Return True only if a route is safe to probe AND explicitly approved by the user."""
    if not feature.get("approved", False):
        return False
    if not feature.get("prefix_resolved", True):
        return False
    method = str(feature.get("method", "")).lower()
    path = str(feature.get("path", ""))
    if method not in ("get", "route", "head"):
        return False
    if _DYNAMIC_RE.search(path):
        return False
    return True


def probe_single_route(
    base_url: str,
    feature: dict[str, Any],
    *,
    allowed_hosts: Iterable[str] | None = None,
    timeout: float = 10.0,
) -> tuple[str, int | None, str]:
    """Probe an explicitly approved route using DNS-rebinding-safe HTTP GET.

    Returns (measured_status, http_status_code, detail_note).
    """
    if not feature.get("prefix_resolved", True):
        return "untested", None, "Prefix unresolved; not probed"
    if not feature.get("approved", False):
        return "untested", None, "Not approved by user for probing"
    method = str(feature.get("method", "")).lower()
    path = str(feature.get("path", ""))
    if method not in ("get", "route", "head") or _DYNAMIC_RE.search(path):
        return "untested", None, "Non-GET or parameterized route; not probed"

    full_url = base_url.rstrip("/") + "/" + path.lstrip("/")
    try:
        resp = safe_http_get(full_url, allowed_hosts=allowed_hosts, timeout=timeout)
        code = resp.status_code
    except httpx.HTTPError as exc:
        return "partial", None, f"Network error: {type(exc).__name__}"

    if code in (401, 403, 405):
        return "untested", code, f"HTTP {code} (requires auth or different method)"
    if code == 404:
        return "not found", code, "HTTP 404 Not Found"
    if code < 400:
        return "working", code, f"HTTP {code} OK"
    return "partial", code, f"HTTP {code} error"


def probe_approved_features(
    base_url: str,
    features: list[dict[str, Any]],
    *,
    approved_indices: list[int] | None = None,
    allowed_hosts: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Probe ONLY explicitly approved routes, keeping measured_status separate from employee overrides."""
    if approved_indices is not None:
        approved_set = set(approved_indices)
        for i, feat in enumerate(features):
            feat["approved"] = i in approved_set

    for feat in features:
        if not can_probe_feature(feat):
            continue
        measured, code, note = probe_single_route(base_url, feat, allowed_hosts=allowed_hosts)
        feat["measured_status"] = measured
        feat["http_status"] = code
        feat["probe_note"] = note
        # Preserve explicit employee override if they set one; otherwise mirror measured_status
        if not feat.get("employee_override"):
            feat["status"] = measured
    return features
