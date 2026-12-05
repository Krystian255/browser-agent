import unittest
from unittest.mock import patch

from core import agent


CONVERSATION_ID = "30ff6ea8-f2ab-48a2-8a6d-a45fb419931d"


def tool_call(name, arguments):
    return {
        "function": {
            "name": name,
            "arguments": arguments
        }
    }


def model_message(tool_calls=None, content=""):
    return {
        "role": "assistant",
        "content": content,
        "tool_calls": tool_calls or []
    }


class AgentErrorTrackingTests(unittest.TestCase):

    def run_with_model(self, model_responses, tool_results):
        with patch.object(
            agent,
            "ask_ollama",
            side_effect=model_responses
        ), patch.object(
            agent,
            "execute_tool",
            side_effect=tool_results
        ):
            return agent.run_agent(
                "Wykonaj test",
                conversation_id=CONVERSATION_ID
            )

    def test_error_for_one_path_is_not_cleared_by_success_on_another(self):
        result = self.run_with_model(
            [
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-A.txt"})
                ]),
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-B.txt"})
                ]),
                model_message(content="Gotowe.")
            ],
            [
                RuntimeError("Nie można odczytać pliku A."),
                {
                    "tool": "file_read",
                    "success": True,
                    "result": "Zawartość pliku B"
                }
            ]
        )

        self.assertFalse(result["success"])
        self.assertIn("Nie można odczytać pliku A.", result["answer"])
        self.assertEqual(len(result["tools"]), 2)

    def test_identical_action_error_then_success_resolves_error(self):
        result = self.run_with_model(
            [
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-A.txt"})
                ]),
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-A.txt"})
                ]),
                model_message(content="Plik odczytany.")
            ],
            [
                RuntimeError("Chwilowy błąd odczytu."),
                {
                    "tool": "file_read",
                    "success": True,
                    "result": "Zawartość pliku A"
                }
            ]
        )

        self.assertTrue(result["success"])
        self.assertEqual(len(result["tools"]), 2)
        self.assertFalse(result["tools"][0]["success"])
        self.assertTrue(result["tools"][1]["success"])

    def test_two_different_errors_of_same_tool_remain_visible(self):
        result = self.run_with_model(
            [
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-A.txt"})
                ]),
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-B.txt"})
                ]),
                model_message(content="Nie udało się odczytać plików.")
            ],
            [
                RuntimeError("Błąd pliku A."),
                RuntimeError("Błąd pliku B.")
            ]
        )

        self.assertFalse(result["success"])
        self.assertIn("Błąd pliku A.", result["answer"])
        self.assertIn("Błąd pliku B.", result["answer"])

    def test_all_successful_calls_return_success(self):
        result = self.run_with_model(
            [
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-A.txt"})
                ]),
                model_message(content="Odczyt zakończony.")
            ],
            [
                {
                    "tool": "file_read",
                    "success": True,
                    "result": "Zawartość pliku A"
                }
            ]
        )

        self.assertTrue(result["success"])
        self.assertEqual(len(result["tools"]), 1)
        self.assertTrue(result["tools"][0]["success"])


    def test_repeated_failure_of_same_action_keeps_both_errors(self):
        result = self.run_with_model(
            [
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-A.txt"})
                ]),
                model_message([
                    tool_call("file_read", {"path": "/tmp/plik-A.txt"})
                ]),
                model_message(content="Nie udało się odczytać pliku.")
            ],
            [
                RuntimeError("Pierwsza próba nieudana."),
                RuntimeError("Druga próba nieudana.")
            ]
        )

        self.assertFalse(result["success"])
        self.assertIn("Pierwsza próba nieudana.", result["answer"])
        self.assertIn("Druga próba nieudana.", result["answer"])

    def test_tool_call_limit_returns_failure(self):
        with patch.object(agent, "MAX_TOTAL_TOOL_CALLS", 0), patch.object(
            agent,
            "ask_ollama",
            side_effect=[
                model_message([
                    tool_call("system_info", {})
                ]),
                model_message(content="Gotowe.")
            ]
        ):
            result = agent.run_agent(
                "Wykonaj test",
                conversation_id=CONVERSATION_ID
            )

        self.assertFalse(result["success"])
        self.assertIn("maksymalny limit 30 wywołań", result["answer"])
        self.assertEqual(len(result["tools"]), 1)
        self.assertFalse(result["tools"][0]["success"])



    def test_missing_required_browser_argument_is_resolved_after_corrected_call(self):
        with patch.object(
            agent,
            "ask_ollama",
            side_effect=[
                model_message([tool_call("browser_new_tab", {})]),
                model_message([tool_call("browser_new_tab", {"url": "https://www.wikipedia.org"})]),
                model_message(content="Wikipedia została otwarta.")
            ]
        ), patch.object(
            agent,
            "execute_tool",
            return_value={"success": True, "result": {"title": "Wikipedia"}}
        ) as execute:
            result = agent.run_agent(
                "Otwórz nową kartę i przejdź na https://www.wikipedia.org.",
                conversation_id=CONVERSATION_ID
            )

        self.assertTrue(result["success"])
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(len(result["tools"]), 2)
        self.assertFalse(result["tools"][0]["success"])
        self.assertTrue(result["tools"][1]["success"])
        self.assertNotIn("Nie mogę potwierdzić pełnego wykonania", result["answer"])

    def test_new_task_plan_defaults_missing_step_status_to_pending(self):
        plan = [
            {
                "title": "Otwórz Wikipedię",
                "description": "Otwórz stronę i potwierdź tytuł."
            },
            {
                "title": "Odczytaj wyniki",
                "description": "Odczytaj tytuły i adresy z listy linków."
            }
        ]

        self.assertTrue(
            agent._validate_new_task_plan(
                "Analiza Wikipedii",
                "Wyszukaj i przeanalizuj artykuł.",
                plan
            ) is None
        )
        self.assertNotIn("status", plan[0])

    def test_new_task_plan_rejects_non_pending_explicit_status(self):
        with self.assertRaisesRegex(ValueError, "status pending"):
            agent._validate_new_task_plan(
                "Analiza Wikipedii",
                "Wyszukaj i przeanalizuj artykuł.",
                [{
                    "title": "Etap",
                    "description": "Wykonaj czynność.",
                    "status": "completed"
                }]
            )

    def test_task_step_retries_finalization_without_repeating_browser_actions(self):
        responses = [
            model_message([tool_call("browser_new_tab", {"url": "https://pl.wikipedia.org/"} )]),
            model_message([tool_call("browser_read", {})]),
            model_message([tool_call("browser_observe", {})]),
            model_message(content="Strona została otwarta i rozpoznana."),
            model_message([
                tool_call("task_submit_verification", {
                    "task_id": "task-123",
                    "step_index": 0,
                    "summary": "Strona Wikipedii została otwarta i rozpoznana.",
                    "verification_method": "Sprawdzenie wyników browser_new_tab, browser_read i browser_observe.",
                    "evidence": "Wszystkie trzy narzędzia zwróciły success=true."
                })
            ]),
            model_message(content="Etap zgłoszony do weryfikacji.")
        ]

        with patch.object(agent, "ask_ollama", side_effect=responses) as ask, patch.object(
            agent,
            "execute_tool",
            return_value={"success": True, "result": {"status": "awaiting_verification"}}
        ) as execute:
            result = agent.run_agent(
                "Wykonaj wskazany etap.",
                conversation_id=CONVERSATION_ID,
                execution_mode="task_step",
                task_context={
                    "task_id": "task-123",
                    "task_title": "Test",
                    "task_description": "Test przepływu",
                    "step_index": 0,
                    "step_count": 1,
                    "title": "Otwarcie strony",
                    "description": "Otwórz i rozpoznaj stronę."
                },
                allowed_tool_names={
                    "task_get",
                    "task_submit_verification",
                    "task_fail_step",
                    "browser_new_tab",
                    "browser_read",
                    "browser_observe"
                }
            )

        self.assertTrue(result["success"])
        self.assertEqual(ask.call_count, 6)
        self.assertEqual(execute.call_count, 4)
        self.assertEqual(
            [item["name"] for item in result["tools"]],
            [
                "browser_new_tab",
                "browser_read",
                "browser_observe",
                "task_submit_verification"
            ]
        )
        self.assertTrue(all(item["success"] for item in result["tools"]))



    def test_browser_site_search_prefers_browser_over_web_search(self):
        self.assertIn("wyszukanie czegoś wewnątrz niej", agent.SYSTEM_PROMPT)
        self.assertIn("Nie wywołuj web_search równolegle", agent.SYSTEM_PROMPT)

if __name__ == "__main__":
    unittest.main()
