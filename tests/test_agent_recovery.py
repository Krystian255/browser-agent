import unittest
from unittest.mock import patch

from core import agent


def tool_call(tool_name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tool_name, "arguments": arguments}}]}


def ok(name):
    return {"tool": name, "success": True, "result": {}}


class RunHarness:
    def run_with(self, responses, tool_results):
        executed = []

        def fake_execute(name, arguments=None, context=None):
            executed.append(name)
            outcome = tool_results[len(executed) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with patch.object(agent, "ask_ollama", side_effect=responses), patch.object(
            agent, "execute_tool", side_effect=fake_execute
        ), patch.object(agent, "validate_tool_call", return_value=True), patch.object(
            agent, "_log_performance"
        ):
            return agent.run_agent("test", history=[], conversation_id="c1")


class RecoveryTests(RunHarness, unittest.TestCase):
    def test_failed_click_by_name_is_forgiven_after_click_by_role_succeeds(self):
        result = self.run_with(
            [
                tool_call("browser_click_by_name", name="Cennik"),
                tool_call("browser_click_by_role", role="link", name="Cennik"),
                {"role": "assistant", "content": "Plan B kosztuje 99 zł"},
            ],
            [ValueError("nie jednoznaczny"), ok("browser_click_by_role")],
        )
        self.assertTrue(result["success"])
        self.assertNotIn("Nie mogę potwierdzić", result["answer"])

    def test_unrelated_tool_success_does_not_hide_error(self):
        result = self.run_with(
            [
                tool_call("browser_click_by_role", role="link", name="X"),
                tool_call("browser_read"),
                {"role": "assistant", "content": "gotowe"},
            ],
            [ValueError("nie ma"), ok("browser_read")],
        )
        self.assertFalse(result["success"])
        self.assertIn("Nie mogę potwierdzić", result["answer"])

    def test_empty_final_answer_triggers_one_summary_retry(self):
        result = self.run_with(
            [
                tool_call("browser_read"),
                {"role": "assistant", "content": ""},
                {"role": "assistant", "content": "Adres: biuro@example.test"},
            ],
            [ok("browser_read")],
        )
        self.assertEqual(result["answer"], "Adres: biuro@example.test")

    def test_click_by_name_hidden_from_default_chat_tools(self):
        self.assertNotIn("browser_click_by_name", agent.default_chat_tool_names())
        self.assertIn("browser_click_by_role", agent.default_chat_tool_names())


if __name__ == "__main__":
    unittest.main()


class IntentAndRoutingTests(RunHarness, unittest.TestCase):
    def test_intent_detector(self):
        self.assertTrue(agent.looks_like_unfinished_intent("Widzę linki. Muszę kliknąć w Kontakt."))
        self.assertTrue(agent.looks_like_unfinished_intent("Przeklikam się po stronie i znajdę opcję."))
        self.assertFalse(agent.looks_like_unfinished_intent("Adres e-mail to biuro@example.test"))
        self.assertFalse(agent.looks_like_unfinished_intent(""))

    def test_unfinished_intent_is_nudged_to_use_a_tool(self):
        result = self.run_with(
            [
                {"role": "assistant", "content": "Muszę kliknąć w link do Kontaktu."},
                tool_call("browser_read"),
                {"role": "assistant", "content": "Adres: biuro@example.test"},
            ],
            [ok("browser_read")],
        )
        self.assertEqual(result["answer"], "Adres: biuro@example.test")

    def test_intent_nudge_is_limited(self):
        result = self.run_with(
            [{"role": "assistant", "content": "Muszę kliknąć."}] * 3,
            [],
        )
        self.assertEqual(result["answer"], "Muszę kliknąć.")

    def test_url_in_request_hides_file_and_terminal_tools(self):
        captured = {}

        def fake_ask(messages, tool_names=None, max_tokens=1024):
            captured["tools"] = set(tool_names)
            return {"role": "assistant", "content": "ok"}

        with patch.object(agent, "ask_ollama", side_effect=fake_ask), patch.object(agent, "_log_performance"):
            agent.run_agent("Wejdź na http://127.0.0.1:1/ i podaj tytuł", history=[], conversation_id="c1")
        self.assertIn("browser_observe", captured["tools"])
        self.assertFalse(any(n.startswith(("file_", "terminal_")) for n in captured["tools"]))

        with patch.object(agent, "ask_ollama", side_effect=fake_ask), patch.object(agent, "_log_performance"):
            agent.run_agent("Pokaż strukturę projektu", history=[], conversation_id="c1")
        self.assertIn("file_list", captured["tools"])
