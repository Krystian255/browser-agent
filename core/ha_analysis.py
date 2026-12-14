"""Analiza inwentarza Home Assistant i generator szkicu dashboardu (bez zapisu do HA).

Cała ciężka praca (łączenie rejestrów, zliczanie, wybór kart) odbywa się tu,
deterministycznie. Model dostaje tylko zwięzłe podsumowanie i opisuje je użytkownikowi.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
CONTROL_DOMAINS = ("light", "switch", "climate", "cover", "fan", "lock", "media_player",
                   "humidifier", "vacuum", "water_heater", "alarm_control_panel", "input_boolean")
SENSE_DOMAINS = ("sensor", "binary_sensor")
RELEVANT = set(CONTROL_DOMAINS) | set(SENSE_DOMAINS)
POWER_UNITS = {"w", "kw"}
ENERGY_UNITS = {"wh", "kwh", "mwh"}
ENERGY_NAME = re.compile(r"pv|solar|fotowolt|falownik|inverter|bateri|battery|magazyn|grid|siec|sieć|import|export|eksport", re.I)
STORAGE_NAME = re.compile(r"bateri|battery|magazyn|soc|storage", re.I)
UNAVAILABLE = {"unavailable", "unknown"}
PHONE_RE = re.compile(r"iphone|ipad|android|phone|telefon|smartwatch|apple_watch|pixel", re.I)
FORECAST_RE = re.compile(r"solcast|forecast|prognoz|next_hour|current_hour|peak|szczyt", re.I)
SOC_NAME = re.compile(r"soc|state_of_charge|remaining_battery|battery_capacity|bateri.*(poziom|naładow)|magazyn", re.I)
NOT_SOC = re.compile(r"health|force_|_limit|min_|max_|over_discharge|cutoff|target", re.I)
PROPOSALS_DIR = Path.home() / "AgentWorkspace" / "ha-proposals"


def slugify(text: str) -> str:
    text = (text or "").lower().replace("ł", "l")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "widok"


def build_entities(inv: dict) -> list[dict]:
    registry = {e.get("entity_id"): e for e in (inv.get("entity_registry") or []) if isinstance(e, dict)}
    devices = {d.get("id"): d for d in (inv.get("device_registry") or []) if isinstance(d, dict)}
    areas = {a.get("area_id"): a.get("name") for a in (inv.get("area_registry") or []) if isinstance(a, dict)}
    entities = []
    for state in inv.get("states") or []:
        entity_id = state.get("entity_id", "")
        if "." not in entity_id:
            continue
        attrs = state.get("attributes") or {}
        reg = registry.get(entity_id, {})
        device = devices.get(reg.get("device_id")) or {}
        area_id = reg.get("area_id") or device.get("area_id")
        entities.append({
            "id": entity_id,
            "domain": entity_id.split(".", 1)[0],
            "name": attrs.get("friendly_name") or entity_id,
            "state": state.get("state"),
            "device_class": attrs.get("device_class"),
            "unit": (attrs.get("unit_of_measurement") or "").lower(),
            "area": areas.get(area_id) if area_id else None,
            "device": device.get("name_by_user") or device.get("name"),
            "hidden": bool(reg.get("hidden_by")),
            "category": reg.get("entity_category"),
        })
    return entities


def is_usable(entity: dict) -> bool:
    return entity["domain"] in RELEVANT and not entity["hidden"] and not entity["category"]


def _walk_entity_refs(node, known: set, found: set):
    if isinstance(node, dict):
        for value in node.values():
            _walk_entity_refs(value, known, found)
    elif isinstance(node, list):
        for value in node:
            _walk_entity_refs(value, known, found)
    elif isinstance(node, str) and ENTITY_RE.match(node) and node in known:
        found.add(node)


def _count_cards(cards) -> int:
    total = 0
    for card in cards or []:
        if isinstance(card, dict):
            total += 1 + _count_cards(card.get("cards"))
    return total


def _dashboard_stats(title: str, url_path: str, config: dict | None, known: set) -> tuple[dict, set]:
    if not isinstance(config, dict):
        return {"url_path": url_path, "title": title, "views": None, "cards": None, "entities_used": None}, set()
    views = config.get("views") or []
    cards = 0
    for view in views:
        if isinstance(view, dict):
            cards += _count_cards(view.get("cards"))
            for section in view.get("sections") or []:
                if isinstance(section, dict):
                    cards += _count_cards(section.get("cards"))
    found: set = set()
    _walk_entity_refs(config, known, found)
    return {"url_path": url_path, "title": title, "views": len(views), "cards": cards, "entities_used": len(found)}, found


def is_phone(entity: dict) -> bool:
    return bool(PHONE_RE.search(entity["id"]) or PHONE_RE.search(entity.get("device") or ""))


def classify_energy(entities: list[dict]) -> dict:
    power, energy, soc, f_power, f_energy = [], [], [], [], []
    # odkurzacze, telefony itp. mają własne baterie: wykluczamy po prefiksie encji
    vacuum_prefixes = {e["id"].split(".", 1)[1] for e in entities if e["domain"] == "vacuum"}
    for e in entities:
        if e["domain"] != "sensor" or e["hidden"] or e["category"] or e["state"] in UNAVAILABLE or is_phone(e):
            continue
        slug = e["id"].split(".", 1)[1]
        if any(slug.startswith(p) for p in vacuum_prefixes):
            continue
        text = e["id"] + " " + e["name"]
        named = bool(ENERGY_NAME.search(text))
        forecast = bool(FORECAST_RE.search(text))
        if e["unit"] == "%" and SOC_NAME.search(text) and not NOT_SOC.search(text):
            soc.append(e)
        elif e["device_class"] == "power" or e["unit"] in POWER_UNITS:
            (f_power if forecast else power).append((named, e))
        elif e["device_class"] == "energy" or e["unit"] in ENERGY_UNITS:
            (f_energy if forecast else energy).append((named, e))
    rank = lambda items: [e for _, e in sorted(items, key=lambda x: (not x[0], x[1]["id"]))]
    soc.sort(key=lambda e: (bool(re.search(r"random", e["id"])), e["id"]))
    return {"power": rank(power), "energy": rank(energy), "soc": soc,
            "forecast_power": rank(f_power), "forecast_energy": rank(f_energy)}


def analyze(inv: dict) -> dict:
    entities = build_entities(inv)
    known = {e["id"] for e in entities}
    usable = [e for e in entities if is_usable(e)]

    dashboards, used = [], set()
    default_stats, default_used = _dashboard_stats("Domyślny", "(domyślny)", inv.get("default_dashboard"), known)
    if inv.get("default_dashboard") is None:
        default_stats["note"] = "tryb automatyczny albo brak konfiguracji"
    dashboards.append(default_stats)
    used |= default_used
    for item in inv.get("dashboards") or []:
        stats, found = _dashboard_stats(item["title"], item["url_path"], item.get("config"), known)
        dashboards.append(stats)
        used |= found

    unused = [e for e in usable if e["id"] not in used and e["state"] not in UNAVAILABLE]
    unavailable_all = [e for e in usable if e["state"] in UNAVAILABLE]
    unavailable = [e for e in unavailable_all if not is_phone(e)]
    unavailable_phones = len(unavailable_all) - len(unavailable)
    area_map: dict = defaultdict(Counter)
    without_area = 0
    for e in usable:
        if e["area"]:
            area_map[e["area"]][e["domain"]] += 1
        elif e["domain"] in CONTROL_DOMAINS:
            without_area += 1
    return {
        "entities": entities, "usable": usable, "dashboards": dashboards, "used": used,
        "unused": unused, "unavailable": unavailable, "unavailable_phones": unavailable_phones, "areas": area_map,
        "without_area": without_area, "energy": classify_energy(entities),
        "warnings": inv.get("warnings") or [],
    }


def overview(inv: dict, max_chars: int = 3800) -> dict:
    a = analyze(inv)
    by_domain = Counter(e["domain"] for e in a["entities"])
    result = {
        "total_entities": len(a["entities"]),
        "active_entities": len(a["usable"]),
        "on_dashboards": len(a["used"]),
        "by_domain": dict(by_domain.most_common(12)),
        "areas": [
            {"name": name, "entities": sum(c.values()), "domains": dict(c.most_common(5))}
            for name, c in sorted(a["areas"].items(), key=lambda kv: -sum(kv[1].values()))[:15]
        ],
        "controllable_without_area": a["without_area"],
        "dashboards": a["dashboards"],
        "unused_on_dashboards": {
            "count": len(a["unused"]),
            "by_domain": dict(Counter(e["domain"] for e in a["unused"]).most_common(8)),
            "examples": [e["name"] for e in a["unused"] if e["domain"] in CONTROL_DOMAINS][:12],
        },
        "unavailable": {"count": len(a["unavailable"]) + a["unavailable_phones"],
                        "phones_companion_app": a["unavailable_phones"],
                        "examples": [e["id"] for e in a["unavailable"]][:10]},
        "energy_candidates": {
            "power": [e["id"] for e in a["energy"]["power"]][:8],
            "energy": [e["id"] for e in a["energy"]["energy"]][:8],
            "battery_soc": [e["id"] for e in a["energy"]["soc"]][:3],
            "forecast": [e["id"] for e in a["energy"]["forecast_power"] + a["energy"]["forecast_energy"]][:4],
        },
        "note": "unused = brak na żadnym dashboardzie, to nie znaczy 'do usunięcia'; karty bez encji (mapa, iframe) mają entities_used=0",
        "warnings": a["warnings"][:5],
    }
    for d in result["dashboards"]:
        if d.get("entities_used") == 0:
            d["note"] = "brak odwołań do encji (np. mapa/iframe)"
    # Zmieść się w budżecie kontekstu: przycinaj przykłady, potem obszary.
    for _ in range(6):
        if len(json.dumps(result, ensure_ascii=False)) <= max_chars:
            break
        result["unused_on_dashboards"]["examples"] = result["unused_on_dashboards"]["examples"][:5]
        result["unavailable"]["examples"] = result["unavailable"]["examples"][:4]
        result["areas"] = result["areas"][:8]
        result["energy_candidates"] = {k: v[:3] for k, v in result["energy_candidates"].items()}
        result.pop("note", None)
        result["dashboards"] = result["dashboards"][:5]
    return result


# ---------------------------------------------------------------- szkic dashboardu

def _entities_card(title, ids, toggle=False):
    card = {"type": "entities", "title": title, "entities": [{"entity": i} for i in ids]}
    if toggle:
        card["show_header_toggle"] = True
    return card


def build_draft(inv: dict, max_area_views: int = 8, max_device_views: int = 6, overrides: dict | None = None) -> dict:
    a = analyze(inv)
    unknown = apply_overrides(a, overrides)
    if unknown:
        raise ValueError("Nieznane encje: " + ", ".join(unknown[:10]))
    usable = a["usable"]
    views = []

    # --- Przegląd
    overview_cards = [{
        "type": "markdown",
        "content": f"## Dom\nSzkic wygenerowany automatycznie: {len(usable)} encji, "
                   f"{len(a['areas'])} obszarów. Sprawdź i dostosuj przed użyciem.",
    }]
    lights = [e["id"] for e in usable if e["domain"] == "light"][:15]
    if lights:
        overview_cards.append(_entities_card("Światła", lights, toggle=True))
    for e in [e for e in usable if e["domain"] == "climate"][:4]:
        overview_cards.append({"type": "thermostat", "entity": e["id"]})
    security = [e["id"] for e in usable if e["domain"] == "binary_sensor"
                and e["device_class"] in {"door", "window", "motion", "occupancy", "garage_door", "smoke", "moisture"}][:10]
    if security:
        overview_cards.append({"type": "glance", "title": "Czujniki", "entities": [{"entity": i} for i in security]})
    covers = [e["id"] for e in usable if e["domain"] == "cover"][:8]
    if covers:
        overview_cards.append(_entities_card("Rolety i bramy", covers))
    views.append({"title": "Przegląd", "path": "przeglad", "icon": "mdi:home", "cards": overview_cards})

    # --- Widoki obszarów
    per_area: dict = defaultdict(list)
    for e in usable:
        if e["area"]:
            per_area[e["area"]].append(e)
    ranked = sorted(per_area.items(), key=lambda kv: -len(kv[1]))
    for name, items in [kv for kv in ranked if len(kv[1]) >= 2][:max_area_views]:
        cards = []
        controls = [e["id"] for e in items if e["domain"] in CONTROL_DOMAINS][:12]
        if controls:
            cards.append(_entities_card(name, controls, toggle=any(i.startswith(("light.", "switch.")) for i in controls)))
        binary = [e["id"] for e in items if e["domain"] == "binary_sensor"][:8]
        if binary:
            cards.append({"type": "glance", "title": "Czujniki", "entities": [{"entity": i} for i in binary]})
        temps = [e["id"] for e in items if e["domain"] == "sensor" and e["device_class"] in {"temperature", "humidity"}][:4]
        if temps:
            cards.append({"type": "history-graph", "title": "Klimat", "hours_to_show": 24, "entities": [{"entity": i} for i in temps]})
        if cards:
            views.append({"title": name, "path": slugify(name), "icon": "mdi:floor-plan", "cards": cards})

    # --- Widoki urządzeń (encje bez obszaru, grupowane po urządzeniu)
    per_device: dict = defaultdict(list)
    for e in usable:
        if not e["area"] and e["device"] and not is_phone(e) and e["state"] not in UNAVAILABLE:
            per_device[e["device"]].append(e)
    for name, items in sorted(per_device.items(), key=lambda kv: -len(kv[1])):
        if len([v for v in views if v.get("icon") == "mdi:devices"]) >= max_device_views:
            break
        if len(items) < 3:
            continue
        cards = []
        controls = [e["id"] for e in items if e["domain"] in CONTROL_DOMAINS][:12]
        if controls:
            cards.append(_entities_card(name, controls))
        binary = [e["id"] for e in items if e["domain"] == "binary_sensor"][:8]
        if binary:
            cards.append({"type": "glance", "title": "Stany", "entities": [{"entity": i} for i in binary]})
        sensors = [e["id"] for e in items if e["domain"] == "sensor"][:12]
        if sensors:
            cards.append(_entities_card("Odczyty", sensors))
        if cards:
            views.append({"title": name[:24], "path": slugify(name), "icon": "mdi:devices", "cards": cards})

    # --- Energia
    energy = a["energy"]
    if any(energy[k] for k in ("power", "energy", "soc", "forecast_power", "forecast_energy")):
        cards = [{"type": "gauge", "entity": e["id"], "name": e["name"], "min": 0, "max": 100,
                  "severity": {"red": 0, "yellow": 20, "green": 50}} for e in energy["soc"][:2]]
        if energy["power"]:
            cards.append({"type": "history-graph", "title": "Moc (rzeczywista)", "hours_to_show": 24,
                          "entities": [{"entity": e["id"]} for e in energy["power"][:5]]})
        if energy["energy"]:
            cards.append({"type": "statistics-graph", "title": "Energia (dziennie)", "period": "day",
                          "stat_types": ["change"], "entities": [e["id"] for e in energy["energy"][:5]]})
        forecast = energy["forecast_power"][:4]
        if forecast:
            cards.append({"type": "history-graph", "title": "Prognoza PV", "hours_to_show": 24,
                          "entities": [{"entity": e["id"]} for e in forecast]})
        listing = [e["id"] for e in (energy["soc"] + energy["power"] + energy["energy"] + energy["forecast_energy"])][:12]
        if listing:
            cards.append(_entities_card("Odczyty energii", listing))
        views.append({"title": "Energia", "path": "energia", "icon": "mdi:solar-power", "cards": cards})

    # --- Diagnostyka
    soc_ids = {x["id"] for x in energy["soc"]}
    batteries = [e["id"] for e in usable if e["domain"] == "sensor" and e["device_class"] == "battery"
                 and e["id"] not in soc_ids and not is_phone(e) and e["state"] not in UNAVAILABLE][:15]
    diag = []
    if a["unavailable"] or a["unavailable_phones"]:
        by_device = Counter(e["device"] or "(bez urządzenia)" for e in a["unavailable"])
        lines = "\n".join(f"- {name}: {count}" for name, count in by_device.most_common(8))
        diag.append({"type": "markdown", "content":
                     f"## Niedostępne encje: {len(a['unavailable']) + a['unavailable_phones']}\n"
                     f"Telefony (aplikacja Companion, normalnie bywają niedostępne): {a['unavailable_phones']}\n\n{lines}"})
        if a["unavailable"]:
            diag.append(_entities_card("Niedostępne (bez telefonów)", [e["id"] for e in a["unavailable"]][:15]))
    if batteries:
        diag.append(_entities_card("Baterie urządzeń", batteries))
    if diag:
        views.append({"title": "Diagnostyka", "path": "diagnostyka", "icon": "mdi:stethoscope", "cards": diag})

    return {"title": "Dom (szkic agenta)", "views": views}


def find(inv: dict, query: str = "", domain: str = "", device_class: str = "", unit: str = "", limit: int = 25) -> dict:
    """Wyszukiwanie encji dla agenta: każde słowo z query musi wystąpić w id, nazwie, urządzeniu lub obszarze."""
    words = [w for w in re.split(r"\s+", (query or "").lower().strip()) if w]
    limit = max(1, min(int(limit or 25), 40))
    found = []
    for e in build_entities(inv):
        if e["hidden"] or e["category"]:
            continue
        if domain and e["domain"] != domain.lower():
            continue
        if device_class and (e["device_class"] or "") != device_class.lower():
            continue
        if unit and e["unit"] != unit.lower():
            continue
        haystack = " ".join([e["id"], e["name"], e["device"] or "", e["area"] or ""]).lower()
        if all(w in haystack for w in words):
            found.append(e)
    rows = [{"id": e["id"], "name": e["name"], "state": e["state"], "unit": e["unit"] or None,
             "device_class": e["device_class"], "area": e["area"], "device": e["device"]} for e in found[:limit]]
    return {"matches": len(found), "shown": len(rows), "entities": rows}


def apply_overrides(a: dict, overrides: dict | None) -> list[str]:
    """Nadpisuje klasyfikację energii wyborem agenta. Zwraca listę nieznanych encji."""
    unknown = []
    by_id = {e["id"]: e for e in a["entities"]}
    for key, ids in (overrides or {}).items():
        if key not in ("soc", "power", "energy"):
            continue
        chosen = []
        for entity_id in ids:
            if entity_id in by_id:
                chosen.append(by_id[entity_id])
            else:
                unknown.append(entity_id)
        if chosen:
            a["energy"][key] = chosen
    return unknown


def draft_summary(config: dict) -> list[dict]:
    return [{"title": v["title"], "cards": _count_cards(v.get("cards"))} for v in config["views"]]


def save_draft(config: dict, directory: Path | None = None) -> Path:
    directory = directory or PROPOSALS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"dashboard-{time.strftime('%Y%m%d-%H%M%S')}.yaml"
    header = ("# Szkic dashboardu wygenerowany przez agenta. NIE został zastosowany w Home Assistant.\n"
              "# Użycie: Ustawienia > Dashboardy > (dashboard) > Edytuj > Surowy edytor konfiguracji > wklej.\n")
    path.write_text(header + yaml.safe_dump(config, allow_unicode=True, sort_keys=False, width=100), encoding="utf-8")
    return path
