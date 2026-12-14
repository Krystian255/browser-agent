import unittest

import app as app_module
from core.browser_runtime import is_risky_action


class HostOriginTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    def test_local_host_is_allowed(self):
        response = self.client.get("/", headers={"Host": "127.0.0.1:5001"})
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/", headers={"Host": "localhost:5001"})
        self.assertEqual(response.status_code, 200)

    def test_foreign_host_is_rejected(self):
        response = self.client.get("/", headers={"Host": "evil.example:5001"})
        self.assertEqual(response.status_code, 403)

    def test_foreign_origin_is_rejected(self):
        response = self.client.post(
            "/api/chat",
            json={"message": "x", "conversation_id": "y"},
            headers={"Host": "127.0.0.1:5001", "Origin": "https://evil.example"},
        )
        self.assertEqual(response.status_code, 403)

    def test_local_origin_passes_the_guard(self):
        response = self.client.post(
            "/api/chat",
            json={"message": "", "conversation_id": "y"},
            headers={"Host": "127.0.0.1:5001", "Origin": "http://127.0.0.1:5001"},
        )
        self.assertEqual(response.status_code, 400)  # walidacja wiadomości, nie guard


class RiskyActionTests(unittest.TestCase):
    def test_state_changing_labels_are_blocked(self):
        for label in ("Save", "Zapisz", "Apply", "Zastosuj", "Restart", "Wyłącz", "Install"):
            self.assertTrue(is_risky_action(label), label)

    def test_search_and_navigation_labels_are_allowed(self):
        for label in ("Search", "Szukaj", "Dashboard", "Next", "Login"):
            self.assertFalse(is_risky_action(label), label)


if __name__ == "__main__":
    unittest.main()
