"""Narzędzie http_get: tylko odczyt z API na hostach z allowlisty."""

from __future__ import annotations

import json
import os
from urllib.parse import urlsplit

import requests

from core.config import http_settings

MAX_BYTES = 200_000
MAX_TEXT = 12_000
TIMEOUT = 15


def _host_keys(parsed):
    host = (parsed.hostname or "").lower()
    keys = {host}
    if parsed.port:
        keys.add(f"{host}:{parsed.port}")
    return keys


def check_url_allowed(url, settings):
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        raise ValueError("url musi być niepustym tekstem do 2048 znaków.")
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Dozwolone są wyłącznie pełne adresy HTTP/HTTPS.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Adres nie może zawierać danych logowania.")
    allowed = settings["allowed_hosts"]
    if not allowed:
        raise PermissionError(
            "Brak hostów dozwolonych dla http_get. Dodaj je w "
            "~/.browser-agent/config.toml ([http] allowed_hosts) albo w zmiennej "
            "BROWSER_AGENT_HTTP_ALLOWED_HOSTS."
        )
    matched = _host_keys(parsed) & allowed
    if not matched:
        raise PermissionError(f"Host {parsed.netloc!r} nie znajduje się na liście dozwolonych.")
    return parsed, matched


def http_get(url, settings=None):
    settings = settings or http_settings()
    parsed, matched = check_url_allowed(url, settings)

    headers = {"Accept": "application/json, text/plain;q=0.9, */*;q=0.1"}
    for key in matched:
        env_name = settings["auth"].get(key)
        if env_name:
            token = os.environ.get(env_name)
            if not token:
                raise PermissionError(f"Zmienna środowiskowa {env_name} z tokenem nie jest ustawiona.")
            headers["Authorization"] = f"Bearer {token}"
            break

    response = requests.get(
        url.strip(),
        headers=headers,
        timeout=TIMEOUT,
        allow_redirects=False,  # przekierowanie mogłoby wyjść poza allowlistę
        stream=True,
    )
    try:
        body = response.raw.read(MAX_BYTES + 1, decode_content=True)
    finally:
        response.close()
    truncated = len(body) > MAX_BYTES
    body = body[:MAX_BYTES]
    text = body.decode(response.encoding or "utf-8", errors="replace")

    result = {
        "url": url.strip(),
        "status": response.status_code,
        "content_type": response.headers.get("Content-Type", ""),
    }
    location = response.headers.get("Location")
    if location:
        result["redirect_to"] = location
    try:
        parsed_json = json.loads(text) if not truncated else None
    except ValueError:
        parsed_json = None
    if parsed_json is not None:
        dumped = json.dumps(parsed_json, ensure_ascii=False)
        result["json"] = parsed_json if len(dumped) <= MAX_TEXT else None
        if result["json"] is None:
            result["text"] = dumped[:MAX_TEXT]
            truncated = True
    else:
        result["text"] = text[:MAX_TEXT]
        truncated = truncated or len(text) > MAX_TEXT
    result["truncated"] = truncated
    return result
