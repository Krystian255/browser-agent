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


PROJECT_ROOT = Path.home() / "browser-agent"
WORKSPACE = Path.home() / "AgentWorkspace"


def safe_path(root, path):
    target = (root / path).resolve()

    if not target.is_relative_to(root.resolve()):
        raise PermissionError("Dostęp poza dozwolonym katalogiem jest zablokowany.")

    return target


def browser_read(url=None):
    code = ""

    if url:
        code += f"new_tab({json.dumps(url)})\n"
        code += "wait_for_load()\n"

    code += """
import json

data = {
    "title": js("document.title"),
    "url": js("location.href"),
    "text": js("document.body.innerText.slice(0, 12000)")
}

print("BROWSER_AGENT_DATA:" + json.dumps(data, ensure_ascii=False))
"""

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_DATA:"):
            return json.loads(line[len("BROWSER_AGENT_DATA:"):])

    raise RuntimeError(
        "Nie udało się odczytać strony.\n"
        + result.stdout[-1500:]
        + result.stderr[-1500:]
    )



def browser_links():
    code = r"""
import json

links = js("JSON.stringify(Array.from(document.querySelectorAll('a[href]')).filter(a => a.innerText.trim()).slice(0, 40).map(a => ({text: a.innerText.trim().slice(0, 200), url: a.href})))")

print("BROWSER_AGENT_LINKS:" + links)
"""
    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_LINKS:"):
            return json.loads(line[len("BROWSER_AGENT_LINKS:"):])

    raise RuntimeError(
        "Nie udało się odczytać linków ze strony.\n"
        + result.stdout[-1000:]
        + result.stderr[-1000:]
    )




def browser_inspect():
    expression = r"""
JSON.stringify(Array.from(document.querySelectorAll('input, textarea, select, button')).filter(el => {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const type = (el.getAttribute('type') || '').toLowerCase();
    return r.width > 0 && r.height > 0
        && style.visibility !== 'hidden'
        && style.display !== 'none'
        && !el.disabled && !el.readOnly
        && !['hidden', 'password', 'submit', 'reset', 'image', 'file'].includes(type);
}).slice(0, 60).map((el, index) => {
    const r = el.getBoundingClientRect();
    const labels = el.labels
        ? Array.from(el.labels).map(label => label.innerText.trim()).filter(Boolean)
        : [];
    return {
        index,
        tag: el.tagName.toLowerCase(),
        type: el.getAttribute('type') || '',
        text: (el.innerText || el.value || '').trim().slice(0, 160),
        label: labels.join(' '),
        placeholder: el.getAttribute('placeholder') || '',
        aria_label: el.getAttribute('aria-label') || '',
        name: el.getAttribute('name') || '',
        id: el.id || '',
        x: Math.round(r.left + r.width / 2),
        y: Math.round(r.top + r.height / 2),
        options: el.tagName.toLowerCase() === 'select'
            ? Array.from(el.options).slice(0, 30).map(option => ({
                text: option.text,
                value: option.value
            }))
            : []
    };
}))
"""
    code = (
        "import json\n"
        "raw = js(" + json.dumps(expression) + ")\n"
        "data = json.loads(raw) if isinstance(raw, str) else raw\n"
        "print('BROWSER_AGENT_ELEMENTS:' + json.dumps(data, ensure_ascii=False))\n"
    )

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_ELEMENTS:"):
            return json.loads(line[len("BROWSER_AGENT_ELEMENTS:"):])

    raise RuntimeError(
        "Nie udało się rozpoznać elementów strony.\n"
        + result.stdout[-1000:]
        + result.stderr[-1000:]
    )




