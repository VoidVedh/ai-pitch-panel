"""Standalone isolated Playwright explorer worker.

Designed to run inside an unprivileged Docker container (docker/explorer/Dockerfile) OR
an isolated subprocess with stripped environment variables.
Reads JSON config on stdin and prints a single JSON result object on stdout.

Security invariants enforced inside the browser context:
- Every network request is intercepted via context.route("**/*") and verified against
  the allowlist + metadata/link-local blocklist (blocks SSRF via <img>, <iframe>, fetch, redirects).
- Destructive HTTP methods (DELETE, PUT, PATCH) are unconditionally aborted.
- Only explicitly approved paths (plus optional login_url when test credentials are supplied) are visited.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

BLOCKED_HOSTS = {
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
    "metadata.azure.com",
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
}
BLOCKED_NETS = [
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::/32"),
    ipaddress.ip_network("::/128"),
]
_COMMIT_HEADER_KEYS = ("x-git-commit", "x-commit-sha", "x-git-sha", "x-app-commit", "x-version", "x-app-version", "x-release")
_SHA_RE = re.compile(r"\b[0-9a-fA-F]{7,40}\b")


def _ip_blocked(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return True
    variants = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            variants.append(ip.ipv4_mapped)
        if ip.sixtofour:
            variants.append(ip.sixtofour)
        if ip.teredo:
            variants.extend(ip.teredo)
    for v in variants:
        if v.is_link_local or v.is_multicast or v.is_unspecified or v.is_reserved:
            return True
        for net in BLOCKED_NETS:
            if v.version == net.version and v in net:
                return True
    return False


def _url_allowed(url: str, allowed_hosts: set[str]) -> bool:
    u = urlparse(url)
    if u.scheme in ("data", "blob", "about"):
        return True
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    host = u.hostname.lower().rstrip(".")
    if host in BLOCKED_HOSTS or host not in allowed_hosts:
        return False
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        return False
    for info in infos:
        if _ip_blocked(info[4][0]):
            return False
    return True


def _slugify(path: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", path.strip("/")) or "root"
    return clean[:50]


def _extract_commit_from_headers(headers: dict[str, str]) -> str:
    lower = {k.lower(): v for k, v in headers.items()}
    for key in _COMMIT_HEADER_KEYS:
        val = (lower.get(key) or "").strip()
        if val:
            return val
    return ""


def _extract_commit_from_body(content_type: str, text: str) -> str:
    if "json" in (content_type or "").lower():
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                for key in ("commit", "commit_sha", "git_commit", "git_sha", "sha", "revision", "version"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        except ValueError:
            pass
    m = re.search(r'<meta[^>]+name=["\'](?:git-commit|commit-sha|app-version)["\'][^>]+content=["\']([^"\']+)["\']', text, re.I)
    if m:
        return m.group(1).strip()
    return ""


def run_exploration(cfg: dict[str, Any]) -> dict[str, Any]:
    base_url = str(cfg["base_url"]).rstrip("/")
    allowed_hosts = {str(h).strip().lower().rstrip(".") for h in cfg.get("allowed_hosts", []) if str(h).strip()}
    approved_paths: list[str] = list(cfg.get("approved_paths", []))
    screenshot_dir = Path(cfg["screenshot_dir"])
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    test_account = cfg.get("test_account") or None
    timeout_ms = int(cfg.get("timeout_ms", 12000))

    blocked_requests: list[str] = []
    route_results: list[dict[str, Any]] = []
    screenshots: list[dict[str, Any]] = []
    deployed_commit = ""
    login_result: dict[str, Any] = {"performed": False, "success": False, "detail": "No test account configured"}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(viewport={"width": 1280, "height": 800}, ignore_https_errors=False)

        allow_login_post = {"active": False}

        def _intercept(route):
            req = route.request
            method = req.method.upper()
            if method in ("DELETE", "PUT", "PATCH"):
                blocked_requests.append(f"Blocked destructive {method} {req.url}")
                route.abort("blockedbyclient")
                return
            if method == "POST" and not allow_login_post["active"]:
                blocked_requests.append(f"Blocked unapproved POST {req.url}")
                route.abort("blockedbyclient")
                return
            if not _url_allowed(req.url, allowed_hosts):
                blocked_requests.append(f"Blocked disallowed host {req.url}")
                route.abort("blockedbyclient")
                return
            route.continue_()

        context.route("**/*", _intercept)
        page = context.new_page()

        console_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda msg: console_errors.append(msg.text[:250]) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)[:250]))

        # 1. Optional test-account login flow
        if test_account and test_account.get("username") and test_account.get("password"):
            login_path = str(test_account.get("login_url") or "/login")
            login_full = login_path if login_path.startswith(("http://", "https://")) else f"{base_url}/{login_path.lstrip('/')}"
            if _url_allowed(login_full, allowed_hosts):
                try:
                    allow_login_post["active"] = True
                    resp = page.goto(login_full, wait_until="domcontentloaded", timeout=timeout_ms)
                    u_sel = test_account.get("username_selector") or 'input[type="email"], input[name*="user" i], input[name*="email" i], input[type="text"]'
                    p_sel = test_account.get("password_selector") or 'input[type="password"]'
                    s_sel = test_account.get("submit_selector") or 'button[type="submit"], input[type="submit"], button'

                    page.locator(u_sel).first.fill(str(test_account["username"]), timeout=5000)
                    page.locator(p_sel).first.fill(str(test_account["password"]), timeout=5000)
                    statuses: list[int] = []

                    def _record(r):
                        if r.request.method == "POST" or r.request.is_navigation_request():
                            statuses.append(r.status)

                    page.on("response", _record)
                    try:
                        page.locator(s_sel).first.click(timeout=5000)
                        page.wait_for_load_state("networkidle", timeout=5000)
                    finally:
                        page.remove_listener("response", _record)

                    rejected = next((s for s in statuses if s >= 400), None)
                    if rejected or page.locator(p_sel).first.is_visible():
                        raise RuntimeError(
                            f"Login rejected (HTTP {rejected})" if rejected else "Still on the login form after submit"
                        )
                    shot_name = "00_post_login.png"
                    page.screenshot(path=str(screenshot_dir / shot_name), full_page=False)
                    screenshots.append({"file": shot_name, "path": urlparse(page.url).path or "/", "label": "After test-account login"})
                    login_result = {
                        "performed": True,
                        "success": True,
                        "detail": f"Submitted test login form; landed at {urlparse(page.url).path or '/'}",
                    }
                except Exception as exc:
                    login_result = {
                        "performed": True,
                        "success": False,
                        "detail": f"Test-account login did not complete cleanly: {str(exc)[:180]}",
                    }
                finally:
                    allow_login_post["active"] = False
            else:
                login_result = {"performed": False, "success": False, "detail": "Login URL host not allowlisted"}

        # 2. Visit approved paths (always include '/' only if explicitly in approved_paths or as safe read-only landing preview when approved_paths is non-empty)
        paths_to_visit: list[str] = []
        for path in approved_paths:
            norm = "/" + str(path).lstrip("/")
            if norm not in paths_to_visit:
                paths_to_visit.append(norm)

        for idx, path in enumerate(paths_to_visit[:20], start=1):
            console_errors.clear()
            page_errors.clear()
            full_url = f"{base_url}{path}"
            if not _url_allowed(full_url, allowed_hosts):
                route_results.append({"path": path, "status": "untested", "http_status": None, "note": "Host not allowlisted"})
                continue

            try:
                resp = page.goto(full_url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    page.wait_for_load_state("networkidle", timeout=2500)
                except Exception:
                    pass
                code = resp.status if resp else None
                headers = resp.all_headers() if resp else {}
                ctype = headers.get("content-type", "")
                raw_body = ""
                try:
                    raw_body = resp.text()[:6000] if resp else ""
                except Exception:
                    pass

                # Commit SHA discovery
                if not deployed_commit:
                    deployed_commit = _extract_commit_from_headers(headers) or _extract_commit_from_body(ctype, raw_body)

                title = ""
                try:
                    title = page.title()[:120]
                except Exception:
                    pass

                shot_name = f"{idx:02d}_{_slugify(path)}.png"
                page.screenshot(path=str(screenshot_dir / shot_name), full_page=False)
                screenshots.append({"file": shot_name, "path": path, "label": title or path, "http_status": code})

                if code is None:
                    measured = "partial"
                    note = "No HTTP response received"
                elif code in (401, 403, 405):
                    measured = "untested"
                    note = f"HTTP {code} (authentication or different method required)"
                elif code == 404:
                    measured = "not found"
                    note = "HTTP 404 Not Found"
                elif code < 400:
                    measured = "partial" if page_errors else "working"
                    note = f"HTTP {code} OK" + (f" ({len(page_errors)} JS page error(s))" if page_errors else "")
                else:
                    measured = "partial"
                    note = f"HTTP {code} server/client error"

                route_results.append(
                    {
                        "path": path,
                        "status": measured,
                        "http_status": code,
                        "title": title,
                        "screenshot": shot_name,
                        "console_errors": list(console_errors[:5]),
                        "page_errors": list(page_errors[:5]),
                        "note": note,
                    }
                )
            except Exception as exc:
                route_results.append(
                    {
                        "path": path,
                        "status": "partial",
                        "http_status": None,
                        "note": f"Browser navigation error: {str(exc)[:180]}",
                        "console_errors": list(console_errors[:5]),
                        "page_errors": list(page_errors[:5]),
                    }
                )

        browser.close()

    return {
        "login": login_result,
        "routes": route_results,
        "screenshots": screenshots,
        "deployed_commit": deployed_commit,
        "blocked_requests": blocked_requests[:20],
    }


def main() -> None:
    raw = sys.stdin.read()
    cfg = json.loads(raw)
    result = run_exploration(cfg)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
