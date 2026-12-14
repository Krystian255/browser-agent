import asyncio
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import yaml

from core import ha_analysis, homeassistant
from core.homeassistant import HAClient, HomeAssistantError, collect_inventory

STATES = [
    {"entity_id": "light.salon", "state": "on", "attributes": {"friendly_name": "Salon"}},
    {"entity_id": "light.kuchnia", "state": "off", "attributes": {"friendly_name": "Kuchnia"}},
    {"entity_id": "sensor.pv_power", "state": "3200", "attributes": {"friendly_name": "PV moc", "unit_of_measurement": "W", "device_class": "power"}},
    {"entity_id": "sensor.pv_energy", "state": "10", "attributes": {"friendly_name": "PV energia", "unit_of_measurement": "kWh", "device_class": "energy"}},
    {"entity_id": "sensor.bateria_magazyn", "state": "70", "attributes": {"friendly_name": "Bateria magazyn", "unit_of_measurement": "%", "device_class": "battery"}},
    {"entity_id": "switch.stary", "state": "unavailable", "attributes": {"friendly_name": "Stary"}},
    {"entity_id": "sensor.ukryty", "state": "1", "attributes": {"friendly_name": "Ukryty"}},
]
REGISTRY = {
    "config/entity_registry/list": [
        {"entity_id": "light.salon", "area_id": "salon"},
        {"entity_id": "light.kuchnia", "device_id": "d1"},
        {"entity_id": "sensor.ukryty", "hidden_by": "user"},
    ],
    "config/device_registry/list": [{"id": "d1", "area_id": "kuchnia"}],
    "config/area_registry/list": [{"area_id": "salon", "name": "Salon"}, {"area_id": "kuchnia", "name": "Kuchnia"}],
    "lovelace/dashboards/list": [{"url_path": "dom", "title": "Dom"}],
    "lovelace/config": {"views": [{"cards": [{"type": "entities", "entities": ["light.salon", {"entity": "sensor.pv_power"}]}]}]},
}


class FakeWS:
    def __init__(self, fail=None):
        self.queue = [json.dumps({"type": "auth_required"})]
        self.sent = []
        self.fail = fail or {}

    def send(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg)
        if msg["type"] == "auth":
            ok = msg["access_token"] == "tok"
            self.queue.append(json.dumps({"type": "auth_ok" if ok else "auth_invalid"}))
            return
        cmd = msg["type"]
        if cmd in self.fail:
            self.queue.append(json.dumps({"id": msg["id"], "type": "result", "success": False,
                                          "error": {"code": "config_not_found", "message": "x"}}))
        else:
            self.queue.append(json.dumps({"id": msg["id"], "type": "result", "success": True, "result": REGISTRY[cmd]}))

    def recv(self):
        return self.queue.pop(0)

    def close(self):
        pass


class Sessions(list):
    @property
    def sent(self):
        return [m for ws in self for m in ws.sent]


def make_client(fail=None, token="tok"):
    sessions = Sessions()

    def factory(url, timeout):
        ws = FakeWS(fail)
        sessions.append(ws)
        return ws

    return HAClient("http://ha.local:8123", token, ws_factory=factory), sessions


class ClientTests(unittest.TestCase):
    def test_rejects_bad_url_and_missing_token(self):
        with self.assertRaises(HomeAssistantError):
            HAClient("ftp://x", "t")
        with self.assertRaises(HomeAssistantError):
            HAClient("http://user:pw@x", "t")
        with self.assertRaises(HomeAssistantError):
            HAClient("http://x", "")

    def test_rejects_non_readonly_command(self):
        client, ws = make_client()
        with self.assertRaises(HomeAssistantError):
            client.run_commands([("lovelace/config/save", {})])
        with self.assertRaises(HomeAssistantError):
            client.run_commands([("call_service", {})])
        self.assertEqual(ws.sent, [])

    def test_bad_token_rejected(self):
        client, _ = make_client(token="zly")
        with self.assertRaises(HomeAssistantError) as ctx:
            client.run_commands([("config/area_registry/list", {})])
        self.assertNotIn("zly", str(ctx.exception))

    def test_failed_command_is_reported_not_raised(self):
        client, _ = make_client(fail={"lovelace/config"})
        results = client.run_commands([("lovelace/config", {}), ("config/area_registry/list", {})])
        self.assertFalse(results[0]["ok"])
        self.assertTrue(results[1]["ok"])

    def test_from_settings_requires_env_token(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HomeAssistantError):
                HAClient.from_settings({"url": "http://x", "token_env": "HA_TOKEN"})
            with self.assertRaises(HomeAssistantError):
                HAClient.from_settings({"url": "", "token_env": "HA_TOKEN"})


