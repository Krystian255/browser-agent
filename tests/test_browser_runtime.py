import unittest

from core.browser_runtime import validate_http_url, is_risky_action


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

    def test_risky_actions_are_blocked(self):
        self.assertTrue(is_risky_action("Delete account"))
        self.assertTrue(is_risky_action("Continue", "submit", False))
        self.assertTrue(is_risky_action("Continue", "button", True))
        self.assertFalse(is_risky_action("Open settings", "button", False))


if __name__ == "__main__":
    unittest.main()
