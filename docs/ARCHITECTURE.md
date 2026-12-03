# NACH Architecture

NACH is a local-first, model-agnostic personal AI system. It has one brain, the **Core**, which every
interface talks to: CLI, chat, voice, HUD, events and schedules. Everything the Core can't do itself
(models, memory, tools, agents) sits behind an interface. Every subsystem publishes what it does to the
**Bus**, which persists it, so any decision can be explained afterwards.

```
 CLI ─┐  Chat UI ─┐  Voice ─┐  HUD ─┐  Events/Scheduler ─┐
      └───────────┴─────────┴──────┴───────────┬────────┘
                                   server.py (REST + WS)  /  direct
                                               │
                                        ┌──────▼──────┐
                                        │    CORE     │  core.py
                                        └──────┬──────┘
   input → context → intent → plan? → route → execute → verify → respond → remember
              │         │        │        │        │         │                │
           memory    intent  planner  router   models    verify          memory
           obsidian            agents            tools   recovery        obsidian
           perception                            ↓ permissions (single choke point)
                                         computer / browser / OS / APIs / plugins
                                               │
                                       Bus ──► Trace (SQLite) ──► `nach trace`, HUD, evals
```

## Principles → mechanisms

| Principle | How it is enforced |
|---|---|
| Model-agnostic | Code refers only to model **keys** (`fast`, `general`…). Runtime ids, wire formats and options live in config and `models.py` adapters. |
| Local-first | The default runtime is Ollama on localhost. All state lives in `~/.nach` (SQLite) and `~/vault-nach` (Markdown). No cloud dependency. |
| Tool-agnostic | Tools self-describe (schema, risk, verifier) and are discovered, not hard-coded. Core never imports a specific tool. |
| Permission-aware | Every tool invocation passes through `Permissions.authorize` in `ToolRunner`; nothing else calls a tool's `run`. |
| Observable | Every lifecycle step is a Bus event, persisted to the `trace` table with secrets redacted. |
| Recoverable | Model fallback and cooldown; classified tool failures (transient errors retried once, identical failures blocked); local plan repair; planning failure falls back to direct execution. |
| Testable | Each subsystem takes its collaborators in its constructor. Tests run the whole Core on a stub runtime. |

## Repository

```
config/default.toml   all defaults; ~/.nach/config.toml deep-merges over it
nach/
  types.py        shared contracts: Request, Response, Context, Intent, Message, ToolCall, Route, Event, Chunk
  config.py       load + merge config, resolve NACH_HOME
  db.py           SQLite connection (WAL). Each subsystem owns its tables.
  bus.py          async pub/sub: sinks (sync, always), handlers (prefix), queues (slow consumers)
  obs.py          JSON logs, trace sink/query, secret redaction
  models.py       ModelSpec registry, adapters (ollama native, openai-compatible), health, RAM
  router.py       capability/context/availability/RAM filters → quality-vs-speed scoring → fallbacks
  intent.py       heuristic signals + optional fast-model classifier (hybrid)
  personality.py  trait sliders × context mode → style directives (never overrides facts/safety)
  memory.py       long-term memory: 7 stored kinds, lifecycle, hybrid recall, provenance, privacy
  obsidian.py     human-readable vault: managed-block projection, human-edit reconciliation, note ingestion
  tools/          universal tool layer: Tool contract, @tool, discovery (builtin + ~/.nach/tools plugins), selection
  tools/builtin/  fs (list/read/search/write/trash), web (fetch/search), knowledge (memory_*, vault_*, time_now),
                  shell (shell_run, project_info), macos (app_*, screen_capture, gui_*), browser (browser_*)
  browser.py      Playwright session: persistent isolated profile, lazy start, element-ref snapshots
  voice.py        VAD, STT (whisper-server/cli), TTS (piper), player, sentence splitter, wake words, VoiceSession
  perception.py   vision analysis → Observations (summary, text, entities, confidence, privacy), system state
  events.py       event sources (files, apps/focus, system, external inbox) + Proactivity (relevance → notify/act/offer)
  notify.py       Notifier + attention gate (dedupe, urgent, quiet hours, focus, budget, digest), notifications table
  scheduler.py    persisted jobs (once/interval/calendar/condition), runs, timeouts, retries, recovery, grants
  daemon.py       background process (scheduler + events + proactivity + vault sync) + launchd login agent
  permissions.py  levels 0–5, the single authorize() choke point, confirmers, append-only audit, Keychain secrets
  execute.py      call_models (fallback/deadline/budget), ToolRunner, tool_loop — the only way models/tools run
  verify.py       failure classes, Recovery (retry/report/block), unbacked-action-claim detection
  agents.py       one runtime; agents are data (prompt + tool globs + needs + max_risk + max_tokens)
  planner.py      plan generation (JSON, positional ids), approval, ordered execution, step checks, local repair
  core.py         request lifecycle + build() wiring
  server.py       FastAPI app: pairing/auth, WebSocket (chat, events, permissions, voice), observability API; hosts the Daemon
  webio.py        WebConfirmer (permission prompts answered from any paired client), WebPlayer (TTS to the browser)
  cli.py          nach chat | ask | doctor | route | trace | memory | vault | tools | audit | secret | plans | voice | look
                  | daemon | jobs | remind | notifications | personality | serve | pair
  ── built in later milestones ──
  evals.py        M8  benchmark tasks, scoring, regressions
web/              the HUD's source: React + TypeScript + Vite + Motion, Tailwind v4 tokens (see below)
hud/              the HUD's built output (pnpm --dir web build), committed so `nach serve` never needs Node
tests/            unit tests on a stub runtime; `-m live` for the real runtime
docs/             this file, DECISIONS.md, DEVELOPING.md
```

