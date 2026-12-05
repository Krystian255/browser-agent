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


    def test_retries_when_model_writes_plan_instead_of_calling_task_create(self):
        request = (
            "Otwórz stronę, znajdź pole wyszukiwania, wpisz Home Assistant, "
            "kliknij Search, odczytaj wyniki i podaj trzy pierwsze."
        )
        planned = {
            "title": "Wyszukanie Home Assistant",
            "description": "Wykonaj wyszukiwanie i zbierz trzy wyniki.",
            "plan": [
                {"title": "Otwórz Wikipedię", "description": "Otwórz stronę i potwierdź jej załadowanie."},
                {"title": "Wyszukaj frazę", "description": "Wpisz Home Assistant w polu wyszukiwania."},
                {"title": "Odczytaj wyniki", "description": "Zbierz trzy pierwsze wyniki i ich adresy."},
            ],
        }
        text_only_response = {
            "role": "assistant",
            "content": "Plan: otwarcie strony, wyszukanie frazy i odczyt wyników.",
        }
        tool_response = {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "function": {
                    "name": "task_create",
                    "arguments": planned,
                }
            }],
        }
        with patch.object(
            agent, "ask_ollama", side_effect=[text_only_response, tool_response]
        ) as ask, patch.object(
            agent, "execute_tool", return_value={
                "success": True,
                "result": {
                    "id": "task-retried",
                    "title": planned["title"],
                    "current_step": 0,
                },
            }
        ) as execute:
            result = agent.run_agent(
                request,
                history=[],
                conversation_id=CONVERSATION_ID,
                stop_after_task_create=True,
            )

        self.assertTrue(result["success"], result)
        self.assertEqual(result["task_created"]["id"], "task-retried")
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(ask.call_args_list[0].args[1], ["task_create"])
        self.assertEqual(ask.call_args_list[1].args[1], ["task_create"])
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(execute.call_args.args[0], "task_create")

    def test_does_not_execute_other_tools_while_retrying_task_plan_creation(self):
        request = (
            "Otwórz stronę, znajdź pole wyszukiwania, wpisz Home Assistant, "
            "kliknij Search, odczytaj wyniki i podaj trzy pierwsze."
        )
        responses = [
            {"role": "assistant", "content": "Plan w tekście."},
            {"role": "assistant", "content": "Nadal opisuję plan."},
            {"role": "assistant", "content": "Nie udało się."},
        ]
        with patch.object(agent, "ask_ollama", side_effect=responses) as ask, patch.object(
            agent, "execute_tool"
        ) as execute:
            result = agent.run_agent(
                request,
                history=[],
                conversation_id=CONVERSATION_ID,
                stop_after_task_create=True,
            )

        self.assertFalse(result["success"])
        self.assertIn("nie udało się utworzyć wymaganego planu", result["answer"])
        self.assertEqual(ask.call_count, 3)
        self.assertTrue(all(call.args[1] == ["task_create"] for call in ask.call_args_list))
        execute.assert_not_called()

if __name__ == "__main__":
    unittest.main()
