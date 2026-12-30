"""Phase 7: Safe Android APK static inspection and optional Appium live exploration.

Security guarantees:
- NEVER executes APK bytecode on the host.
- Validates ZIP structure, APK size limit, and rejects zip-bomb expansion ratios.
- Appium connections are strictly restricted to allowlisted localhost/configured APPIUM_URL.
- Skips destructive UI elements (delete, logout, reset, uninstall, pay, clear) during Appium exploration.
"""

from __future__ import annotations

import base64
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException

from pitch_panel.explorer import get_screenshots_dir

MAX_APK_BYTES = int(os.getenv("MAX_APK_MB", "100")) * 1024 * 1024
ALLOWED_APPIUM_HOSTS = {"127.0.0.1", "localhost", "appium"}

DANGEROUS_PERMISSIONS = {
    "android.permission.READ_CONTACTS",
    "android.permission.READ_SMS",
    "android.permission.SEND_SMS",
    "android.permission.READ_CALL_LOG",
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.RECORD_AUDIO",
    "android.permission.CAMERA",
    "android.permission.READ_EXTERNAL_STORAGE",
    "android.permission.WRITE_EXTERNAL_STORAGE",
    "android.permission.MANAGE_EXTERNAL_STORAGE",
    "android.permission.SYSTEM_ALERT_WINDOW",
}

_DESTRUCTIVE_UI_RE = re.compile(
    r"\b(?:delete|remove|logout|log out|sign out|reset|clear all|uninstall|drop|destroy|pay|checkout|transfer)\b",
    re.I,
)
_PERM_RE = re.compile(rb"android\.permission\.[A-Z0-9_]+")
_PKG_HINT_RE = re.compile(rb"(?:com|org|io|net|in|dev)\.[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,5}")


def get_android_tooling_status() -> dict[str, Any]:
    """Report availability of local Android / Appium tooling honestly."""
    adb_bin = shutil.which("adb")
    appium_bin = shutil.which("appium")
    aapt2_bin = shutil.which("aapt2")
    appium_url = os.getenv("APPIUM_URL", "http://127.0.0.1:4723")

    devices: list[str] = []
    if adb_bin:
        try:
            out = subprocess.check_output([adb_bin, "devices"], text=True, timeout=5)
            for line in out.splitlines()[1:]:
                parts = line.strip().split()
                if len(parts) >= 2 and parts[1] == "device":
                    devices.append(parts[0])
        except Exception:
            pass

    appium_reachable = False
    try:
        r = httpx.get(f"{appium_url.rstrip('/')}/status", timeout=2.0)
        appium_reachable = r.status_code == 200
    except Exception:
        pass

    return {
        "static_apk_inspection_ready": True,
        "adb_installed": bool(adb_bin),
        "aapt2_installed": bool(aapt2_bin),
        "appium_cli_installed": bool(appium_bin),
        "appium_url": appium_url,
        "appium_server_reachable": appium_reachable,
        "connected_devices": devices,
        "live_exploration_ready": bool(appium_reachable and devices),
    }


def _extract_utf16_ascii_strings(blob: bytes) -> list[str]:
    """Extract ASCII and UTF-16LE printable strings from Android binary XML (AXML)."""
    found: list[str] = []
    for m in re.finditer(rb"[\x20-\x7e]{5,120}", blob):
        found.append(m.group(0).decode("ascii", errors="ignore"))
    # Binary AndroidManifest.xml stores string pool entries as UTF-16LE in many APKs
    for m in re.finditer(rb"(?:[\x20-\x7e]\x00){5,120}", blob):
        try:
            found.append(m.group(0).decode("utf-16le", errors="ignore"))
        except UnicodeDecodeError:
            pass
    return found


