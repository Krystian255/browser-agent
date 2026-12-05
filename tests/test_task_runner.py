import tempfile
import json
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from core import memory, task_manager, task_runner


class TaskRunnerTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "runner.db"

        patcher = patch.object(memory, "DB_PATH", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

        self.conversation_id = str(uuid.uuid4())
        self.task = task_manager.create_task(
            title="Test Runnera",
            description="Test kolejki",
            conversation_id=self.conversation_id,
            plan=[
                {"title": "Etap pierwszy"},
                {"title": "Etap drugi"},
            ],
            approval_mode="manual",
        )

    def test_step_instruction_supports_bounded_source_fallbacks(self):
        instruction = task_runner._build_task_step_instruction()

        self.assertIn("najbliższej merytorycznej części tego samego źródła", instruction)
        self.assertIn("podaj tylko fakty potwierdzone", instruction)
        self.assertIn("Nie korzystaj z zewnętrznych źródeł", instruction)
        self.assertIn("task_fail_step dopiero wtedy", instruction)
        self.assertIn("użyj browser_links", instruction)
        self.assertIn("dokładne adresy URL zwrócone przez narzędzie", instruction)
        self.assertIn("Nie odtwarzaj ani nie zgaduj adresów", instruction)

    def test_browser_step_gets_a_scoped_tool_set(self):
        all_tools = {
            "task_get", "task_submit_verification", "task_fail_step",
            "browser_observe", "browser_wait_for", "browser_read", "browser_inspect",
            "browser_accessibility", "browser_links", "browser_tabs",
            "browser_fill_by_label", "browser_click_by_name", "browser_click_by_role",
            "browser_set_checkable_by_label",
            "browser_navigate", "file_read", "terminal_run",
        }
        selected = task_runner._allowed_tools_for_step(
            {
                "title": "Wpisanie frazy",
                "description": (
                    "Użyj browser_fill_by_label, aby wpisać tekst. "
                    "Nie wysyłaj formularza."
                ),
            },
            all_tools,
        )
        self.assertIn("browser_fill_by_label", selected)
        self.assertIn("browser_observe", selected)
        self.assertIn("browser_wait_for", selected)
        self.assertIn("browser_read", selected)
        self.assertIn("task_submit_verification", selected)
        self.assertNotIn("browser_click_by_name", selected)
        self.assertNotIn("browser_click_by_role", selected)
        self.assertNotIn("browser_set_checkable_by_label", selected)
        self.assertNotIn("file_read", selected)
        self.assertNotIn("terminal_run", selected)

    def test_navigation_step_gets_navigate_and_new_tab_tools(self):
        step = {
            "title": "Wyszukanie Home Assistant na Wikipedii",
            "description": (
                "Przejście na stronę polskiej Wikipedii i wykonanie "
                "wyszukiwania hasła Home Assistant."
            ),
        }
        all_tools = {
            "task_get", "task_submit_verification", "task_fail_step",
            "browser_observe", "browser_wait_for", "browser_read",
            "browser_inspect", "browser_accessibility", "browser_links",
            "browser_tabs", "browser_navigate", "browser_new_tab",
            "browser_fill_by_label",
        }
        allowed = task_runner._allowed_tools_for_step(step, all_tools)
        self.assertIn("browser_navigate", allowed)
        self.assertIn("browser_new_tab", allowed)
        self.assertIn("browser_fill_by_label", allowed)

    def test_search_bar_step_gets_form_fill_tool(self):
        step = {
            "title": "Wyszukiwanie hasła Home Assistant",
            "description": (
                "Użycie paska wyszukiwania na stronie głównej "
                "dla frazy Home Assistant i wyświetlenie wyników."
            ),
        }
        all_tools = {
            "task_get", "task_submit_verification", "task_fail_step",
            "browser_observe", "browser_wait_for", "browser_read",
            "browser_inspect", "browser_accessibility", "browser_links",
            "browser_tabs", "browser_navigate", "browser_new_tab",
            "browser_fill_by_label",
        }
        allowed = task_runner._allowed_tools_for_step(step, all_tools)
        self.assertIn("browser_fill_by_label", allowed)
        self.assertIn("browser_observe", allowed)
        self.assertNotIn("browser_click_by_role", allowed)

    def test_reading_search_results_does_not_get_form_fill_tool(self):
        step = {
            "title": "Odczytanie wyników wyszukiwania",
            "description": (
                "Wyświetlenie i odczytanie trzech pierwszych wyników "
                "wyszukiwania na stronie polskiej Wikipedii."
            ),
        }
        all_tools = {
            "task_get", "task_submit_verification", "task_fail_step",
            "browser_observe", "browser_wait_for", "browser_read",
            "browser_inspect", "browser_accessibility", "browser_links",
            "browser_tabs", "browser_navigate", "browser_new_tab",
            "browser_fill_by_label",
        }
        allowed = task_runner._allowed_tools_for_step(step, all_tools)
        self.assertNotIn("browser_fill_by_label", allowed)

    def test_new_tab_wording_gets_navigation_tools(self):
        step = {
            "title": "Otwórz nową kartę",
            "description": "Otwórz nową kartę i przejdź na stronę Wikipedii.",
        }
        all_tools = {
            "task_get", "task_submit_verification", "task_fail_step",
            "browser_observe", "browser_wait_for", "browser_read",
            "browser_inspect", "browser_accessibility", "browser_links",
            "browser_tabs", "browser_navigate", "browser_new_tab",
        }
        allowed = task_runner._allowed_tools_for_step(step, all_tools)
        self.assertIn("browser_new_tab", allowed)
        self.assertIn("browser_navigate", allowed)

    def test_click_step_cannot_execute_later_form_fill_step(self):
        all_tools = {
            "task_get", "task_submit_verification", "task_fail_step",
            "browser_observe", "browser_wait_for", "browser_read",
            "browser_accessibility", "browser_links", "browser_tabs",
            "browser_click_by_role", "browser_click_by_name",
            "browser_fill_by_label", "browser_select_by_label",
            "browser_set_checkable_by_label",
        }
        selected = task_runner._allowed_tools_for_step(
            {
                "title": "Kliknięcie linku do polskiej wersji Wikipedii",
                "description": "Użyj browser_click_by_role, aby kliknąć link Polski.",
            },
            all_tools,
        )
        self.assertIn("browser_click_by_role", selected)
        self.assertIn("browser_wait_for", selected)
        self.assertIn("task_submit_verification", selected)
        self.assertNotIn("browser_fill_by_label", selected)
        self.assertNotIn("browser_select_by_label", selected)
        self.assertNotIn("browser_set_checkable_by_label", selected)

    def test_non_browser_step_keeps_existing_tool_capabilities(self):
        all_tools = {"task_get", "task_submit_verification", "file_read", "terminal_run"}
        selected = task_runner._allowed_tools_for_step(
            {"title": "Przeanalizuj plik", "description": "Odczytaj plik i podsumuj."},
            all_tools,
        )
        self.assertEqual(selected, all_tools)

    def test_enqueue_and_claim_job(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        self.assertEqual(job["status"], "queued")

        claimed = task_runner.claim_next_job("worker-1")

        self.assertEqual(claimed["id"], job["id"])
        self.assertEqual(claimed["status"], "running")
        self.assertEqual(claimed["attempts"], 1)
        self.assertEqual(claimed["worker_id"], "worker-1")

        self.assertIsNone(task_runner.claim_next_job("worker-2"))

    def test_duplicate_enqueue_returns_existing_job(self):
        first = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )
        second = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["status"], "queued")

    def test_wrong_worker_cannot_complete_job(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )
        task_runner.claim_next_job("worker-1")

        with self.assertRaises(ValueError):
            task_runner.complete_job(
                job["id"], "worker-2", {"ok": True}
            )

        current = task_runner.get_job(
            job["id"], self.conversation_id
        )
        self.assertEqual(current["status"], "running")

    def test_correct_worker_can_complete_job(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )
        task_runner.claim_next_job("worker-1")

        completed = task_runner.complete_job(
            job["id"], "worker-1", {"verified": True}
        )

        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["result"], {"verified": True})

    def test_interrupted_job_requires_manual_review(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )
        task_runner.claim_next_job("worker-1")

        recovered = task_runner.recover_interrupted_jobs()

        self.assertEqual(recovered, [job["id"]])

        current = task_runner.get_job(
            job["id"], self.conversation_id
        )
        self.assertEqual(current["status"], "needs_review")
        self.assertIn("Wymagana ręczna weryfikacja", current["error"])

        self.assertIsNone(task_runner.claim_next_job("worker-2"))

    def test_authorized_paused_retry_can_be_claimed(self):
        job = task_runner.enqueue_job(self.task["id"], 0, self.conversation_id)
        started = task_manager.start_step(
            self.task["id"], 0, conversation_id=self.conversation_id
        )
        task_manager.recover_step(
            self.task["id"], 0, "authorize_retry",
            "Autoryzuję ponowienie testowe.",
            "Etap wymaga ponownego wykonania.",
            conversation_id=self.conversation_id,
            expected_version=started["version"],
        )
        claimed = task_runner.claim_next_job("worker-retry")
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["id"], job["id"])
        self.assertEqual(claimed["status"], "running")

    def test_paused_job_without_retry_authorization_is_not_claimed(self):
        job = task_runner.enqueue_job(self.task["id"], 0, self.conversation_id)
        task_manager.start_step(
            self.task["id"], 0, conversation_id=self.conversation_id
        )
        task_manager.recover_step(
            self.task["id"], 0, "keep_paused",
            "Pozostawiam zadanie wstrzymane.",
            conversation_id=self.conversation_id,
        )
        self.assertIsNone(task_runner.claim_next_job("worker-paused"))
        current = task_runner.get_job(job["id"], self.conversation_id)
        self.assertEqual(current["status"], "queued")

    def test_stale_job_is_not_claimed(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        with memory.connect() as db:
            row = db.execute(
                "SELECT plan FROM tasks WHERE id = ?",
                (self.task["id"],),
            ).fetchone()
            plan = json.loads(row["plan"])
            plan[0]["status"] = "completed"

            db.execute(
                "UPDATE tasks SET plan = ? WHERE id = ?",
                (json.dumps(plan), self.task["id"]),
            )
            db.commit()

        self.assertIsNone(task_runner.claim_next_job("worker-1"))

        current = task_runner.get_job(
            job["id"], self.conversation_id
        )
        self.assertEqual(current["status"], "queued")

    def test_job_is_isolated_by_conversation(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        self.assertIsNone(
            task_runner.get_job(job["id"], str(uuid.uuid4()))
        )

    def test_cannot_enqueue_non_current_step(self):
        with self.assertRaises(ValueError):
            task_runner.enqueue_job(
                self.task["id"], 1, self.conversation_id
            )


    def _prepare_rejected_job(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )
        task_runner.claim_next_job("worker-1")

        task_manager.start_step(
            self.task["id"], 0,
            conversation_id=self.conversation_id
        )
        submitted = task_manager.submit_step_for_verification(
            self.task["id"],
            0,
            summary="Etap wykonany.",
            verification_method="Kontrola testowa.",
            evidence="Dowód testowy.",
            conversation_id=self.conversation_id
        )
        rejected = task_manager.reject_step_verification(
            self.task["id"],
            0,
            rationale="Wymaga poprawy.",
            expected_version=submitted["version"],
            conversation_id=self.conversation_id
        )
        task_runner.mark_job_needs_review(
            job["id"], "worker-1", "Weryfikacja odrzucona."
        )
        return job, rejected

    def test_requeue_requires_explicit_retry_authorization(self):
        job, rejected = self._prepare_rejected_job()

        with self.assertRaises(ValueError):
            task_runner.requeue_authorized_job(
                self.task["id"], 0, self.conversation_id
            )

        current = task_runner.get_job(job["id"], self.conversation_id)
        self.assertEqual(current["status"], "needs_review")

    def test_authorized_retry_requeues_existing_job(self):
        job, rejected = self._prepare_rejected_job()

        task_manager.recover_step(
            self.task["id"],
            0,
            "authorize_retry",
            "Zatwierdzam ponowienie.",
            "Etap wymaga poprawienia.",
            conversation_id=self.conversation_id,
            expected_version=rejected["version"]
        )

        requeued = task_runner.requeue_authorized_job(
            self.task["id"], 0, self.conversation_id
        )

        self.assertEqual(requeued["id"], job["id"])
        self.assertEqual(requeued["status"], "queued")
        self.assertEqual(requeued["attempts"], 1)
        self.assertIsNone(requeued["worker_id"])
        self.assertEqual(requeued["error"], "")

    def test_retry_authorization_is_conversation_scoped(self):
        job, rejected = self._prepare_rejected_job()

        task_manager.recover_step(
            self.task["id"],
            0,
            "authorize_retry",
            "Zatwierdzam ponowienie.",
            "Etap wymaga poprawienia.",
            conversation_id=self.conversation_id,
            expected_version=rejected["version"]
        )

        with self.assertRaises(ValueError):
            task_runner.requeue_authorized_job(
                self.task["id"], 0, str(uuid.uuid4())
            )

        current = task_runner.get_job(job["id"], self.conversation_id)
        self.assertEqual(current["status"], "needs_review")

    def test_supervised_is_the_default_approval_mode(self):
        task = task_manager.create_task(
            title="Domyślny tryb",
            description="Test wartości domyślnej",
            conversation_id=self.conversation_id,
            plan=[{"title": "Etap"}],
        )
        self.assertEqual(task["approval_mode"], "supervised")

    def test_invalid_approval_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Nieprawidłowy tryb"):
            task_manager.create_task(
                title="Nieprawidłowy tryb",
                description="Test walidacji",
                conversation_id=self.conversation_id,
                plan=[{"title": "Etap"}],
                approval_mode="instant",
            )

    def test_supervised_auto_approves_clean_step_and_queues_next(self):
        task = task_manager.create_task(
            title="Automatyczne przejście",
            description="Dwa bezpieczne etapy",
            conversation_id=self.conversation_id,
            plan=[{"title": "Etap pierwszy"}, {"title": "Etap drugi"}],
            approval_mode="supervised",
        )
        task_runner.enqueue_job(task["id"], 0, self.conversation_id)

        def fake_run_agent(**kwargs):
            context = kwargs["task_context"]
            task_manager.submit_step_for_verification(
                task_id=context["task_id"],
                step_index=context["step_index"],
                summary="Etap wykonany poprawnie",
                verification_method="Weryfikacja testowa",
                evidence="Dowód z narzędzia testowego",
                conversation_id=self.conversation_id,
            )
            return {
                "success": True,
                "answer": "Etap zgłoszony.",
                "tools": [{"name": "task_submit_verification", "success": True}],
            }

        with patch("core.agent.run_agent", side_effect=fake_run_agent):
            result = task_runner.process_next_job("worker-test")

        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["result"]["auto_approved"])
        self.assertIsNotNone(result["result"]["next_job_id"])
        current = task_manager.get_task(task["id"], self.conversation_id)
        self.assertEqual(current["status"], "in_progress")
        self.assertEqual(current["current_step"], 1)
        self.assertEqual(current["plan"][0]["status"], "completed")
        queued = task_runner.get_job(result["result"]["next_job_id"], self.conversation_id)
        self.assertEqual(queued["status"], "queued")
        events = task_manager.list_task_events(task["id"], self.conversation_id)
        self.assertEqual(events[-1]["event_type"], "step_verification_approved")
        self.assertEqual(events[-1]["event_data"]["source"], "runner_auto")

    def test_supervised_keeps_step_for_manual_review_after_tool_error(self):
        task = task_manager.create_task(
            title="Weryfikacja po błędzie",
            description="Etap wymaga kontroli",
            conversation_id=self.conversation_id,
            plan=[{"title": "Etap"}],
            approval_mode="supervised",
        )
        task_runner.enqueue_job(task["id"], 0, self.conversation_id)

        def fake_run_agent(**kwargs):
            context = kwargs["task_context"]
            task_manager.submit_step_for_verification(
                task_id=context["task_id"],
                step_index=context["step_index"],
                summary="Model zgłosił wynik",
                verification_method="Weryfikacja testowa",
                evidence="Dowód zgłoszenia",
                conversation_id=self.conversation_id,
            )
            return {
                "success": False,
                "answer": "Etap zgłoszony po błędzie.",
                "tools": [
                    {"name": "browser_click_by_role", "success": False, "error": "Nie znaleziono elementu"},
                    {"name": "task_submit_verification", "success": True},
                ],
            }

        with patch("core.agent.run_agent", side_effect=fake_run_agent):
            result = task_runner.process_next_job("worker-test")

        self.assertFalse(result["result"]["auto_approved"])
        self.assertTrue(result["result"]["manual_review_required"])
        current = task_manager.get_task(task["id"], self.conversation_id)
        self.assertEqual(current["status"], "awaiting_verification")
        self.assertEqual(current["plan"][0]["status"], "awaiting_verification")

    def test_autonomous_auto_approves_verified_step(self):
        task = task_manager.create_task(
            title="Tryb autonomiczny",
            description="Automatyczne zatwierdzanie",
            conversation_id=self.conversation_id,
            plan=[{"title": "Etap"}],
            approval_mode="autonomous",
        )
        task_runner.enqueue_job(task["id"], 0, self.conversation_id)

        def fake_run_agent(**kwargs):
            context = kwargs["task_context"]
            task_manager.submit_step_for_verification(
                task_id=context["task_id"],
                step_index=context["step_index"],
                summary="Etap wykonany",
                verification_method="Weryfikacja testowa",
                evidence="Dowód",
                conversation_id=self.conversation_id,
            )
            return {
                "success": True,
                "answer": "Gotowe.",
                "tools": [{"name": "task_submit_verification", "success": True}],
            }

        with patch("core.agent.run_agent", side_effect=fake_run_agent):
            result = task_runner.process_next_job("worker-test")

        self.assertTrue(result["result"]["auto_approved"])
        current = task_manager.get_task(task["id"], self.conversation_id)
        self.assertEqual(current["status"], "completed")
        self.assertEqual(current["plan"][0]["status"], "completed")

    def test_process_next_job_requires_real_verification(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        def fake_run_agent(**kwargs):
            context = kwargs["task_context"]
            task_manager.submit_step_for_verification(
                task_id=context["task_id"],
                step_index=context["step_index"],
                summary="Etap wykonany",
                verification_method="Kontrola testowa",
                evidence="Dowód testowy",
                conversation_id=self.conversation_id,
            )
            return {
                "success": True,
                "answer": "Etap zgłoszony.",
                "tools": [
                    {
                        "name": "task_submit_verification",
                        "success": True,
                    }
                ],
            }

        with patch("core.agent.run_agent", side_effect=fake_run_agent):
            result = task_runner.process_next_job("worker-test")

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["verification"]["summary"], "Etap wykonany")

        current_task = task_manager.get_task(
            self.task["id"],
            conversation_id=self.conversation_id,
        )
        self.assertEqual(current_task["status"], "awaiting_verification")
        self.assertEqual(
            current_task["plan"][0]["status"],
            "awaiting_verification",
        )

    def test_process_next_job_without_verification_requires_review(self):
        job = task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        fake_result = {
            "success": True,
            "answer": "Gotowe.",
            "tools": [],
        }

        with patch("core.agent.run_agent", return_value=fake_result):
            result = task_runner.process_next_job("worker-test")

        self.assertEqual(result["status"], "needs_review")
        self.assertIn("oczekującego na weryfikację", result["error"])

        current_task = task_manager.get_task(
            self.task["id"],
            conversation_id=self.conversation_id,
        )
        self.assertEqual(current_task["status"], "in_progress")
        self.assertEqual(current_task["plan"][0]["status"], "in_progress")


    def test_process_next_job_accepts_verification_after_tool_error(self):
        task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        def fake_run_agent(**kwargs):
            context = kwargs["task_context"]
            task_manager.submit_step_for_verification(
                task_id=context["task_id"],
                step_index=context["step_index"],
                summary="Etap wykonany mimo błędu pomocniczego",
                verification_method="Kontrola testowa",
                evidence="Potwierdzenie zapisane w bazie",
                conversation_id=self.conversation_id,
            )
            return {
                "success": False,
                "answer": "Weryfikacja zgłoszona.",
                "tools": [
                    {
                        "name": "terminal_run",
                        "success": False,
                        "error": "Polecenie niedozwolone",
                    },
                    {
                        "name": "task_submit_verification",
                        "success": True,
                    },
                ],
            }

        with patch("core.agent.run_agent", side_effect=fake_run_agent):
            result = task_runner.process_next_job("worker-test")

        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["result"]["agent_success"])
        self.assertEqual(
            result["result"]["verification"]["summary"],
            "Etap wykonany mimo błędu pomocniczego",
        )

        current_task = task_manager.get_task(
            self.task["id"],
            conversation_id=self.conversation_id,
        )
        self.assertEqual(current_task["status"], "awaiting_verification")
        self.assertEqual(
            current_task["plan"][0]["status"],
            "awaiting_verification",
        )


    def test_process_next_job_preserves_diagnostics_on_review(self):
        task_runner.enqueue_job(
            self.task["id"], 0, self.conversation_id
        )

        fake_result = {
            "success": False,
            "answer": "Nie udało się zgłosić etapu.",
            "tools": [
                {
                    "name": "file_list",
                    "success": True,
                },
                {
                    "name": "file_search",
                    "success": False,
                    "error": "Podana ścieżka nie jest katalogiem.",
                },
            ],
        }

        with patch("core.agent.run_agent", return_value=fake_result):
            result = task_runner.process_next_job("worker-test")

        self.assertEqual(result["status"], "needs_review")
        diagnostics = result["result"]
        self.assertFalse(diagnostics["agent_success"])
        self.assertFalse(diagnostics["verification_call_succeeded"])
        self.assertEqual(
            [item["name"] for item in diagnostics["tool_calls"]],
            ["file_list", "file_search"],
        )
        self.assertEqual(
            diagnostics["tool_calls"][1]["error"],
            "Podana ścieżka nie jest katalogiem.",
        )


if __name__ == "__main__":
    unittest.main()
