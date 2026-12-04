import json
import platform
import subprocess
from datetime import datetime
from pathlib import Path

from pypdf import PdfReader
from docx import Document
from openpyxl import load_workbook
from core import memory
from core.file_proposals import create_proposal
from core.file_batches import create_batch
from core import task_manager
from core.documents import document_create
from core.search import web_search
from core.browser_runtime import browser_call


PROJECT_ROOT = Path.home() / "browser-agent"
WORKSPACE = Path.home() / "AgentWorkspace"


def safe_path(root, path):
    target = (root / path).resolve()

    if not target.is_relative_to(root.resolve()):
        raise PermissionError("Dostęp poza dozwolonym katalogiem jest zablokowany.")

    return target


def browser_navigate(url):
    return browser_call("navigate", url=url)


def browser_new_tab(url):
    return browser_call("new_tab", url=url)


def browser_read(url=None):
    return browser_call("read", url=url)


def browser_accessibility():
    return browser_call("accessibility")


def browser_links():
    return browser_call("links")


def browser_inspect():
    return browser_call("inspect")


def browser_observe():
    """Returns a bounded, structured, read-only snapshot of the current page."""
    return browser_call("observe")


def browser_click_by_name(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise ValueError("Podaj dostępną nazwę przycisku (maksymalnie 200 znaków).")
    return browser_call("click_by_name", name=name)


def browser_fill_by_label(label, text):
    if not isinstance(label, str) or not label.strip() or len(label) > 200:
        raise ValueError("Podaj dokładną etykietę pola (maksymalnie 200 znaków).")
    if not isinstance(text, str) or not text or len(text) > 4000:
        raise ValueError("Tekst musi mieć od 1 do 4000 znaków.")
    return browser_call("fill_by_label", label=label, text=text)


def browser_select_by_label(label, option_text):
    if not isinstance(label, str) or not label.strip() or len(label) > 200:
        raise ValueError("Podaj dokładną etykietę listy (maksymalnie 200 znaków).")
    if not isinstance(option_text, str) or not option_text.strip() or len(option_text) > 200:
        raise ValueError("Podaj nazwę istniejącej opcji (maksymalnie 200 znaków).")
    return browser_call("select_by_label", label=label, option_text=option_text)


def browser_type_text(index, text):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 100:
        raise ValueError("Nieprawidłowy indeks elementu.")
    if not isinstance(text, str) or not text or len(text) > 4000:
        raise ValueError("Tekst musi mieć od 1 do 4000 znaków.")
    return browser_call("type", index=index, text=text)


def browser_press_key(key):
    return browser_call("press_key", key=key)


def browser_scroll(direction, amount=500):
    if direction not in {"up", "down"}:
        raise ValueError("Dozwolone kierunki: up, down.")
    if isinstance(amount, bool) or not isinstance(amount, int) or not 100 <= amount <= 2000:
        raise ValueError("Przewijanie musi wynosić od 100 do 2000 pikseli.")
    return browser_call("scroll", direction=direction, amount=amount)


def browser_select_option(index, option_text):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 100:
        raise ValueError("Nieprawidłowy indeks elementu.")
    if not isinstance(option_text, str) or not option_text.strip() or len(option_text) > 200:
        raise ValueError("Nieprawidłowa nazwa opcji.")
    return browser_call("select", index=index, option_text=option_text)


def browser_click_link(link_text):
    if not isinstance(link_text, str) or not link_text.strip() or len(link_text) > 200:
        raise ValueError("Podaj tekst linku (maksymalnie 200 znaków).")
    return browser_call("click_link", link_text=link_text)


def browser_click_button(index):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 100:
        raise ValueError("Nieprawidłowy indeks przycisku.")
    return browser_call("click_button", index=index)


def browser_set_checkable_by_label(label, checked):
    if not isinstance(label, str) or not label.strip() or len(label) > 200:
        raise ValueError("Etykieta musi mieć od 1 do 200 znaków.")
    if not isinstance(checked, bool):
        raise ValueError("Argument checked musi mieć wartość true lub false.")
    return browser_call(
        "set_checkable_by_label", label=label.strip(), checked=checked
    )


def browser_set_checkable(index, checked):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 100:
        raise ValueError("Nieprawidłowy indeks elementu.")
    if not isinstance(checked, bool):
        raise ValueError("Argument checked musi mieć wartość true lub false.")
    return browser_call("checkable", index=index, checked=checked)


def browser_screenshot(full_page=False):
    if not isinstance(full_page, bool):
        raise ValueError("full_page musi być wartością logiczną.")
    return browser_call("screenshot", full_page=full_page)


def browser_tabs():
    return browser_call("tabs")


def browser_switch_tab(index):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 50:
        raise ValueError("Nieprawidłowy indeks karty.")
    return browser_call("switch_tab", index=index)


def file_propose_write(path, content, summary="", conversation_id=None):
    if not conversation_id:
        raise ValueError("Brak kontekstu rozmowy.")
    return create_proposal(
        conversation_id=conversation_id,
        path=path,
        content=content,
        summary=summary
    )


def file_propose_batch(files, summary="", conversation_id=None):
    if not conversation_id:
        raise ValueError("Brak kontekstu rozmowy.")

    return create_batch(
        conversation_id=conversation_id,
        files=files,
        summary=summary
    )


def file_list(path="."):
    target = safe_path(PROJECT_ROOT, path)

    if not target.is_dir():
        raise ValueError("Podana ścieżka nie jest katalogiem.")

    return {
        "path": str(target.relative_to(PROJECT_ROOT)),
        "items": [
            {
                "name": item.name,
                "type": "directory" if item.is_dir() else "file"
            }
            for item in sorted(target.iterdir())
            if not item.name.startswith(".")
        ]
    }


FILE_EXCLUDED_NAMES = {
    ".env", ".env.local", ".env.production", ".env.development",
    "agent.db", "agent.db-wal", "agent.db-shm",
    "terminal.log", "credentials.json", "secrets.json",
    "id_rsa", "id_ed25519",
}

FILE_EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules",
    ".pytest_cache", ".mypy_cache", "backups",
}

FILE_SEARCH_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".md", ".txt", ".sh", ".sql", ".xml", ".php",
    ".java", ".c", ".cpp", ".h", ".rs", ".go",
}