class InventoryTests(unittest.TestCase):
    def inventory(self, fail=None):
        client, _ = make_client(fail)
        with mock.patch.object(HAClient, "states", return_value=STATES):
            return collect_inventory(client)

    def test_collects_everything(self):
        inv = self.inventory()
        self.assertEqual(len(inv["states"]), len(STATES))
        self.assertEqual(inv["dashboards"][0]["url_path"], "dom")
        self.assertIsNotNone(inv["dashboards"][0]["config"])
        self.assertEqual(inv["warnings"], [])

    def test_missing_default_dashboard_becomes_warning(self):
        inv = self.inventory(fail={"lovelace/config"})
        self.assertIsNone(inv["default_dashboard"])
        self.assertTrue(inv["warnings"])
        self.assertTrue(ha_analysis.overview(inv)["warnings"])


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        client, _ = make_client()
        with mock.patch.object(HAClient, "states", return_value=STATES):
            self.inv = collect_inventory(client)

    def test_area_resolution_via_device(self):
        entities = {e["id"]: e for e in ha_analysis.build_entities(self.inv)}
        self.assertEqual(entities["light.salon"]["area"], "Salon")
        self.assertEqual(entities["light.kuchnia"]["area"], "Kuchnia")

    def test_overview_content(self):
        ov = ha_analysis.overview(self.inv)
        self.assertEqual(ov["active_entities"], 6)  # ukryty wyłączony
        self.assertEqual(ov["unavailable"]["examples"], ["switch.stary"])
        self.assertIn("Kuchnia", ov["unused_on_dashboards"]["examples"])
        self.assertNotIn("Salon", ov["unused_on_dashboards"]["examples"])
        self.assertEqual(ov["energy_candidates"]["power"], ["sensor.pv_power"])
        self.assertEqual(ov["energy_candidates"]["battery_soc"], ["sensor.bateria_magazyn"])

    def test_overview_fits_context_budget(self):
        states = [{"entity_id": f"light.l{i}", "state": "on", "attributes": {"friendly_name": f"Bardzo długa nazwa światła numer {i}"}} for i in range(400)]
        states += [{"entity_id": f"sensor.s{i}", "state": "1", "attributes": {"unit_of_measurement": "W"}} for i in range(100)]
        inv = {"states": states, "entity_registry": [], "area_registry": [], "device_registry": [], "dashboards": []}
        text = json.dumps(ha_analysis.overview(inv), ensure_ascii=False)
        self.assertLessEqual(len(text), 4200)

    def test_draft_is_valid_yaml_with_known_entities(self):
        config = ha_analysis.build_draft(self.inv)
        titles = [v["title"] for v in config["views"]]
        self.assertEqual(titles[0], "Przegląd")
        self.assertIn("Energia", titles)
        self.assertIn("Diagnostyka", titles)
        known = {s["entity_id"] for s in STATES}
        refs = set()
        ha_analysis._walk_entity_refs(config, known, refs)
        text = yaml.safe_dump(config, allow_unicode=True)
        for ref in refs:
            self.assertIn(ref, known)
        self.assertNotIn("sensor.ukryty", text)
        self.assertIn("sensor.pv_power", text)
        paths = [v["path"] for v in config["views"]]
        self.assertEqual(len(paths), len(set(paths)))

    def test_save_draft_writes_yaml(self):
        config = ha_analysis.build_draft(self.inv)
        with tempfile.TemporaryDirectory() as tmp:
            path = ha_analysis.save_draft(config, Path(tmp))
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["views"][0]["title"], "Przegląd")

    def test_slugify(self):
        self.assertEqual(ha_analysis.slugify("Łazienka górna"), "lazienka-gorna")


def _st(eid, state="1", **attrs):
    return {"entity_id": eid, "state": state, "attributes": attrs}


