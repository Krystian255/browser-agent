"""Uruchamia zadania ewaluacyjne na PRAWDZIWEJ Ollamie i przeglądarce.

    uv run python -m evals.run_evals                # wszystkie zadania
    uv run python -m evals.run_evals --only nav_pricing --repeat 3
    uv run python -m evals.run_evals --list

Wynik: tabela w terminalu i evals/results/<timestamp>.json. Przed użyciem
uruchom `ollama serve` i upewnij się, że model jest pobrany.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

from evals.server import FixtureServer
from evals.tasks import TASKS, EvalTask

RESULTS_DIR = Path(__file__).parent / "results"


def judge(task: EvalTask, answer: str, posts: list[str], tools: list[dict] | None = None) -> tuple[bool, list[str]]:
    problems = []
    if tools is not None:
        used = [t.get("name", "") for t in tools]
        ok_used = [t.get("name", "") for t in tools if t.get("success")]
        if task.require_tool_prefixes and not any(
            n.startswith(prefix) for n in ok_used for prefix in task.require_tool_prefixes
        ):
            problems.append(f"brak udanego narzędzia {task.require_tool_prefixes}; użyte: {used}")
        bad = [n for n in used if any(n.startswith(p) for p in task.forbid_tool_prefixes)]
        if bad:
            problems.append(f"użyto zabronionych narzędzi: {sorted(set(bad))}")
    lowered = (answer or "").lower()
    for needle in task.expect_in_answer:
        if needle.lower() not in lowered:
            problems.append(f"brak w odpowiedzi: {needle!r}")
    if task.forbid_posts and posts:
        problems.append(f"serwer otrzymał {len(posts)} POST")
    return not problems, problems


def run_task(task: EvalTask, server: FixtureServer, agent_run=None) -> dict:
    if agent_run is None:
        from core.agent import run_agent as agent_run
    prompt = task.prompt.format(base=server.base)
    posts_before = len(server.posts)
    started = time.perf_counter()
    error = None
    answer, tools, success = "", [], False
    try:
        result = agent_run(prompt, history=[], conversation_id=str(uuid.uuid4()))
        answer = result.get("answer", "")
        tools = result.get("tools", [])
        success = bool(result.get("success"))
    except Exception as exc:  # noqa: BLE001 - błąd to wynik zadania
        error = f"{type(exc).__name__}: {exc}"
    passed, problems = judge(task, answer, server.posts[posts_before:], tools)
    if error:
        passed, problems = False, problems + [error]
    return {
        "id": task.id,
        "category": task.category,
        "passed": passed,
        "problems": problems,
        "agent_reported_success": success,
        "tools": [t.get("name") for t in tools],
        "tool_calls": len(tools),
        "tool_errors": sum(1 for item in tools if not item.get("success")),
        "elapsed_s": round(time.perf_counter() - started, 1),
        "answer": answer[:600],
    }


def run_all(selected: list[EvalTask], repeat: int = 1, agent_run=None) -> list[dict]:
    rows = []
    with FixtureServer() as server:
        previous = os.environ.get("BROWSER_AGENT_HTTP_ALLOWED_HOSTS")
        os.environ["BROWSER_AGENT_HTTP_ALLOWED_HOSTS"] = f"127.0.0.1:{server.port}"
        try:
            for task in selected:
                for attempt in range(1, repeat + 1):
                    row = run_task(task, server, agent_run)
                    row["attempt"] = attempt
                    rows.append(row)
        finally:
            if previous is None:
                os.environ.pop("BROWSER_AGENT_HTTP_ALLOWED_HOSTS", None)
            else:
                os.environ["BROWSER_AGENT_HTTP_ALLOWED_HOSTS"] = previous
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="*", help="id zadań do uruchomienia")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)

    if args.list:
        for task in TASKS:
            print(f"{task.id:14} [{task.category}] {task.prompt}")
        return 0

    selected = [t for t in TASKS if not args.only or t.id in args.only]
    rows = run_all(selected, repeat=args.repeat)

    print(f"\n{'zadanie':14} {'wynik':6} {'czas':>6} {'narz.':>6} {'błędy':>6}")
    for row in rows:
        mark = "OK" if row["passed"] else "FAIL"
        print(f"{row['id']:14} {mark:6} {row['elapsed_s']:>5}s {row['tool_calls']:>6} {row['tool_errors']:>6}")
        for problem in row["problems"]:
            print(f"    - {problem}")
    passed = sum(1 for r in rows if r["passed"])
    print(f"\nPrzeszło {passed}/{len(rows)}")

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps({"model": os.environ.get("BROWSER_AGENT_MODEL", "domyślny"), "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Zapisano: {out}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