## Request lifecycle (core.py)

| Step | What happens | Event |
|---|---|---|
| input | Normalized into a `Request` (text, channel, session, attachments) | `request.received` |
| context | Working memory (session turns), environment (time, channel), **recalled memories** (run concurrently with intent), **standing preferences**. Later also perception and the active app. | `memory.recall` |
| intent | `IntentClassifier`: heuristics; if not confident, a structured-output call to the fast model. Hard signals (image attached, urgency, paths/URLs) override the model. | `intent` |
| planning decision | **planned**: `needs_planning` → planner. **tools**: instructions, tool signals, or image-less vision → default `nach` agent on the tool loop. **direct**: questions, small talk, first-person statements, serious personal moments. If planning fails, the request falls back to tools. | `plan.decision` |
| route | `Router.route(intent, est_tokens)` → ordered candidates and a reason | `route` |
| execute | Stream from the first candidate. Each call has a wall-clock deadline (`max_seconds`, applied to each chunk wait, never across a yield), and thinking models have a `think_budget`. On a `ModelError` before any text has streamed, try the next candidate. Failures put the model in cooldown, except budget overruns. Never splice two models' output together. | `model.call/thinking/result/failed` |
| verify | Empty or truncated output is flagged. Tool and plan results get real verifiers in M3. | `verify.warn` |
| respond | `Chunk`s stream deltas, then exactly one final `Response` | `request.done` / `request.failed` |
| remember | Session history is trimmed to `history_turns`. **Memory capture runs as a background task** after the final chunk. `run()` and the CLI `drain()` it, and it then triggers the vault flush. | `memory.store`, `request.remembered`, `vault.sync` |

## Model layer

- **ModelSpec** (from config): `key, runtime, id, caps, context, quality, speed, ram_gb, options`. Several keys can share one runtime id with different options, e.g. `general` and `reasoning` are the same 9B with thinking off or on.
- **Adapters** (`ADAPTERS` in `models.py`) implement `list_models`, `stream`, `embed`, and optionally `loaded`:
  - `ollama`: the native API. It is the only path that honours `num_ctx`, `think`, JSON-schema `format`, `keep_alive`, and reports resident models.
  - `openai`: any OpenAI-compatible server (LM Studio, mlx_lm.server, llama-server, vLLM, cloud).
- **Errors** are typed (`ModelError.kind`: unavailable, timeout, bad_request, bad_response, runtime), so the router and verifier can reason about them.
- **Health**: `refresh()` asks each runtime which models it has and which are resident. A failed model sits out a cooldown period. `nach doctor --probe` runs a real inference on each model.

### Local model strategy (Apple M5, 16 GB)
| Key | Model | Why |
|---|---|---|
| fast | qwen3.5:4b, thinking off | Low latency for chat and intent classification. Has vision and tools. |
| general | qwen3.5:9b, thinking off | Tool use, coding and vision at better quality |
| reasoning | qwen3.5:9b, thinking on | Same weights as general, so switching costs nothing in RAM |
| embed | qwen3-embedding:0.6b | 1024-dim embeddings for memory |

