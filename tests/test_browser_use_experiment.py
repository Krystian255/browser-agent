import importlib.util
import unittest
from pathlib import Path


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "experiments"
    / "browser-use-legacy"
    / "run_agent.py"
)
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

    def test_experiment_excludes_mutating_and_arbitrary_actions(self):
        required = {
            "click",
            "input",
            "send_keys",
            "select_dropdown",
            "upload_file",
            "replace_file",
            "read_file",
            "read_long_content",
            "evaluate",
            "close",
            "switch",
            "search",
        }
        self.assertTrue(required.issubset(set(MODULE.EXCLUDED_ACTIONS)))

    def test_experiment_uses_a_separate_profile(self):
        self.assertIn("browser-use-experiment-profile", str(MODULE.PROFILE_DIR))
        self.assertNotIn(".browser-agent/chrome-profile", str(MODULE.PROFILE_DIR))

    def test_experiment_step_limit_is_bounded(self):
        self.assertIn("--max-steps", MODULE.parse_args.__code__.co_consts)


if __name__ == "__main__":
    unittest.main()
