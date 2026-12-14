# Lokalny Agent AI

Lokalny agent do wieloetapowych zadań, obsługi stron internetowych i pracy z plikami. Model działa przez Ollama; przeglądarka jest sterowana lokalnie przez Playwright.

## Wymagania

- macOS, Windows lub Linux
- Python 3.12+
- uv
- Ollama z modelem Qwen obsługującym tool calling
- Google Chrome (zalecany) lub Chromium

Domyślny model i endpoint (zmienne środowiskowe nadpisują domyślne):
- BROWSER_AGENT_MODEL (domyślnie qwen3.5:9b)
- BROWSER_AGENT_OLLAMA_URL (domyślnie http://localhost:11434/api/chat)
- BROWSER_AGENT_NUM_CTX (domyślnie 16384; prompt + narzędzia zajmują ok. 6 tys. tokenów)

Ollama na Macu: ustaw `OLLAMA_FLASH_ATTENTION=1` i `OLLAMA_KV_CACHE_TYPE=q8_0`, aby zmniejszyć zużycie pamięci przez kontekst.

## Instalacja na macOS

    brew install uv
    brew install --cask google-chrome
    curl -fsSL https://ollama.com/install.sh | sh
    ollama pull qwen3.5:9b
    cd ~/browser-agent
    uv lock
    uv sync
    uv run playwright install chromium

Jeśli Chrome jest już zainstalowany, Playwright spróbuje użyć kanału Chrome. W razie braku Chrome wykorzysta Chromium zarządzany przez Playwright.

## Uruchomienie

W pierwszym oknie Terminala uruchom Ollama:

    ollama serve

W drugim oknie:

    cd ~/browser-agent
    uv run python app.py

Aplikacja Flask jest dostępna lokalnie pod adresem http://127.0.0.1:5001.

## Trwała sesja przeglądarki

Pierwsze wywołanie narzędzia przeglądarki uruchamia jedną sesję Chrome/Chromium w osobnym wątku. Wszystkie kolejne narzędzia korzystają z tej samej sesji i profilu:

- profil: ~/.browser-agent/chrome-profile
- zrzuty ekranu: ~/.browser-agent/screenshots

To osobny profil przeglądarki — nie kopiuje ani nie modyfikuje domyślnego profilu Chrome użytkownika. Logowanie do serwisów należy wykonać w oknie agenta.

Narzędzia obejmują nawigację, odczyt strony, inspekcję pól i przycisków, wpisywanie tekstu, wybór opcji, checkboxy, linki, przewijanie, karty i zrzuty ekranu. Operacje formularzy i akcje potencjalnie nieodwracalne są konserwatywnie blokowane.

## Zadania i bezpieczeństwo

- Wieloetapowe zadania są zapisywane w SQLite w data/agent.db.
- Etapy są zgłaszane do ręcznej weryfikacji; sam agent nie zatwierdza własnej pracy.
- Przerwane zadania wymagają sprawdzenia, zamiast automatycznego ponawiania operacji.
- Zmiany plików projektu są proponowane do zatwierdzenia w interfejsie.
- Nie umieszczaj haseł, tokenów ani prywatnych danych w repozytorium.

## Dostęp do API (http_get)

Agent może odczytywać (GET) dane z API, np. Home Assistant lub falownika, ale tylko z hostów, które sam wskażesz. Plik `~/.browser-agent/config.toml`:

    [http]
    allowed_hosts = ["homeassistant.local:8123"]

    [http.auth."homeassistant.local:8123"]
    token_env = "HA_TOKEN"

Token trzymasz w zmiennej środowiskowej `HA_TOKEN`; serwer dopisuje nagłówek Authorization, model go nie widzi. Szybkie ustawienie bez pliku: `BROWSER_AGENT_HTTP_ALLOWED_HOSTS=host1:8123,host2`. Przekierowania nie są śledzone, zapis (POST) nie jest obsługiwany.

## Ewaluacja agenta

Zestaw zadań z lokalnymi stronami testowymi i kryteriami sukcesu (bez internetu):

    uv run python -m evals.run_evals --list
    uv run python -m evals.run_evals --repeat 3

Wynik trafia do `evals/results/*.json` (sukces, czas, liczba wywołań narzędzi i błędów). Uruchamiaj po każdej zmianie promptu, narzędzi lub modelu. Test prawdziwej przeglądarki: `BROWSER_AGENT_LIVE=1 uv run python -m unittest tests.test_browser_live -v`.

## Testy

    uv run python -m unittest discover -s tests -v

The first `uv lock` creates a platform-specific `uv.lock`; keep that file committed so dependency versions are reproducible.

## Ograniczenia aktualnej fazy

Trwały kontekst przeglądarki, sterowanie DOM, semantyczne drzewo dostępności i przekazywanie skompresowanych zrzutów ekranu do lokalnego modelu multimodalnego są już dostępne. Pełna obsługa wizualnego wskazywania elementów, bardziej odporne odzyskiwanie po błędach, planowanie/replanowanie oraz kontrolowane zatwierdzanie akcji zewnętrznych będą rozwijane w kolejnych etapach.


## Home Assistant: analiza encji i szkic dashboardu

Agent potrafi przeanalizować Twój Home Assistant i zaproponować dashboard (tylko odczyt, nic nie jest zmieniane w HA).

1. W HA: profil użytkownika > Zabezpieczenia > Długoterminowe tokeny dostępu > utwórz token.
2. `~/.browser-agent/config.toml`:
   ```toml
   [homeassistant]
   url = "http://homeassistant.local:8123"
   # token_env = "HA_TOKEN"   # nazwa zmiennej ze tokenem (domyślnie HA_TOKEN)
   ```
   Alternatywnie zmienna `BROWSER_AGENT_HA_URL`.
3. W terminalu, w którym uruchamiasz aplikację (token nie trafia do historii powłoki ani do modelu):
   ```bash
   read -s HA_TOKEN; export HA_TOKEN
   uv run python app.py
   ```
4. W czacie np.: „Przeanalizuj moje encje i dashboardy w Home Assistant i zaproponuj dashboard".

Narzędzia: `ha_overview` (podsumowanie: obszary, nieużywane i niedostępne encje, kandydaci energii)
oraz `ha_dashboard_draft` (YAML zapisany w `~/AgentWorkspace/ha-proposals/`; wklej w Edytuj dashboard >
Surowy edytor konfiguracji). Dozwolone są wyłącznie komendy WebSocket z białej listy odczytu.