def inspect_apk_bytes(apk_bytes: bytes, *, filename: str = "app.apk") -> dict[str, Any]:
    """Statically inspect an Android APK archive without executing any code."""
    if not filename.lower().endswith(".apk"):
        raise HTTPException(400, "Upload must be an .apk file.")
    if not apk_bytes:
        raise HTTPException(400, "Uploaded APK is empty.")
    if len(apk_bytes) > MAX_APK_BYTES:
        raise HTTPException(413, f"APK exceeds maximum size limit ({MAX_APK_BYTES // (1024 * 1024)} MB).")

    try:
        zf = zipfile.ZipFile(io.BytesIO(apk_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise HTTPException(400, "Uploaded file is not a valid APK (invalid ZIP archive).") from exc

    with zf:
        names = zf.namelist()
        if "AndroidManifest.xml" not in names:
            raise HTTPException(400, "Invalid APK: AndroidManifest.xml is missing.")

        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if total_uncompressed > MAX_APK_BYTES * 5:
            raise HTTPException(413, "APK uncompressed size exceeds safety ratio limit.")

        manifest_bytes = zf.read("AndroidManifest.xml")

    strings = _extract_utf16_ascii_strings(manifest_bytes)
    joined_ascii = "\n".join(strings)

    permissions = sorted(
        {m.group(0) for m in re.finditer(r"android\.permission\.[A-Z0-9_]+", joined_ascii)}
        | {m.group(0).decode("ascii") for m in _PERM_RE.finditer(manifest_bytes)}
    )
    activities = sorted(
        {
            s
            for s in strings
            if ("Activity" in s or "MainActivity" in s)
            and re.fullmatch(r"[A-Za-z0-9_.$]{4,120}", s)
            and not s.startswith("android.app.")
        }
    )

    package_name = ""
    # Try aapt2 if installed for authoritative package & launchable-activity extraction
    aapt2_bin = shutil.which("aapt2")
    if aapt2_bin:
        with tempfile.TemporaryDirectory(prefix="apk_aapt_") as td:
            apk_path = Path(td) / "upload.apk"
            apk_path.write_bytes(apk_bytes)
            try:
                out = subprocess.check_output([aapt2_bin, "dump", "badging", str(apk_path)], text=True, timeout=15)
                pm = re.search(r"package:\s+name='([^']+)'", out)
                if pm:
                    package_name = pm.group(1)
                am = re.search(r"launchable-activity:\s+name='([^']+)'", out)
                if am and am.group(1) not in activities:
                    activities.insert(0, am.group(1))
            except Exception:
                pass

    if not package_name:
        for s in strings:
            if re.fullmatch(r"(?:com|org|io|net|in|dev)\.[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,4}", s):
                if not s.startswith(("com.android.", "com.google.android.")):
                    package_name = s
                    break
        if not package_name:
            pm_raw = _PKG_HINT_RE.search(manifest_bytes)
            if pm_raw:
                package_name = pm_raw.group(0).decode("ascii", errors="ignore")

    has_dex = any(n.endswith(".dex") for n in names)
    has_native_libs = any(n.startswith("lib/") and n.endswith(".so") for n in names)
    sensitive_perms = [p for p in permissions if p in DANGEROUS_PERMISSIONS]

    return {
        "filename": Path(filename).name,
        "size_bytes": len(apk_bytes),
        "package_name": package_name or "unknown",
        "activities": activities[:30],
        "permissions": permissions,
        "sensitive_permissions": sensitive_perms,
        "has_dex": has_dex,
        "has_native_libs": has_native_libs,
        "file_count": len(names),
        "executed_on_host": False,
    }


def _validate_appium_url(appium_url: str) -> str:
    u = urlparse(appium_url)
    extra = set(filter(None, (h.strip().lower() for h in os.getenv("ALLOWED_APPIUM_HOSTS", "").split(","))))
    allowed = ALLOWED_APPIUM_HOSTS | extra
    if u.scheme not in ("http", "https") or not u.hostname or u.hostname.lower() not in allowed:
        raise HTTPException(400, "Appium URL host is not allowlisted (use localhost/127.0.0.1).")
    return appium_url.rstrip("/")


def explore_apk_with_appium(
    *,
    project_id: str,
    apk_path: Path,
    package_name: str,
    appium_url: str | None = None,
    device_name: str = "Android Emulator",
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Drive a read-only smoke check on an isolated Android emulator via W3C WebDriver Appium API."""
    base = _validate_appium_url(appium_url or os.getenv("APPIUM_URL", "http://127.0.0.1:4723"))
    own_client = client is None
    http = client or httpx.Client(timeout=45.0)
    session_id = None
    screenshots: list[dict[str, Any]] = []
    skipped_destructive: list[str] = []

    try:
        caps = {
            "capabilities": {
                "alwaysMatch": {
                    "platformName": "Android",
                    "appium:automationName": "UiAutomator2",
                    "appium:deviceName": device_name,
                    "appium:app": str(apk_path.resolve()),
                    "appium:appPackage": package_name,
                    "appium:noReset": False,
                    "appium:autoGrantPermissions": False,
                }
            }
        }
        sess_resp = http.post(f"{base}/session", json=caps)
        sess_resp.raise_for_status()
        sess_body = sess_resp.json()
        session_id = sess_body.get("value", {}).get("sessionId") or sess_body.get("sessionId")
        if not session_id:
            raise HTTPException(502, "Appium did not return a sessionId.")

        # 1. Capture initial screen screenshot
        shot_resp = http.get(f"{base}/session/{session_id}/screenshot")
        shot_resp.raise_for_status()
        b64_png = shot_resp.json().get("value", "")
        if b64_png:
            shot_dir = get_screenshots_dir(project_id)
            shot_name = "android_01_launch.png"
            (shot_dir / shot_name).write_bytes(base64.b64decode(b64_png))
            screenshots.append({"file": shot_name, "path": f"android://{package_name}/launch", "label": "Android launch screen", "http_status": 200})

        # 2. Read accessibility tree XML (page_source) to check for crash dialogs & safe UI labels
        src_resp = http.get(f"{base}/session/{session_id}/source")
        src_resp.raise_for_status()
        xml_source = str(src_resp.json().get("value", ""))
        crashed = bool(re.search(r"keeps stopping|has stopped|isn't responding", xml_source, re.I))

        # Inspect clickable labels; record any destructive buttons we explicitly avoid tapping
        labels = re.findall(r'(?:text|content-desc)="([^"]{1,80})"', xml_source)
        safe_labels: list[str] = []
        for lbl in labels:
            if _DESTRUCTIVE_UI_RE.search(lbl):
                skipped_destructive.append(lbl)
            elif lbl not in safe_labels:
                safe_labels.append(lbl)

        return {
            "status": "partial" if crashed else "working",
            "crashed": crashed,
            "package_name": package_name,
            "visible_labels": safe_labels[:20],
            "skipped_destructive_controls": skipped_destructive[:10],
            "screenshots": screenshots,
        }
    except httpx.HTTPError as exc:
        raise HTTPException(
            503,
            f"Could not connect to Appium server at {base}. Start Appium with an Android emulator to run live APK tests.",
        ) from exc
    finally:
        if session_id:
            try:
                http.delete(f"{base}/session/{session_id}")
            except Exception:
                pass
        if own_client:
            http.close()
