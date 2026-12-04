import unittest
from unittest.mock import patch

from core import agent


CONVERSATION_ID = "planning-test-conversation"


class AgentPlanningTests(unittest.TestCase):
    def test_detects_multi_action_browser_requests(self):
        request = (
            "Wróć do Wikipedii, wykonaj wyszukiwanie, odczytaj URL, "
            "podaj trzy pierwsze wyniki i sprawdź ich adresy."
        )
        self.assertTrue(agent.requires_task_plan(request))

    def test_keeps_single_action_requests_in_direct_mode(self):
        self.assertFalse(agent.requires_task_plan("Otwórz https://example.com"))

    def test_complex_request_can_only_create_plan_before_execution(self):
        request = (
            "Otwórz stronę, znajdź pole wyszukiwania, wpisz Home Assistant, "
            "kliknij Search, odczytaj wyniki i podaj trzy pierwsze."
        )
        planned = {
            "title": "Wyszukanie Home Assistant",
            "description": "Wykonaj wyszukiwanie i zbierz trzy wyniki.",
            "plan": [
                {"title": "Otwórz Wikipedię", "description": "Otwórz stronę.", "status": "pending"},
                {"title": "Wyszukaj frazę", "description": "Użyj pola wyszukiwania.", "status": "pending"},
                {"title": "Zweryfikuj wyniki", "description": "Odczytaj trzy wyniki.", "status": "pending"},
            ],
        }
        model_response = {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "function": {
                    "name": "task_create",
                    "arguments": planned,
                }
            }],
        }
        with patch.object(agent, "ask_ollama", return_value=model_response) as ask, patch.object(
            agent, "execute_tool", return_value={
                "success": True,
                "result": {"id": "task-123", "title": planned["title"]},
            }
        ) as execute:
            result = agent.run_agent(
                request,
                history=[],
                conversation_id=CONVERSATION_ID,
                stop_after_task_create=True,
            )

        self.assertTrue(result["success"], result)
        self.assertEqual(result["task_created"]["id"], "task-123")
        self.assertEqual(ask.call_args.args[1], ["task_create"])
        self.assertEqual(execute.call_args.args[0], "task_create")
        self.assertEqual(len(result["tools"]), 1)
        system_prompt = ask.call_args.args[0][0]["content"]
        self.assertIn("wariant awaryjny", system_prompt)
        self.assertIn("najbliższą merytoryczną część tego samego źródła", system_prompt)


if __name__ == "__main__":
    unittest.main()
