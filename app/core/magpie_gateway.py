"""Discover only the local Magpie gateway, without writing its configuration."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

DEFAULT_PORT = 3425
APP_TAG_KEY = "magpie-interviewtutor"
_ALLOWED_SUFFIXES = {"", "/v1", "/v1/messages", "/v1/chat/completions", "/v1/responses"}
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def is_magpie(provider_id: str) -> bool:
    return provider_id.startswith("magpie-")


def settings_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".config"
    return base / "magpie" / "settings.json"


def local_port() -> int:
    try:
        path = settings_path()
        if path.stat().st_size > 2 * 1024 * 1024:
            return DEFAULT_PORT
        config = json.loads(path.read_text(encoding="utf-8"))
        port = config.get("port") if isinstance(config, dict) else None
        if type(port) is int and 1 <= port <= 65535:
            return port
    except (OSError, ValueError):
        pass
    return DEFAULT_PORT


def local_origin(raw_url: str) -> str:
    """Validate an explicit Magpie loopback endpoint, or follow the local port."""
    if not raw_url.strip():
        return f"http://127.0.0.1:{local_port()}"
    try:
        url = urlsplit(raw_url.strip())
        port = url.port
    except ValueError:
        raise ValueError("Magpie 地址无效，请使用本机回环地址或留空。") from None
    if (url.scheme != "http" or url.hostname not in _LOOPBACK
        or not port or url.path.rstrip("/") not in _ALLOWED_SUFFIXES
        or url.username is not None or url.password is not None or url.query or url.fragment):
        raise ValueError("Magpie 仅支持本机 HTTP 地址，或留空自动发现本机端口。")
    # Use literal loopback to bypass DNS for localhost while retaining IPv6 explicitly.
    host = "[::1]" if url.hostname == "::1" else "127.0.0.1"
    return f"http://{host}:{port}"


def verify_local(origin: str) -> None:
    """Check Magpie's identity before sending any model key or prompt."""
    try:
        with httpx.Client(base_url=origin, trust_env=False, follow_redirects=False,
                          timeout=httpx.Timeout(1.2, connect=.6)) as client:
            hello = client.get("/api/hello").raise_for_status().json()
        if not isinstance(hello, dict) or hello.get("name") != "magpie":
            raise ValueError("wrong local service")
    except (httpx.HTTPError, ValueError, OSError):
        raise ValueError("未找到已验证的本机 Magpie。请打开 Magpie 或检查本机端口。") from None


def api_root(origin: str, protocol: str) -> str:
    return origin if protocol == "anthropic" else origin + "/v1"
