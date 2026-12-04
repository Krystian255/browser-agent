import unittest
from unittest.mock import Mock, patch

from core import agent
from core import tools


class ToolContextTests(unittest.TestCase):

    def test_validator_ignores_model_conversation_id(self):
        arguments = {
            "title": "Test",
            "description": "Opis zadania testowego",
            "plan": [
                {
                    "title": "Etap testowy",
                    "description": "Wykonaj test i potwierdź jego wynik.",
                    "status": "pending",
                }
            ],
            "conversation_id": "fake-model-id",
        }

        agent.validate_tool_call("task_create", arguments)

        self.assertNotIn("conversation_id", arguments)

    def test_execute_tool_uses_trusted_context_id(self):
        fake_function = Mock(return_value={"id": "task-123"})
        arguments = {
            "title": "Test",
            "description": "Opis",
            "plan": [],
            "conversation_id": "fake-model-id",
        }

        with patch.dict(
            tools.TOOLS["task_create"],
            {"function": fake_function},
        ):
            result = tools.execute_tool(
                "task_create",
                arguments,
                context={"conversation_id": "trusted-context-id"},
            )

        self.assertTrue(result["success"])
        self.assertEqual(arguments["conversation_id"], "fake-model-id")
        self.assertEqual(
            fake_function.call_args.kwargs["conversation_id"],
            "trusted-context-id",
        )




class ToolDefinitionSelectionTests(unittest.TestCase):
    def test_default_returns_all_tools(self):
        definitions = agent.get_tool_definitions()
        names = {item["function"]["name"] for item in definitions}
        self.assertEqual(names, set(tools.TOOLS))

    def test_selected_tools_returns_only_requested_tools(self):
        definitions = agent.get_tool_definitions(["task_get", "file_read"])
        names = {item["function"]["name"] for item in definitions}
        self.assertEqual(names, {"task_get", "file_read"})

    def test_unknown_tool_is_rejected(self):
        with self.assertRaises(ValueError):
            agent.get_tool_definitions(["unknown_tool"])

    def test_invalid_selection_type_is_rejected(self):
        with self.assertRaises(TypeError):
            agent.get_tool_definitions("task_get")




class ToolSelectorTests(unittest.TestCase):
    def test_explicit_diagnostics_request_is_narrowed(self):
        result = agent.select_tool_names("Sprawdź konfigurację agenta")
        self.assertEqual(result, {"system_info", "agent_info"})

    def test_explicit_task_list_request_is_narrowed(self):
        result = agent.select_tool_names("Pokaż moje zadania")
        self.assertEqual(result, {"task_list", "task_get", "task_events"})

    def test_diagnostics_request_with_trailing_period_is_narrowed(self):
        result = agent.select_tool_names("Sprawdź konfigurację agenta.")
        self.assertEqual(result, {"system_info", "agent_info"})

    def test_diagnostics_request_with_trailing_exclamation_is_narrowed(self):
        result = agent.select_tool_names("Sprawdź konfigurację agenta!")
        self.assertEqual(result, {"system_info", "agent_info"})

    def test_ambiguous_request_uses_full_registry(self):
        result = agent.select_tool_names("Zbuduj nową funkcję")
        self.assertIsNone(result)

    def test_request_with_history_uses_full_registry(self):
        history = [{"role": "user", "content": "wcześniej"}]
        result = agent.select_tool_names(
            "Sprawdź konfigurację agenta", history
        )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
