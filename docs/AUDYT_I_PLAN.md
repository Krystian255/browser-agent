# Audyt i plan rozwoju: browser-agent

Stan: gałąź `rebuild/persistent-browser-runtime` @ 73f9802 (2026-12-05), ~15 tys. linii, 199 testów jednostkowych (wszystkie przechodzą).
Metoda: czytanie kodu (agent.py, tools.py, browser_runtime.py, task_runner.py, app.py), uruchomienie testów, pomiar rozmiaru promptu. Agent NIE był uruchomiony z żywą Ollamą ani przeglądarką (brak ich w środowisku audytu).

## 0. Status wdrożenia (po tej iteracji)

| Faza | Status | Co zrobiono |
|------|--------|-------------|
| 0 | zrobiona | `import logging`, poprawne `\n`, `num_ctx` 16384 konfigurowalny, testy regresyjne |
| 1 | zrobiona (runner gotowy, **pomiar na modelu do wykonania u Ciebie**) | `evals/`: 7 zadań, lokalny serwer fixture'ów, kryteria w kodzie, zapis wyników JSON; test live przeglądarki |
| 2 | zrobiona | prompt 11,3k → 3,8k znaków; narzędzia w rozmowie 43 → 35; narzut ok. 6,5 tys. tokenów (≈40% z 16384) |
| 3 | częściowo | `http_get` (allowlista, token z env, bez przekierowań). **Nie zrobione:** sandbox na kod, zapis do HA z zatwierdzaniem, poziomy zatwierdzania |
| 4 | częściowo | Host/Origin guard, rozszerzona blokada akcji. **Nie zrobione:** allowlista domen dla przeglądarki |
| 5 | częściowo | usunięty martwy `agent.py` i zależność `browser-use`. **Nie zrobione:** `core/paths.py`, rozbicie `core/agent.py`, scalenie gałęzi |

Zweryfikowane na żywo (Playwright + Xvfb, lokalne strony): nawigacja, klik po roli, wyszukiwanie GET, `wait_for` na treści dynamicznej, wypełnianie pól, blokada wysyłki POST (0 żądań POST na serwerze). **Niezweryfikowane:** zachowanie modelu Qwen na Ollamie (brak Ollamy w środowisku audytu), zatem skuteczność agenta end-to-end jest nieznana, dopóki nie uruchomisz `evals`.

## 1. Werdykt

Fundament przeglądarkowy jest dobry (trwała sesja, semantyczne klikanie, bezpieczne domyślne blokady, kolejka zadań, audyt, testy).
Projekt stoi w miejscu z trzech powodów:

1. **Kontekst modelu jest za mały względem stałego narzutu** (prompt + 43 narzędzia) i nic tego nie mierzy.
2. **Tworzenie "uniwersalności" przez dopisywanie promptu i reguł słownikowych** (regexy po polskich słowach, listy fraz do wyboru narzędzi). Każdy nowy przypadek to nowa łatka. 142 commity w 2 dni to w większości łatki testowe.
3. **Brak zamkniętej pętli pomiaru**: testy sprawdzają logikę z mockami, nic nie sprawdza, czy agent faktycznie kończy realne zadania.

## 2. Znaleziska (od najpoważniejszych)

| # | Waga | Znalezisko | Dowód |
|---|------|-----------|-------|
| 1 | Krytyczne | `num_ctx=8192`, a stały narzut to ok. 4,5-9,7 tys. tokenów (prompt systemowy 11,3k znaków + definicje 43 narzędzi 17,9k znaków). Ollama obcina początek promptu po cichu, więc model może tracić instrukcje i/lub definicje narzędzi bez żadnego błędu. Najbardziej prawdopodobna przyczyna "agent głupieje". | pomiar w audycie; zweryfikuj: `grep prompt_eval_count data/performance.log` (wartości blisko 8192 = obcinanie) |
| 2 | Krytyczne | `core/agent.py` używał `logging` bez `import logging`. Każdy błąd HTTP z Ollamy kończył się `NameError`, nie czytelnym komunikatem. | naprawione w fazie 0, test regresyjny |
| 3 | Wysokie | Podwójnie zescapowane `\\n` w prompcie trybu Runner, w komunikacie o powtarzającym się błędzie,, w błędach `terminal_run` i w tytule rozmowy (`app.py`). Model widział dosłowne `\n`, a tytuły rozmów nie zamieniały łamań wierszy na spacje. | naprawione w fazie 0 |
| 4 | Wysokie | Wybór narzędzi dla etapu Runnera to dopasowanie polskich podciągów w opisie etapu (`_allowed_tools_for_step`). Etap opisany inaczej niż lista fraz dostanie złe narzędzia. Jest to główne źródło łatek. | `core/task_runner.py` 37-115 |
| 5 | Wysokie | Brak narzędzia "uniwersalnego": agent nie ma HTTP do API (np. Home Assistant), nie uruchamia kodu, `terminal_run` ma allowlistę 12 poleceń diagnostycznych, pliki tylko jako propozycje do zatwierdzenia. W obecnym kształcie nie zrobi zadań z początku rozmowy (dashboard HA, diagnoza PV). | `terminal_run`, `TOOLS` |
| 6 | Średnie | Blokada ryzykownych akcji to regex po tekście przycisku. Nie blokuje "Zapisz", "Save", "Apply", "Toggle", "Włącz". Edycja w HA lub portalu PV przejdzie bez zgody. | `RISKY` w `browser_runtime.py` |
| 7 | Średnie | Brak allowlisty domen i jakiejkolwiek ochrony przed nawigacją do adresów lokalnych z poziomu treści strony (prompt injection). Profil przeglądarki zachowuje sesje. | `validate_http_url` |
| 8 | Średnie | Serwer Flask bez sprawdzania nagłówka Host/Origin. Wymaga JSON, więc zwykły CSRF z formularza nie zadziała, ale DNS rebinding teoretycznie tak. Niskie ryzyko, tania poprawka. | `app.py` |
| 9 | Średnie | Zależność `browser-use==1.0.2` (ciężka) używana tylko przez martwy `agent.py` (stary CLI). | `pyproject.toml`, `agent.py` |
| 10 | Niskie | `PROJECT_ROOT = Path.home()/"browser-agent"` na sztywno w 3 modułach; `data/performance.log` ścieżka względna; zduplikowana numeracja punktów w prompcie (31, 49); 1,6 tys. linii w jednym `core/agent.py` + 1,9 tys. w `index.html`. | |
| 11 | Niskie | Gałąź `main` jest o 160 commitów za gałęzią roboczą; PR #1 i #2 w stanie draft, łańcuch gałęzi `fix/*` scalany do `rebuild/*`. Nie wiadomo, co jest "wersją wydaną". | `git log` |

