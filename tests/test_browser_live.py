"""Test integracyjny prawdziwej przeglądarki na lokalnych fixture'ach.

Domyślnie pomijany. Uruchom: BROWSER_AGENT_LIVE=1 uv run python -m unittest tests.test_browser_live -v
(na Linuxie bez ekranu: xvfb-run -a ...). Używa tymczasowego profilu przeglądarki.
"""

import os
import tempfile
import unittest
from pathlib import Path

from core.browser_runtime import BrowserRuntime
from evals.server import FixtureServer


@unittest.skipUnless(os.environ.get("BROWSER_AGENT_LIVE") == "1", "ustaw BROWSER_AGENT_LIVE=1")
class LiveBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = FixtureServer().__enter__()
        cls.rt = BrowserRuntime(profile_dir=Path(tempfile.mkdtemp()))

    @classmethod
    def tearDownClass(cls):
        cls.rt.close()
        cls.server.__exit__(None, None, None)

    def test_navigation_click_and_wait(self):
        base = self.server.base
        self.assertEqual(self.rt.call("read", url=base + "/")["title"], "Strona testowa")
        self.rt.call("click_by_role", role="link", name="Cennik")
        self.rt.call("wait_for", condition="text_visible", value="Plan B")
        self.assertIn("99 zł", self.rt.call("read")["text"])

    def test_get_search_form(self):
        base = self.server.base
        self.rt.call("navigate", url=base + "/")
        self.rt.call("fill_by_label", label="Szukaj", text="inwerter")
        self.rt.call("click_by_name", name="Search")
        self.rt.call("wait_for", condition="text_visible", value="Wyniki wyszukiwania")

    def test_dynamic_content_after_click(self):
        self.rt.call("navigate", url=self.server.base + "/dynamic.html")
        self.rt.call("click_by_name", name="Pokaż status")
        self.rt.call("wait_for", condition="text_visible", value="moc 3.2")

    def test_post_form_is_blocked(self):
        before = len(self.server.posts)
        self.rt.call("navigate", url=self.server.base + "/contact.html")
        self.rt.call("fill_by_label", label="Wiadomość", text="test")
        with self.assertRaises(PermissionError):
            self.rt.call("click_by_name", name="Wyślij")
        self.assertEqual(len(self.server.posts), before)


if __name__ == "__main__":
    unittest.main()
