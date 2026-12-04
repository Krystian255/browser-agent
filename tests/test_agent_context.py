import json
import unittest
from unittest.mock import patch

from core import agent


class AgentContextTests(unittest.TestCase):
    def test_context_has_strict_budget_when_history_is_one_large_turn(self):
        messages = [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "Open a page and inspect it"},
        ]
        for index in range(8):
            messages.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": f"call-{index}", "function": {"name": "browser_observe", "arguments": {}}}],
            })
            messages.append({
                "role": "tool",
                "tool_name": "browser_observe",
                "content": json.dumps({
                    "success": True,
                    "result": {
                        "text": "page text " * 4000,
                        "controls": [{"name": f"control-{n}"} for n in range(200)],
                        "links": [{"text": f"link-{n}"} for n in range(200)],
                    },
                }),
            })

        context = agent.build_model_context(messages, max_history_chars=8000)
        history = context[1:]
        history_chars = sum(
            len(json.dumps(item, ensure_ascii=False, default=str))
            for item in history
        )

        self.assertLessEqual(history_chars, 8000)
        self.assertEqual(history[0]["content"], "Open a page and inspect it")
        self.assertTrue(any(item.get("tool_name") == "browser_observe" for item in history))
        for index, item in enumerate(history):
            if item.get("role") == "tool":
                self.assertGreater(index, 0)
                self.assertEqual(history[index - 1].get("role"), "assistant")
                self.assertTrue(history[index - 1].get("tool_calls"))

    def test_context_compacts_browser_results_without_mutating_full_history(self):
        original_content = json.dumps({
            "success": True,
            "result": {
                "title": "Wikipedia",
                "text": "x" * 20000,
                "controls": [{"name": f"control-{n}"} for n in range(100)],
                "counts": {"controls": 100},
            },
        })
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Inspect Wikipedia"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
            {"role": "tool", "tool_name": "browser_observe", "content": original_content},
        ]

        context = agent.build_model_context(messages, max_history_chars=8000)
        compacted = json.loads(context[-1]["content"])

        self.assertLess(len(context[-1]["content"]), len(original_content))
        self.assertEqual(compacted["result"]["title"], "Wikipedia")
        self.assertEqual(compacted["result"]["counts"]["controls"], 100)
        self.assertEqual(len(messages[-1]["content"]), len(original_content))

    def test_ollama_request_uses_per_call_output_limit(self):
        class Response:
            ok = True
            content = b"{}"

            def json(self):
                return {"message": {"role": "assistant", "content": "OK"}}

        with patch.object(agent.requests, "post", return_value=Response()) as post:
            agent.ask_ollama(
                [{"role": "user", "content": "test"}],
                {"browser_observe"},
                max_tokens=384,
            )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["options"]["num_ctx"], 8192)
        self.assertEqual(payload["options"]["num_predict"], 384)


if __name__ == "__main__":
    unittest.main()