def _file_is_excluded(target):
    if target.name.lower() in FILE_EXCLUDED_NAMES:
        return True
    if target.name.startswith("."):
        return True
    if any(part in FILE_EXCLUDED_DIRS for part in target.parts):
        return True
    return False


def file_read(path, start_line=None, end_line=None):
    for key, value in (("start_line", start_line), ("end_line", end_line)):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            raise ValueError(f"{key} musi być dodatnią liczbą całkowitą.")

    if start_line is not None and end_line is not None and end_line < start_line:
        raise ValueError("end_line nie może być mniejsze niż start_line.")

    if start_line is not None and end_line is not None and end_line - start_line + 1 > 300:
        raise ValueError("Jednorazowo można odczytać maksymalnie 300 linii.")

    target = safe_path(PROJECT_ROOT, path)

    if not target.is_file():
        raise ValueError("Plik nie istnieje.")

    if target.is_symlink() or _file_is_excluded(target):
        raise PermissionError("Odczyt tego pliku jest zablokowany.")

    if target.stat().st_size > 1_000_000:
        raise ValueError("Plik jest zbyt duży.")

    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ValueError("To nie jest obsługiwany plik tekstowy.")

    lines = content.splitlines(keepends=True)
    total_lines = len(lines)

    if start_line is None and end_line is None:
        selected = content[:20000]
        actual_start = 1
        actual_end = len(selected.splitlines())
    else:
        actual_start = start_line if start_line is not None else 1
        actual_end = end_line if end_line is not None else actual_start + 299

        if actual_end - actual_start + 1 > 300:
            raise ValueError("Jednorazowo można odczytać maksymalnie 300 linii.")

        if actual_start > total_lines and total_lines > 0:
            raise ValueError("start_line wykracza poza koniec pliku.")

        selected = "".join(lines[actual_start - 1:actual_end])
        actual_end = min(actual_end, total_lines)

    return {
        "path": str(target.relative_to(PROJECT_ROOT)),
        "content": selected[:20000],
        "start_line": actual_start,
        "end_line": actual_end,
        "total_lines": total_lines,
        "truncated": len(selected) > 20000
    }


def file_search(query, path="."):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Zapytanie wyszukiwania nie może być puste.")

    if len(query) > 200:
        raise ValueError("Zapytanie jest zbyt długie.")

    root = safe_path(PROJECT_ROOT, path)

    if not root.is_dir():
        raise ValueError("Podana ścieżka nie jest katalogiem.")

    if root.is_symlink() or _file_is_excluded(root):
        raise PermissionError("Wyszukiwanie w tym katalogu jest zablokowane.")

    query_lower = query.lower()
    results = []
    scanned = 0
    max_files = 2000
    max_results = 40
    max_file_size = 300_000

    for target in root.rglob("*"):
        if len(results) >= max_results or scanned >= max_files:
            break

        if not target.is_file():
            continue

        if target.is_symlink() or _file_is_excluded(target):
            continue

        if target.suffix.lower() not in FILE_SEARCH_EXTENSIONS:
            continue

        try:
            if target.stat().st_size > max_file_size:
                continue
        except OSError:
            continue

        scanned += 1

        try:
            content = target.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        for line_number, line in enumerate(content.splitlines(), start=1):
            if query_lower in line.lower():
                results.append({
                    "path": str(target.relative_to(PROJECT_ROOT)),
                    "line": line_number,
                    "text": line.strip()[:500]
                })

                if len(results) >= max_results:
                    break

    return {
        "query": query,
        "directory": str(root.relative_to(PROJECT_ROOT)),
        "results": results,
        "scanned_files": scanned,
        "limited": len(results) >= max_results or scanned >= max_files
    }
