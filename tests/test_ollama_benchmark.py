import unittest
from unittest.mock import patch

import benchmark_ollama


class OllamaBenchmarkTests(unittest.TestCase):

    def test_extract_metrics_converts_ollama_nanoseconds(self):
        metrics = benchmark_ollama.extract_metrics(
            {
                "message": {"content": "GOTOWE", "tool_calls": []},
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
        self.assertEqual(metrics["tool_calls_returned"], 0)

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
        self.assertEqual(request_payload["options"]["num_ctx"], 8192)
        self.assertFalse(request_payload["stream"])
        self.assertFalse(request_payload["think"])
        self.assertTrue(request_payload["tools"])

    def test_run_benchmark_rejects_out_of_range_iterations(self):
        with self.assertRaises(ValueError):
            benchmark_ollama.run_benchmark(iterations=0)

        with self.assertRaises(ValueError):
            benchmark_ollama.run_benchmark(iterations=11)


if __name__ == "__main__":
    unittest.main()