## 3. Co jest dobre (zachować)

- `BrowserRuntime`: jeden wątek-właściciel Playwright, odzyskiwanie po zamknięciu Chrome, wątek serializujący wywołania.
- Semantyczne klikanie po roli i etykiecie z wymogiem jednoznaczności, wpisywanie z weryfikacją.
- Zatwierdzanie zmian plików, kopie zapasowe, cofanie pakietów, kolejka zadań w SQLite, odzyskiwanie po przerwaniu.
- Limity pętli (rundy, liczba wywołań, powtarzające się błędy), zrzuty ekranu tylko jako kontekst przejściowy.

## 4. Plan

### Faza 0 (zrobiona w tej gałęzi)
Import `logging`, poprawne `\n`, `num_ctx` konfigurowalne (domyślnie 16384, zmienna `BROWSER_AGENT_NUM_CTX`), model i adres przez zmienne środowiskowe, 2 testy regresyjne. 201 testów przechodzi.

### Faza 1: pomiar zanim cokolwiek dopiszesz (1-2 dni)
- Zestaw 8-10 zadań ewaluacyjnych (`evals/`): Wikipedia, formularz GET na lokalnej stronie testowej, logowanie na własny serwis, odczyt HA, odczyt portalu PV. Każde z kryterium sukcesu w kodzie.
- Skrypt uruchamia zestaw na żywej Ollamie i zapisuje: sukces, liczba rund, czas, `prompt_eval_count`, błędy JSON. Wynik do `evals/results/*.json`.
- To jest warunek decyzji o dalszym kierunku. Bez tego każda zmiana to zgadywanie.

### Faza 2: odchudzenie kontekstu (2-3 dni)
- Cel: stały narzut poniżej 50% `num_ctx` (obecnie ok. 60-75%).
- Skrócić prompt systemowy do ok. 1,5 tys. znaków (zasady bezpieczeństwa), resztę przenieść do "skilli" ładowanych na żądanie (pliki markdown).
- Z 43 narzędzi zostawić ok. 12-15 w jednym czasie; wybór po kategorii (przeglądarka / pliki / zadania), nie po frazach w opisie.
- Usunąć z modelu narzędzia indeksowe (`*_by_index`), które są tylko awaryjne.

### Faza 3: uniwersalne narzędzia (3-5 dni)
- `http_request` z allowlistą hostów (HA, API falowników), tylko GET domyślnie; zapis wymaga zatwierdzenia.
- `python_run` / `shell_run` w sandboxie (osobny katalog roboczy, limit czasu i pamięci, brak sieci domyślnie), wynik obcinany. To jest narzędzie, które daje "uniwersalność" bez dopisywania kolejnych narzędzi.
- Połączenie z Home Assistant przez MCP lub własny cienki klient WebSocket (odczyt `lovelace/config`, zapis po zatwierdzeniu, kopia przed zmianą).
- Poziomy zatwierdzania: odczyt (auto) / odwracalne (log) / mutujące (zgoda człowieka), zamiast regexa po tekście przycisku.

### Faza 4: bezpieczeństwo (1-2 dni)
- Allowlista domen per zadanie, blokada adresów loopback/prywatnych dla nawigacji inicjowanej przez model, chyba że domena jest na liście.
- Sprawdzanie `Host` i `Origin` w Flasku.
- Usunięcie `browser-use` i `agent.py` (po potwierdzeniu, że nie używasz CLI).

### Faza 5: porządki (1-2 dni)
- Wspólny moduł ścieżek (`core/paths.py`), konfiguracja z `~/.browser-agent/config.toml`.
- Rozbicie `core/agent.py` na: konfigurację, prompt, pętlę, kontekst.
- Ustalić jedną gałąź główną: scalić łańcuch `rebuild/*` do `main` po przejściu ewaluacji z fazy 1.

## 5. Decyzja architektoniczna, która wymaga Twojego wyboru

**A. Zostać przy własnym rdzeniu** (obecny kierunek) i wykonać fazy 1-5. Pełna kontrola, ale dużo pracy własnej.
**B. Przenieść pętlę agenta na gotowy harness** (np. Goose, OpenCode) z Ollamą, a z tego repo wziąć tylko to, co unikalne: `BrowserRuntime`, zatwierdzanie zmian plików i kolejkę zadań jako serwery MCP. Mniej kodu do utrzymania, szybciej do "uniwersalności", ale zależność od cudzego projektu.

Rekomendacja: wykonać fazę 1 (pomiar) i dopiero na jej wynikach wybrać A albo B. Przy modelu 9B decyduje jakość kontekstu i liczba narzędzi, nie wybór frameworka.