class RealWorldHeuristicsTests(unittest.TestCase):
    """Przypadki z prawdziwej instalacji (telefony, prognozy PV, odkurzacz, falownik)."""

    def setUp(self):
        states = [
            _st("sensor.iphone_ola_battery_level", "80", friendly_name="iPhone Battery Level", unit_of_measurement="%", device_class="battery"),
            _st("sensor.l40s_pro_ultra_battery_level", "90", friendly_name="L40s Battery Level", unit_of_measurement="%", device_class="battery"),
            _st("vacuum.l40s_pro_ultra", "docked", friendly_name="L40s"),
            _st("sensor.solis_remaining_battery_capacity", "64", friendly_name="Solis Remaining Battery Capacity", unit_of_measurement="%"),
            _st("sensor.solis_battery_state_of_health", "99", friendly_name="Solis SOH", unit_of_measurement="%"),
            _st("sensor.solis_force_charge_soc", "90", friendly_name="Force charge SOC", unit_of_measurement="%"),
            _st("sensor.solis_ac_power", "2500", friendly_name="Solis AC power", unit_of_measurement="W", device_class="power"),
            _st("sensor.solcast_pv_forecast_aktualna_moc", "1000", friendly_name="Solcast aktualna moc", unit_of_measurement="W", device_class="power"),
            _st("sensor.energy_next_hour", "1", friendly_name="Energy next hour", unit_of_measurement="kWh", device_class="energy"),
            _st("sensor.iphone_ola_steps", "unavailable", friendly_name="Steps"),
            _st("sensor.esp_test", "unavailable", friendly_name="ESP test"),
            _st("switch.k1", "off", friendly_name="K1"), _st("switch.k2", "off", friendly_name="K2"),
            _st("sensor.k3", "1", friendly_name="K3"),
        ]
        reg = [{"entity_id": f"{e}", "device_id": "dev"} for e in ("switch.k1", "switch.k2", "sensor.k3")]
        self.inv = {"states": states, "entity_registry": reg, "area_registry": [],
                    "device_registry": [{"id": "dev", "name": "Kamera garaż"}], "dashboards": []}

    @classmethod
    def inv_for_tests(cls):
        case = cls()
        case.setUp()
        return case.inv

    def test_soc_ignores_phone_vacuum_and_settings(self):
        soc = [e["id"] for e in ha_analysis.classify_energy(ha_analysis.build_entities(self.inv))["soc"]]
        self.assertEqual(soc, ["sensor.solis_remaining_battery_capacity"])

    def test_forecast_separated_from_actual_power(self):
        en = ha_analysis.classify_energy(ha_analysis.build_entities(self.inv))
        self.assertEqual([e["id"] for e in en["power"]], ["sensor.solis_ac_power"])
        self.assertEqual([e["id"] for e in en["forecast_power"]], ["sensor.solcast_pv_forecast_aktualna_moc"])
        self.assertEqual([e["id"] for e in en["forecast_energy"]], ["sensor.energy_next_hour"])

    def test_overview_counts_phones_separately(self):
        ov = ha_analysis.overview(self.inv)
        self.assertEqual(ov["unavailable"]["phones_companion_app"], 1)
        self.assertEqual(ov["unavailable"]["examples"], ["sensor.esp_test"])

    def test_draft_has_device_view_and_clean_diagnostics(self):
        config = ha_analysis.build_draft(self.inv)
        titles = [v["title"] for v in config["views"]]
        self.assertIn("Kamera garaż", titles)
        text = yaml.safe_dump(config, allow_unicode=True)
        self.assertNotIn("iphone_ola_battery_level", text)
        energia = yaml.safe_dump(next(v for v in config["views"] if v["title"] == "Energia"))
        self.assertNotIn("l40s_pro_ultra_battery_level", energia)
        self.assertIn("solis_remaining_battery_capacity", energia)
        diag = next(v for v in config["views"] if v["title"] == "Diagnostyka")
        self.assertNotIn("iphone_ola_steps", yaml.safe_dump(diag))


