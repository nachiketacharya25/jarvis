# Developing NACH

```sh
uv sync                       # create .venv with deps
uv run pytest -q -m "not live" # unit tests (stub runtime, ~0.2s)
uv run pytest -q -m live      # against the real Ollama models
.venv/bin/nach doctor --probe # runtime + model health with real inference
.venv/bin/nach chat -v        # chat; -v shows model, latency, intent, route
.venv/bin/nach route "…"      # explain routing without calling a model (--model to use the classifier)
.venv/bin/nach trace [id]     # everything NACH did for a request (default: last)
.venv/bin/nach tools          # tools (level, verified?, dynamic risk?) and agents (available?)
.venv/bin/nach audit          # permission decisions, who decided, outcome
.venv/bin/nach plans [id]     # plan history with step status
.venv/bin/nach secret set NAME   # store a secret in the macOS Keychain (prompted, hidden)
```

### The HUD (web/ → hud/)
```sh
pnpm --dir web install
pnpm --dir web dev            # http://127.0.0.1:5173, proxied to an isolated NACH server (NACH_URL, default :7788)
pnpm --dir web test           # vitest: the turns reducer, markdown safety, Core state mapping, trace spans
pnpm --dir web build          # typecheck + build into hud/ (served by `nach serve`; commit it)
```
Dev-only fixtures: `/?fixture=comp|consent|empty&freeze=12` (+ `&core=idle|thinking|acting|speaking|needs|error|offline`).
Run a dev NACH server with an isolated home: `NACH_HOME=/tmp/nachdev nach serve --port 7788 --host 127.0.0.1 --no-open`.

State lives in `~/.nach` (override with `NACH_HOME=/some/dir`); logs in `~/.nach/logs/nach.log` (JSON lines).

## Adding things
- **A model**: add a `[models.<key>]` block to `~/.nach/config.toml`. No code.
- **A runtime**: if it speaks the OpenAI API, add `[runtimes.<name>] adapter="openai" base_url=…`. Otherwise write an
  adapter class with `list_models / stream / embed` (optionally `loaded`) and register it in `models.ADAPTERS`.
- **A tool**: write an async function with `@tool(name, description, params, risk=…, verify=…)` in
  `nach/tools/builtin/<area>.py` (built-in) or `~/.nach/tools/<anything>.py` (plugin). Give it a `verify` hook if it changes
  the world, and `risk_for` if its danger depends on its arguments. `nach tools` lists everything, including invalid plugins.
- **An agent**: add `[agents.<name>]` to config with a description, tool globs, `max_risk` and `max_steps`. No code.
- **A new capability**: follow playbook §27: find the owning subsystem in `ARCHITECTURE.md`, publish Bus events
  for what it does, add stub-runtime tests, update the architecture doc and add a `DECISIONS.md` entry.
