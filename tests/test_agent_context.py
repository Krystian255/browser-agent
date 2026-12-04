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


    def test_latest_user_request_is_retained_in_multi_turn_history(self):
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Old unrelated request"},
            {"role": "assistant", "content": "Old answer"},
            {"role": "user", "content": "Current browser task"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "call-current"}]},
            {"role": "tool", "tool_name": "browser_read", "content": json.dumps({"success": True, "result": {"text": "Current page"}})},
        ]
        context = agent.build_model_context(messages, max_history_chars=8000)
        self.assertEqual(context[1]["content"], "Current browser task")
        self.assertNotIn("Old unrelated request", json.dumps(context, ensure_ascii=False))
        self.assertEqual(context[-1]["tool_name"], "browser_read")

    def test_only_latest_screenshot_is_kept_in_model_context(self):
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Inspect this page"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "shot-1"}]},
            {"role": "tool", "tool_name": "browser_screenshot", "content": '{"success":true}'},
            {"role": "user", "content": "First screenshot", "images": ["old-image"]},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "shot-2"}]},
            {"role": "tool", "tool_name": "browser_screenshot", "content": '{"success":true}'},
            {"role": "user", "content": "Latest screenshot", "images": ["latest-image"]},
        ]
        context = agent.build_model_context(messages, max_history_chars=8000)
        image_messages = [item for item in context if item.get("images")]
        self.assertEqual(len(image_messages), 1)
        self.assertEqual(image_messages[0]["images"], ["latest-image"])
        self.assertEqual(image_messages[0]["content"], "Latest screenshot")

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
