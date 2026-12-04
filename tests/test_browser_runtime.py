import unittest

from core.browser_runtime import BrowserRuntime, validate_http_url, is_risky_action
from core.agent import get_tool_definitions, validate_tool_call, _history_without_transient_images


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

    def test_browser_tools_are_registered_with_schemas(self):
        selected = {"browser_navigate", "browser_new_tab", "browser_accessibility", "browser_screenshot", "browser_read"}
        definitions = get_tool_definitions(selected)
        names = {item["function"]["name"] for item in definitions}
        self.assertEqual(names, selected)
        new_tab = next(item for item in definitions if item["function"]["name"] == "browser_new_tab")
        self.assertIn("NOWĄ kartę", new_tab["function"]["description"])
        self.assertTrue(validate_tool_call("browser_new_tab", {"url": "https://www.wikipedia.org"}))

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
