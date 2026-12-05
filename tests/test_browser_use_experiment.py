import asyncio
import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "experiments" / "browser-use-legacy" / "run_agent.py"
PROJECT_PATH = ROOT / "experiments" / "browser-use-legacy" / "pyproject.toml"
SPEC = importlib.util.spec_from_file_location("browser_use_experiment", SCRIPT_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class BrowserUseExperimentSafetyTests(unittest.TestCase):
    def test_experiment_uses_only_wikipedia_domains(self):
        self.assertEqual(
            MODULE.ALLOWED_DOMAINS,
            ["wikipedia.org", "*.wikipedia.org"],
        )

    def test_experiment_excludes_mutating_arbitrary_and_llm_extract_actions(self):
        required = {
            "click",
            "input",
            "send_keys",
            "select_dropdown",
            "upload_file",
            "write_file",
            "replace_file",
            "read_file",
            "read_long_content",
            "evaluate",
            "extract",
            "close",
            "switch",
            "search",
        }
        self.assertTrue(required.issubset(set(MODULE.EXCLUDED_ACTIONS)))

    def test_experiment_declares_browser_use_settings_runtime_dependency(self):
        project = PROJECT_PATH.read_text(encoding="utf-8")
        self.assertIn('"pydantic-settings>=2.10.1"', project)

    def test_experiment_uses_a_separate_profile(self):
        self.assertIn("browser-use-experiment-profile", str(MODULE.PROFILE_DIR))
        self.assertNotIn(".browser-agent/chrome-profile", str(MODULE.PROFILE_DIR))

    def test_experiment_rejects_unbounded_step_counts_before_startup(self):
        with self.assertRaisesRegex(ValueError, "between 1 and 30"):
            asyncio.run(MODULE.run("read the article", 31))

    def test_article_snapshot_formats_lead_and_headings(self):
        raw = json.dumps({
            "introduction": ["Pierwszy akapit.", "Drugi akapit."],
            "headings": [
                {"level": 2, "text": "Historia"},
                {"level": 3, "text": "Wersje"},
            ],
        })
        result = MODULE.format_article_snapshot(
            "https://pl.wikipedia.org/wiki/Home_Assistant",
            "Home Assistant – Wikipedia",
            raw,
        )
        self.assertIn("Pierwszy akapit.", result)
        self.assertIn("- Historia", result)
        self.assertIn("  - Wersje", result)

    def test_search_query_parser_extracts_polish_query(self):
        self.assertEqual(
            MODULE.extract_search_query(
                "Wyszukaj Home Assistant. Odczytaj pierwsze 3 wyniki."
            ),
            "Home Assistant",
        )

    def test_search_query_parser_extracts_quoted_query(self):
        self.assertEqual(
            MODULE.extract_search_query('Wyszukaj "Home Assistant Core".'),
            "Home Assistant Core",
        )

    def test_search_query_parser_ignores_tasks_without_search_intent(self):
        self.assertIsNone(
            MODULE.extract_search_query("Otwórz artykuł Home Assistant.")
        )

    def test_search_url_uses_canonical_mediawiki_endpoint(self):
        self.assertEqual(
            MODULE.build_wikipedia_search_url("Home Assistant"),
            "https://pl.wikipedia.org/w/index.php?search=Home+Assistant",
        )

    def test_search_url_rejects_empty_query(self):
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            MODULE.build_wikipedia_search_url("  ")

    def test_search_snapshot_formats_three_real_results(self):
        raw = json.dumps({
            "results": [
                {"title": "Home Assistant", "url": "https://pl.wikipedia.org/wiki/Home_Assistant", "snippet": "Opis artykułu"},
                {"title": "Automatyka domowa", "url": "https://pl.wikipedia.org/wiki/Automatyka_domowa", "snippet": "Inny opis"},
                {"title": "Inteligentny dom", "url": "https://pl.wikipedia.org/wiki/Inteligentny_dom", "snippet": ""},
                {"title": "Czwarty wynik", "url": "https://pl.wikipedia.org/wiki/Czwarty", "snippet": ""},
            ]
        })
        results = MODULE.format_search_results_snapshot(
            "https://pl.wikipedia.org/w/index.php?search=Home+Assistant",
            raw,
        )
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0]["title"], "Home Assistant")
        self.assertEqual(results[0]["url"], "https://pl.wikipedia.org/wiki/Home_Assistant")
        self.assertEqual(results[0]["snippet"], "Opis artykułu")

    def test_search_snapshot_rejects_non_search_pages(self):
        raw = json.dumps({"results": [
            {"title": "Home Assistant", "url": "https://pl.wikipedia.org/wiki/Home_Assistant"}
        ]})
        self.assertIsNone(
            MODULE.format_search_results_snapshot(
                "https://pl.wikipedia.org/wiki/Home_Assistant",
                raw,
            )
        )

    def test_search_snapshot_rejects_external_result_urls(self):
        raw = json.dumps({"results": [
            {"title": "External", "url": "https://example.com/article", "snippet": ""}
        ]})
        self.assertIsNone(
            MODULE.format_search_results_snapshot(
                "https://pl.wikipedia.org/w/index.php?search=Home+Assistant",
                raw,
            )
        )

    def test_article_snapshot_rejects_non_wikipedia_urls(self):
        raw = json.dumps({"introduction": ["tekst"], "headings": []})
        self.assertIsNone(
            MODULE.format_article_snapshot("https://example.com/wiki/Test", "Test", raw)
        )

    def test_article_snapshot_rejects_non_article_urls(self):
        raw = json.dumps({"introduction": ["tekst"], "headings": []})
        self.assertIsNone(
            MODULE.format_article_snapshot("https://pl.wikipedia.org/", "Wikipedia", raw)
        )


if __name__ == "__main__":
    unittest.main()