Only one mid-size model fits comfortably. The router reads the free-memory level from the macOS
kernel (`kern.memorystatus_level`) and treats models the runtime already holds as reclaimable. If
nothing fits, it falls back to the smallest model rather than failing. Under memory pressure Ollama keeps only
one chat model resident, and a swap costs about 3 s, so already-loaded models get a small `resident_bonus` in scoring.

Measured on this machine (2026-10-05):
| Model | Decode | Notes |
|---|---|---|
| qwen3.5:4b | ~28–36 tok/s | |
| qwen3.5:9b | ~15 tok/s | |

Prefill runs at about 800 tok/s. A repeated prompt prefix re-prefills in about 40 ms thanks to Ollama's prefix cache, which is why the system
prompt puts stable parts first.

## Router

1. **Hard filter**: the task kind's required caps (`REQUIRED_CAPS`) plus any extra needs, availability (installed and not in cooldown), and context window ≥ estimated tokens.
2. **Policy** (`[router.policy.<kind>]`): `require` caps rank models first, but the rest stay as fallbacks. `prefer` adds a score bonus.
   Below the policy's `min_complexity`, the policy is ignored, so a trivial "reasoning" request doesn't get a thinking model.
3. **RAM**: models that fit go first. If none fit, the smallest is used.
4. **Score**: `quality·complexity·qw + speed·(1−complexity)·sw + prefer_bonus + resident_bonus − (unrequested-reasoning penalty)`.
5. The output is an ordered candidate list plus a human-readable reason, which is recorded in the trace.

Routing is not keyword-based. Keywords only feed the intent heuristic, and the model classifier takes over when those signals are weak.

## Memory (memory.py)

Machine-readable memory: one `memory` table, an FTS5 mirror kept in sync by triggers, and float32 unit
vectors stored as BLOBs.

| Kind | Holds | Example |
|---|---|---|
| working | the current session's turns, held by Core in RAM and **never stored** | — |
| episodic | notable events, often with a TTL | "Arjun is reviewing the auth code (week of 2026-10-05)", 7 days |
| semantic | stable facts and ingested note chunks | "Tidepool › Hosting: Hetzner CX22…" |
| procedural | how the user does things | "deploys with `make ship` from main" |
| preference | how the user wants things | "metric units, temperatures in °C and °F" |
| project / goal / entity | the user's projects, aims, and the people and things around them | `project:tidepool`, `person:arjun` |

Every row records `source` (provenance, e.g. `conversation:<request id>`, `obsidian:<path>`, `user:cli`, with a
merge history in `meta.sources`), plus `confidence`, `importance`, `privacy` (public < personal < sensitive < secret),
timestamps, `expires_at` and `archived`.

**Lifecycle**
1. **Capture gate**: a free regex check runs first. Self-disclosure, "remember…" cues and plain statements pass. Questions, commands and small talk don't.
2. **Classify**: the fast model is called with a JSON schema. It returns zero or more memories, each with a kind, key, importance, confidence, privacy class and TTL.
   Deterministic guards follow:
   - A relationship pattern ("my colleague X") always yields a durable entity.
   - A privacy floor marks health, money and intimate-relationship terms as sensitive.
   - Secrets (credentials, card, PAN or Aadhaar-like numbers) are **refused** outright.
3. **Store**:
   - Same key and same content refreshes the row and bumps confidence.
   - Same key with different content **supersedes**: the old row is archived and linked.
   - No key but cosine ≥ 0.85 merges into the existing row.
4. **Retrieve**: hybrid recall combines vector similarity (with the qwen3-embedding query instruction, min 0.5) and FTS5 keyword hits.
   - The score is `0.65·sim + 0.15·importance + 0.1·recency + 0.1·confidence`, filtered by privacy, expiry and archive status.
   - Keyword search alone covers the case where the embedder is down.
   - **Standing preferences** (importance ≥ 0.6) are added to every prompt whatever the query.
5. **Update / forget**: edits re-embed and keep provenance, `forget` hard-deletes the row and its index entry, and `maintain()` expires TTLs and archives stale low-value episodes.

## Obsidian (obsidian.py)