def browser_type_text(index, text):
    if not isinstance(index, int) or index < 0 or index >= 60:
        raise ValueError("Nieprawidłowy indeks elementu.")

    if not isinstance(text, str) or not text or len(text) > 2000:
        raise ValueError("Tekst musi mieć od 1 do 2000 znaków.")

    expression = """
JSON.stringify(Array.from(document.querySelectorAll('input, textarea, select, button')).filter(el => {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const type = (el.getAttribute('type') || '').toLowerCase();
    return r.width > 0 && r.height > 0
        && style.visibility !== 'hidden'
        && style.display !== 'none'
        && !el.disabled && !el.readOnly
        && !['hidden', 'password', 'submit', 'reset', 'image', 'file'].includes(type);
}).slice(0, 60).map(el => {
    const r = el.getBoundingClientRect();
    return {
        tag: el.tagName.toLowerCase(),
        type: (el.getAttribute('type') || '').toLowerCase(),
        x: Math.round(r.left + r.width / 2),
        y: Math.round(r.top + r.height / 2),
        value: el.value || ''
    };
}))
"""

    code = (
        "import json\n"
        "elements = js(" + json.dumps(expression) + ")\n"
        "elements = json.loads(elements) if isinstance(elements, str) else elements\n"
        f"index = {index}\n"
        "if index >= len(elements): raise ValueError('Element o takim indeksie nie istnieje.')\n"
        "element = elements[index]\n"
        "if element['tag'] not in ('input', 'textarea'): raise ValueError('Można wpisywać tekst tylko do pól tekstowych.')\n"
        "if element['type'] in ('password', 'file', 'hidden', 'submit', 'reset'): raise ValueError('Ten typ pola jest niedozwolony.')\n"
        "click_at_xy(element['x'], element['y'])\n"
        "press_key('a', modifiers=4)\n"
        "type_text(" + json.dumps(text, ensure_ascii=False) + ")\n"
        "print('BROWSER_AGENT_TYPED:' + json.dumps({'index': index, 'tag': element['tag'], 'text_length': len(" + json.dumps(text, ensure_ascii=False) + ")}))\n"
    )

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_TYPED:"):
            return json.loads(line[len("BROWSER_AGENT_TYPED:"):])

    raise RuntimeError(
        "Nie udało się wpisać tekstu.\n"
        + result.stdout[-1000:]
        + result.stderr[-1000:]
    )




def browser_press_key(key):
    allowed = {
        "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
        "Home", "End", "PageUp", "PageDown", "Backspace", "Escape"
    }

    if key not in allowed:
        raise ValueError("Ten klawisz nie jest dozwolony bez dodatkowego potwierdzenia.")

    code = (
        "press_key(" + json.dumps(key) + ")\n"
        "print('BROWSER_AGENT_KEY:' + " + json.dumps(key) + ")\n"
    )

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_KEY:"):
            return {"pressed": key}

    raise RuntimeError(
        "Nie udało się nacisnąć klawisza.\n"
        + result.stdout[-1000:]
        + result.stderr[-1000:]
    )




def browser_scroll(direction, amount=500):
    directions = {
        "down": 1,
        "up": -1
    }

    if direction not in directions:
        raise ValueError("Dozwolone kierunki: up, down.")

    if not isinstance(amount, int) or not 100 <= amount <= 1500:
        raise ValueError("Przewijanie musi wynosić od 100 do 1500 pikseli.")

    code = (
        "scroll(700, 500, dy)\n"
        "print('BROWSER_AGENT_SCROLL:' + str(dy))\n"
    ).replace("dy", str(directions[direction] * amount))

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_SCROLL:"):
            return {"direction": direction, "amount": amount}

    raise RuntimeError("Nie udało się przewinąć strony. " + result.stderr[-1000:])




def browser_select_option(index, option_text):
    if not isinstance(index, int) or index < 0 or index >= 60:
        raise ValueError("Nieprawidłowy indeks elementu.")

    if not isinstance(option_text, str) or not option_text.strip() or len(option_text) > 200:
        raise ValueError("Nieprawidłowa nazwa opcji.")

    expression = """
JSON.stringify(Array.from(document.querySelectorAll('input, textarea, select, button')).filter(el => {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const type = (el.getAttribute('type') || '').toLowerCase();
    return r.width > 0 && r.height > 0
        && style.visibility !== 'hidden'
        && style.display !== 'none'
        && !el.disabled && !el.readOnly
        && !['hidden', 'password', 'submit', 'reset', 'image', 'file'].includes(type);
}).slice(0, 60).map(el => ({
    tag: el.tagName.toLowerCase(),
    options: el.tagName.toLowerCase() === 'select'
        ? Array.from(el.options).map(o => ({text: o.text.trim(), value: o.value}))
        : []
})))
"""

    code = (
        "import json\n"
        "elements = js(" + json.dumps(expression) + ")\n"
        "elements = json.loads(elements) if isinstance(elements, str) else elements\n"
        f"index = {index}\n"
        "if index >= len(elements): raise ValueError('Nie znaleziono elementu.')\n"
        "el = elements[index]\n"
        "if el['tag'] != 'select': raise ValueError('Wskazany element nie jest listą rozwijaną.')\n"
        "matches = [o for o in el['options'] if o['text'].lower() == "
        + json.dumps(option_text.lower(), ensure_ascii=False) + "]\n"
        "if len(matches) != 1: raise ValueError('Nie znaleziono jednoznacznej opcji.')\n"
        "value = matches[0]['value']\n"
        "js_code = \"(() => { const els = Array.from(document.querySelectorAll('input, textarea, select, button')).filter(el => { const r = el.getBoundingClientRect(); const st = getComputedStyle(el); const t = (el.getAttribute('type') || '').toLowerCase(); return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none' && !el.disabled && !el.readOnly && !['hidden','password','submit','reset','image','file'].includes(t); }).slice(0,60); const el = els[\" + str(index) + \"]; el.value = \" + json.dumps(value, ensure_ascii=False) + \"; el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); })()\"\n"
        "js(js_code)\n"
        "print('BROWSER_AGENT_SELECTED:' + json.dumps({'index': index, 'option': matches[0]['text']}))\n"
    )

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_SELECTED:"):
            return json.loads(line[len("BROWSER_AGENT_SELECTED:"):])

    raise RuntimeError(
        "Nie udało się wybrać opcji.\n"
        + result.stdout[-1000:]
        + result.stderr[-1000:]
    )

