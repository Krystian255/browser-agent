import unittest
from unittest.mock import patch

import benchmark_ollama


class OllamaBenchmarkTests(unittest.TestCase):

    def test_extract_metrics_converts_ollama_nanoseconds(self):
        metrics = benchmark_ollama.extract_metrics(
            {
                "message": {
                    "content": "GOTOWE",
                    "tool_calls": [
                        {"function": {"name": "browser_tabs", "arguments": {}}}
                    ],
                },
                "total_duration": 2_000_000_000,
                "load_duration": 500_000_000,
                "prompt_eval_count": 100,
                "prompt_eval_duration": 1_000_000_000,
                "eval_count": 20,
                "eval_duration": 2_000_000_000,
            },
            2100,
        )

        self.assertEqual(metrics["wall_ms"], 2100)
        self.assertEqual(metrics["total_duration_ms"], 2000)
        self.assertEqual(metrics["load_duration_ms"], 500)
        self.assertEqual(metrics["prompt_tokens_per_second"], 100)
        self.assertEqual(metrics["generation_tokens_per_second"], 10)
        self.assertEqual(metrics["tool_calls_returned"], 1)
        self.assertEqual(metrics["tool_names"], ["browser_tabs"])
        self.assertEqual(metrics["response_chars"], 6)

    def test_run_benchmark_performs_warmup_and_requested_samples(self):
        payloads = [
            {
                "message": {"content": "GOTOWE"},
                "total_duration": duration * 1_000_000,
                "load_duration": 10_000_000,
                "prompt_eval_count": 50,
                "prompt_eval_duration": 100_000_000,
                "eval_count": 5,
                "eval_duration": duration * 1_000_000,
            }
            for duration in (200, 300, 400)
        ]

        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        with patch(
            "benchmark_ollama.requests.post",
            side_effect=[FakeResponse(item) for item in payloads],
        ) as post:
            report = benchmark_ollama.run_benchmark(iterations=2)

        self.assertEqual(post.call_count, 3)
        self.assertEqual(report["iterations"], 2)
        self.assertEqual(len(report["samples"]), 2)
        self.assertEqual(report["median"]["total_duration_ms"], 350)
        request_payload = post.call_args_list[0].kwargs["json"]
        self.assertEqual(request_payload["model"], benchmark_ollama.MODEL)
        self.assertEqual(request_payload["options"]["num_ctx"], benchmark_ollama.CONTEXT_WINDOW)
        self.assertFalse(request_payload["stream"])
        self.assertFalse(request_payload["think"])
        self.assertTrue(request_payload["tools"])

    def test_all_scenarios_run_warmup_and_samples_without_executing_tools(self):
        payload = {
            "message": {
                "content": "",
                "tool_calls": [
                    {"function": {"name": "browser_tabs", "arguments": {}}}
                ],
            },
            "total_duration": 100_000_000,
            "load_duration": 1_000_000,
            "prompt_eval_count": 100,
            "prompt_eval_duration": 10_000_000,
            "eval_count": 5,
            "eval_duration": 50_000_000,
        }

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return payload

        with patch(
            "benchmark_ollama.requests.post",
            return_value=FakeResponse(),
        ) as post:
            report = benchmark_ollama.run_benchmark(
                iterations=1,
                scenario="all",
            )

        self.assertEqual(set(report["scenarios"]), {"short", "long", "tool_call"})
        self.assertEqual(post.call_count, 6)
        self.assertEqual(
            report["scenarios"]["tool_call"]["samples"][0]["tool_names"],
            ["browser_tabs"],
        )

    def test_run_benchmark_rejects_invalid_iterations_and_scenario(self):
        with self.assertRaises(ValueError):
            benchmark_ollama.run_benchmark(iterations=0)

        with self.assertRaises(ValueError):
            benchmark_ollama.run_benchmark(iterations=11)

        with self.assertRaises(ValueError):
            benchmark_ollama.run_benchmark(scenario="unknown")


if __name__ == "__main__":
    unittest.main()