def system_info():
    return {
        "system": platform.system(),
        "version": platform.version(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "project": str(PROJECT_ROOT)
    }


def agent_info():
    return {
        "model": "qwen3.5:9b",
        "engine": "Ollama",
        "api": "http://localhost:11434",
        "memory": str(PROJECT_ROOT / "data" / "agent.db"),
        "workspace": str(WORKSPACE),
        "project": str(PROJECT_ROOT)
    }


def document_read(path):
    target = safe_path(WORKSPACE, path)

    if not target.is_file():
        raise ValueError("Nie znaleziono dokumentu.")

    if target.stat().st_size > 25_000_000:
        raise ValueError("Dokument przekracza limit 25 MB.")

    extension = target.suffix.lower()

    if extension == ".pdf":
        reader = PdfReader(str(target))
        pages = []

        for number, page in enumerate(reader.pages[:30], start=1):
            pages.append({
                "page": number,
                "text": page.extract_text() or ""
            })

        return {
            "type": "PDF",
            "path": target.name,
            "pages": len(reader.pages),
            "content": pages
        }

    if extension == ".docx":
        document = Document(str(target))

        paragraphs = [
            p.text for p in document.paragraphs if p.text.strip()
        ]

        tables = []

        for table in document.tables:
            tables.append([
                [cell.text for cell in row.cells]
                for row in table.rows
            ])

        return {
            "type": "Word",
            "path": target.name,
            "paragraphs": paragraphs,
            "tables": tables
        }

    if extension == ".xlsx":
        workbook = load_workbook(
            str(target),
            read_only=True,
            data_only=True
        )

        sheets = []

        for sheet in workbook.worksheets:
            rows = []

            for row in sheet.iter_rows(
                min_row=1,
                max_row=200,
                max_col=30,
                values_only=True
            ):
                values = list(row)

                if any(value is not None for value in values):
                    rows.append(values)

            sheets.append({
                "name": sheet.title,
                "rows": rows
            })

        workbook.close()

        return {
            "type": "Excel",
            "path": target.name,
            "sheets": sheets
        }

    raise ValueError(
        "Obsługiwane formaty: PDF, DOCX i XLSX."
    )



def task_create(title, description="", plan=None, conversation_id=None):
    return task_manager.create_task(
        title=title,
        description=description,
        plan=plan,
        conversation_id=conversation_id
    )


def task_get(task_id, conversation_id=None):
    return task_manager.get_task(
        task_id=task_id,
        conversation_id=conversation_id
    )


def task_update(
    task_id,
    summary=None,
    conversation_id=None
):
    return task_manager.update_task(
        task_id=task_id,
        summary=summary,
        conversation_id=conversation_id
    )


def task_list(status=None, conversation_id=None):
    return task_manager.list_tasks(
        status=status,
        conversation_id=conversation_id
    )


def task_start_step(task_id, step_index, conversation_id=None):
    return task_manager.start_step(
        task_id=task_id,
        step_index=step_index,
        conversation_id=conversation_id
    )


def task_submit_verification(
    task_id,
    step_index,
    summary,
    verification_method,
    evidence,
    conversation_id=None
):
    return task_manager.submit_step_for_verification(
        task_id=task_id,
        step_index=step_index,
        summary=summary,
        verification_method=verification_method,
        evidence=evidence,
        conversation_id=conversation_id
    )


def task_fail_step(task_id, step_index, error, conversation_id=None):
    return task_manager.fail_step(
        task_id=task_id,
        step_index=step_index,
        error=error,
        conversation_id=conversation_id
    )


def task_resume(task_id, conversation_id=None):
    return task_manager.resume_task(
        task_id=task_id,
        conversation_id=conversation_id
    )


def task_events(task_id, conversation_id=None):
    return task_manager.list_task_events(
        task_id=task_id,
        conversation_id=conversation_id
    )


TERMINAL_ALLOWED_COMMANDS = {
    ("pwd",),
    ("ls",),
    ("ls", "-la"),
    ("python3", "--version"),
    ("uv", "--version"),
    ("git", "status"),
    ("git", "status", "--short"),
    ("git", "status", "--short", "--branch"),
    ("git", "diff", "--stat"),
    ("git", "log", "-5", "--oneline"),
    ("git", "branch", "--show-current"),
    ("git", "rev-parse", "--show-toplevel"),
}


def terminal_run(command, cwd=".", timeout=15):
    if not isinstance(command, list) or not command:
        raise ValueError("command musi być niepustą listą argumentów.")

    if any(not isinstance(part, str) or not part or len(part) > 300 for part in command):
        raise ValueError("Każdy argument polecenia musi być niepustym tekstem do 300 znaków.")

    if tuple(command) not in TERMINAL_ALLOWED_COMMANDS:
        raise PermissionError(
            "To polecenie nie znajduje się na liście dozwolonych poleceń "
            "diagnostycznych. Nie wykonano go."
        )

    if not isinstance(cwd, str) or not cwd.strip():
        raise ValueError("cwd musi być niepustą ścieżką tekstową.")

    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 30:
        raise ValueError("timeout musi być liczbą całkowitą od 1 do 30 sekund.")

    target = safe_path(PROJECT_ROOT, cwd)

    if not target.is_dir():
        raise ValueError("Katalog roboczy nie istnieje.")

    result = subprocess.run(
        command,
        cwd=target,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        stdin=subprocess.DEVNULL
    )

    log_dir = PROJECT_ROOT / "data"
    log_dir.mkdir(parents=True, exist_ok=True)

    log_entry = {
        "timestamp": datetime.now().astimezone().isoformat(),
        "command": command,
        "cwd": str(target),
        "returncode": result.returncode
    }

    with (log_dir / "terminal.log").open("a", encoding="utf-8") as log:
        log.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

    if result.returncode != 0:
        raise RuntimeError(
            f"Polecenie zakończyło się kodem {result.returncode}.\\n"
            f"STDOUT:\\n{result.stdout[-5000:]}\\n"
            f"STDERR:\\n{result.stderr[-5000:]}"
        )

    return {
        "command": command,
        "cwd": str(target),
        "returncode": result.returncode,
        "stdout": result.stdout[-12000:],
        "stderr": result.stderr[-5000:]
    }


TOOLS = {
    "terminal_run": {
        "description": "Uruchamia ściśle dozwolone, tylko diagnostyczne polecenia terminala w katalogu projektu. Nie obsługuje dowolnego shella, instalacji ani modyfikacji danych.",
        "function": terminal_run,
        "parameters": ["command", "cwd", "timeout"]
    },
    "task_create": {
        "description": "Tworzy trwałe zadanie z tytułem, opisem i listą kroków planu. Używaj przy złożonych zadaniach wieloetapowych.",
        "function": task_create,
        "parameters": ["title", "description", "plan"]
    },
    "task_get": {
        "description": "Odczytuje zapisane zadanie, jego plan, status i postęp. Używaj do wznawiania przerwanych zadań.",
        "function": task_get,
        "parameters": ["task_id"]
    },
    "task_update": {
        "description": "Aktualizuje wyłącznie podsumowanie zadania. Nie zmienia statusu, planu ani bieżącego etapu.",
        "function": task_update,
        "parameters": ["task_id", "summary"]
    },
    "task_list": {
        "description": "Wyświetla zapisane zadania. Można filtrować po statusie: planned, in_progress, awaiting_verification, paused, completed lub failed.",
        "function": task_list,
        "parameters": ["status"]
    },

    "task_start_step": {
        "description": "Oznacza etap zadania jako rozpoczęty. Wywołaj przed rozpoczęciem pracy nad etapem.",
        "function": task_start_step,
        "parameters": ["task_id", "step_index"]
    },
    "task_submit_verification": {
        "description": "Zgłasza wykonany etap do ręcznej weryfikacji. Nie oznacza go jako ukończonego. Wymaga podsumowania, metody weryfikacji i dowodów.",
        "function": task_submit_verification,
        "parameters": [
            "task_id", "step_index", "summary",
            "verification_method", "evidence"
        ]
    },
    "task_fail_step": {
        "description": "Zapisuje błąd etapu i wstrzymuje zadanie.",
        "function": task_fail_step,
        "parameters": ["task_id", "step_index", "error"]
    },
    "task_resume": {
        "description": "Sprawdza, czy zapisane zadanie można bezpiecznie kontynuować. Nie ponawia automatycznie operacji.",
        "function": task_resume,
        "parameters": ["task_id"]
    },
    "task_events": {
        "description": "Odczytuje audytowalną historię zdarzeń i decyzji dotyczących zadania.",
        "function": task_events,
        "parameters": ["task_id"]
    },
    "browser_observe": {
        "description": "Tworzy ustrukturyzowany, wyłącznie do odczytu obraz aktualnej strony: nagłówki, sekcje, linki, formularze, kontrolki, tabele, dialogi, obrazy, ramki i wymiary. Nie wykonuje żadnych działań. Nie zwraca wartości pól formularzy ani haseł.",
        "function": browser_observe,
        "parameters": []
    },
    "browser_accessibility": {
        "description": "Odczytuje semantyczne drzewo dostępności aktualnej strony z nazwami, rolami i strukturą elementów.",
        "function": browser_accessibility,
        "parameters": []
    },
    "browser_navigate": {
        "description": "Przechodzi pod adres HTTP/HTTPS w AKTYWNEJ karcie (zastępuje jej obecną stronę).",
        "function": browser_navigate,
        "parameters": ["url"]
    },
    "browser_new_tab": {
        "description": "Otwiera NOWĄ kartę w tej samej trwałej sesji Chrome i przechodzi pod wskazany adres. Nie zastępuje istniejących kart.",
        "function": browser_new_tab,
        "parameters": ["url"]
    },
    "browser_screenshot": {
        "description": "Zapisuje zrzut ekranu i przekazuje skompresowany obraz do lokalnego modelu multimodalnego.",
        "function": browser_screenshot,
        "parameters": ["full_page"]
    },
    "browser_tabs": {
        "description": "Wyświetla karty otwarte w trwałej sesji przeglądarki.",
        "function": browser_tabs,
        "parameters": []
    },
    "browser_switch_tab": {
        "description": "Przełącza aktywną kartę według indeksu z browser_tabs.",
        "function": browser_switch_tab,
        "parameters": ["index"]
    },
    "browser_click_by_name": {
        "description": "Klika dokładnie jeden widoczny przycisk na podstawie jego dostępnej nazwy, bez indeksów. Odrzuca niejednoznaczne dopasowania, przyciski wyłączone i ryzykowne akcje.",
        "function": browser_click_by_name,
        "parameters": ["name"]
    },
    "browser_fill_by_label": {
        "description": "Wpisuje tekst do dokładnie jednego pola input lub textarea na podstawie jego etykiety dostępności. Nie obsługuje haseł ani pól tylko do odczytu i nie wysyła formularza.",
        "function": browser_fill_by_label,
        "parameters": ["label", "text"]
    },
    "browser_select_by_label": {
        "description": "Wybiera istniejącą opcję z dokładnie jednej natywnej listy select wskazanej etykietą dostępności. Nie wysyła formularza.",
        "function": browser_select_by_label,
        "parameters": ["label", "option_text"]
    },
    "browser_click_button": {
        "description": "Klika zwykły przycisk na aktualnej stronie. Blokuje przyciski formularzy i potencjalnie ryzykowne akcje.",
        "function": browser_click_button,
        "parameters": ["index"]
    },
    "browser_set_checkable_by_label": {
        "description": "Ustawia dokładny stan checkboxa lub radio wskazanego dokładną etykietą dostępności. Wymaga jednego widocznego elementu i weryfikuje stan po akcji.",
        "function": browser_set_checkable_by_label,
        "parameters": ["label", "checked"]
    },
    "browser_set_checkable": {
        "description": "Zaznacza lub odznacza checkbox albo wybiera przycisk radio. Wymaga indeksu z browser_inspect i wartości checked.",
        "function": browser_set_checkable,
        "parameters": ["index", "checked"]
    },
    "web_search": {
        "description": "Wyszukuje aktualne informacje w Internecie i zwraca tytuły, adresy oraz opisy wyników.",
        "function": web_search,
        "parameters": ["query"]
    },
    "browser_select_option": {
        "description": "Wybiera istniejącą opcję z natywnej listy select. Nie wysyła formularza.",
        "function": browser_select_option,
        "parameters": ["index", "option_text"]
    },
    "browser_scroll": {
        "description": "Przewija aktualną stronę w górę lub w dół.",
        "function": browser_scroll,
        "parameters": ["direction", "amount"]
    },
    "browser_press_key": {
        "description": "Naciska bezpieczny klawisz Tab, strzałki, Escape, Backspace lub klawisz nawigacyjny. Enter i kombinacje skrótów są zablokowane.",
        "function": browser_press_key,
        "parameters": ["key"]
    },
    "browser_type_text": {
        "description": "Wpisuje tekst do wskazanego widocznego pola input lub textarea. Nie wysyła formularza.",
        "function": browser_type_text,
        "parameters": ["index", "text"]
    },
    "browser_inspect": {
        "description": "Rozpoznaje widoczne pola tekstowe, listy i przyciski na aktualnej stronie. Nie wykonuje żadnych działań.",
        "function": browser_inspect,
        "parameters": []
    },
    "browser_click_link": {
        "description": "Otwiera link z aktualnej strony na podstawie jego widocznego tekstu i odczytuje stronę docelową.",
        "function": browser_click_link,
        "parameters": ["link_text"]
    },
    "browser_links": {
        "description": "Odczytuje linki z aktualnie otwartej strony internetowej.",
        "function": browser_links,
        "parameters": []
    },
    "browser_read": {
        "description": "Odczytuje treść aktualnej karty; opcjonalnie najpierw otwiera podany adres HTTP/HTTPS.",
        "function": browser_read,
        "parameters": ["url"]
    },
    "file_propose_write": {
        "description": "Przygotowuje propozycję utworzenia lub zmiany jednego pliku. NICZEGO NIE ZAPISUJE. Zmiana wymaga zatwierdzenia w panelu.",
        "function": file_propose_write,
        "parameters": ["path", "content", "summary"]
    },
    "file_propose_batch": {
        "description": "Przygotowuje jeden pakiet zmian obejmujący wiele plików projektu. NICZEGO NIE ZAPISUJE. Cały pakiet wymaga zatwierdzenia przez użytkownika w panelu.",
        "function": file_propose_batch,
        "parameters": ["files", "summary"]
    },
    "file_list": {
        "description": "Wyświetla pliki i katalogi projektu agenta.",
        "function": file_list,
        "parameters": ["path"]
    },
    "file_read": {
        "description": "Odczytuje bezpieczny plik tekstowy. Opcjonalnie przyjmuje start_line i end_line, aby odczytać fragment do 300 linii.",
        "function": file_read,
        "parameters": ["path", "start_line", "end_line"]
    },
    "file_search": {
        "description": "Wyszukuje fragment tekstu, nazwę funkcji lub frazę w plikach kodu projektu.",
        "function": file_search,
        "parameters": ["query", "path"]
    },
    "system_info": {
        "description": "Zwraca informacje o komputerze i środowisku.",
        "function": system_info,
        "parameters": []
    },
    "agent_info": {
        "description": "Sprawdza konfigurację agenta i używany model AI.",
        "function": agent_info,
        "parameters": []
    },
    "document_create": {
        "description": "Tworzy nowy dokument PDF, DOCX, XLSX lub TXT jako wersję roboczą w AgentWorkspace/Proposals. Nigdy nie nadpisuje istniejących plików.",
        "function": document_create,
        "parameters": ["filename", "format", "content"]
    },
    "document_read": {
        "description": "Odczytuje dokument PDF, DOCX lub XLSX z katalogu AgentWorkspace.",
        "function": document_read,
        "parameters": ["path"]
    }
}


def execute_tool(name, arguments=None, context=None):
    if name not in TOOLS:
        raise ValueError(f"Nieznane narzędzie: {name}")

    arguments = dict(arguments or {})
    tool = TOOLS[name]

    # Model nie może wskazywać identyfikatora rozmowy.
    # Dla narzędzi zadań używamy wyłącznie kontekstu aplikacji.
    if name in {
        "task_create",
        "task_get",
        "task_update",
        "task_list",
        "task_start_step",
        "task_submit_verification",
        "task_fail_step",
        "task_resume",
        "task_events",
    }:
        arguments.pop("conversation_id", None)

    unknown = set(arguments) - set(tool["parameters"])

    if unknown:
        raise ValueError(
            f"Nieobsługiwane argumenty: {', '.join(unknown)}"
        )

    task_tools = {
        "task_create",
        "task_get",
        "task_update",
        "task_list",
        "task_start_step",
        "task_submit_verification",
        "task_fail_step",
        "task_resume",
        "task_events",
    }

    if name in task_tools:
        conversation_id = (context or {}).get("conversation_id")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("Brak prawidłowego kontekstu rozmowy.")
        arguments["conversation_id"] = conversation_id

    if name in ("file_propose_write", "file_propose_batch"):
        arguments["conversation_id"] = (context or {}).get("conversation_id")

    result = tool["function"](**arguments)

    return {
        "tool": name,
        "success": True,
        "result": result
    }


def available_tools():
    return {
        name: {
            "description": tool["description"],
            "parameters": tool["parameters"]
        }
        for name, tool in TOOLS.items()
    }
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 100:
        raise ValueError("Nieprawidłowy indeks elementu.")
    if not isinstance(checked, bool):
        raise ValueError("Argument checked musi mieć wartość true lub false.")
    return browser_call("checkable", index=index, checked=checked)


def browser_screenshot(full_page=False):
    if not isinstance(full_page, bool):
        raise ValueError("full_page musi być wartością logiczną.")
    return browser_call("screenshot", full_page=full_page)


def browser_tabs():
    return browser_call("tabs")


def browser_switch_tab(index):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 50:
        raise ValueError("Nieprawidłowy indeks karty.")
    return browser_call("switch_tab", index=index)


def file_propose_write(path, content, summary="", conversation_id=None):
    if not conversation_id:
        raise ValueError("Brak kontekstu rozmowy.")
    return create_proposal(
        conversation_id=conversation_id,
        path=path,
        content=content,
        summary=summary
    )


def file_propose_batch(files, summary="", conversation_id=None):
    if not conversation_id:
        raise ValueError("Brak kontekstu rozmowy.")

    return create_batch(
        conversation_id=conversation_id,
        files=files,
        summary=summary
    )


def file_list(path="."):
    target = safe_path(PROJECT_ROOT, path)

    if not target.is_dir():
        raise ValueError("Podana ścieżka nie jest katalogiem.")

    return {
        "path": str(target.relative_to(PROJECT_ROOT)),
        "items": [
            {
                "name": item.name,
                "type": "directory" if item.is_dir() else "file"
            }
            for item in sorted(target.iterdir())
            if not item.name.startswith(".")
        ]
    }


FILE_EXCLUDED_NAMES = {
    ".env", ".env.local", ".env.production", ".env.development",
    "agent.db", "agent.db-wal", "agent.db-shm",
    "terminal.log", "credentials.json", "secrets.json",
    "id_rsa", "id_ed25519",
}

FILE_EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules",
    ".pytest_cache", ".mypy_cache", "backups",
}