def browser_click_link(link_text):
    link_text = str(link_text).strip()

    if not link_text or len(link_text) > 200:
        raise ValueError("Podaj tekst linku (maksymalnie 200 znaków).")

    expression = """
    (() => {
        const links = Array.from(document.querySelectorAll('a[href]'))
            .filter(a => a.innerText.trim())
            .map(a => ({
                text: a.innerText.trim(),
                url: a.href
            }));

        const exact = links.filter(a =>
            a.text.toLowerCase() === SEARCH_TEXT.toLowerCase()
        );

        if (exact.length === 1) return JSON.stringify(exact[0]);

        const matches = links.filter(a =>
            a.text.toLowerCase().includes(SEARCH_TEXT.toLowerCase())
        );

        if (matches.length === 1) return JSON.stringify(matches[0]);

        return JSON.stringify({
            error: matches.length
                ? "Znaleziono kilka pasujących linków."
                : "Nie znaleziono takiego linku.",
            matches: matches.slice(0, 10)
        });
    })()
    """.replace("SEARCH_TEXT", json.dumps(link_text, ensure_ascii=False))

    code = (
        "import json\n"
        "from urllib.parse import urlsplit\n"
        f"raw = js({json.dumps(expression)})\n"
        "data = json.loads(raw) if isinstance(raw, str) else raw\n"
        "if data.get('error'):\n"
        "    result = data\n"
        "else:\n"
        "    parsed = urlsplit(data['url'])\n"
        "    if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password:\n"
        "        raise ValueError('Niedozwolony adres linku.')\n"
        "    goto_url(data['url'])\n"
        "    wait_for_load()\n"
        "    result = {\n"
        "        'clicked_link': data,\n"
        "        'page': {\n"
        "            'title': js('document.title'),\n"
        "            'url': js('location.href'),\n"
        "            'text': js('document.body.innerText.slice(0, 12000)')\n"
        "        }\n"
        "    }\n"
        "print('BROWSER_AGENT_RESULT:' + json.dumps(result, ensure_ascii=False))\n"
    )

    process = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in process.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_RESULT:"):
            result = json.loads(line[len("BROWSER_AGENT_RESULT:"):])
            if "error" in result:
                raise ValueError(json.dumps(result, ensure_ascii=False))
            return result

    raise RuntimeError(
        "Nie udało się otworzyć linku.\n"
        + process.stdout[-1000:]
        + process.stderr[-1000:]
    )





