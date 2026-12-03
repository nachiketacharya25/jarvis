# NACH: a local-first personal AI system

NACH is a personal assistant in the spirit of JARVIS that runs entirely on your own Mac. It uses local models through Ollama, remembers you in SQLite and an Obsidian vault, and plans and acts on your files, browser, apps and schedule. Every action passes through an explicit permission level, and every claim that it did something is backed by a verified tool result.

The built-in HUD is a React web app served from NACH's own server. It shows the conversation, live tool calls with their evidence, plan progress and permission prompts, and you can answer it from the Mac or from a paired phone on the same Wi-Fi.

## Highlights

- **One brain, many interfaces.** The CLI, chat, voice, HUD, scheduler and event sources all talk to a single Core. A request flows through `context → intent → plan → route → execute → verify → respond → remember`.
- **Model-agnostic routing.** Code refers only to model roles (`fast`, `general`, vision…). A router picks a model by capability, context size, availability and free RAM, and falls back when one fails.
- **Permissions as a single choke point.** Levels run from 0 (observe) to 5 (restricted). Every tool call goes through one `authorize()` function with an append-only audit log. Secrets live in the macOS Keychain.
- **Verified actions.** Tools that change the world have verifier hooks. Recovery classifies failures, retries transient ones once, blocks repeated ones and flags any reply that claims an action no tool performed.
- **Long-term memory.** It stores seven kinds of memory with hybrid recall, provenance and privacy rules, mirrored into a human-editable Obsidian vault.
- **Observability.** Every step is a Bus event persisted to a trace table with secrets redacted. `nach trace` explains why NACH did anything.
- **Voice.** Voice activity detection, Whisper speech-to-text, Piper text-to-speech and wake words, with barge-in.
- **Background daemon.** It runs persisted jobs (one-off, interval, calendar or condition), file and app events, and proactive notifications behind an attention gate with quiet hours and budgets.
- **Configurable personality.** Sliders for humour, sarcasm, formality, directness, verbosity and proactivity. These change style only, never facts or safety.

## Tech stack

**Backend:** Python 3.12, FastAPI, Uvicorn, WebSockets, SQLite (WAL), httpx, Playwright, NumPy, Ollama
**HUD:** React 19, TypeScript, Vite, Motion, Tailwind CSS v4, Radix UI
**Tooling:** uv, pytest, Vitest

## Architecture

```
 CLI ─┐  Chat UI ─┐  Voice ─┐  HUD ─┐  Events/Scheduler ─┐
      └───────────┴─────────┴──────┴───────────┬────────┘
                                   server.py (REST + WS)
                                               │
                                        ┌──────▼──────┐
                                        │    CORE     │
                                        └──────┬──────┘
   input → context → intent → plan? → route → execute → verify → respond → remember
                                                 │
                                      permissions (single choke point)
                                                 │
                              computer / browser / OS / APIs / plugins
                                               │
                                Bus ──► Trace (SQLite) ──► `nach trace`, HUD
```

The full module map and design principles are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and the reasoning behind key choices is in [docs/DECISIONS.md](docs/DECISIONS.md).

## Getting started

Requirements: macOS, Python 3.12+, [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com) with the models named in `config/default.toml`.

```bash
uv sync                          # install dependencies
uv run pytest -q -m "not live"   # unit tests on a stub runtime
.venv/bin/nach doctor --probe    # check the runtime and models
.venv/bin/nach chat -v           # chat in the terminal
.venv/bin/nach serve             # start the server and open the HUD at http://127.0.0.1:7777
```

Some other commands: `nach trace`, `nach tools`, `nach audit`, `nach plans`, `nach memory`, `nach jobs`, `nach remind`, `nach voice`.

### HUD development

```bash
pnpm --dir web install
pnpm --dir web dev     # http://127.0.0.1:5173
pnpm --dir web test
pnpm --dir web build   # builds into hud/, which `nach serve` serves
```

## Extending NACH

- **Add a model:** add a `[models.<key>]` block to `~/.nach/config.toml`. No code is needed.
- **Add a tool:** write an async function decorated with `@tool(...)` in `nach/tools/builtin/` or drop a plugin file in `~/.nach/tools/`.
- **Add an agent:** add an `[agents.<name>]` block with a description, tool globs and a risk ceiling.

See [docs/DEVELOPING.md](docs/DEVELOPING.md) for details.
