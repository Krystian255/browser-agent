"""Persistent Playwright browser session shared by all agent tool calls."""

from __future__ import annotations

import base64
import queue
import re
import threading
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, unquote_plus, urlsplit


ALLOWED_KEYS = {
    "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
    "Home", "End", "PageUp", "PageDown", "Backspace", "Escape",
}
INTERACTIVE = (
    "input:visible, textarea:visible, select:visible, button:visible, "
    "[role=button]:visible, [role=checkbox]:visible, [role=radio]:visible"
)
RISKY = re.compile(
    r"\b(delete|remove|purchase|buy|checkout|pay|payment|order|book|reserve|"
    r"reservation|confirm|submit|send|cancel|unsubscribe|usuń|usun|kup|"
    r"zapłać|zaplac|płatność|zamów|rezerwuj|potwierdź|wysył|anuluj|"
    r"save|apply|install|restart|reboot|reset|restore|publish|upload|toggle|"
    r"enable|disable|zapisz|zastosuj|zainstaluj|zrestartuj|zresetuj|"
    r"przywróć|opublikuj|prześlij|przeslij|włącz|wlacz|wyłącz|wylacz)\b",
    re.IGNORECASE,
)


def validate_http_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip() or len(url) > 4096:
        raise ValueError("Adres strony musi być niepustym tekstem do 4096 znaków.")
    value = url.strip()
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Dozwolone są wyłącznie pełne adresy HTTP/HTTPS.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Adres nie może zawierać danych logowania.")
    return value


def is_risky_action(
    label: str,
    element_type: str = "",
    form_method: str | None = None,
    form_action: str = "",
) -> bool:
    """Block destructive/external actions while allowing ordinary GET searches.

    A submit control is allowed only when it belongs to a GET form. POST forms
    and submit controls without a known form method remain blocked by default.
    """
    method = (form_method or "").strip().lower()
    return (
        bool(RISKY.search(label or ""))
        or bool(RISKY.search(form_action or ""))
        or (
            element_type.strip().lower() == "submit"
            and method != "get"
        )
    )


