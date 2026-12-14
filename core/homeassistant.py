"""Klient Home Assistant tylko do odczytu (REST + WebSocket).

Token pochodzi ze zmiennej środowiskowej i nigdy nie trafia do modelu ani do logów.
Dozwolona jest wyłącznie biała lista komend odczytu; zapis jest zablokowany.
"""

from __future__ import annotations

import json
import os
from urllib.parse import urlsplit

import requests

from core.config import ha_settings

READ_ONLY_COMMANDS = frozenset({
    "config/entity_registry/list",
    "config/device_registry/list",
    "config/area_registry/list",
    "lovelace/dashboards/list",
    "lovelace/config",
})
TIMEOUT = 15


class HomeAssistantError(RuntimeError):
    pass


def _ws_url(base_url: str) -> str:
    parsed = urlsplit(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/api/websocket"


class HAClient:
    def __init__(self, url: str, token: str, ws_factory=None, timeout: int = TIMEOUT):
        parsed = urlsplit(url or "")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise HomeAssistantError("Nieprawidłowy adres Home Assistant (wymagany http:// lub https://).")
        if parsed.username or parsed.password:
            raise HomeAssistantError("Adres Home Assistant nie może zawierać danych logowania.")
        if not token:
            raise HomeAssistantError("Brak tokenu Home Assistant.")
        self.url = url.rstrip("/")
        self._token = token
        self.timeout = timeout
        self._ws_factory = ws_factory

    @classmethod
    def from_settings(cls, settings: dict | None = None, ws_factory=None):
        settings = settings or ha_settings()
        if not settings.get("url"):
            raise HomeAssistantError(
                "Nie skonfigurowano Home Assistant. Dodaj [homeassistant] url=... w "
                "~/.browser-agent/config.toml albo ustaw BROWSER_AGENT_HA_URL."
            )
        env_name = settings.get("token_env", "HA_TOKEN")
        token = os.environ.get(env_name)
        if not token:
            raise HomeAssistantError(f"Zmienna środowiskowa {env_name} z tokenem Home Assistant nie jest ustawiona.")
        return cls(settings["url"], token, ws_factory=ws_factory)

    # --- REST ---
    def states(self) -> list[dict]:
        try:
            response = requests.get(
                f"{self.url}/api/states",
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=self.timeout,
                allow_redirects=False,
            )
        except requests.RequestException as error:
            raise HomeAssistantError(f"Nie można połączyć się z Home Assistant: {type(error).__name__}") from error
        if response.status_code == 401:
            raise HomeAssistantError("Home Assistant odrzucił token (401).")
        if response.status_code != 200:
            raise HomeAssistantError(f"Home Assistant zwrócił status {response.status_code}.")
        data = response.json()
        return data if isinstance(data, list) else []

    # --- WebSocket ---
    def _connect(self):
        if self._ws_factory is not None:
            return self._ws_factory(_ws_url(self.url), self.timeout)
        import websocket

        return websocket.create_connection(_ws_url(self.url), timeout=self.timeout)

    def run_commands(self, commands: list[tuple[str, dict]]) -> list[dict]:
        """Wykonuje komendy odczytu na jednym połączeniu.

        Zwraca listę {'ok': bool, 'result'|'error': ...} w kolejności komend.
        """
        for command, _ in commands:
            if command not in READ_ONLY_COMMANDS:
                raise HomeAssistantError(f"Komenda {command!r} nie jest dozwolona (tylko odczyt).")
        ws = self._connect()
        results = []
        try:
            hello = json.loads(ws.recv())
            if hello.get("type") != "auth_required":
                raise HomeAssistantError("Nieoczekiwana odpowiedź serwera WebSocket Home Assistant.")
            ws.send(json.dumps({"type": "auth", "access_token": self._token}))
            auth = json.loads(ws.recv())
            if auth.get("type") != "auth_ok":
                raise HomeAssistantError("Home Assistant odrzucił token (WebSocket).")
            for index, (command, payload) in enumerate(commands, start=1):
                ws.send(json.dumps({"id": index, "type": command, **payload}))
                while True:
                    message = json.loads(ws.recv())
                    if message.get("id") == index and message.get("type") == "result":
                        break
                if message.get("success"):
                    results.append({"ok": True, "result": message.get("result")})
                else:
                    error = message.get("error") or {}
                    results.append({"ok": False, "error": f"{error.get('code', 'error')}: {error.get('message', '')}"[:200]})
        except HomeAssistantError:
            raise
        except Exception as error:  # noqa: BLE001
            raise HomeAssistantError(f"Błąd połączenia WebSocket z Home Assistant: {type(error).__name__}") from error
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
        return results


def collect_inventory(client: HAClient, max_dashboards: int = 10) -> dict:
    """Pobiera surowe dane potrzebne do analizy (bez zapisu czegokolwiek)."""
    states = client.states()
    first = client.run_commands([
        ("config/entity_registry/list", {}),
        ("config/device_registry/list", {}),
        ("config/area_registry/list", {}),
        ("lovelace/dashboards/list", {}),
        ("lovelace/config", {"force": False}),  # domyślny dashboard
    ])
    names = ("entity_registry", "device_registry", "area_registry", "dashboards_list", "default_dashboard")
    inventory = {"states": states, "warnings": []}
    for name, item in zip(names, first):
        if item["ok"]:
            inventory[name] = item["result"]
        else:
            inventory[name] = None
            inventory["warnings"].append(f"{name}: {item['error']}")
    listed = [d for d in (inventory.get("dashboards_list") or []) if isinstance(d, dict) and d.get("url_path")]
    dashboards = []
    if listed[:max_dashboards]:
        extra = client.run_commands([
            ("lovelace/config", {"url_path": d["url_path"], "force": False}) for d in listed[:max_dashboards]
        ])
        for meta, item in zip(listed, extra):
            dashboards.append({"url_path": meta["url_path"], "title": meta.get("title") or meta["url_path"], "config": item.get("result") if item["ok"] else None})
            if not item["ok"]:
                inventory["warnings"].append(f"dashboard {meta['url_path']}: {item['error']}")
    inventory["dashboards"] = dashboards
    return inventory
