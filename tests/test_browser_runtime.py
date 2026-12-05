import unittest

from core.browser_runtime import BrowserRuntime, validate_http_url, is_risky_action
from core.agent import get_tool_definitions, validate_tool_call, _history_without_transient_images


class BrowserRuntimeRecoveryTests(unittest.TestCase):
    def _runtime_with_fake_playwright(self, profile_dir):
        from types import ModuleType

        class FakePage:
            def __init__(self):
                self.closed = False

            def is_closed(self):
                return self.closed

        class FakeContext:
            def __init__(self):
                self.pages = []
                self.close_handler = None
                self.closed = False

            def on(self, event, handler):
                if event == "close":
                    self.close_handler = handler

            def new_page(self):
                page = FakePage()
                self.pages.append(page)
                return page

            def close(self):
                self.closed = True
                for page in self.pages:
                    page.closed = True
                if self.close_handler:
                    self.close_handler()

        contexts = []

        class FakeChromium:
            def __init__(self):
                self.fail_next_launches = 0

            def launch_persistent_context(self, **kwargs):
                if self.fail_next_launches:
                    self.fail_next_launches -= 1
                    raise RuntimeError("simulated launch failure")
                context = FakeContext()
                contexts.append(context)
                return context

        chromium = FakeChromium()

        class FakePlaywright:
            def __init__(self):
                self.chromium = chromium

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        playwright_module = ModuleType("playwright")
        playwright_module.__path__ = []
        sync_api_module = ModuleType("playwright.sync_api")
        sync_api_module.sync_playwright = lambda: FakePlaywright()
        modules = {
            "playwright": playwright_module,
            "playwright.sync_api": sync_api_module,
        }
        return BrowserRuntime(profile_dir), contexts, modules, chromium

    def test_closed_context_is_recreated_before_next_operation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as directory:
            runtime, contexts, modules, _chromium = self._runtime_with_fake_playwright(Path(directory))
            dispatched = []

            def dispatch(context, page, action, args):
                dispatched.append((context, page, action))
                return {"ok": True}

            try:
                with patch.dict("sys.modules", modules), patch.object(
                    BrowserRuntime, "_dispatch", side_effect=dispatch
                ):
                    runtime.call("first")
                    self.assertEqual(len(contexts), 1)

                    # Simulate the user closing Chrome outside the runtime.
                    contexts[0].close()
                    runtime.call("second")

                    self.assertEqual(len(contexts), 2)
                    self.assertIs(dispatched[0][0], contexts[0])
                    self.assertIs(dispatched[1][0], contexts[1])
            finally:
                runtime.close()

    def test_failed_context_relaunch_is_retried_on_the_following_operation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as directory:
            runtime, contexts, modules, chromium = self._runtime_with_fake_playwright(Path(directory))
            dispatched = []

            def dispatch(context, page, action, args):
                dispatched.append((context, page, action))
                return {"ok": True}

            try:
                with patch.dict("sys.modules", modules), patch.object(
                    BrowserRuntime, "_dispatch", side_effect=dispatch
                ):
                    runtime.call("first")
                    contexts[0].close()
                    chromium.fail_next_launches = 2

                    with self.assertRaisesRegex(RuntimeError, "Nie udało się uruchomić"):
                        runtime.call("second")

                    # Both Chrome and Chromium launch attempts failed above.
                    # The next queued operation must retry instead of using the
                    # already-closed context.
                    runtime.call("third")

                    self.assertEqual(len(contexts), 2)
                    self.assertIs(dispatched[0][0], contexts[0])
                    self.assertIs(dispatched[1][0], contexts[1])
            finally:
                runtime.close()

    def test_closed_active_page_is_replaced_without_relaunching_context(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as directory:
            runtime, contexts, modules, _chromium = self._runtime_with_fake_playwright(Path(directory))
            dispatched = []

            def dispatch(context, page, action, args):
                dispatched.append((context, page, action))
                return {"ok": True}

            try:
                with patch.dict("sys.modules", modules), patch.object(
                    BrowserRuntime, "_dispatch", side_effect=dispatch
                ):
                    runtime.call("first")
                    first_page = dispatched[0][1]
                    first_page.closed = True
                    contexts[0].pages.clear()

                    runtime.call("second")

                    self.assertEqual(len(contexts), 1)
                    self.assertIs(dispatched[1][0], contexts[0])
                    self.assertIsNot(dispatched[1][1], first_page)
            finally:
                runtime.close()


class BrowserRuntimeValidationTests(unittest.TestCase):
    def test_accepts_http_and_localhost_urls(self):
        self.assertEqual(validate_http_url("https://example.com"), "https://example.com")
        self.assertEqual(validate_http_url("http://127.0.0.1:8123"), "http://127.0.0.1:8123")

    def test_rejects_non_http_schemes_and_embedded_credentials(self):
        values = (
            "file:///etc/passwd",
            "javascript:alert(1)",
            "ftp://example.com",
            "https://user:pass@example.com",
        )
        for value in values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_http_url(value)

    def test_rejects_empty_and_overlong_urls(self):
        with self.assertRaises(ValueError):
            validate_http_url("")
        with self.assertRaises(ValueError):
            validate_http_url("https://example.com/" + "a" * 4100)

    def test_browser_read_can_use_current_tab_without_url(self):
        self.assertTrue(validate_tool_call("browser_read", {}))

    def test_browser_observe_is_registered_without_arguments(self):
        self.assertTrue(validate_tool_call("browser_observe", {}))
        definitions = get_tool_definitions({"browser_observe"})
        self.assertEqual(definitions[0]["function"]["name"], "browser_observe")
        self.assertEqual(definitions[0]["function"]["parameters"]["required"], [])

    def test_observe_returns_structured_read_only_page_snapshot(self):
        expected = {
            "title": "Example",
            "url": "https://example.com/",
            "headings": [{"level": 1, "text": "Example"}],
            "controls": [],
            "tables": [],
        }

        class FakePage:
            def is_closed(self):
                return False

            def evaluate(self, script):
                self.assert_script = script
                return dict(expected)

            @property
            def frames(self):
                class Frame:
                    name = "main"
                    url = "https://example.com/"
                return [Frame()]

        page = FakePage()
        result = BrowserRuntime._dispatch(object(), page, "observe", {})
        self.assertIn(r"replace(/\n{3,}/g", page.assert_script)
        self.assertIn("const liveRegions =", page.assert_script)
        self.assertIn("live_regions: liveRegions", page.assert_script)
        self.assertEqual(result["title"], "Example")
        self.assertEqual(result["headings"], expected["headings"])
        self.assertEqual(result["frames"], [{"name": "main", "url": "https://example.com/"}])

    def test_browser_wait_tool_is_registered_and_waits_for_expected_state(self):
        self.assertTrue(validate_tool_call(
            "browser_wait_for",
            {"condition": "text_visible", "value": "Wyniki wyszukiwania"}
        ))
        definition = get_tool_definitions({"browser_wait_for"})[0]["function"]
        self.assertEqual(definition["name"], "browser_wait_for")
        self.assertIn("timeout_ms", definition["parameters"]["properties"])

        class FakeLocator:
            def __init__(self):
                self.wait = None

            @property
            def first(self):
                return self

            def wait_for(self, state, timeout):
                self.wait = (state, timeout)

        class FakePage:
            def __init__(self):
                self.target = FakeLocator()
                self.url = "https://example.com/results"
            def is_closed(self):
                return False
            def get_by_text(self, value, exact):
                self.assertions = (value, exact)
                return self.target
            def title(self):
                return "Results"

        page = FakePage()
        result = BrowserRuntime._dispatch(
            object(), page, "wait_for",
            {"condition": "text_visible", "value": "Wyniki wyszukiwania", "timeout_ms": 7000}
        )
        self.assertEqual(page.assertions, ("Wyniki wyszukiwania", False))
        self.assertEqual(page.target.wait, ("visible", 7000))
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["url"], "https://example.com/results")

    def test_browser_wait_url_contains_matches_percent_encoded_search_query(self):
        class FakePage:
            url = "https://pl.wikipedia.org/w/index.php?title=Specjalna:Szukaj&search=Home+Assistant+integracja+urz%C4%85dze%C5%84"
            def is_closed(self):
                return False
            def wait_for_url(self, *args, **kwargs):
                raise AssertionError("Current URL already satisfies the condition")
            def title(self):
                return "Wyniki wyszukiwania"

        page = FakePage()
        result = BrowserRuntime._dispatch(
            object(), page, "wait_for",
            {"condition": "url_contains", "value": "Home Assistant integracja urządzeń", "timeout_ms": 15000}
        )
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["url"], page.url)

    def test_browser_wait_url_contains_waits_for_navigation_commit_not_load(self):
        class FakePage:
            def __init__(self):
                self.url = "https://pl.wikipedia.org/wiki/stara_strona"
                self.wait_args = None
            def is_closed(self):
                return False
            def wait_for_url(self, predicate, wait_until, timeout):
                target = "https://pl.wikipedia.org/w/index.php?title=Specjalna:Szukaj"
                self.wait_args = (predicate(target), wait_until, timeout)
                self.url = target
            def title(self):
                return "Wyniki wyszukiwania"

        page = FakePage()
        result = BrowserRuntime._dispatch(
            object(), page, "wait_for",
            {"condition": "url_contains", "value": "Specjalna:Szukaj", "timeout_ms": 30000}
        )
        self.assertEqual(page.wait_args, (True, "commit", 30000))
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["url"], page.url)

    def test_browser_wait_rejects_unknown_conditions_and_invalid_load_states(self):
        from core.tools import browser_wait_for
        with self.assertRaises(ValueError):
            browser_wait_for("anything", "value")
        with self.assertRaises(ValueError):
            browser_wait_for("load_state", "interactive")
        with self.assertRaises(ValueError):
            browser_wait_for("text_visible", "", timeout_ms=10000)
        with self.assertRaises(ValueError):
            browser_wait_for("text_visible", "ready", timeout_ms=30001)

    def test_browser_tools_are_registered_with_schemas(self):
        selected = {"browser_navigate", "browser_new_tab", "browser_accessibility", "browser_screenshot", "browser_read"}
        definitions = get_tool_definitions(selected)
        names = {item["function"]["name"] for item in definitions}
        self.assertEqual(names, selected)
        new_tab = next(item for item in definitions if item["function"]["name"] == "browser_new_tab")
        self.assertIn("NOWĄ kartę", new_tab["function"]["description"])
        self.assertTrue(validate_tool_call("browser_new_tab", {"url": "https://www.wikipedia.org"}))

    def test_semantic_browser_tools_are_registered(self):
        cases = {
            "browser_click_by_role": {"role": "link", "name": "Home"},
            "browser_click_by_name": {"name": "Search"},
            "browser_fill_by_label": {"label": "Search Wikipedia", "text": "test"},
            "browser_select_by_label": {"label": "Language", "option_text": "Polski"},
        }
        for name, arguments in cases.items():
            with self.subTest(name=name):
                self.assertTrue(validate_tool_call(name, arguments))
                self.assertEqual(
                    get_tool_definitions({name})[0]["function"]["name"],
                    name
                )

    def test_semantic_click_requires_one_visible_safe_button(self):
        class FakeLocator:
            def __init__(self, count=1):
                self.matches = count
                self.clicked = False

            def count(self):
                return self.matches

            def is_visible(self):
                return True

            def evaluate(self, script):
                return {
                    "tag": "button", "type": "button", "text": "Search",
                    "disabled": False, "formMethod": None, "formAction": "",
                    "role": ""
                }

            def click(self, **kwargs):
                self.clicked = True

        class FakePage:
            def __init__(self, locator):
                self.locator = locator

            def is_closed(self):
                return False

            def get_by_role(self, role, name, exact):
                self.assertions = (role, name, exact)
                return self.locator

        locator = FakeLocator()
        page = FakePage(locator)
        result = BrowserRuntime._dispatch(object(), page, "click_by_name", {"name": "Search"})
        self.assertTrue(locator.clicked)
        self.assertTrue(result["verified_unique"])

        with self.assertRaisesRegex(ValueError, "nie jest jednoznaczny"):
            BrowserRuntime._dispatch(
                object(), FakePage(FakeLocator(count=2)),
                "click_by_name", {"name": "Search"}
            )

    def test_semantic_click_by_role_supports_link_tab_and_menuitem(self):
        class FakeLocator:
            def __init__(self, info, count=1):
                self.info = info
                self.matches = count
                self.clicked = False
            def count(self):
                return self.matches
            def is_visible(self):
                return True
            def evaluate(self, script):
                return self.info
            def click(self, **kwargs):
                self.clicked = True

        class FakePage:
            def __init__(self, locator):
                self.locator = locator
            def is_closed(self):
                return False
            def get_by_role(self, role, name, exact):
                self.query = (role, name, exact)
                return self.locator

        cases = [
            ("link", "Home", "https://example.com/home"),
            ("tab", "Settings", ""),
            ("menuitem", "Open", ""),
        ]
        for role, name, href in cases:
            with self.subTest(role=role):
                locator = FakeLocator({
                    "tag": "a" if role == "link" else "div",
                    "type": "", "text": name, "disabled": False,
                    "href": href, "formMethod": None, "formAction": "", "role": role
                })
                page = FakePage(locator)
                result = BrowserRuntime._dispatch(
                    object(), page, "click_by_role", {"role": role, "name": name}
                )
                self.assertTrue(locator.clicked)
                self.assertEqual(page.query, (role, name, True))
                self.assertTrue(result["verified_unique"])
                self.assertEqual(result["href"], href or None)

    def test_semantic_click_by_role_rejects_ambiguous_disabled_and_unsafe_link(self):
        class FakeLocator:
            def __init__(self, info, count=1):
                self.info, self.matches = info, count
            def count(self):
                return self.matches
            def is_visible(self):
                return True
            def evaluate(self, script):
                return self.info

        class FakePage:
            def __init__(self, locator):
                self.locator = locator
            def is_closed(self):
                return False
            def get_by_role(self, role, name, exact):
                return self.locator

        info = {
            "tag": "a", "type": "", "text": "Home", "disabled": False,
            "href": "javascript:alert(1)", "formMethod": None, "formAction": "", "role": "link"
        }
        with self.assertRaises(PermissionError):
            BrowserRuntime._dispatch(
                object(), FakePage(FakeLocator(info)), "click_by_role",
                {"role": "link", "name": "Home"}
            )
        disabled = dict(info, href="https://example.com", disabled=True)
        with self.assertRaisesRegex(ValueError, "zablokowany"):
            BrowserRuntime._dispatch(
                object(), FakePage(FakeLocator(disabled)), "click_by_role",
                {"role": "link", "name": "Home"}
            )
        with self.assertRaisesRegex(ValueError, "nie jest jednoznaczny"):
            BrowserRuntime._dispatch(
                object(), FakePage(FakeLocator(dict(disabled, disabled=False), count=2)),
                "click_by_role", {"role": "link", "name": "Home"}
            )

    def test_semantic_fill_and_select_verify_the_target(self):
        class FakeOption:
            def inner_text(self):
                return "Polski"

        class FakeLocator:
            def __init__(self, tag):
                self.tag = tag
                self.value = ""
                self.selected = ""

            def count(self):
                return 1

            def is_visible(self):
                return True

            def evaluate(self, script):
                if "typeof el.value" in script:
                    return len(self.value)
                if "tagName.toLowerCase" in script and "type" not in script:
                    return self.tag
                return {
                    "tag": self.tag, "type": "search",
                    "disabled": False, "readOnly": False
                }

            def fill(self, value, **kwargs):
                self.value = value

            def select_option(self, label, **kwargs):
                self.selected = label

            def locator(self, selector):
                return FakeOption()

        class FakePage:
            def __init__(self, locator):
                self.target = locator

            def is_closed(self):
                return False

            def get_by_label(self, label, exact):
                return self.target

        field = FakeLocator("input")
        filled = BrowserRuntime._dispatch(
            object(), FakePage(field), "fill_by_label",
            {"label": "Search Wikipedia", "text": "test query"}
        )
        self.assertTrue(filled["filled"])
        self.assertEqual(field.value, "test query")

        select = FakeLocator("select")
        selected = BrowserRuntime._dispatch(
            object(), FakePage(select), "select_by_label",
            {"label": "Language", "option_text": "Polski"}
        )
        self.assertEqual(selected["selected"], "Polski")

    def test_semantic_fill_ignores_hidden_duplicate_label_match(self):
        class FakeLocator:
            def __init__(self, value="", visible=True):
                self.value = value
                self.visible = visible
            def count(self):
                return 2
            def nth(self, index):
                return FakeLocator(visible=(index == 1))
            def is_visible(self):
                return self.visible
            def evaluate(self, script):
                if "typeof el.value" in script:
                    return len(self.value)
                return {
                    "tag": "input", "type": "search",
                    "disabled": False, "readOnly": False
                }
            def fill(self, value, **kwargs):
                self.value = value

        class FakePage:
            def is_closed(self):
                return False
            def get_by_label(self, label, exact):
                return FakeLocator()

        result = BrowserRuntime._dispatch(
            object(), FakePage(), "fill_by_label",
            {"label": "Przeszukaj Wikipedię", "text": "Home Assistant"}
        )
        self.assertTrue(result["filled"])
        self.assertEqual(result["text_length"], len("Home Assistant"))

    def test_semantic_fill_rejects_multiple_visible_duplicate_label_matches(self):
        class FakeLocator:
            def __init__(self):
                self.value = ""
            def count(self):
                return 2
            def nth(self, index):
                return self
            def is_visible(self):
                return True
            def evaluate(self, script):
                return {"tag": "input", "type": "search", "disabled": False, "readOnly": False}
        class FakePage:
            def is_closed(self):
                return False
            def get_by_label(self, label, exact):
                return FakeLocator()

        with self.assertRaisesRegex(ValueError, "2 widoczne dopasowania"):
            BrowserRuntime._dispatch(
                object(), FakePage(), "fill_by_label",
                {"label": "Przeszukaj Wikipedię", "text": "Home Assistant"}
            )

    def test_semantic_fill_falls_back_to_exact_combobox_name(self):
        class FakeLocator:
            def __init__(self, matches):
                self.matches = matches
                self.value = ""

            def count(self):
                return self.matches

            def is_visible(self):
                return True

            def evaluate(self, script):
                if "typeof el.value" in script:
                    return len(self.value)
                return {
                    "tag": "input", "type": "search",
                    "disabled": False, "readOnly": False
                }

            def fill(self, value, **kwargs):
                self.value = value

        class FakePage:
            def __init__(self):
                self.field = FakeLocator(1)
                self.label_attempted = False
                self.role_attempted = False

            def is_closed(self):
                return False

            def get_by_label(self, label, exact):
                self.label_attempted = True
                return FakeLocator(0)

            def get_by_role(self, role, name, exact):
                self.role_attempted = True
                self.assertions = (role, name, exact)
                return self.field

            def get_by_placeholder(self, label, exact):
                raise AssertionError("Placeholder fallback should not be needed")

        page = FakePage()
        result = BrowserRuntime._dispatch(
            object(), page, "fill_by_label",
            {"label": "Przeszukaj Wikipedię", "text": "test agenta"}
        )
        self.assertTrue(page.label_attempted)
        self.assertTrue(page.role_attempted)
        self.assertEqual(page.assertions, ("combobox", "Przeszukaj Wikipedię", True))
        self.assertEqual(page.field.value, "test agenta")
        self.assertTrue(result["filled"])
        self.assertTrue(result["verified_unique"])

    def test_semantic_checkable_tool_is_registered_and_verified(self):
        self.assertTrue(validate_tool_call(
            "browser_set_checkable_by_label",
            {"label": "60 języków", "checked": True}
        ))
        self.assertEqual(
            get_tool_definitions({"browser_set_checkable_by_label"})[0]["function"]["name"],
            "browser_set_checkable_by_label"
        )

        class FakeLocator:
            def __init__(self):
                self.checked = False
                self.checked_calls = 0

            def count(self):
                return 1

            def is_visible(self):
                return True

            def evaluate(self, script):
                return {
                    "tag": "input", "type": "checkbox",
                    "role": "", "disabled": False
                }

            def check(self, **kwargs):
                self.checked = True
                self.checked_calls += 1

            def uncheck(self, **kwargs):
                self.checked = False

            def is_checked(self):
                return self.checked

        class FakePage:
            def __init__(self):
                self.locator = FakeLocator()

            def is_closed(self):
                return False

            def get_by_label(self, label, exact):
                self.assertions = (label, exact)
                return self.locator

        page = FakePage()
        result = BrowserRuntime._dispatch(
            object(), page, "set_checkable_by_label",
            {"label": "60 języków", "checked": True}
        )
        self.assertEqual(page.assertions, ("60 języków", True))
        self.assertEqual(page.locator.checked_calls, 1)
        self.assertTrue(result["checked"])
        self.assertTrue(result["verified_unique"])
        self.assertTrue(result["verified_state"])

    def test_semantic_checkable_supports_aria_checkbox(self):
        class FakeLocator:
            def __init__(self):
                self.checked = False
                self.clicks = 0

            def count(self):
                return 1

            def is_visible(self):
                return True

            def evaluate(self, script):
                return {
                    "tag": "div", "type": "",
                    "role": "checkbox", "disabled": False
                }

            def get_attribute(self, name):
                return "true" if self.checked else "false"

            def click(self, **kwargs):
                self.checked = not self.checked
                self.clicks += 1

        class FakePage:
            def __init__(self):
                self.locator = FakeLocator()

            def is_closed(self):
                return False

            def get_by_label(self, label, exact):
                return self.locator

        page = FakePage()
        result = BrowserRuntime._dispatch(
            object(), page, "set_checkable_by_label",
            {"label": "Menu languages", "checked": True}
        )
        self.assertEqual(page.locator.clicks, 1)
        self.assertTrue(result["checked"])
        self.assertTrue(result["verified_state"])

    def test_semantic_checkable_rejects_non_checkbox_and_ambiguous_label(self):
        class FakeLocator:
            def __init__(self, count=1, tag="input"):
                self.matches = count
                self.tag = tag

            def count(self):
                return self.matches

            def is_visible(self):
                return True

            def evaluate(self, script):
                return {
                    "tag": self.tag, "type": "text",
                    "role": "", "disabled": False
                }

        class FakePage:
            def __init__(self, locator):
                self.locator = locator

            def is_closed(self):
                return False

            def get_by_label(self, label, exact):
                return self.locator

        with self.assertRaisesRegex(ValueError, "nie jest checkboxem"):
            BrowserRuntime._dispatch(
                object(), FakePage(FakeLocator(tag="input")),
                "set_checkable_by_label",
                {"label": "Nie checkbox", "checked": True}
            )
        with self.assertRaisesRegex(ValueError, "nie jest jednoznaczny"):
            BrowserRuntime._dispatch(
                object(), FakePage(FakeLocator(count=2)),
                "set_checkable_by_label",
                {"label": "60 języków", "checked": True}
            )

    def test_screenshot_payload_is_not_persisted_in_chat_history(self):
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Inspect this page"},
            {"role": "assistant", "content": "Screenshot requested."},
            {"role": "tool", "content": "Screenshot saved."},
            {"role": "user", "content": "Transient screenshot", "images": ["base64-image"]},
            {"role": "assistant", "content": "I see the page."},
        ]
        history = _history_without_transient_images(messages)
        self.assertEqual(history[0]["content"], "Inspect this page")
        self.assertEqual(len(history), 4)
        self.assertFalse(any("images" in item for item in history))

    def test_risky_actions_are_blocked_but_get_search_is_allowed(self):
        self.assertTrue(is_risky_action("Delete account"))
        self.assertTrue(is_risky_action("Continue", "submit", "post"))
        self.assertTrue(is_risky_action("Continue", "submit", None))
        self.assertTrue(is_risky_action("Pay now", "submit", "get"))
        self.assertTrue(is_risky_action("Search", "submit", "get", "/checkout"))
        self.assertFalse(is_risky_action("Search", "submit", "get", "/w/index.php"))
        self.assertFalse(is_risky_action("Open settings", "button"))


if __name__ == "__main__":
    unittest.main()
