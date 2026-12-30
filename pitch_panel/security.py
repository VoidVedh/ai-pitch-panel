"""Security controls: proven secret scanning/redaction and SSRF/DNS-rebinding-safe HTTP."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse, urlunparse

import httpx
from detect_secrets.core.scan import scan_file
from detect_secrets.settings import transient_settings
from fastapi import HTTPException

DETECT_SECRETS_PLUGINS = [
    {"name": "AWSKeyDetector"},
    {"name": "AzureStorageKeyDetector"},
    {"name": "Base64HighEntropyString", "limit": 4.5},
    {"name": "BasicAuthDetector"},
    {"name": "CloudantDetector"},
    {"name": "DiscordBotTokenDetector"},
    {"name": "GitHubTokenDetector"},
    {"name": "GitLabTokenDetector"},
    {"name": "HexHighEntropyString", "limit": 3.0},
    {"name": "IbmCloudIamDetector"},
    {"name": "IbmCosHmacDetector"},
    {"name": "JwtTokenDetector"},
    {"name": "KeywordDetector"},
    {"name": "MailchimpDetector"},
    {"name": "NpmDetector"},
    {"name": "OpenAIDetector"},
    {"name": "PrivateKeyDetector"},
    {"name": "PypiTokenDetector"},
    {"name": "SendGridDetector"},
    {"name": "SlackDetector"},
    {"name": "SoftlayerDetector"},
    {"name": "SquareOAuthDetector"},
    {"name": "StripeDetector"},
    {"name": "TelegramBotTokenDetector"},
    {"name": "TwilioKeyDetector"},
]

# Cloud metadata & internal link-local hostnames that are ALWAYS blocked, even if allowlisted.
BLOCKED_METADATA_HOSTS = {
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
    "instance-data.ec2.internal",
    "metadata.azure.com",
    "metadata.tencentyun.com",
    "metadata.packet.net",
    "169.254.169.254",
    "169.254.170.2",
    "169.254.169.253",
    "169.254.169.123",
    "100.100.100.200",
    "fd00:ec2::254",
}

BLOCKED_METADATA_NETWORKS = [
    ipaddress.ip_network("169.254.0.0/16"),   # AWS/GCP/Azure/Oracle link-local metadata
    ipaddress.ip_network("100.64.0.0/10"),    # CGNAT / Alibaba Cloud 100.100.100.200 metadata
    ipaddress.ip_network("0.0.0.0/8"),        # Unspecified / "this host"
    ipaddress.ip_network("fe80::/10"),        # IPv6 link-local
    ipaddress.ip_network("fd00:ec2::/32"),    # AWS IPv6 IMDS (fd00:ec2::254)
    ipaddress.ip_network("::/128"),           # IPv6 unspecified
]

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
)
_JWT_FULL_RE = re.compile(r"eyJ[A-Za-z0-9_-]{4,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*")
_URI_CREDS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s]+)@([^\s\"'<>]+)")
_GH_FINE_PAT_RE = re.compile(r"github_pat_[A-Za-z0-9_]{20,}")
_GCP_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{35}")

# Common placeholder tokens that KeywordDetector can occasionally flag on harmless docs/code.
_BENIGN_PLACEHOLDERS = {
    "bearer",
    "basic",
    "none",
    "null",
    "true",
    "false",
    "changeme",
    "your_api_key",
    "your-api-key",
    "example",
    "placeholder",
    "[redacted]",
}


def _scan_text_detect_secrets(text: str, suffix: str = ".py") -> list[dict]:
    """Run Yelp detect-secrets on in-memory text via a temporary file."""
    if not text or not text.strip():
        return []
    safe_suffix = suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", suffix or "") else ".txt"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=safe_suffix, encoding="utf-8", delete=False) as tmp:
            tmp.write(text)
            tmp_path = tmp.name
        findings: list[dict] = []
        with transient_settings({"plugins_used": DETECT_SECRETS_PLUGINS}):
            for secret in scan_file(tmp_path):
                findings.append(
                    {
                        "line": secret.line_number,
                        "detector": secret.type,
                        "secret_value": secret.secret_value,
                    }
                )
        return findings
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def scan_directory_with_gitleaks(repo_dir: Path) -> dict[str, list[dict]]:
    """Run gitleaks (if installed) on a cloned repo directory without executing repo code.

    Returns a mapping of relative POSIX file paths -> list of findings containing
    line, detector (RuleID), and secret_value (used only transiently for redaction and
    never returned to clients or logged).
    """
    gitleaks_bin = shutil.which("gitleaks")
    if not gitleaks_bin:
        return {}
    report_path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as rep:
            report_path = rep.name
        proc = subprocess.run(
            [
                gitleaks_bin,
                "detect",
                "--no-git",
                "--source",
                str(repo_dir),
                "--report-format",
                "json",
                "--report-path",
                report_path,
                "--exit-code",
                "0",
                "--no-banner",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0 or not os.path.exists(report_path):
            return {}
        raw = Path(report_path).read_text(encoding="utf-8", errors="ignore").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        if not isinstance(data, list):
            return {}
        by_file: dict[str, list[dict]] = {}
        for item in data:
            rel_file = str(item.get("File", "")).replace("\\", "/")
            secret_val = item.get("Secret") or item.get("Match") or ""
            if not rel_file or not secret_val:
                continue
            by_file.setdefault(rel_file, []).append(
                {
                    "line": int(item.get("StartLine", 0) or 0),
                    "detector": f"gitleaks:{item.get('RuleID', 'secret')}",
                    "secret_value": secret_val,
                }
            )
        return by_file
    except (subprocess.SubprocessError, OSError, ValueError):
        return {}
    finally:
        if report_path:
            try:
                os.unlink(report_path)
            except OSError:
                pass


def scan_and_redact(
    text: str,
    filename_hint: str = "snippet.py",
    extra_findings: list[dict] | None = None,
) -> tuple[str, list[dict]]:
    """Scan text with proven detectors (detect-secrets + optional gitleaks findings) and redact secrets.

    Returns (redacted_text, public_findings) where public_findings NEVER contain the raw secret.
    """
    if not text:
        return text, []

    suffix = Path(filename_hint).suffix or ".txt"
    findings = _scan_text_detect_secrets(text, suffix=suffix)
    if extra_findings:
        findings.extend(extra_findings)

    public_findings: list[dict] = []
    seen_public: set[tuple[int, str]] = set()

    def _record(line_no: int, detector: str) -> None:
        key = (line_no, detector)
        if key not in seen_public:
            seen_public.add(key)
            public_findings.append({"file": filename_hint, "line": line_no, "detector": detector})

    # 1. Handle multi-line PEM private key blocks when flagged or present
    if any("Private Key" in f.get("detector", "") or "private-key" in f.get("detector", "") for f in findings) or "PRIVATE KEY-----" in text:
        for m in _PEM_BLOCK_RE.finditer(text):
            line_no = text[: m.start()].count("\n") + 1
            _record(line_no, "Private Key")
        text = _PEM_BLOCK_RE.sub("[REDACTED]", text)

    lines = text.splitlines(keepends=True)

    # Group findings by 1-indexed line number
    by_line: dict[int, list[dict]] = {}
    for f in findings:
        ln = int(f.get("line") or 0)
        if 1 <= ln <= len(lines):
            by_line.setdefault(ln, []).append(f)

    # 2. Apply line-scoped redactions based on proven detector findings
    for ln, line_findings in by_line.items():
        line = lines[ln - 1]
        # Collect concrete values to redact on this line, longest first so shorter prefixes don't break longer tokens
        values: list[str] = []
        for f in line_findings:
            det = f.get("detector", "secret")
            val = str(f.get("secret_value") or "")
            if det == "Private Key":
                continue
            if det == "Basic Auth Credentials":
                def _redact_uri(m: re.Match[str]) -> str:
                    creds = m.group(2)
                    if ":" in creds:
                        user = creds.split(":", 1)[0]
                        return f"{m.group(1)}{user}:[REDACTED]@{m.group(3)}"
                    return f"{m.group(1)}[REDACTED]@{m.group(3)}"
                new_line = _URI_CREDS_RE.sub(_redact_uri, line)
                if new_line != line:
                    line = new_line
                    _record(ln, det)
                    continue
            if det == "JSON Web Token":
                new_line = _JWT_FULL_RE.sub("[REDACTED]", line)
                if new_line != line:
                    line = new_line
                    _record(ln, det)
                    continue
            if not val:
                continue
            if det == "Secret Keyword" and val.lower() in _BENIGN_PLACEHOLDERS:
                continue
            # Avoid replacing tiny substrings (like 'ghp' alone when full token is on the line)
            if len(val) < 4:
                continue
            values.append(val)
            _record(ln, det)

        # If a GitHubTokenDetector returned just 'ghp' alongside a full token, expand any ghp_/gho_/ghu_/ghs_/ghr_ token on that line
        if any("GitHub" in f.get("detector", "") for f in line_findings):
            for m in re.finditer(r"gh[pousr]_[A-Za-z0-9_]{20,}", line):
                values.append(m.group(0))
                _record(ln, "GitHub Token")

        for val in sorted(set(values), key=len, reverse=True):
            if val in line:
                line = line.replace(val, "[REDACTED]")
        lines[ln - 1] = line

    redacted = "".join(lines)

    # 3. Catch well-known structured token formats that detect-secrets 1.5 doesn't cover natively
    # (GitHub fine-grained PATs, Google API keys) without touching generic variable assignments.
    for pattern, label in ((_GH_FINE_PAT_RE, "GitHub Fine-Grained Token"), (_GCP_KEY_RE, "Google API Key")):
        for m in pattern.finditer(redacted):
            line_no = redacted[: m.start()].count("\n") + 1
            _record(line_no, label)
        redacted = pattern.sub("[REDACTED]", redacted)

    return redacted, public_findings


def redact(text: str, filename_hint: str = "snippet.py") -> str:
    """Redact secrets from text using proven secret scanners without damaging normal code."""
    redacted_text, _ = scan_and_redact(text, filename_hint=filename_hint)
    return redacted_text


@dataclass(frozen=True)
class ValidatedTarget:
    normalized_url: str
    scheme: str
    hostname: str
    port: int
    pinned_ip: str
    path: str
    query: str

    @property
    def host_header(self) -> str:
        default_port = 443 if self.scheme == "https" else 80
        host_part = f"[{self.hostname}]" if ":" in self.hostname else self.hostname
        return host_part if self.port == default_port else f"{host_part}:{self.port}"

    @property
    def pinned_request_url(self) -> str:
        ip_obj = ipaddress.ip_address(self.pinned_ip)
        host_part = f"[{self.pinned_ip}]" if ip_obj.version == 6 else self.pinned_ip
        default_port = 443 if self.scheme == "https" else 80
        netloc = host_part if self.port == default_port else f"{host_part}:{self.port}"
        return urlunparse((self.scheme, netloc, self.path or "/", "", self.query, ""))


def _unwrap_ip_variants(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Return the IP plus any embedded IPv4 address (IPv4-mapped, 6to4, Teredo)."""
    variants: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            variants.append(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            variants.append(ip.sixtofour)
        if ip.teredo is not None:
            variants.append(ip.teredo[0])
            variants.append(ip.teredo[1])
    return variants


def _is_always_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    for v in _unwrap_ip_variants(ip):
        if v.is_link_local or v.is_multicast or v.is_unspecified or v.is_reserved:
            return True
        for net in BLOCKED_METADATA_NETWORKS:
            if v.version == net.version and v in net:
                return True
    return False


def _is_local_or_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    for v in _unwrap_ip_variants(ip):
        if v.is_loopback or v.is_private:
            return True
    return False


def _is_explicit_local_hostname(hostname: str) -> bool:
    """Return True if hostname is literally localhost or an explicit IP literal (not an external domain)."""
    if hostname in ("localhost", "localhost.localdomain"):
        return True
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def _normalize_allowed(allowed_hosts: Iterable[str] | None) -> set[str]:
    if allowed_hosts is None:
        raw = os.getenv("ALLOWED_HOSTS", "")
        allowed_hosts = filter(None, (h.strip() for h in raw.split(",")))
    normalized: set[str] = set()
    for h in allowed_hosts:
        h = h.strip().lower().rstrip(".")
        if h.startswith("[") and h.endswith("]"):
            h = h[1:-1]
        if h:
            normalized.add(h)
    return normalized


def resolve_and_pin_url(
    url: str,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool | None = None,
) -> ValidatedTarget:
    """Validate URL against allowlist, block metadata/IPv4-mapped/rebinding targets, and pin resolved IP."""
    if not isinstance(url, str) or not url.strip():
        raise HTTPException(400, "URL is required")
    if any(c.isspace() or ord(c) < 32 for c in url.strip()):
        raise HTTPException(400, "URL contains invalid whitespace or control characters")

    u = urlparse(url.strip())
    if u.scheme not in ("http", "https"):
        raise HTTPException(400, "Only http and https URLs are allowed")
    if u.username is not None or u.password is not None:
        raise HTTPException(400, "URLs with embedded credentials are not allowed")
    if not u.hostname:
        raise HTTPException(400, "URL must include a hostname")

    hostname = u.hostname.lower().rstrip(".")
    if hostname in BLOCKED_METADATA_HOSTS or hostname.endswith(".internal") and "metadata" in hostname:
        raise HTTPException(400, "Cloud metadata and link-local addresses are blocked")

    # Reject IP literals that are metadata/link-local even before allowlist check
    try:
        literal_ip = ipaddress.ip_address(hostname)
        if _is_always_blocked_ip(literal_ip):
            raise HTTPException(400, "Cloud metadata, link-local, and reserved addresses are blocked")
    except ValueError:
        literal_ip = None

    allowed = _normalize_allowed(allowed_hosts)
    if hostname not in allowed:
        raise HTTPException(400, "Host is not in ALLOWED_HOSTS")

    try:
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        raise HTTPException(400, "Invalid port in URL")

    if allow_private is None:
        allow_private = os.getenv("ALLOW_PRIVATE_HOSTS", "").lower() in ("1", "true", "yes")

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise HTTPException(400, f"Could not resolve hostname '{hostname}': {exc}") from exc

    if not infos:
        raise HTTPException(400, f"Hostname '{hostname}' resolved to no addresses")

    pinned_ip: str | None = None
    explicit_local = _is_explicit_local_hostname(hostname)

    for info in infos:
        raw_ip = info[4][0].split("%", 1)[0]  # strip IPv6 zone index if present
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise HTTPException(400, f"Resolved address '{raw_ip}' is invalid") from exc

        if _is_always_blocked_ip(ip_obj):
            raise HTTPException(400, "Cloud metadata, link-local, and reserved addresses are blocked")

        if _is_local_or_private_ip(ip_obj) and not (explicit_local or allow_private):
            raise HTTPException(
                400,
                "External host resolved to a private or loopback address (possible DNS rebinding)",
            )

        if pinned_ip is None:
            pinned_ip = str(ip_obj)

    assert pinned_ip is not None
    normalized = url.strip().rstrip("/")
    return ValidatedTarget(
        normalized_url=normalized,
        scheme=u.scheme,
        hostname=hostname,
        port=port,
        pinned_ip=pinned_ip,
        path=u.path or "/",
        query=u.query or "",
    )


def check_url(
    url: str,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool | None = None,
) -> str:
    """Validate URL and return normalized string."""
    return resolve_and_pin_url(url, allowed_hosts=allowed_hosts, allow_private=allow_private).normalized_url


def safe_http_get(
    url: str,
    *,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool | None = None,
    timeout: float = 10.0,
    headers: dict[str, str] | None = None,
    client: httpx.Client | None = None,
) -> httpx.Response:
    """Perform a DNS-rebinding-safe HTTP GET pinned directly to the validated IP address."""
    target = resolve_and_pin_url(url, allowed_hosts=allowed_hosts, allow_private=allow_private)
    req_headers = {"Host": target.host_header, "User-Agent": "AIPitchPanel/1.0"}
    if headers:
        req_headers.update(headers)
    extensions: dict[str, bytes] = {}
    if target.scheme == "https":
        extensions["sni_hostname"] = target.hostname.encode("ascii")

    if client is not None:
        return client.get(
            target.pinned_request_url,
            headers=req_headers,
            extensions=extensions or None,
            timeout=timeout,
            follow_redirects=False,
        )

    with httpx.Client(timeout=timeout, follow_redirects=False) as local_client:
        return local_client.get(
            target.pinned_request_url,
            headers=req_headers,
            extensions=extensions or None,
        )