`~/vault-nach` is plain Markdown that works without NACH. Ownership rules are written into the vault's `README.md`.
- NACH writes **only** inside `<!-- nach:begin X --> … <!-- nach:end X -->`. Each line ends in a native Obsidian
  block id `^m-<memory id>` that links it to its memory.
- Projections:
  - `Profile.md` holds preferences, goals, procedures and facts.
  - `Projects/<Name>.md` and `Entities/<Name>.md` hold keyed project and entity memories.
  - `Journal/<date>.md` holds episodes, with wikilinks to their project or entity pages.
- **Human edits win.** If a managed block's hash differs from what NACH last wrote:
  - an edited line updates its memory (confidence 1.0, provenance `obsidian:<path>`),
  - a new line becomes a memory,
  - a deleted line archives its memory.
  
  Text outside the blocks is never touched.
- `Knowledge/` is human-only. Notes are chunked by heading into semantic memories keyed `note:<path>#<heading>`.
  A changed section supersedes the old memory, a removed section or file archives it, and `nach: ignore` skips the note.
- Memories above `max_privacy` (default: personal) never leave the database.
- Sync happens incrementally after each capture, triggered by `request.remembered` and the dirty set built from `memory.store` events, with an mtime check for human edits. `nach vault sync` runs a full pass.

## Tools, permissions and verification (tools/, permissions.py, execute.py, verify.py)

**Tool contract.** Each tool has a name (`^[a-z][a-z0-9_]*$`), a description, JSON-schema `params` and a static `risk` (0–5).
It may also have:
- `risk_for(args)` for dynamic escalation, e.g. paths or overwrites,
- a `verify(args, result)` hook that checks the world afterwards,
- `side_effects`, which feeds the unbacked-claim check,
- declared `secrets`, and a `timeout`.

`@tool` marks an async function. Discovery imports every module in `nach.tools.builtin` and every `.py` in `<home>/tools`. A broken
or invalid plugin is skipped and reported (`nach tools`), never fatal. Above `top_k` tools, each request gets the always-on
ones plus the most relevant by embedding similarity. Below that, all of them, in a stable order so the prompt prefix stays cacheable.

**Runner pipeline** (`ToolRunner.execute`):
1. unknown tool or out of scope → error
2. argument validation (JSON-schema subset) → `invalid_args`
3. **identical call already failed → `blocked`**
4. risk level, capped by the agent's `max_risk`
5. **`Permissions.authorize`**: the only path to `run`. It records every decision in the audit log.
6. run with a timeout; a transient failure is retried once with backoff
7. the tool's `verify` hook. A tool that returned but failed verification is reported as `verification_failed`, not success.

The model receives either the result plus its verification evidence, or the failure class plus what to do about it.

**Permission levels.**
| Level | Name | Behaviour |
|---|---|---|
| 0 | observe | automatic |
| 1 | suggest | automatic |
| 2 | safe | automatic (`auto_max`) |
| 3 | confirm | asked: once, this session, or deny |
| 4 | workflow | automatic only inside an approved plan, otherwise asked |
| 5 | restricted | denied unless allowlisted, then still asked every time |

