"""HTTP session setup with explicit proxy handling and secret redaction."""
from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import urlparse, urlunparse

import requests

from .config import APP_NAME, VERSION

USER_AGENT = (
    f"{APP_NAME}/{VERSION} (local image forensics; Python requests) "
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
)


def _normalise_proxy(value: str) -> str | None:
    value = value.strip()
    if not value or value.lower() in {"direct", "none", "off", "false", "0"}:
        return None
    if "://" not in value:
        value = "http://" + value
    return value


def _env_proxy() -> str | None:
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name, "").strip()
        if value:
            return _normalise_proxy(value)
    return None


def _windows_system_proxy() -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
        with key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        if not enabled or not server:
            return None
        server = str(server).strip()
        if "=" in server:
            parts = dict(
                piece.split("=", 1) for piece in server.split(";") if "=" in piece
            )
            server = parts.get("https") or parts.get("http") or next(iter(parts.values()))
        return _normalise_proxy(server)
    except Exception:
        return None


def resolve_proxy(settings: dict[str, Any], override: str | None = None) -> str | None:
    """Resolve override → config → env → Windows system proxy → direct."""
    requested = override if override is not None else settings.get("network", {}).get("proxy", "auto")
    if requested is None:
        requested = "auto"
    requested = str(requested).strip()
    if requested.lower() == "auto":
        return _env_proxy() or _windows_system_proxy()
    return _normalise_proxy(requested)


def mask_proxy(proxy: str | None) -> str:
    if not proxy:
        return "直连"
    try:
        parsed = urlparse(proxy)
        host = parsed.hostname or "proxy"
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{host}{port}"
    except Exception:
        return "已配置代理"


def build_session(settings: dict[str, Any], proxy_override: str | None = None) -> tuple[requests.Session, str | None]:
    """Return a session that ignores ambient proxy env unless resolved above."""
    proxy = resolve_proxy(settings, proxy_override)
    session = requests.Session()
    session.trust_env = False
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"})
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    return session, proxy


_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9_.\-]{12,}"),
)


def redact(text: str, secrets: list[str] | tuple[str, ...] | None = None) -> str:
    """Remove API-key-like strings from anything that may reach a report."""
    result = str(text)
    for secret in secrets or ():
        if secret and len(secret) >= 6:
            result = result.replace(secret, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub("[REDACTED]", result)
    return result


def short_error_text(text: str, limit: int = 320) -> str:
    cleaned = re.sub(r"\s+", " ", redact(text or "")).strip()
    return cleaned[:limit]


def response_error(response: requests.Response, limit: int = 280) -> str:
    """A compact, secret-free reason for an HTTP failure."""
    body = ""
    try:
        payload = response.json()
        if isinstance(payload, dict):
            err = payload.get("error", payload.get("message", payload))
            if isinstance(err, dict):
                body = str(err.get("message") or err.get("code") or err)
            else:
                body = str(err)
        else:
            body = str(payload)
    except Exception:
        body = response.text
    return f"HTTP {response.status_code}: {short_error_text(body, limit)}"

