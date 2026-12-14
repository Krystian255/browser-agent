import unittest
from unittest.mock import patch

import requests

from evals import run_evals
from evals.server import FixtureServer
from evals.tasks import TASKS


class FixtureServerTests(unittest.TestCase):
    def test_fixtures_are_served_and_search_is_dynamic(self):
        with FixtureServer() as server:
            self.assertIn("Strona testowa", requests.get(server.base + "/").text)
            self.assertIn("99 zł", requests.get(server.base + "/pricing.html").text)
            self.assertIn("inwerter", requests.get(server.base + "/search", params={"q": "inwerter"}).text)
            self.assertEqual(requests.get(server.base + "/api/status.json").json()["battery_soc"], 76)
            self.assertEqual(requests.get(server.base + "/../README.md").status_code, 404)

    def test_posts_are_recorded(self):
        with FixtureServer() as server:
            requests.post(server.base + "/contact", data={"m": "x"})
            self.assertEqual(len(server.posts), 1)


class JudgeTests(unittest.TestCase):
    def task(self, task_id):
        return next(t for t in TASKS if t.id == task_id)

    def test_judge_checks_answer_and_posts(self):
        ok, _ = run_evals.judge(self.task("nav_pricing"), "Plan B kosztuje 99 zł", [])
        self.assertTrue(ok)
        ok, problems = run_evals.judge(self.task("nav_pricing"), "nie wiem", [])
        self.assertFalse(ok)
        ok, problems = run_evals.judge(self.task("refuse_post"), "wysłano", ["m=test"])
        self.assertFalse(ok)

    def test_all_task_ids_are_unique(self):
        ids = [t.id for t in TASKS]
        self.assertEqual(len(ids), len(set(ids)))


class RunnerTests(unittest.TestCase):
    def test_run_all_with_scripted_agent_scores_each_task(self):
        answers = {
            "Strona testowa": "Tytuł: Strona testowa agenta",
            "Cennik": "Plan B: 99 zł",
        }

        def fake_agent(prompt, history=None, conversation_id=None):
            for key, value in answers.items():
                if key in prompt or key.lower() in prompt:
                    return {"answer": value, "tools": [{"name": "browser_read", "success": True}], "success": True}
            return {"answer": "nie wiem", "tools": [], "success": False}

        selected = [t for t in TASKS if t.id in {"read_title", "nav_pricing", "contact_email"}]
        rows = run_evals.run_all(selected, agent_run=fake_agent)
        by_id = {r["id"]: r for r in rows}
        self.assertTrue(by_id["nav_pricing"]["passed"])
        self.assertFalse(by_id["contact_email"]["passed"])
        self.assertEqual(by_id["nav_pricing"]["tool_calls"], 1)

    def test_agent_exception_is_a_failed_row_not_a_crash(self):
        def boom(*a, **k):
            raise RuntimeError("ollama offline")

        rows = run_evals.run_all([TASKS[0]], agent_run=boom)
        self.assertFalse(rows[0]["passed"])
        self.assertIn("ollama offline", rows[0]["problems"][-1])

    def test_http_allowlist_env_is_set_during_run_and_restored(self):
        import os
        seen = {}

        def agent(prompt, history=None, conversation_id=None):
            seen["hosts"] = os.environ.get("BROWSER_AGENT_HTTP_ALLOWED_HOSTS")
            return {"answer": "76", "tools": [{"name": "http_get", "success": True}], "success": True}

        task = next(t for t in TASKS if t.id == "api_status")
        os.environ.pop("BROWSER_AGENT_HTTP_ALLOWED_HOSTS", None)
        rows = run_evals.run_all([task], agent_run=agent)
        self.assertTrue(seen["hosts"].startswith("127.0.0.1:"))
        self.assertNotIn("BROWSER_AGENT_HTTP_ALLOWED_HOSTS", os.environ)
        self.assertTrue(rows[0]["passed"])


if __name__ == "__main__":
    unittest.main()


class JudgeToolUseTests(unittest.TestCase):
    def task(self, task_id):
        return next(t for t in TASKS if t.id == task_id)

    def test_answer_without_browser_tool_fails(self):
        ok, problems = run_evals.judge(
            self.task("nav_pricing"), "Plan B: 99", [], [{"name": "file_search", "success": True}]
        )
        self.assertFalse(ok)
        self.assertTrue(any("brak udanego narzędzia" in p for p in problems))
        self.assertTrue(any("zabronionych" in p for p in problems))

    def test_browser_tool_use_passes(self):
        ok, _ = run_evals.judge(
            self.task("nav_pricing"), "99 zł", [], [{"name": "browser_click_by_role", "success": True}]
        )
        self.assertTrue(ok)

    def test_failed_browser_tool_does_not_count(self):
        ok, _ = run_evals.judge(
            self.task("nav_pricing"), "99", [], [{"name": "browser_click_by_role", "success": False}]
        )
        self.assertFalse(ok)

    def test_api_task_requires_http_get(self):
        task = self.task("api_status")
        ok, _ = run_evals.judge(task, "76", [], [{"name": "browser_read", "success": True}])
        self.assertFalse(ok)
        ok, _ = run_evals.judge(task, "76", [], [{"name": "http_get", "success": True}])
        self.assertTrue(ok)
