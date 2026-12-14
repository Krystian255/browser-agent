import unittest
from unittest.mock import patch

from core import agent


def tool_call(tool_name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tool_name, "arguments": arguments}}]}


def ok(name):
    return {"tool": name, "success": True, "result": {}}


class RecoveryTests(unittest.TestCase):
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