FILE_SEARCH_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".md", ".txt", ".sh", ".sql", ".xml", ".php",
    ".java", ".c", ".cpp", ".h", ".rs", ".go",
}


def _file_is_excluded(target):
    if target.name.lower() in FILE_EXCLUDED_NAMES:
        return True
    if target.name.startswith("."):
        return True
    if any(part in FILE_EXCLUDED_DIRS for part in target.parts):
        return True
    return False


def file_read(path, start_line=None, end_line=None):
    for key, value in (("start_line", start_line), ("end_line", end_line)):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            raise ValueError(f"{key} musi być dodatnią liczbą całkowitą.")

    if start_line is not None and end_line is not None and end_line < start_line:
        raise ValueError("end_line nie może być mniejsze niż start_line.")

    if start_line is not None and end_line is not None and end_line - start_line + 1 > 300:
        raise ValueError("Jednorazowo można odczytać maksymalnie 300 linii.")

    target = safe_path(PROJECT_ROOT, path)

    if not target.is_file():
        raise ValueError("Plik nie istnieje.")

    if target.is_symlink() or _file_is_excluded(target):
        raise PermissionError("Odczyt tego pliku jest zablokowany.")

    if target.stat().st_size > 1_000_000:
        raise ValueError("Plik jest zbyt duży.")

    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ValueError("To nie jest obsługiwany plik tekstowy.")

    lines = content.splitlines(keepends=True)
    total_lines = len(lines)

    if start_line is None and end_line is None:
        selected = content[:20000]
        actual_start = 1
        actual_end = len(selected.splitlines())
    else:
        actual_start = start_line if start_line is not None else 1
        actual_end = end_line if end_line is not None else actual_start + 299

        if actual_end - actual_start + 1 > 300:
            raise ValueError("Jednorazowo można odczytać maksymalnie 300 linii.")

        if actual_start > total_lines and total_lines > 0:
            raise ValueError("start_line wykracza poza koniec pliku.")

        selected = "".join(lines[actual_start - 1:actual_end])
        actual_end = min(actual_end, total_lines)

    return {
        "path": str(target.relative_to(PROJECT_ROOT)),
        "content": selected[:20000],
        "start_line": actual_start,
        "end_line": actual_end,
        "total_lines": total_lines,
        "truncated": len(selected) > 20000
    }


