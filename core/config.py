"""Konfiguracja użytkownika z ~/.browser-agent/config.toml (opcjonalna).

Przykład:

    [http]
    allowed_hosts = ["homeassistant.local:8123", "192.168.1.50"]

    [http.auth."homeassistant.local:8123"]
    token_env = "HA_TOKEN"      # nazwa zmiennej środowiskowej z tokenem Bearer

Tokeny nigdy nie trafiają do modelu: narzędzie http_get dopisuje nagłówek
Authorization po stronie serwera, a w pliku konfiguracyjnym jest tylko nazwa
zmiennej środowiskowej.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

CONFIG_PATH = Path(
    os.environ.get("BROWSER_AGENT_CONFIG")
    or Path.home() / ".browser-agent" / "config.toml"
)


def load_config(path: Path | None = None) -> dict:
    target = Path(path) if path else CONFIG_PATH
    try:
        with target.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (tomllib.TOMLDecodeError, OSError) as error:
        raise ValueError(f"Nieprawidłowy plik konfiguracji {target}: {error}") from error
    return data if isinstance(data, dict) else {}


def http_settings(config: dict | None = None) -> dict:
    """Zwraca {'allowed_hosts': set[str], 'auth': {host: token_env}}."""
    config = load_config() if config is None else config
    section = config.get("http", {}) if isinstance(config.get("http"), dict) else {}
    hosts = {
        str(item).strip().lower()
        for item in section.get("allowed_hosts", [])
        if isinstance(item, str) and item.strip()
    }
    env_hosts = os.environ.get("BROWSER_AGENT_HTTP_ALLOWED_HOSTS", "")
    hosts |= {item.strip().lower() for item in env_hosts.split(",") if item.strip()}
    auth = {}
    raw_auth = section.get("auth", {})
    if isinstance(raw_auth, dict):
        for host, settings in raw_auth.items():
            if isinstance(settings, dict) and isinstance(settings.get("token_env"), str):
                auth[str(host).strip().lower()] = settings["token_env"]
    return {"allowed_hosts": hosts, "auth": auth}