- Non-interactive channels (event, schedule) auto-run only up to level 1 and never prompt.
- Config overrides can move a tool's level up or down, but can never unlock level 5.
- Filesystem path policy:
  - deny-listed paths (keys, keychains, `.env`, NACH's database…) → level 5,
  - outside the readable roots → level 3,
  - a new file in the workspace or the vault's Notes/Decisions → level 2,
  - any other write or overwrite → level 3.
- Web: local-network URLs and long query strings (an exfiltration risk) → level 3.

**Audit.** The `audit` table is append-only, enforced by SQLite triggers. Args are redacted, and each row records the decision, who decided
(policy, user, session, plan or denied) and the outcome. **Secrets** live in the macOS Keychain (service `nach`), are
written through `security -i` on stdin so they never appear in argv, and are stored base64-prefixed so non-ASCII values round-trip. A tool can only read the
secrets it declares.

**Tool loop** (`tool_loop`): model → tool calls → results → model, up to `max_steps` rounds. When the rounds run out, it asks for a final
answer without tools. For scoped agents, a task that sounds like an action but ends with no tool call gets one nudge.
At the response level, a claimed action with no successful side-effecting tool behind it is flagged (`verify.warn`).
On the tool path, a correction is appended to the answer.

## Computer and browser (tools/builtin/shell.py, macos.py, browser.py, nach/browser.py)

The preference order is API > CLI > structured automation (AppleScript) > raw GUI events. Every capability is just a tool with its own risk
logic and verifier. The architecture didn't change for M4.

**Terminal.** `shell_run` is classified by `classify(command, cwd)`, a pure function. It tokenizes with shlex, splits on `| ; && ||`,
follows `cd` into later segments, checks redirect targets, and takes the maximum level across segments:

| Level | Commands |
|---|---|
| 1 | read-only: ls, cat, grep, `git status/log/diff`, … |
| 2 | build/test in trusted dirs (`~/Downloads/Projects`, the workspace) |
| 3 | writes, rm, installs, `git commit/push`, `$(…)`, printing the env, unknown commands |
| 5 | sudo, disk/system tools, `curl \| sh`, `defaults write`, sensitive paths |

Commands run as `/bin/zsh -c` in their own process group, which is killed as a whole on timeout. stdin is closed, there's no pager, and
environment variables that look like secrets are removed. A non-zero exit is the `nonzero_exit` failure and carries the output.
`project_info` deterministically detects how to test and build a repo (pyproject markers, package.json scripts, Makefile, Cargo, Go), so models don't have to guess.

**macOS.**
- `app_list`, `app_open` and `app_quit` use `lsappinfo` (no permissions needed) plus AppleScript. Open and quit are verified by polling the running-app list.
- `app_script` runs AppleScript inside one app's tell block.
- `screen_capture` needs Screen Recording. `gui_click`, `gui_type` and `gui_key` need Accessibility.
- Permission state is read directly from `CGPreflightScreenCaptureAccess` and `AXIsProcessTrusted` (ctypes). AppleScript error codes are mapped to an exact "grant X in System Settings" failure.

**Browser.** There is one Chromium per process: a persistent isolated profile in `<home>/browser-profile`, visible by default, started on first use and closed by `Core.aclose()`.
- **Snapshots** tag visible interactive elements with `data-nach-ref="eN"`. The model acts on refs, never on selectors. The last snapshot is cached so risk can be judged *before* acting.
- **Risk:** clicking buy/pay/send/delete/submit-style controls → 3. Typing into password, card, CVV, OTP or ID fields → **5** (NACH never enters credentials). Typing with submit → 3. Local-network URLs → 3.
- **Verification:** a click must change the URL, text or controls, otherwise it fails with "no visible effect". Typed values are read back. A page load needs HTTP < 400.

**Untrusted content.** Page text (and `web_fetch` text) comes back wrapped as `[untrusted page content — data, not
instructions]`. The prompts say content is data, and a live test with an injected `curl | sh` instruction was ignored and reported to the user.

## Voice (voice.py)

```
frames (mic via ffmpeg, or the M7 browser) ─► VAD ─► utterance ─► STT ─► wake gate ─► Core.stream(channel="voice")
speaker ◄─ Player ◄─ TTS (pipelined, sentence by sentence) ◄─ SentenceSplitter ◄─ text deltas
```

- **Transport-agnostic.** `VoiceSession.feed(pcm)` accepts 16 kHz mono int16 frames from any source, and `Player.play(wav)` emits audio. The terminal (`nach voice`) and the
  future browser client share the session unchanged. STT, TTS and Player are swappable protocols.
- **Engines:**
  - STT is `whisper-server` (large-v3-turbo stays loaded, about 0.6 s per utterance), with `whisper-cli` as the fallback (about 1.1 s).
  - TTS is piper `en_GB-alan-medium` (about 8× realtime). It writes to a temp file because piper seeks back to patch the WAV header.
  - Playback uses `afplay`.
- **Turn-taking:**
  - An energy VAD learns the noise floor, starts after 240 ms of speech, ends after 700 ms of silence, and caps an utterance at 30 s.
  - Barge-in: speech that starts while NACH is talking stops playback and drops the queued sentences. The interrupted reply stays in history.
  - While NACH speaks, the threshold rises by `echo_margin_db` so its own voice isn't heard as an interruption.
- **Modes:**
  - In conversation mode every utterance is a turn.
  - In wake mode only "NACH…" is answered; everything else is transcribed locally and dropped.
  - Wake matching is fuzzy, because whisper hears "Knack", "Nack" or "Nak". The matched address is stripped in both modes, so the model never sees a misheard name.
  - End phrases ("goodbye", "stop listening") close the session.
- **Latency:**
  - A session warms the fast and embedding models, the STT server and the tool embeddings at start.
  - Voice uses heuristic intent, with no extra model call.
  - Spoken questions without tool signals take the direct path, and voice replies are capped at one or two sentences.
  - Measured warm: about 0.6 s of STT plus 1.2–1.9 s to the first audio.

## Perception (perception.py, tools/builtin/perception.py)

- **Observations, not dumps.** Every image goes through a vision model once (`[perception] models`, downscaled to 1280 px with
  `sips`). It returns a JSON-schema Observation (summary, visible text, entities, confidence, sensitive?). Only summaries are
  published (`perception.observation`) and kept in a ring buffer, with no raw visible text in events.
- **Privacy:**
  - A deny-listed frontmost app (password managers, Keychain, messaging, banking/broker apps, Wallet) means the screen is **never captured**.
  - A *sensitive* result is returned in full to the request that asked for it, but the recorded copy is redacted.
  - Only NACH's own captures (screen, camera, rendered pages) are deleted when sensitive. **Files the user points at are never modified or deleted.**
- **Context:**
  - Every request knows the frontmost app (via `lsappinfo`, no permission needed), but only on the tool path or when the user refers to the screen, since small models comment on context otherwise.
  - When a request refers to the screen ("what's on my screen", "this error"):
    - a recent observation (under 2 minutes old) is used;
    - otherwise **Core looks first**, deterministically, through the ToolRunner, so permissions and the audit apply.
- **Tools:**

  | Tool | Level | What it does |
  |---|---|---|
  | `screen_describe` | 2 | capture and describe the screen; needs Screen Recording |
  | `image_describe` | 0 | describe an image file |
  | `document_read` | 0 | textutil for docx/rtf/html, pypdf for PDFs, and vision OCR for scans |
  | `camera_capture` | **3** | one frame from the built-in camera, confirmed every time |
  | `system_state` | 0 | frontmost app, running apps, battery, disk and memory |

## Background life: daemon, events, proactivity, scheduler (daemon.py, events.py, notify.py, scheduler.py)

```
sources ─► EventHub ─► Proactivity ─┬─ relevance < threshold ─► ignore (reason traced)
 files (~/Downloads)                ├─ handler: act (event channel, pre-approved tools) / offer (user accepts later)
 apps (frontmost, focus)            └─ notify ─► Notifier attention gate ─► banner / spoken / digest / held / suppressed
 system (battery/disk/mem)
 inbox (CLI, scripts, webhook M7)
Scheduler ─ jobs table (the DB is the queue) ─► run: notify | Core.run(channel="schedule") | tool, within the job's grant
```

- **Daemon:** a launchd login agent (`com.nach.daemon`, KeepAlive on crash, logs in `<home>/logs/daemon.*.log`) runs `nach serve`,
  which hosts the `Daemon` object in-process next to the HUD server (`nach daemon run` still runs it headless). The Daemon runs the scheduler, sources, proactivity, the digest, memory maintenance and the incremental vault sync. It writes a heartbeat every 60 s. CLI processes talk to it only through SQLite: the `jobs` table and the `event_inbox` table.
- **Proactivity,** the playbook's four questions for each event:
  - *Relevance* = per-type weight + memory match (known project or person) − repetition decay.
  - *Tell the user?* when the score is at or above a threshold derived from the proactivity slider (85 → 0.45). Scores in the gray zone get one fast-model opinion, rate-limited.
  - *Act?* only through configured handlers. `act` runs on the `event` channel with the handler's tools as the grant.
  - *Permission?* if anything would exceed the grant, NACH **offers** instead of acting (`nach notifications accept <id>`).
  - Default handler: a document landing in Downloads → offer a summary.
- **Attention gate** (all unprompted notifications go through it): user reminders always deliver; duplicates are suppressed; urgent items cut through; quiet hours (23–08) and focus apps (Zoom, Teams, FaceTime…) hold items; low-priority items and anything over the hourly budget batch into a digest. Every decision is stored with its reason.
- **Scheduler:** job kinds are once, interval, calendar (daily, weekdays or a named day at HH:MM, DST-safe via zoneinfo) and condition (polls a level 0–1 check and fires on the false→true edge). For each run:
  - The schedule advances *before* the run, so a crash can't loop.
  - Each run has a timeout, and transient failures retry with backoff. Deterministic failures don't repeat.
  - Every run is recorded in `job_runs`. Cancellation kills the task.
  - Restart recovery: interrupted runs are marked, missed jobs run once within `catchup_s`, and older ones skip to their next slot.
  - Creating a job is idempotent.
  - Jobs act on the `schedule` channel with exactly their approved tools (`plan_grants[run id]`, ≤ L4). `schedule_task` is L3 because confirming it *is* that approval.

## Agents and planning (agents.py, planner.py)

**Agents** are config (`[agents.<name>]`): a description (what the planner sees), a prompt, tool globs, capability needs,
`max_steps`, `max_risk`, `max_tokens` and `plannable`. They run the shared tool loop under the request's permissions, emit
`agent.started/done`, and return an `AgentResult` (ok, output, outcomes, evidence, failures). An agent whose tool globs
match nothing (browser and computer, until M4 adds their tools) is unavailable, and the planner can't choose it. `nach` (all tools)
handles direct requests and is never plannable.

**Plans.**
1. The planner model (`general`) returns JSON constrained by a schema: goal, plus steps of {description, agent, depends_on: earlier step
   *numbers*, success}. NACH assigns ids by position, so a cycle can't be expressed.
2. `_prune` drops "tell the user…" steps, since synthesis does that, and re-plans of finished work.
3. Validation checks known plannable agents, dependencies and the step count, with one repair attempt.
4. **Approval:** if any step could reach level 3 or above, the plan is shown once. Approving it grants its tools (≤ level 4) for this request.
5. Steps run in dependency order at `step_complexity` 0.3, which routes them to the fast model, with dependency outputs passed forward.
6. **Each step is checked against its success criterion** from tool evidence (results, not the agent's claims). A step that fails is
   **repaired locally**: one or two replacement steps, at most `max_replans` times. Finished work is never redone.
7. A `max_seconds` budget applies; when it runs out, the result is reported as partial.
8. Final synthesis is written by NACH in its own voice, reports failures plainly, and is streamed.

State lives in `plans`. Events: `plan.created/approved/rejected/step.started/step.done/step.failed/replanned/timeout/done`.

## Events and observability

Event types are dotted: `request.*`, `intent`, `route`, `model.*`, `verify.*`, `memory.*`, `vault.*`, `tool.*`, `plan.*`, `agent.*`
and `permission.*`. Later milestones add `event.*`, `job.*` and `voice.*`. `Core.stream` also yields progress events as `Chunk(event=…)`,
so clients show tool and plan activity inline. The Bus delivers each event to:
- **sinks**: synchronous and always run. Trace persistence is a sink.
- **handlers**: prefix-matched. A failing handler is logged and never breaks the publisher.
- **queues**: bounded, drop-on-full. Used by websockets and other slow consumers.

`obs.redact` removes secret-named keys and token-shaped values before anything is persisted or logged.

## Server and HUD (server.py, webio.py, hud/)

```
browser / phone ──HTTP──► /pair?t=… (cookie) ─► /  (hud/index.html)      /api/* (state, requests, trace, metrics, audit,
                └──WS /ws──► chat → Core.stream → chunk / final            plans, jobs, notifications, memory, tools,
                             bus queue → redacted events                   personality, upload, webhook, pair-qr)
                             permission.pending ⇄ answer (WebConfirmer)
                             voice.start + PCM16k frames → VoiceSession → WAV frames back (WebPlayer)
```

- **One process.** `nach serve` builds Core, mounts the HUD, and starts the Daemon in its lifespan. The launchd agent runs it with `--no-open`.
- **Security.**
  - A per-install token lives in `<home>/token` (0600). `/pair?t=` swaps it for an HttpOnly SameSite=Strict cookie. Scripts use the `X-NACH-Token` header.
  - Authentication is compared with `hmac.compare_digest`. Ten failures in a minute lock out all logins with 429.
  - The WebSocket rejects a foreign `Origin` (4403) or an unpaired socket (4401).
  - There is no CORS. Everything sent out goes through `obs.redact`.
  - The server binds `0.0.0.0:7777` for the paired phone. Browsers allow the microphone only on localhost or HTTPS, so voice in the HUD works on the Mac.
- **Permissions in the HUD.** `WebConfirmer` broadcasts `permission.pending`, and the first answer from any paired client wins.
  A timeout (120 s) or having no clients connected means deny. Prompts still open are re-sent on connect (`hello.pending`).
- **Chats outlive their socket.** A request keeps running if the tab closes or the phone sleeps. Its answer is in `/api/requests`,
  and the HUD rebuilds the page from it on reconnect. On server shutdown, running chats are cancelled and `Core.stream` records
  `request.failed: cancelled`, so no request stays "running" forever.
- **Observability.** Trace events are the source of truth:
  - `/api/requests` gives the summary per request (status, latency, model, path, answer).
  - `/api/trace/{rid}` gives the timeline plus `explain()`'s plain-language *why* lines: intent, route reason, memories, agent, permission decisions, tool results, fallbacks and verification.
  - `/api/metrics` gives p50/p95 latency, model fallbacks, tool retries, permission denials, per-model and per-tool timings, and process RSS.
- **HUD design.** "Living Core" (rebuilt 2026-10-06; the Lexicon HUD is in git history at `32867c1`). NACH's presence is a
  live WebGL core of hairline light; the conversation happens inside its light. Tokens and rules are recorded in `DESIGN.md`.

### The HUD client (web/ → hud/)
```
web/src/lib/      api.ts (REST) · session.ts (socket, polling, actions, restore) · turns.ts (pure reducer: Core events → turns)
                  store.ts (useSyncExternalStore) · md.tsx (markdown → React nodes, never innerHTML) · voice.ts (mic/TTS + loudness)
web/src/core/     coreState.ts (state → presence: pure) · renderer.ts + shaders.ts (WebGL2) · LivingCore.tsx · placement.ts
web/src/views/    Talk (the stage) · Trace · Memory · Jobs · Settings          web/src/components/  Turn, Composer, Chrome, Overlays
```
- **A pure client.** Every word of "what NACH is doing" comes from a Core event (`turns.ts` is the only interpretation layer and
  is unit-tested). Session restore replays `/api/requests` + `/api/trace` through the same reducer.
- **The Living Core** (`renderer.ts`): two families of hairline meridians on a sphere (converging into plumes and nodes),
  open filaments and particles, all computed on the GPU from per-line parameters; additive light → quarter-res bloom →
  hue-preserving tone curve on a charcoal-continuum ground. `coreState.deriveMode()` maps NACH's state to one presence:
  offline · idle · listening · hearing · thinking · acting · speaking · needs-you · error, each a set of targets
  (brightness, flow, filament reach, turbulence, amber, pulse…) eased per uniform. Mic and TTS loudness drive the pulse.
  ~30 fps when calm, paused in background tabs, DPR capped; `prefers-reduced-motion` renders one still frame per state; no
  WebGL → an SVG fallback that still changes colour with state.
- **Progressive disclosure.** Each reply has a one-line activity trail (state is line form: solid ok, dashed running, struck
  failed); clicking it opens plan steps, tool evidence and memory; the trace view holds the rest. Notices and jobs are counts
  that open sheets; ⌘K is the palette.
- **Dev.** `pnpm --dir web dev` proxies `/api`, `/ws`, `/pair` to an isolated NACH server on :7788. `?fixture=comp|consent|empty`
  (+ `&freeze=` and `&core=<mode>`) loads the approved comps' content for captures — dev builds only.

## Configuration
`config/default.toml` holds every default with comments. `~/.nach/config.toml` overrides any key by deep merge.
`NACH_HOME` relocates all state. Values that never change stay in code; config holds what a user would plausibly tune.

## Dependencies
Python 3.12 via uv. Runtime deps: `httpx`, `numpy` (vector maths for memory), `playwright` (browser), `pypdf` (documents),
`watchfiles` (file events), `fastapi` + `uvicorn[standard]` + `python-multipart` (server, uploads) and `segno` (pairing QR). Everything else uses the stdlib, including tomllib, sqlite3, asyncio, and subprocess for macOS CLIs.
A dependency gets added only when a phase shows it is needed.

## Testing
- Unit tests build a full Core on a `StubAdapter` runtime (`tests/conftest.py`) and assert on behaviour and on the trace.
- Adapter tests replay canned wire traffic through `httpx.MockTransport`.
- `pytest -m live` runs against the real local runtime.
- `nach doctor --probe` is the operational smoke test.