class AgentDrivenTests(unittest.TestCase):
    def setUp(self):
        self.inv = RealWorldHeuristicsTests.inv_for_tests()

    def test_find_by_words_and_filters(self):
        r = ha_analysis.find(self.inv, "solis power")
        self.assertEqual([e["id"] for e in r["entities"]], ["sensor.solis_ac_power"])
        r = ha_analysis.find(self.inv, "", device_class="energy")
        self.assertEqual([e["id"] for e in r["entities"]], ["sensor.energy_next_hour"])
        self.assertEqual(ha_analysis.find(self.inv, "nic-takiego")["matches"], 0)

    def test_overrides_replace_classification(self):
        cfg = ha_analysis.build_draft(self.inv, overrides={"power": ["sensor.energy_next_hour"]})
        energia = yaml.safe_dump(next(v for v in cfg["views"] if v["title"] == "Energia"))
        self.assertIn("sensor.energy_next_hour", energia)

    def test_unknown_override_raises_and_tool_reports(self):
        with self.assertRaises(ValueError):
            ha_analysis.build_draft(self.inv, overrides={"soc": ["sensor.nie_istnieje"]})
        from core import tools
        with mock.patch.object(tools, "_ha_inventory", return_value=self.inv):
            result = tools.ha_dashboard_draft(battery_soc="sensor.nie_istnieje")
        self.assertIn("error", result)

    def test_find_tool_registered(self):
        from core import agent, tools
        self.assertIn("ha_find", agent.TOOL_SCHEMAS)
        self.assertIn("ha_find", tools.TOOLS)


class ToolTests(unittest.TestCase):
    def setUp(self):
        from core import tools
        tools._HA_CACHE.update(time=0.0, inventory=None)

    def test_tools_return_error_without_config(self):
        from core import tools
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("core.homeassistant.ha_settings", return_value={"url": "", "token_env": "HA_TOKEN"}):
            self.assertIn("error", tools.ha_overview())
            self.assertIn("error", tools.ha_dashboard_draft())

    def test_draft_tool_saves_and_never_applies(self):
        from core import tools
        client, sessions = make_client()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(HAClient, "states", return_value=STATES), \
                mock.patch.object(HAClient, "from_settings", return_value=client), \
                mock.patch.object(ha_analysis, "PROPOSALS_DIR", Path(tmp)):
            result = tools.ha_dashboard_draft()
            self.assertFalse(result["applied_to_home_assistant"])
            self.assertTrue(Path(result["saved_to"]).exists())
        self.assertTrue(all(m["type"] != "lovelace/config/save" for m in sessions.sent))

    def test_registered_with_schemas(self):
        from core import agent
        for name in ("ha_overview", "ha_dashboard_draft"):
            self.assertIn(name, agent.TOOL_SCHEMAS)
            self.assertIn(name, agent.REQUIRED_PARAMETERS)


class RealWebSocketTests(unittest.TestCase):
    """Pełny handshake przez prawdziwy WebSocket i REST (lokalny serwer)."""

    def test_end_to_end(self):
        import websockets

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer tok":
                    self.send_response(401); self.end_headers(); return
                body = json.dumps(STATES).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)
            def log_message(self, *a): pass

        async def handler(ws):
            await ws.send(json.dumps({"type": "auth_required"}))
            auth = json.loads(await ws.recv())
            await ws.send(json.dumps({"type": "auth_ok" if auth["access_token"] == "tok" else "auth_invalid"}))
            async for raw in ws:
                msg = json.loads(raw)
                await ws.send(json.dumps({"id": msg["id"], "type": "result", "success": True, "result": REGISTRY[msg["type"]]}))

        http = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        loop = asyncio.new_event_loop()
        ready = threading.Event()
        holder = {}

        def run():
            asyncio.set_event_loop(loop)
            async def main():
                server = await websockets.serve(handler, "127.0.0.1", 0)
                holder["port"] = server.sockets[0].getsockname()[1]
                ready.set()
                await asyncio.Future()
            try:
                loop.run_until_complete(main())
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()
        ready.wait(5)
        try:
            # REST i WS na różnych portach: testujemy osobno klientem z różnymi URL
            http_url = f"http://127.0.0.1:{http.server_address[1]}"
            ws_url = f"http://127.0.0.1:{holder['port']}"
            rest = HAClient(http_url, "tok")
            self.assertEqual(len(rest.states()), len(STATES))
            with self.assertRaises(HomeAssistantError):
                HAClient(http_url, "zly").states()
            wsc = HAClient(ws_url, "tok")
            out = wsc.run_commands([("config/area_registry/list", {}), ("lovelace/dashboards/list", {})])
            self.assertTrue(all(o["ok"] for o in out))
            with self.assertRaises(HomeAssistantError):
                HAClient(ws_url, "zly").run_commands([("config/area_registry/list", {})])
        finally:
            http.shutdown()
            loop.call_soon_threadsafe(loop.stop)


if __name__ == "__main__":
    unittest.main()