def file_search(query, path="."):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Zapytanie wyszukiwania nie może być puste.")

    if len(query) > 200:
        raise ValueError("Zapytanie jest zbyt długie.")

    root = safe_path(PROJECT_ROOT, path)

    if not root.is_dir():
        raise ValueError("Podana ścieżka nie jest katalogiem.")

    if root.is_symlink() or _file_is_excluded(root):
        raise PermissionError("Wyszukiwanie w tym katalogu jest zablokowane.")

    query_lower = query.lower()
    results = []
    scanned = 0
    max_files = 2000
    max_results = 40
    max_file_size = 300_000

    for target in root.rglob("*"):
        if len(results) >= max_results or scanned >= max_files:
            break

        if not target.is_file():
            continue

        if target.is_symlink() or _file_is_excluded(target):
            continue

        if target.suffix.lower() not in FILE_SEARCH_EXTENSIONS:
            continue

        try:
            if target.stat().st_size > max_file_size:
                continue
        except OSError:
            continue

        scanned += 1

        try:
            content = target.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        for line_number, line in enumerate(content.splitlines(), start=1):
            if query_lower in line.lower():
                results.append({
                    "path": str(target.relative_to(PROJECT_ROOT)),
                    "line": line_number,
                    "text": line.strip()[:500]
                })

                if len(results) >= max_results:
                    break

    return {
        "query": query,
        "directory": str(root.relative_to(PROJECT_ROOT)),
        "results": results,
        "scanned_files": scanned,
        "limited": len(results) >= max_results or scanned >= max_files
    }