class BrowserRuntime:
    """Runs synchronous Playwright on one owner thread; calls are serialized."""

    def __init__(self, profile_dir: Path | None = None):
        self.profile_dir = profile_dir or Path.home() / ".browser-agent" / "chrome-profile"
        self._queue: queue.Queue = queue.Queue()
        self._thread = None
        self._ready = None
        self._start_lock = threading.Lock()
        self._closed = False

    def _ensure_started(self):
        with self._start_lock:
            if self._closed:
                raise RuntimeError("Sesja przeglądarki została zamknięta.")
            if self._thread is None or not self._thread.is_alive():
                self._ready = Future()
                self._thread = threading.Thread(
                    target=self._thread_main, name="browser-runtime", daemon=True
                )
                self._thread.start()
        self._ready.result(timeout=90)

    def _thread_main(self):
        try:
            from playwright.sync_api import sync_playwright

            self.profile_dir.mkdir(parents=True, exist_ok=True)
            with sync_playwright() as pw:
                options = {
                    "user_data_dir": str(self.profile_dir),
                    "headless": False,
                    "viewport": {"width": 1440, "height": 900},
                    "args": ["--disable-session-crashed-bubble"],
                }
                context_closed = threading.Event()

                def launch_context():
                    context_closed.clear()
                    try:
                        try:
                            browser_context = pw.chromium.launch_persistent_context(
                                channel="chrome", **options
                            )
                        except Exception as chrome_error:
                            try:
                                browser_context = pw.chromium.launch_persistent_context(**options)
                            except Exception as chromium_error:
                                raise RuntimeError(
                                    "Nie udało się uruchomić Chrome ani Chromium. "
                                    "Uruchom: uv run playwright install chromium. "
                                    f"Chrome: {chrome_error}; Chromium: {chromium_error}"
                                ) from chromium_error

                        browser_context.on("close", lambda *_: context_closed.set())
                        pages = browser_context.pages
                        page = pages[0] if pages else browser_context.new_page()
                        return browser_context, page
                    except BaseException:
                        # Keep recovery pending if launching or initializing the
                        # replacement context fails; the next operation can retry.
                        context_closed.set()
                        raise

                context, active = launch_context()
                self._ready.set_result(True)

                while True:
                    item = self._queue.get()
                    if item is None:
                        break
                    action, args, future = item
                    try:
                        # Chrome can be closed or crash independently of this
                        # runtime thread. Recreate the persistent context before
                        # dispatching the next queued browser operation.
                        if context_closed.is_set():
                            context, active = launch_context()
                        elif active.is_closed():
                            pages = context.pages
                            active = pages[-1] if pages else context.new_page()

                        result = self._dispatch(context, active, action, args)
                        if isinstance(result, tuple) and len(result) == 2:
                            active, result = result
                        future.set_result(result)
                    except BaseException as error:
                        future.set_exception(error)
                context.close()
        except BaseException as error:
            if self._ready is not None and not self._ready.done():
                self._ready.set_exception(error)
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if item is not None and not item[2].done():
                    item[2].set_exception(error)

    @staticmethod
    def _snapshot(page):
        try:
            title = page.title()
        except Exception:
            title = ""
        try:
            text = page.locator("body").inner_text(timeout=5000)[:16000]
        except Exception:
            text = ""
        return {"title": title, "url": page.url, "text": text}

    @staticmethod
    def _elements(page):
        return page.locator(INTERACTIVE)

    @classmethod
    def _dispatch(cls, context, active, action, args):
        page = active
        if page.is_closed():
            pages = context.pages
            page = pages[-1] if pages else context.new_page()

        if action in {"navigate", "read"}:
            if args.get("url"):
                page.goto(validate_http_url(args["url"]), wait_until="domcontentloaded", timeout=45000)
            return page, cls._snapshot(page)

        if action == "inspect":
            locator = cls._elements(page)
            items = []
            for index in range(min(locator.count(), 100)):
                element = locator.nth(index)
                try:
                    data = element.evaluate("""el => {
                        const labels = el.labels ? Array.from(el.labels).map(x => x.innerText.trim()).filter(Boolean) : [];
                        const type = (el.getAttribute('type') || '').toLowerCase();
                        const tag = el.tagName.toLowerCase();
                        return {
                            tag, type,
                            text: (el.innerText || (type === 'password' ? '' : el.value) || '').trim().slice(0, 180),
                            label: labels.join(' '),
                            placeholder: el.getAttribute('placeholder') || '',
                            aria_label: el.getAttribute('aria-label') || '',
                            name: el.getAttribute('name') || '',
                            id: el.id || '',
                            role: el.getAttribute('role') || '',
                            disabled: !!el.disabled,
                            checked: typeof el.checked === 'boolean' ? el.checked : null,
                            options: tag === 'select' ? Array.from(el.options).slice(0, 40).map(o => ({text:o.text, value:o.value, selected:o.selected})) : []
                        };
                    }""")
                    data["index"] = index
                    items.append(data)
                except Exception:
                    continue
            return {"url": page.url, "title": page.title(), "elements": items}

        if action == "accessibility":
            try:
                snapshot = page.locator("body").aria_snapshot()
            except Exception as error:
                raise RuntimeError(f"Nie udało się odczytać drzewa dostępności: {error}") from error
            return {"url": page.url, "title": page.title(), "snapshot": snapshot[:24000]}


        if action == "observe":
            observation = page.evaluate("""() => {
                const visible = el => {
                    const style = window.getComputedStyle(el);
                    return !!(el.getClientRects().length && style.visibility !== 'hidden' && style.display !== 'none');
                };
                const clean = (value, limit = 240) => String(value || '').replace(/\\s+/g, ' ').trim().slice(0, limit);
                const labelledBy = el => {
                    const ids = (el.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean);
                    return ids.map(id => document.getElementById(id)?.innerText || '').join(' ');
                };
                const labelFor = el => {
                    const labels = el.labels ? Array.from(el.labels).map(item => item.innerText || item.textContent || '') : [];
                    return clean([...labels, el.getAttribute('aria-label'), labelledBy(el)].filter(Boolean).join(' '));
                };
                const nameFor = el => clean([
                    labelFor(el),
                    el.innerText,
                    el.getAttribute('placeholder'),
                    el.getAttribute('title'),
                    el.getAttribute('alt')
                ].filter(Boolean).join(' '));
                const all = (selector, limit, mapper) =>
                    Array.from(document.querySelectorAll(selector)).filter(visible).slice(0, limit).map(mapper);
                const controls = all(
                    'input,textarea,select,button,[role="button"],[role="checkbox"],[role="radio"],[role="switch"],[role="combobox"],[role="listbox"],[role="option"],[role="tab"],[role="menuitem"],[contenteditable="true"],[tabindex]:not([tabindex="-1"])',
                    180,
                    (el, index) => {
                        const tag = el.tagName.toLowerCase();
                        const type = clean(el.getAttribute('type')).toLowerCase();
                        const sensitive = ['password','file','hidden'].includes(type);
                        const options = tag === 'select'
                            ? Array.from(el.options).slice(0, 30).map(option => ({
                                text: clean(option.text, 120), selected: !!option.selected, disabled: !!option.disabled
                            }))
                            : [];
                        return {
                            index,
                            tag,
                            role: clean(el.getAttribute('role')),
                            type,
                            name: nameFor(el),
                            label: labelFor(el),
                            text: clean(el.innerText || el.textContent, 180),
                            placeholder: clean(el.getAttribute('placeholder'), 160),
                            name_attribute: clean(el.getAttribute('name'), 120),
                            id: clean(el.id, 120),
                            disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
                            read_only: !!el.readOnly,
                            checked: typeof el.checked === 'boolean' ? el.checked : null,
                            expanded: el.getAttribute('aria-expanded'),
                            selected: el.getAttribute('aria-selected'),
                            required: !!el.required || el.getAttribute('aria-required') === 'true',
                            has_value: !sensitive && typeof el.value === 'string' && el.value.length > 0,
                            value_length: !sensitive && typeof el.value === 'string' ? el.value.length : null,
                            options
                        };
                    }
                );
                const headings = all('h1,h2,h3,h4,h5,h6', 100, el => ({
                    level: Number(el.tagName.substring(1)), text: clean(el.innerText || el.textContent, 300)
                }));
                const links = all('a[href]', 160, el => ({
                    text: clean(el.innerText || el.textContent || el.getAttribute('aria-label'), 240),
                    href: el.href,
                    target: clean(el.target),
                    title: clean(el.title, 160)
                })).filter(item => item.text || item.href);
                const landmarks = all(
                    'main,nav,header,footer,aside,[role="main"],[role="navigation"],[role="banner"],[role="contentinfo"],[role="complementary"],[role="search"]',
                    60,
                    el => ({tag: el.tagName.toLowerCase(), role: clean(el.getAttribute('role')), name: clean(el.getAttribute('aria-label') || labelledBy(el) || el.innerText, 180)})
                );
                const forms = all('form', 40, el => ({
                    name: clean(el.getAttribute('aria-label') || el.getAttribute('name') || el.id || el.innerText, 180),
                    method: clean(el.getAttribute('method') || 'get').toLowerCase(),
                    action: el.action,
                    controls: el.querySelectorAll('input,textarea,select,button').length
                }));
                const tables = all('table,[role="table"],[role="grid"]', 25, el => {
                    const rows = Array.from(el.querySelectorAll('tr,[role="row"]')).slice(0, 12).map(row =>
                        Array.from(row.querySelectorAll('th,td,[role="columnheader"],[role="rowheader"],[role="gridcell"]'))
                            .slice(0, 12).map(cell => clean(cell.innerText || cell.textContent, 120))
                    );
                    return {name: clean(el.getAttribute('aria-label') || el.caption?.innerText || el.innerText, 180), rows};
                });
                const dialogs = all('dialog,[role="dialog"],[role="alertdialog"]', 20, el => ({
                    role: clean(el.getAttribute('role') || 'dialog'),
                    name: clean(el.getAttribute('aria-label') || labelledBy(el) || el.innerText, 240)
                }));
                const images = all('img', 80, el => ({
                    alt: clean(el.alt, 200), title: clean(el.title, 160), loaded: !!el.complete && el.naturalWidth > 0
                }));
                const liveRegions = all('[aria-live],[role="status"],[role="alert"]', 30, el => ({
                    role: clean(el.getAttribute('role')), live: clean(el.getAttribute('aria-live')),
                    text: clean(el.innerText || el.textContent, 300)
                }));
                const bodyText = String(document.body?.innerText || '').replace(/[ \\t]+/g, ' ').replace(/\\n{3,}/g, '\\n\\n').trim().slice(0, 24000);

                return {
                    title: document.title,
                    url: location.href,
                    language: document.documentElement.lang || '',
                    ready_state: document.readyState,
                    viewport: {width: innerWidth, height: innerHeight, scroll_x: scrollX, scroll_y: scrollY},
                    document_size: {width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight},
                    text: bodyText,
                    headings, landmarks, links, forms, controls, tables, dialogs, images, live_regions: liveRegions,
                    counts: {
                        headings: document.querySelectorAll('h1,h2,h3,h4,h5,h6').length,
                        links: document.querySelectorAll('a[href]').length,
                        forms: document.forms.length,
                        controls: document.querySelectorAll('input,textarea,select,button,[role="button"],[contenteditable="true"]').length,
                        tables: document.querySelectorAll('table,[role="table"],[role="grid"]').length,
                        images: document.images.length
                    }
                };
            }""")
            observation["frames"] = [
                {"name": frame.name, "url": frame.url.split("?")[0].split("#")[0]}
                for frame in page.frames[:30]
            ]
            return observation

        if action == "wait_for":
            condition = args["condition"]
            value = args["value"]
            timeout_ms = args.get("timeout_ms", 10000)
            if condition == "url_contains":
                # Search URLs often percent-encode non-ASCII characters and
                # represent query-string spaces as '+'. Match both the raw URL
                # and decoded forms so a natural-language query can be used.
                def url_matches(url):
                    raw = str(url)
                    candidates = (raw, unquote(raw), unquote_plus(raw))
                    return any(value in candidate for candidate in candidates)

                # The click may have completed navigation before this tool call.
                # In that case, confirm the current URL immediately rather than
                # waiting for a second navigation event that will never happen.
                if not url_matches(page.url):
                    # Confirm the navigation commit, not the full load event.
                    page.wait_for_url(
                        url_matches,
                        wait_until="commit",
                        timeout=timeout_ms,
                    )
            elif condition == "text_visible":
                page.get_by_text(value, exact=False).first.wait_for(
                    state="visible", timeout=timeout_ms
                )
            elif condition == "selector_visible":
                page.locator(value).first.wait_for(
                    state="visible", timeout=timeout_ms
                )
            elif condition == "load_state":
                page.wait_for_load_state(value, timeout=timeout_ms)
            else:
                raise ValueError("Nieobsługiwany warunek oczekiwania.")
            return {
                "condition": condition,
                "value": value,
                "confirmed": True,
                "url": page.url,
                "title": page.title(),
            }

        if action == "links":
            return page.locator("a[href]:visible").evaluate_all(
                "els => els.filter(a => (a.innerText || '').trim()).slice(0,100).map(a => ({text:a.innerText.trim().slice(0,200),url:a.href,target:a.target||''}))"
            )

        if action == "click_by_role":
            role = args["role"]
            name = args["name"]
            allowed_roles = {"button", "link", "tab", "menuitem"}
            if role not in allowed_roles:
                raise ValueError("Dozwolone role: button, link, tab, menuitem.")
            matches = page.get_by_role(role, name=name, exact=True)
            count = matches.count()
            if count != 1:
                raise ValueError(
                    f"Element roli {role!r} i nazwie {name!r} nie jest jednoznaczny "
                    f"(dopasowania: {count})."
                )
            locator = matches
            if not locator.is_visible():
                raise ValueError("Wskazany element nie jest widoczny.")
            info = locator.evaluate("""el => ({
                tag: el.tagName.toLowerCase(),
                type: (el.getAttribute('type') || '').toLowerCase(),
                text: (el.innerText || el.value || el.getAttribute('aria-label') || el.title || '').trim(),
                disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
                href: el.href || '',
                formMethod: el.form ? (el.form.getAttribute('method') || 'get').toLowerCase() : null,
                formAction: el.form ? (el.form.getAttribute('action') || '') : '',
                role: el.getAttribute('role') || ''
            })""")
            if info["disabled"]:
                raise ValueError("Wskazany element jest zablokowany.")
            if role == "link" and info["href"]:
                from urllib.parse import urlsplit
                scheme = urlsplit(info["href"]).scheme.lower()
                if scheme not in {"http", "https"}:
                    raise PermissionError("Zablokowano link poza HTTP/HTTPS.")
            if is_risky_action(
                info["text"], info["type"], info["formMethod"], info["formAction"]
            ) or (role == "link" and is_risky_action(info["href"])):
                raise PermissionError(
                    "Zablokowano potencjalnie ryzykowną akcję. Wymaga osobnego zatwierdzenia."
                )
            locator.click(timeout=10000)
            return {
                "role": role,
                "name": name,
                "clicked": True,
                "href": info["href"] or None,
                "verified_unique": True,
            }

        if action == "click_by_name":
            matches = page.get_by_role("button", name=args["name"], exact=True)
            count = matches.count()
            if count != 1:
                raise ValueError(f"Przycisk o nazwie {args['name']!r} nie jest jednoznaczny (dopasowania: {count}).")
            locator = matches
            if not locator.is_visible():
                raise ValueError("Wskazany przycisk nie jest widoczny.")
            info = locator.evaluate("""el => ({
                tag: el.tagName.toLowerCase(),
                type: (el.getAttribute('type') || '').toLowerCase(),
                text: (el.innerText || el.value || el.getAttribute('aria-label') || el.title || '').trim(),
                disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
                formMethod: el.form ? (el.form.getAttribute('method') || 'get').toLowerCase() : null,
                formAction: el.form ? (el.form.getAttribute('action') || '') : '',
                role: el.getAttribute('role') || ''
            })""")
            if info["disabled"]:
                raise ValueError("Wskazany przycisk jest zablokowany.")
            if info["tag"] != "button" and info["role"] != "button":
                raise ValueError("Dopasowany element nie jest przyciskiem.")
            if is_risky_action(info["text"], info["type"], info["formMethod"], info["formAction"]):
                raise PermissionError("Zablokowano potencjalnie ryzykowną akcję. Wymaga osobnego zatwierdzenia.")
            locator.click(timeout=10000)
            return {"name": args["name"], "clicked": True, "verified_unique": True}

        if action == "fill_by_label":
            # browser_observe exposes a combined semantic name, while Playwright's
            # get_by_label only matches actual labels/aria-label/labelledby. A
            # control may instead expose its accessible name through its role or
            # a placeholder. Try these exact strategies in order, never fuzzy.
            strategies = (
                ("label", lambda: page.get_by_label(args["label"], exact=True)),
                ("combobox", lambda: page.get_by_role(
                    "combobox", name=args["label"], exact=True
                )),
                ("placeholder", lambda: page.get_by_placeholder(
                    args["label"], exact=True
                )),
            )
            locator = None
            matched_by = None
            for strategy_name, make_locator in strategies:
                candidate = make_locator()
                count = candidate.count()
                visible_matches = []
                for index in range(count):
                    item = candidate if count == 1 else candidate.nth(index)
                    if item.is_visible():
                        visible_matches.append(item)
                if len(visible_matches) > 1:
                    raise ValueError(
                        f"Pole o nazwie {args['label']!r} ma "
                        f"{len(visible_matches)} widoczne dopasowania przez "
                        f"{strategy_name}; potrzebna jest dokładniejsza identyfikacja."
                    )
                if len(visible_matches) == 1:
                    locator = visible_matches[0]
                    matched_by = strategy_name
                    break
            if locator is None:
                raise ValueError(
                    f"Nie znaleziono pola o dokładnej nazwie/etykiecie "
                    f"{args['label']!r} (label, combobox ani placeholder)."
                )
            if not locator.is_visible():
                raise ValueError("Wskazane pole nie jest widoczne.")
            details = locator.evaluate("""el => ({
                tag: el.tagName.toLowerCase(),
                type: (el.getAttribute('type') || '').toLowerCase(),
                disabled: !!el.disabled,
                readOnly: !!el.readOnly
            })""")
            if details["tag"] not in {"input", "textarea"}:
                raise ValueError("Wskazany element nie jest polem input ani textarea.")
            if details["type"] in {"password", "file", "hidden", "submit", "reset", "image"}:
                raise PermissionError("To pole jest wyłączone z automatycznego wpisywania.")
            if details["disabled"] or details["readOnly"]:
                raise ValueError("Pole jest zablokowane lub tylko do odczytu.")
            locator.fill(args["text"], timeout=10000)
            length = locator.evaluate("el => typeof el.value === 'string' ? el.value.length : -1")
            if length != len(args["text"]):
                raise RuntimeError("Nie udało się potwierdzić wpisania tekstu do pola.")
            return {"label": args["label"], "text_length": length, "filled": True, "verified_unique": True}

        if action == "select_by_label":
            matches = page.get_by_label(args["label"], exact=True)
            count = matches.count()
            if count != 1:
                raise ValueError(f"Lista o etykiecie {args['label']!r} nie jest jednoznaczna (dopasowania: {count}).")
            locator = matches
            if not locator.is_visible():
                raise ValueError("Wskazana lista nie jest widoczna.")
            if locator.evaluate("el => el.tagName.toLowerCase()") != "select":
                raise ValueError("Wskazany element nie jest natywną listą select.")
            locator.select_option(label=args["option_text"], timeout=10000)
            selected = locator.locator("option:checked").inner_text()
            if selected.strip() != args["option_text"].strip():
                raise RuntimeError("Nie potwierdzono wybranej opcji.")
            return {"label": args["label"], "selected": selected.strip(), "verified_unique": True}

        if action == "type":
            locator = cls._elements(page).nth(args["index"])
            details = locator.evaluate("""el => ({
                tag:el.tagName.toLowerCase(),
                type:(el.getAttribute('type')||'').toLowerCase(),
                disabled:!!el.disabled,
                readOnly:!!el.readOnly
            })""")
            if details["tag"] not in {"input", "textarea"}:
                raise ValueError("Wskazany element nie jest polem tekstowym.")
            if details["type"] in {"password", "file", "hidden", "submit", "reset", "image"}:
                raise PermissionError("To pole jest wyłączone z automatycznego wpisywania.")
            if details["disabled"] or details["readOnly"]:
                raise ValueError("Pole jest zablokowane.")
            locator.fill(args["text"], timeout=10000)
            return {"index": args["index"], "text_length": len(args["text"])}

        if action == "select":
            locator = cls._elements(page).nth(args["index"])
            if locator.evaluate("el => el.tagName.toLowerCase()") != "select":
                raise ValueError("Wskazany element nie jest listą select.")
            locator.select_option(label=args["option_text"], timeout=10000)
            selected = locator.locator("option:checked").inner_text()
            if selected.strip() != args["option_text"].strip():
                raise RuntimeError("Nie potwierdzono wybranej opcji.")
            return {"index": args["index"], "selected": selected.strip()}

        if action == "click_button":
            locator = cls._elements(page).nth(args["index"])
            info = locator.evaluate("""el => ({
                tag:el.tagName.toLowerCase(),
                type:(el.getAttribute('type')||'').toLowerCase(),
                text:(el.innerText||el.value||el.getAttribute('aria-label')||el.title||'').trim(),
                formMethod:el.form ? (el.form.getAttribute('method')||'get').toLowerCase() : null,
                formAction:el.form ? (el.form.getAttribute('action')||'') : '',
                role:el.getAttribute('role')||''
            })""")
            if info["tag"] != "button" and info["role"] != "button":
                raise ValueError("Wskazany element nie jest przyciskiem.")
            if is_risky_action(
                info["text"],
                info["type"],
                info["formMethod"],
                info["formAction"],
            ):
                raise PermissionError(
                    "Zablokowano potencjalnie ryzykowną akcję. "
                    "Formularze POST oraz przyciski o ryzykownym przeznaczeniu wymagają osobnego zatwierdzenia."
                )
            locator.click(timeout=10000)
            return {"index": args["index"], "text": info["text"], "clicked": True}

        if action == "set_checkable_by_label":
            matches = page.get_by_label(args["label"], exact=True)
            count = matches.count()
            if count != 1:
                raise ValueError(
                    f"Checkbox/radio o etykiecie {args['label']!r} "
                    f"nie jest jednoznaczny (dopasowania: {count})."
                )
            locator = matches
            if not locator.is_visible():
                raise ValueError("Wskazany checkbox/radio nie jest widoczny.")
            info = locator.evaluate("""el => ({
                tag: el.tagName.toLowerCase(),
                type: (el.getAttribute('type') || '').toLowerCase(),
                role: el.getAttribute('role') || '',
                disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true'
            })""")
            native_checkable = (
                info["tag"] == "input"
                and info["type"] in {"checkbox", "radio"}
            )
            aria_checkable = info["role"] in {"checkbox", "radio"}
            if not (native_checkable or aria_checkable):
                raise ValueError("Element o podanej etykiecie nie jest checkboxem ani radio.")
            if info["disabled"]:
                raise ValueError("Wskazany checkbox/radio jest wyłączony.")
            checkable_type = info["type"] if native_checkable else info["role"]
            if checkable_type == "radio" and not args["checked"]:
                raise ValueError("Nie można odznaczyć radio.")
            if native_checkable:
                if args["checked"]:
                    locator.check(timeout=10000)
                else:
                    locator.uncheck(timeout=10000)
                actual = locator.is_checked()
            else:
                current = locator.get_attribute("aria-checked") == "true"
                if current is not args["checked"]:
                    locator.click(timeout=10000)
                actual = locator.get_attribute("aria-checked") == "true"
            if actual is not args["checked"]:
                raise RuntimeError("Nie udało się potwierdzić żądanego stanu checkboxa/radio.")
            return {
                "label": args["label"],
                "checked": actual,
                "verified_unique": True,
                "verified_state": True,
            }

        if action == "checkable":
            locator = cls._elements(page).nth(args["index"])
            info = locator.evaluate("""el => ({
                tag:el.tagName.toLowerCase(),
                type:(el.getAttribute('type')||'').toLowerCase(),
                role:el.getAttribute('role')||''
            })""")
            if not (info["tag"] == "input" and info["type"] in {"checkbox", "radio"}) and info["role"] not in {"checkbox", "radio"}:
                raise ValueError("Wskazany element nie jest checkboxem ani radio.")
            if info["type"] == "radio" and not args["checked"]:
                raise ValueError("Nie można odznaczyć radio.")
            locator.check(timeout=10000) if args["checked"] else locator.uncheck(timeout=10000)
            return {"index": args["index"], "checked": args["checked"]}

        if action == "click_link":
            link_text = args["link_text"].strip()
            if is_risky_action(link_text):
                raise PermissionError("Zablokowano link o potencjalnie nieodwracalnym działaniu.")
            matches = page.get_by_role("link", name=link_text, exact=True)
            count = matches.count()
            if count != 1:
                raise ValueError("Nie znaleziono jednoznacznego linku.")
            destination = matches.get_attribute("href") or ""
            if is_risky_action(destination):
                raise PermissionError("Zablokowano link prowadzący do potencjalnie ryzykownej akcji.")
            previous_pages = set(context.pages)
            matches.click(timeout=15000)
            try:
                page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            opened_pages = [candidate for candidate in context.pages if candidate not in previous_pages and not candidate.is_closed()]
            if opened_pages:
                popup = opened_pages[-1]
                try:
                    popup.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                return popup, cls._snapshot(popup)
            return cls._snapshot(page)

        if action == "scroll":
            page.mouse.wheel(0, args["amount"] if args["direction"] == "down" else -args["amount"])
            return {"direction": args["direction"], "amount": args["amount"], "url": page.url}

        if action == "press_key":
            if args["key"] not in ALLOWED_KEYS:
                raise ValueError("Ten klawisz nie jest dozwolony.")
            page.keyboard.press(args["key"])
            return {"pressed": args["key"]}

        if action == "screenshot":
            directory = Path.home() / ".browser-agent" / "screenshots"
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / datetime.now().strftime("page-%Y%m%d-%H%M%S-%f.jpg")
            image_bytes = page.screenshot(
                path=str(target),
                type="jpeg",
                quality=60,
                full_page=bool(args.get("full_page", False)),
            )
            image_base64 = base64.b64encode(image_bytes).decode("ascii")
            return {
                "path": str(target),
                "url": page.url,
                "title": page.title(),
                "image_mime": "image/jpeg",
                "image_base64": image_base64,
            }

        if action == "tabs":
            return [{"index": i, "url": tab.url, "title": tab.title()} for i, tab in enumerate(context.pages) if not tab.is_closed()]

        if action == "switch_tab":
            pages = [tab for tab in context.pages if not tab.is_closed()]
            index = args["index"]
            if index < 0 or index >= len(pages):
                raise ValueError("Nie ma karty o takim indeksie.")
            selected = pages[index]
            selected.bring_to_front()
            return selected, {"index": index, "url": selected.url, "title": selected.title()}

        if action == "new_tab":
            selected = context.new_page()
            selected.goto(validate_http_url(args["url"]), wait_until="domcontentloaded", timeout=45000)
            return selected, cls._snapshot(selected)

        raise ValueError("Nieznana operacja przeglądarki: " + action)

    def call(self, action, **arguments):
        self._ensure_started()
        future = Future()
        self._queue.put((action, arguments, future))
        return future.result(timeout=90)

    def close(self, timeout=10):
        with self._start_lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._closed = True
                return True
            self._closed = True
            self._queue.put(None)
        thread.join(timeout)
        return not thread.is_alive()


_runtime = None
_runtime_lock = threading.Lock()


def get_browser_runtime():
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            _runtime = BrowserRuntime()
        return _runtime


def browser_call(action, **arguments):
    return get_browser_runtime().call(action, **arguments)
