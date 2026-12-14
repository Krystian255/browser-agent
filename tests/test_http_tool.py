import os
import unittest
from unittest.mock import MagicMock, patch

from core import http_tool
from core.config import http_settings, load_config


def settings(hosts=("ha.local:8123",), auth=None):
    return {"allowed_hosts": set(hosts), "auth": auth or {}}


def fake_response(body=b'{"state": "on"}', status=200, headers=None):
    response = MagicMock()
    response.status_code = status
    response.encoding = "utf-8"
    response.headers = headers or {"Content-Type": "application/json"}
    response.raw.read.return_value = body
    return response


class HttpToolTests(unittest.TestCase):
    def test_empty_allowlist_is_refused(self):
        with self.assertRaises(PermissionError):
            http_tool.http_get("http://ha.local:8123/api/", settings=settings(hosts=()))

    def test_host_not_on_allowlist_is_refused(self):
        with patch.object(http_tool.requests, "get") as get:
            with self.assertRaises(PermissionError):
                http_tool.http_get("http://evil.example/api", settings=settings())
        get.assert_not_called()

    def test_host_needs_matching_port_when_listed_with_port(self):
        with self.assertRaises(PermissionError):
            http_tool.http_get("http://ha.local:9999/api", settings=settings())

    def test_rejects_credentials_in_url_and_other_schemes(self):
        for url in ("http://user:pw@ha.local:8123/", "file:///etc/passwd", "ftp://ha.local:8123/"):
            with self.assertRaises(ValueError):
                http_tool.http_get(url, settings=settings())

    def test_returns_json_and_never_follows_redirects(self):
        with patch.object(http_tool.requests, "get", return_value=fake_response()) as get:
            result = http_tool.http_get("http://ha.local:8123/api/states/x", settings=settings())
        self.assertEqual(result["json"], {"state": "on"})
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertFalse(result["truncated"])

    def test_redirect_target_is_reported_not_followed(self):
        response = fake_response(b"", 302, {"Location": "http://other/"})
        with patch.object(http_tool.requests, "get", return_value=response):
            result = http_tool.http_get("http://ha.local:8123/x", settings=settings())
        self.assertEqual(result["redirect_to"], "http://other/")

    def test_bearer_token_comes_from_env_and_is_not_in_result(self):
        cfg = settings(auth={"ha.local:8123": "TEST_HA_TOKEN"})
        with patch.dict(os.environ, {"TEST_HA_TOKEN": "secret123"}):
            with patch.object(http_tool.requests, "get", return_value=fake_response()) as get:
                result = http_tool.http_get("http://ha.local:8123/api/", settings=cfg)
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer secret123")
        self.assertNotIn("secret123", str(result))

    def test_missing_token_env_is_an_error(self):
        cfg = settings(auth={"ha.local:8123": "TEST_MISSING_TOKEN"})
        os.environ.pop("TEST_MISSING_TOKEN", None)
        with self.assertRaises(PermissionError):
            http_tool.http_get("http://ha.local:8123/api/", settings=cfg)

    def test_large_body_is_truncated(self):
        big = b"x" * (http_tool.MAX_BYTES + 10)
        with patch.object(http_tool.requests, "get", return_value=fake_response(big, headers={})):
            result = http_tool.http_get("http://ha.local:8123/big", settings=settings())
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["text"]), http_tool.MAX_TEXT)


class ConfigTests(unittest.TestCase):
    def test_missing_file_gives_empty_config(self):
        from pathlib import Path
        self.assertEqual(load_config(Path("/nonexistent/config.toml")), {})

    def test_http_settings_parse_hosts_and_auth_and_env(self):
        config = {"http": {"allowed_hosts": ["HA.local:8123"], "auth": {"HA.local:8123": {"token_env": "T"}}}}
        with patch.dict(os.environ, {"BROWSER_AGENT_HTTP_ALLOWED_HOSTS": "10.0.0.5, "}):
            parsed = http_settings(config)
        self.assertEqual(parsed["allowed_hosts"], {"ha.local:8123", "10.0.0.5"})
        self.assertEqual(parsed["auth"], {"ha.local:8123": "T"})


if __name__ == "__main__":
    unittest.main()