def system_info():
    return {
        "system": platform.system(),
        "version": platform.version(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "project": str(PROJECT_ROOT)
    }


def agent_info():
    return {
        "model": "qwen3.5:9b",
        "engine": "Ollama",
        "api": "http://localhost:11434",
        "memory": str(PROJECT_ROOT / "data" / "agent.db"),
        "workspace": str(WORKSPACE),
        "project": str(PROJECT_ROOT)
    }


def document_read(path):
    target = safe_path(WORKSPACE, path)

    if not target.is_file():
        raise ValueError("Nie znaleziono dokumentu.")

    if target.stat().st_size > 25_000_000:
        raise ValueError("Dokument przekracza limit 25 MB.")

    extension = target.suffix.lower()

    if extension == ".pdf":
        reader = PdfReader(str(target))
        pages = []

        for number, page in enumerate(reader.pages[:30], start=1):
            pages.append({
                "page": number,
                "text": page.extract_text() or ""
            })

        return {
            "type": "PDF",
            "path": target.name,
            "pages": len(reader.pages),
            "content": pages
        }

    if extension == ".docx":
        document = Document(str(target))

        paragraphs = [
            p.text for p in document.paragraphs if p.text.strip()
        ]

        tables = []

        for table in document.tables:
            tables.append([
                [cell.text for cell in row.cells]
                for row in table.rows
            ])

        return {
            "type": "Word",
            "path": target.name,
            "paragraphs": paragraphs,
            "tables": tables
        }

    if extension == ".xlsx":
        workbook = load_workbook(
            str(target),
            read_only=True,
            data_only=True
        )

        sheets = []

        for sheet in workbook.worksheets:
            rows = []

            for row in sheet.iter_rows(
                min_row=1,
                max_row=200,
                max_col=30,
                values_only=True
            ):
                values = list(row)

                if any(value is not None for value in values):
                    rows.append(values)

            sheets.append({
                "name": sheet.title,
                "rows": rows
            })

        workbook.close()

        return {
            "type": "Excel",
            "path": target.name,
            "sheets": sheets
        }

    raise ValueError(
        "Obsługiwane formaty: PDF, DOCX i XLSX."
    )



def task_create(title, description="", plan=None, conversation_id=None):
    return task_manager.create_task(
        title=title,
        description=description,
        plan=plan,
        conversation_id=conversation_id
    )


def task_get(task_id, conversation_id=None):
    return task_manager.get_task(
        task_id=task_id,
        conversation_id=conversation_id
    )


def task_update(
    task_id,
    summary=None,
    conversation_id=None
):
    return task_manager.update_task(
        task_id=task_id,
        summary=summary,
        conversation_id=conversation_id
    )


def task_list(status=None, conversation_id=None):
    return task_manager.list_tasks(
        status=status,
        conversation_id=conversation_id
    )


def task_start_step(task_id, step_index, conversation_id=None):
    return task_manager.start_step(
        task_id=task_id,
        step_index=step_index,
        conversation_id=conversation_id
    )


def task_submit_verification(
    task_id,
    step_index,
    summary,
    verification_method,
    evidence,
    conversation_id=None
):
    return task_manager.submit_step_for_verification(
        task_id=task_id,
        step_index=step_index,
        summary=summary,
        verification_method=verification_method,
        evidence=evidence,
        conversation_id=conversation_id
    )


def task_fail_step(task_id, step_index, error, conversation_id=None):
    return task_manager.fail_step(
        task_id=task_id,
        step_index=step_index,
        error=error,
        conversation_id=conversation_id
    )


def task_resume(task_id, conversation_id=None):
    return task_manager.resume_task(
        task_id=task_id,
        conversation_id=conversation_id
    )


def task_events(task_id, conversation_id=None):
    return task_manager.list_task_events(
        task_id=task_id,
        conversation_id=conversation_id
    )


TERMINAL_ALLOWED_COMMANDS = {
    ("pwd",),
    ("ls",),
    ("ls", "-la"),
    ("python3", "--version"),
    ("uv", "--version"),
    ("git", "status"),
    ("git", "status", "--short"),
    ("git", "status", "--short", "--branch"),
    ("git", "diff", "--stat"),
    ("git", "log", "-5", "--oneline"),
    ("git", "branch", "--show-current"),
    ("git", "rev-parse", "--show-toplevel"),
}


def terminal_run(command, cwd=".", timeout=15):
    if not isinstance(command, list) or not command:
        raise ValueError("command musi być niepustą listą argumentów.")

    if any(not isinstance(part, str) or not part or len(part) > 300 for part in command):
        raise ValueError("Każdy argument polecenia musi być niepustym tekstem do 300 znaków.")

    if tuple(command) not in TERMINAL_ALLOWED_COMMANDS:
        raise PermissionError(
            "To polecenie nie znajduje się na liście dozwolonych poleceń "
            "diagnostycznych. Nie wykonano go."
        )

    if not isinstance(cwd, str) or not cwd.strip():
        raise ValueError("cwd musi być niepustą ścieżką tekstową.")

    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 30:
        raise ValueError("timeout musi być liczbą całkowitą od 1 do 30 sekund.")

    target = safe_path(PROJECT_ROOT, cwd)

    if not target.is_dir():
        raise ValueError("Katalog roboczy nie istnieje.")

    result = subprocess.run(
        command,
        cwd=target,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        stdin=subprocess.DEVNULL
    )

    log_dir = PROJECT_ROOT / "data"
    log_dir.mkdir(parents=True, exist_ok=True)

    log_entry = {
        "timestamp": datetime.now().astimezone().isoformat(),
        "command": command,
        "cwd": str(target),
        "returncode": result.returncode
    }

    with (log_dir / "terminal.log").open("a", encoding="utf-8") as log:
        log.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

    if result.returncode != 0:
        raise RuntimeError(
            f"Polecenie zakończyło się kodem {result.returncode}.\\n"
            f"STDOUT:\\n{result.stdout[-5000:]}\\n"
            f"STDERR:\\n{result.stderr[-5000:]}"
        )

    return {
        "command": command,
        "cwd": str(target),
        "returncode": result.returncode,
        "stdout": result.stdout[-12000:],
        "stderr": result.stderr[-5000:]
    }


TOOLS = {
    "terminal_run": {
        "description": "Uruchamia ściśle dozwolone, tylko diagnostyczne polecenia terminala w katalogu projektu. Nie obsługuje dowolnego shella, instalacji ani modyfikacji danych.",
        "function": terminal_run,
        "parameters": ["command", "cwd", "timeout"]
    },
    "task_create": {
        "description": "Tworzy trwałe zadanie z tytułem, opisem i listą kroków planu. Używaj przy złożonych zadaniach wieloetapowych.",
        "function": task_create,
        "parameters": ["title", "description", "plan"]
    },
    "task_get": {
        "description": "Odczytuje zapisane zadanie, jego plan, status i postęp. Używaj do wznawiania przerwanych zadań.",
        "function": task_get,
        "parameters": ["task_id"]
    },
    "task_update": {
        "description": "Aktualizuje wyłącznie podsumowanie zadania. Nie zmienia statusu, planu ani bieżącego etapu.",
        "function": task_update,
        "parameters": ["task_id", "summary"]
    },
    "task_list": {
        "description": "Wyświetla zapisane zadania. Można filtrować po statusie: planned, in_progress, awaiting_verification, paused, completed lub failed.",
        "function": task_list,
        "parameters": ["status"]
    },

    "task_start_step": {
        "description": "Oznacza etap zadania jako rozpoczęty. Wywołaj przed rozpoczęciem pracy nad etapem.",
        "function": task_start_step,
        "parameters": ["task_id", "step_index"]
    },
    "task_submit_verification": {
        "description": "Zgłasza wykonany etap do ręcznej weryfikacji. Nie oznacza go jako ukończonego. Wymaga podsumowania, metody weryfikacji i dowodów.",
        "function": task_submit_verification,
        "parameters": [
            "task_id", "step_index", "summary",
            "verification_method", "evidence"
        ]
    },
    "task_fail_step": {
        "description": "Zapisuje błąd etapu i wstrzymuje zadanie.",
        "function": task_fail_step,
        "parameters": ["task_id", "step_index", "error"]
    },
    "task_resume": {
        "description": "Sprawdza, czy zapisane zadanie można bezpiecznie kontynuować. Nie ponawia automatycznie operacji.",
        "function": task_resume,
        "parameters": ["task_id"]
    },
    "task_events": {
        "description": "Odczytuje audytowalną historię zdarzeń i decyzji dotyczących zadania.",
        "function": task_events,
        "parameters": ["task_id"]
    },
    "browser_observe": {
        "description": "Tworzy ustrukturyzowany, wyłącznie do odczytu obraz aktualnej strony: nagłówki, sekcje, linki, formularze, kontrolki, tabele, dialogi, obrazy, ramki i wymiary. Nie wykonuje żadnych działań. Nie zwraca wartości pól formularzy ani haseł.",
        "function": browser_observe,
        "parameters": []
    },
    "browser_accessibility": {
        "description": "Odczytuje semantyczne drzewo dostępności aktualnej strony z nazwami, rolami i strukturą elementów.",
        "function": browser_accessibility,
        "parameters": []
    },
    "browser_navigate": {
        "description": "Przechodzi pod adres HTTP/HTTPS w AKTYWNEJ karcie (zastępuje jej obecną stronę).",
        "function": browser_navigate,
        "parameters": ["url"]
    },
    "browser_new_tab": {
        "description": "Otwiera NOWĄ kartę w tej samej trwałej sesji Chrome i przechodzi pod wskazany adres. Nie zastępuje istniejących kart.",
        "function": browser_new_tab,
        "parameters": ["url"]
    },
    "browser_screenshot": {
        "description": "Zapisuje zrzut ekranu i przekazuje skompresowany obraz do lokalnego modelu multimodalnego.",
        "function": browser_screenshot,
        "parameters": ["full_page"]
    },
    "browser_tabs": {
        "description": "Wyświetla karty otwarte w trwałej sesji przeglądarki.",
        "function": browser_tabs,
        "parameters": []
    },
    "browser_switch_tab": {
        "description": "Przełącza aktywną kartę według indeksu z browser_tabs.",
        "function": browser_switch_tab,
        "parameters": ["index"]
    },
    "browser_click_by_name": {
        "description": "Klika dokładnie jeden widoczny przycisk na podstawie jego dostępnej nazwy, bez indeksów. Odrzuca niejednoznaczne dopasowania, przyciski wyłączone i ryzykowne akcje.",
        "function": browser_click_by_name,
        "parameters": ["name"]
    },
    "browser_fill_by_label": {
        "description": "Wpisuje tekst do dokładnie jednego pola input lub textarea na podstawie jego etykiety dostępności. Nie obsługuje haseł ani pól tylko do odczytu i nie wysyła formularza.",
        "function": browser_fill_by_label,
        "parameters": ["label", "text"]
    },
    "browser_select_by_label": {
        "description": "Wybiera istniejącą opcję z dokładnie jednej natywnej listy select wskazanej etykietą dostępności. Nie wysyła formularza.",
        "function": browser_select_by_label,
        "parameters": ["label", "option_text"]
    },
    "browser_click_button": {
        "description": "Klika zwykły przycisk na aktualnej stronie. Blokuje przyciski formularzy i potencjalnie ryzykowne akcje.",
        "function": browser_click_button,
        "parameters": ["index"]
    },
    "browser_set_checkable": {
        "description": "Zaznacza lub odznacza checkbox albo wybiera przycisk radio. Wymaga indeksu z browser_inspect i wartości checked.",
        "function": browser_set_checkable,
        "parameters": ["index", "checked"]
    },
    "web_search": {
        "description": "Wyszukuje aktualne informacje w Internecie i zwraca tytuły, adresy oraz opisy wyników.",
        "function": web_search,
        "parameters": ["query"]
    },
    "browser_select_option": {
        "description": "Wybiera istniejącą opcję z natywnej listy select. Nie wysyła formularza.",
        "function": browser_select_option,
        "parameters": ["index", "option_text"]
    },
    "browser_scroll": {
        "description": "Przewija aktualną stronę w górę lub w dół.",
        "function": browser_scroll,
        "parameters": ["direction", "amount"]
    },
    "browser_press_key": {
        "description": "Naciska bezpieczny klawisz Tab, strzałki, Escape, Backspace lub klawisz nawigacyjny. Enter i kombinacje skrótów są zablokowane.",
        "function": browser_press_key,
        "parameters": ["key"]
    },
    "browser_type_text": {
        "description": "Wpisuje tekst do wskazanego widocznego pola input lub textarea. Nie wysyła formularza.",
        "function": browser_type_text,
        "parameters": ["index", "text"]
    },
    "browser_inspect": {
        "description": "Rozpoznaje widoczne pola tekstowe, listy i przyciski na aktualnej stronie. Nie wykonuje żadnych działań.",
        "function": browser_inspect,
        "parameters": []
    },
    "browser_click_link": {
        "description": "Otwiera link z aktualnej strony na podstawie jego widocznego tekstu i odczytuje stronę docelową.",
        "function": browser_click_link,
        "parameters": ["link_text"]
    },
    "browser_links": {
        "description": "Odczytuje linki z aktualnie otwartej strony internetowej.",
        "function": browser_links,
        "parameters": []
    },
    "browser_read": {
        "description": "Odczytuje treść aktualnej karty; opcjonalnie najpierw otwiera podany adres HTTP/HTTPS.",
        "function": browser_read,
        "parameters": ["url"]
    },
    "file_propose_write": {
        "description": "Przygotowuje propozycję utworzenia lub zmiany jednego pliku. NICZEGO NIE ZAPISUJE. Zmiana wymaga zatwierdzenia w panelu.",
        "function": file_propose_write,
        "parameters": ["path", "content", "summary"]
    },
    "file_propose_batch": {
        "description": "Przygotowuje jeden pakiet zmian obejmujący wiele plików projektu. NICZEGO NIE ZAPISUJE. Cały pakiet wymaga zatwierdzenia przez użytkownika w panelu.",
        "function": file_propose_batch,
        "parameters": ["files", "summary"]
    },
    "file_list": {
        "description": "Wyświetla pliki i katalogi projektu agenta.",
        "function": file_list,
        "parameters": ["path"]
    },
    "file_read": {
        "description": "Odczytuje bezpieczny plik tekstowy. Opcjonalnie przyjmuje start_line i end_line, aby odczytać fragment do 300 linii.",
        "function": file_read,
        "parameters": ["path", "start_line", "end_line"]
    },
    "file_search": {
        "description": "Wyszukuje fragment tekstu, nazwę funkcji lub frazę w plikach kodu projektu.",
        "function": file_search,
        "parameters": ["query", "path"]
    },
    "system_info": {
        "description": "Zwraca informacje o komputerze i środowisku.",
        "function": system_info,
        "parameters": []
    },
    "agent_info": {
        "description": "Sprawdza konfigurację agenta i używany model AI.",
        "function": agent_info,
        "parameters": []
    },
    "document_create": {
        "description": "Tworzy nowy dokument PDF, DOCX, XLSX lub TXT jako wersję roboczą w AgentWorkspace/Proposals. Nigdy nie nadpisuje istniejących plików.",
        "function": document_create,
        "parameters": ["filename", "format", "content"]
    },
    "document_read": {
        "description": "Odczytuje dokument PDF, DOCX lub XLSX z katalogu AgentWorkspace.",
        "function": document_read,
        "parameters": ["path"]
    }
}


def execute_tool(name, arguments=None, context=None):
    if name not in TOOLS:
        raise ValueError(f"Nieznane narzędzie: {name}")

    arguments = dict(arguments or {})
    tool = TOOLS[name]

    # Model nie może wskazywać identyfikatora rozmowy.
    # Dla narzędzi zadań używamy wyłącznie kontekstu aplikacji.
    if name in {
        "task_create",
        "task_get",
        "task_update",
        "task_list",
        "task_start_step",
        "task_submit_verification",
        "task_fail_step",
        "task_resume",
        "task_events",
    }:
        arguments.pop("conversation_id", None)

    unknown = set(arguments) - set(tool["parameters"])

    if unknown:
        raise ValueError(
            f"Nieobsługiwane argumenty: {', '.join(unknown)}"
        )

    task_tools = {
        "task_create",
        "task_get",
        "task_update",
        "task_list",
        "task_start_step",
        "task_submit_verification",
        "task_fail_step",
        "task_resume",
        "task_events",
    }

    if name in task_tools:
        conversation_id = (context or {}).get("conversation_id")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("Brak prawidłowego kontekstu rozmowy.")
        arguments["conversation_id"] = conversation_id

    if name in ("file_propose_write", "file_propose_batch"):
        arguments["conversation_id"] = (context or {}).get("conversation_id")

    result = tool["function"](**arguments)

    return {
        "tool": name,
        "success": True,
        "result": result
    }


def available_tools():
    return {
        name: {
            "description": tool["description"],
            "parameters": tool["parameters"]
        }
        for name, tool in TOOLS.items()
    }
