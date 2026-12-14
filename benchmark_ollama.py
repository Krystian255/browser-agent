"""Reproducible Ollama benchmark using the agent's real system prompt and tools.

Run from the project root:
    uv run python benchmark_ollama.py --iterations 3 --scenario all

Tool calls are measured but NEVER executed.
"""

import argparse
import json
import statistics
import sys
import time

import requests

from core.agent import (
    MODEL,
    NUM_CTX as CONTEXT_WINDOW,
    OLLAMA_URL,
    SYSTEM_PROMPT,
    get_tool_definitions,
)

SCENARIOS = {
    "short": "Odpowiedz dokładnie jednym słowem: GOTOWE.",
    "long": (
        "Przygotuj po polsku rzeczowe podsumowanie projektu inteligentnego domu "
        "opartego na Home Assistant. Uwzględnij: architekturę lokalną, integracje "
        "urządzeń, automatyzacje, bezpieczeństwo, kopie zapasowe, monitoring "
        "i utrzymanie. Dla każdego z tych siedmiu obszarów podaj 2 konkretne "
        "zalecenia i krótkie uzasadnienie. Nie używaj narzędzi ani nie twierdź, "
        "że sprawdziłeś rzeczywiste urządzenia. Zakończ listą priorytetów."
    ),
    "tool_call": (
        "Sprawdź, jakie karty są aktualnie otwarte w przeglądarce. Użyj "
        "odpowiedniego narzędzia, ale nie wykonuj żadnych innych czynności."
    ),
}


def _milliseconds(payload, key):
    value = payload.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return round(value / 1_000_000, 2)
    return None


def extract_metrics(payload, wall_ms):
    """Convert Ollama's nanosecond counters into a compact benchmark row."""
    if not isinstance(payload, dict):
        raise ValueError("Ollama zwróciła nieprawidłowy JSON.")

    message = payload.get("message")
    if not isinstance(message, dict):
        raise ValueError("Odpowiedź Ollama nie zawiera obiektu message.")

    tool_calls = message.get("tool_calls") or []
    tool_names = [
        item.get("function", {}).get("name")
        for item in tool_calls
        if isinstance(item, dict)
        and isinstance(item.get("function"), dict)
        and isinstance(item["function"].get("name"), str)
    ]
    content = message.get("content") or ""

    prompt_tokens = payload.get("prompt_eval_count")
    generated_tokens = payload.get("eval_count")
    prompt_eval_ms = _milliseconds(payload, "prompt_eval_duration")
    eval_ms = _milliseconds(payload, "eval_duration")

    generation_tokens_per_second = None
    if (
        isinstance(generated_tokens, (int, float))
        and eval_ms is not None
        and eval_ms > 0
    ):
        generation_tokens_per_second = round(
            generated_tokens / (eval_ms / 1000), 2
        )

    prompt_tokens_per_second = None
    if (
        isinstance(prompt_tokens, (int, float))
        and prompt_eval_ms is not None
        and prompt_eval_ms > 0
    ):
        prompt_tokens_per_second = round(
            prompt_tokens / (prompt_eval_ms / 1000), 2
        )

    return {
        "wall_ms": round(wall_ms, 2),
        "total_duration_ms": _milliseconds(payload, "total_duration"),
        "load_duration_ms": _milliseconds(payload, "load_duration"),
        "prompt_tokens": prompt_tokens,
        "prompt_eval_ms": prompt_eval_ms,
        "prompt_tokens_per_second": prompt_tokens_per_second,
        "generated_tokens": generated_tokens,
        "generation_ms": eval_ms,
        "generation_tokens_per_second": generation_tokens_per_second,
        "tool_calls_returned": len(tool_calls),
        "tool_names": tool_names,
        "response_chars": len(content),
        "response_preview": content[:300],
    }


def _request_once(request_payload, timeout):
    started = time.perf_counter()
    response = requests.post(
        OLLAMA_URL,
        json=request_payload,
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    wall_ms = (time.perf_counter() - started) * 1000
    return extract_metrics(payload, wall_ms)


def _median(samples, key):
    values = [
        sample[key]
        for sample in samples
        if isinstance(sample.get(key), (int, float))
    ]
    return round(statistics.median(values), 2) if values else None


def _build_request(user_prompt):
    return {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "tools": get_tool_definitions(),
        "stream": False,
        "think": False,
        "options": {"num_ctx": CONTEXT_WINDOW},
    }


def _run_scenario(name, iterations, timeout):
    request_payload = _build_request(SCENARIOS[name])

    # Keep model loading separate from steady-state measurements.
    warmup = _request_once(request_payload, timeout)
    samples = [
        _request_once(request_payload, timeout)
        for _ in range(iterations)
    ]

    summary_keys = (
        "wall_ms",
        "total_duration_ms",
        "load_duration_ms",
        "prompt_tokens",
        "prompt_eval_ms",
        "prompt_tokens_per_second",
        "generated_tokens",
        "generation_ms",
        "generation_tokens_per_second",
        "response_chars",
    )

    return {
        "scenario": name,
        "user_prompt": SCENARIOS[name],
        "warmup": warmup,
        "samples": samples,
        "median": {
            key: _median(samples, key)
            for key in summary_keys
        },
    }


def run_benchmark(iterations=3, timeout=240, scenario="short"):
    if isinstance(iterations, bool) or not isinstance(iterations, int):
        raise ValueError("Liczba pomiarów musi być liczbą całkowitą.")
    if not 1 <= iterations <= 10:
        raise ValueError("Liczba pomiarów musi mieścić się w zakresie 1–10.")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("Timeout musi być dodatnią liczbą.")
    if scenario != "all" and scenario not in SCENARIOS:
        raise ValueError("Nieznany scenariusz benchmarku.")

    selected = list(SCENARIOS) if scenario == "all" else [scenario]
    results = {
        name: _run_scenario(name, iterations, timeout)
        for name in selected
    }

    report = {
        "model": MODEL,
        "endpoint": OLLAMA_URL,
        "iterations": iterations,
        "context_window": CONTEXT_WINDOW,
        "scenarios": results,
        "note": (
            "Każdy scenariusz używa rzeczywistego promptu systemowego i schematów "
            "narzędzi agenta. Scenariusz tool_call mierzy wygenerowane wywołanie, "
            "ale nigdy go nie wykonuje. Warmup jest raportowany osobno."
        ),
    }

    # Preserve the original top-level fields for the single-scenario CLI/API.
    if scenario != "all":
        report.update(results[scenario])

    return report


def main():
    parser = argparse.ArgumentParser(
        description="Pomiar bazowej i realistycznej wydajności lokalnego modelu Ollama."
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=3,
        help="Liczba pomiarów po rozgrzewce (1–10, domyślnie: 3).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=240,
        help="Limit czasu jednego żądania w sekundach (domyślnie: 240).",
    )
    parser.add_argument(
        "--scenario",
        choices=["short", "long", "tool_call", "all"],
        default="all",
        help="Rodzaj testu; domyślnie wszystkie trzy scenariusze.",
    )
    args = parser.parse_args()

    try:
        report = run_benchmark(args.iterations, args.timeout, args.scenario)
    except (requests.RequestException, ValueError) as error:
        print(f"Benchmark nie powiódł się: {error}", file=sys.stderr)
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
