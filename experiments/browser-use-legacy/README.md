# Browser Use 0.x — isolated engine experiment

This is an opt-in comparison harness, not a replacement for the main app.

## Why this is isolated

The main application currently uses Playwright directly and has its own tool
allow-list, approval workflow, persistent tasks, and verification. Browser Use
1.0 changed its agent loop to execute model-written Python in a persistent REPL.
That execution model is too broad to plug directly into the main Task Runner.

This experiment uses the older structured-action API (0.11.9) in a separate
Python environment and a separate Chrome profile. The main app dependencies,
browser session, database, and Runner are untouched.

## Scope and safeguards

- Dedicated profile: `~/.browser-agent/browser-use-experiment-profile`
- Domain allowlist: Wikipedia only (`wikipedia.org` and subdomains)
- Controller excludes click, input, keyboard, select, upload, file mutation,
  arbitrary JavaScript evaluation, tab closing, and generic search actions.
- Intended for read-only navigation, page inspection, scrolling, and extraction.
- This is an experimental guardrail, not a security sandbox. Do not use it with
  private accounts, credentials, or sensitive data.
- The model still decides how to use the exposed navigation/observation actions.
  Stop the process if it behaves unexpectedly.

## Install

From the repository root:

```bash
uv sync --project experiments/browser-use-legacy
uv run --project experiments/browser-use-legacy python run_agent.py --help
```

The runner uses the existing local Ollama service by default:

- model: `qwen3.5:9b`
- endpoint: `http://localhost:11434`

Optional environment overrides:

```bash
OLLAMA_MODEL=qwen3.5:9b OLLAMA_HOST=http://localhost:11434
```

## First test

```bash
uv run --project experiments/browser-use-legacy python experiments/browser-use-legacy/run_agent.py \
  "Otwórz artykuł Home Assistant na polskiej Wikipedii, odczytaj wstęp i wypisz nagłówki sekcji."
```

This launches a separate browser window. It does not use or replace the main
agent's Chrome profile.

## Comparison criteria

Compare the same read-only task against the main agent:

1. Did it reach the correct article?
2. Did it identify the correct page structure and section headings?
3. Did it extract factual content without inventing details?
4. How many model calls/actions were needed?
5. How long did it take?
6. Did it remain inside the Wikipedia domain allowlist?

Do not merge this engine into the main Runner until it beats the current
Playwright path on real tasks and we have verified its action restrictions.