def browser_click_button(index):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 60:
        raise ValueError("Nieprawidłowy indeks przycisku.")

    expression = """
JSON.stringify(Array.from(document.querySelectorAll('input, textarea, select, button')).filter(el => {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const type = (el.getAttribute('type') || '').toLowerCase();

    return r.width > 0 && r.height > 0
        && style.visibility !== 'hidden'
        && style.display !== 'none'
        && !el.disabled && !el.readOnly
        && !['hidden', 'password', 'submit', 'reset', 'image', 'file'].includes(type);
}).slice(0, 60).map(el => {
    const r = el.getBoundingClientRect();

    return {
        tag: el.tagName.toLowerCase(),
        type: (el.getAttribute('type') || '').toLowerCase(),
        form: !!el.form,
        text: (el.innerText || el.value || el.getAttribute('aria-label') || el.title || '').trim(),
        x: Math.round(r.left + r.width / 2),
        y: Math.round(r.top + r.height / 2)
    };
}))
"""

    code = (
        "import json\n"
        "import re\n"
        "raw = js(" + json.dumps(expression) + ")\n"
        "elements = json.loads(raw) if isinstance(raw, str) else raw\n"
        f"index = {index}\n"
        "if index >= len(elements): raise ValueError('Nie znaleziono elementu.')\n"
        "el = elements[index]\n"
        "if not (el['tag'] == 'button' or (el['tag'] == 'input' and el['type'] == 'button')):\n"
        "    raise ValueError('Wskazany element nie jest zwykłym przyciskiem.')\n"
        "if el['tag'] == 'button' and el['type'] == '' and el['form']:\n"
        "    raise ValueError('Zablokowano przycisk powiązany z formularzem.')\n"
        "if re.search(r'usuń|usun|delete|remove|kup|buy|pay|płać|zaplac|zapłać|checkout|order|zamów|rezerwuj|book|confirm|potwierdź|wyślij|send|submit|cancel|anuluj|accept|akceptuj|zapisz|save|logout|log out', el['text'], re.I):\n"
        "    raise ValueError('Zablokowano potencjalnie ryzykowny przycisk.')\n"
        "click_at_xy(el['x'], el['y'])\n"
        "print('BROWSER_AGENT_CLICKED:' + json.dumps({'index': index, 'text': el['text'], 'type': el['type']}))\n"
    )

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_CLICKED:"):
            return json.loads(line[len("BROWSER_AGENT_CLICKED:"):])

    raise RuntimeError(
        "Nie udało się kliknąć przycisku.\n"
        + result.stdout[-1000:]
        + result.stderr[-1000:]
    )


def browser_set_checkable(index, checked):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 60:
        raise ValueError("Nieprawidłowy indeks elementu.")

    if not isinstance(checked, bool):
        raise ValueError("Argument checked musi mieć wartość true lub false.")

    expression = """
JSON.stringify(Array.from(document.querySelectorAll('input, textarea, select, button')).filter(el => {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const type = (el.getAttribute('type') || '').toLowerCase();
    return r.width > 0 && r.height > 0
        && style.visibility !== 'hidden'
        && style.display !== 'none'
        && !el.disabled && !el.readOnly
        && !['hidden', 'password', 'submit', 'reset', 'image', 'file'].includes(type);
}).slice(0, 60).map(el => {
    const r = el.getBoundingClientRect();
    return {
        tag: el.tagName.toLowerCase(),
        type: (el.getAttribute('type') || '').toLowerCase(),
        checked: !!el.checked,
        x: Math.round(r.left + r.width / 2),
        y: Math.round(r.top + r.height / 2)
    };
}))
"""

    code = (
        "import json\n"
        "raw = js(" + json.dumps(expression) + ")\n"
        "elements = json.loads(raw) if isinstance(raw, str) else raw\n"
        f"index = {index}\n"
        f"desired = {checked!r}\n"
        "if index >= len(elements): raise ValueError('Nie znaleziono elementu.')\n"
        "el = elements[index]\n"
        "if el['tag'] != 'input' or el['type'] not in ('checkbox', 'radio'):\n"
        "    raise ValueError('Wskazany element nie jest checkboxem ani radio.')\n"
        "if el['type'] == 'radio' and not desired:\n"
        "    raise ValueError('Nie można odznaczyć przycisku radio tą operacją.')\n"
        "if el['checked'] != desired:\n"
        "    click_at_xy(el['x'], el['y'])\n"
        "    after = js("
        + json.dumps(
            "JSON.stringify((() => { const els = Array.from(document.querySelectorAll('input, textarea, select, button')).filter(el => { const r = el.getBoundingClientRect(); const style = getComputedStyle(el); const type = (el.getAttribute('type') || '').toLowerCase(); return r.width > 0 && r.height > 0 && style.visibility !== 'hidden' && style.display !== 'none' && !el.disabled && !el.readOnly && !['hidden', 'password', 'submit', 'reset', 'image', 'file'].includes(type); }).slice(0, 60); return {checked: !!els[" + str(index) + "]?.checked}; })())"
        )
        + ")\n"
        "    after = json.loads(after) if isinstance(after, str) else after\n"
        "    if after['checked'] != desired:\n"
        "        raise RuntimeError('Stan elementu nie zmienił się zgodnie z żądaniem.')\n"
        "print('BROWSER_AGENT_CHECKABLE:' + json.dumps({'index': index, 'type': el['type'], 'checked': desired}))\n"
    )

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=PROJECT_ROOT
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_CHECKABLE:"):
            return json.loads(line[len("BROWSER_AGENT_CHECKABLE:"):])

    raise RuntimeError(
        "Nie udało się zmienić stanu checkboxa lub radio.\n"
        + result.stdout[-1000:]
        + result.stderr[-1000:]
    )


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
        "description": "Otwiera stronę internetową i odczytuje jej treść.",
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
