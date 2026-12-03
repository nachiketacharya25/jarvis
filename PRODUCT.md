# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack
React + TypeScript + Vite + Motion, with Tailwind v4 tokens. The source is in `web/` and `pnpm --dir web build` writes the static app into `hud/`,
which NACH's local FastAPI server serves (`nach/server.py`). The build output is committed, so the server never needs Node. The frontend is
a pure client of NACH Core over REST + WebSocket and contains no intelligence. The user chose this stack for the Living Core rebuild (2026-10-06).

## Users
One person: the owner of the Mac NACH runs on. He's a developer who builds his own projects (fintech, side projects) and uses NACH as his
personal AI system. The HUD is his **main way to talk to NACH**: he opens it deliberately to chat or speak with it, and keeps it around while
NACH works. He sometimes uses it from his phone on the same Wi-Fi to chat, read notifications and answer permission prompts. Voice
works only on the Mac, because browser microphones need localhost or HTTPS.

## Product Purpose
NACH is a local-first personal AI system inspired by JARVIS, FRIDAY and TARS. It runs on the user's own Mac with local models, remembers him,
plans and acts on his computer, browser, files and schedule under explicit permissions, and verifies what it did. The HUD makes that
conversation, and what NACH is doing about it, visible and controllable. Success means the user can talk to NACH, see what it is
doing and why, approve or deny consequential actions in a moment, and trust what it reports.

## Positioning
It's not a chatbot window. Everything runs locally on the user's machine (Ollama models, SQLite memory, an Obsidian vault). Every action passes a
permission level (0–5) and an append-only audit. Every claim of an action is backed by a verified tool result. The HUD is where those
guarantees become visible: tool evidence, permission prompts, plan progress and an explanation trace for any request.

## Operating Context
- A browser tab on the Mac at `http://127.0.0.1:7777`, opened through `nach serve` or the always-running login agent. Pairing uses a per-install token.
- Optionally the user's phone on the LAN, after scanning a pairing QR.
- Conversation is the centre. While NACH works, the HUD shows:
  - streamed replies and tool calls with their level and verification evidence;
  - multi-step plan progress;
  - memory recalled or stored;
  - background notifications (with why something was held) and scheduled jobs;
  - the voice state (listening, thinking, speaking, interrupted).
- Permission prompts (level 3+) must be answerable from the HUD on either device. An unanswered prompt times out to "deny".
- Secondary views: the trace explorer ("why did NACH do that"), memory browser, jobs, and settings (personality sliders, pairing).

## Capabilities and Constraints
- **Models are local and sometimes slow.** The 4B answers in seconds; the 9B, vision and plans take 10–60 s or more. The HUD must make waiting legible: what NACH is doing right now, not a generic spinner.
- **Personality is configurable:** humor, sarcasm, formality, directness, verbosity and proactivity, from 0 to 100. Defaults: 80/50/35/95/15/85.
- **Permission levels:** 0 observe, 1 suggest, 2 safe, 3 confirm, 4 approved workflow, 5 restricted.
- **Server-side redaction is mandatory.** The HUD never shows unredacted secrets.
- **Offline-first.** No external CDNs at runtime are required for core function.

## Brand Commitments
- **Name:** NACH, written in uppercase.
- **Personality:** witty, direct, concise, honest, calm and context-sensitive. No fake enthusiasm, and no jokes in serious moments.
- **Inspirations:** JARVIS (competence), FRIDAY (speed) and TARS (honesty, deadpan).
- The wordmark is NACH in widely tracked expanded capitals. Colours and fonts are recorded in DESIGN.md.
- **Visual direction pinned by the user (2026-10-06):** "Living Core". NACH's presence is a living core of hairline light, with the conversation happening inside its light. Quiet when idle, alive when working, amber only when it needs the user. It replaced the earlier "Editorial dark" Lexicon HUD, which the user rejected as feeling like a document, lifeless and cramped. Still ruled out: excessive neon, random gradients, fake holographic clutter, the generic AI-dashboard look, a ChatGPT clone, and animation that doesn't communicate state.

## Evidence on Hand
Real system data is available through the API: trace events, audit rows, plans, jobs, notifications, memories and tool listings, from `~/.nach/nach.db`.
There are no testimonials, metrics or marketing claims, and none should be invented.

## Product Principles
1. **Conversation first, machinery visible on demand.** The user came to talk; the evidence is one glance away, never in the way.
2. **Show what is true.** Display verified evidence, real state and real reasons. Never decorative status.
3. **Make waiting legible.** Local models are slow at times, so always say which step NACH is on.
4. **Consent is a first-class moment.** Permission prompts are clear, calm, reversible where possible, and never buried.
5. **One NACH everywhere.** The same voice and behaviour across the Mac, the phone and speech.

## Accessibility & Inclusion
Solid defaults:
- WCAG AA contrast;
- complete keyboard operation with visible focus;
- semantic landmarks;
- aria-live for streamed replies and prompts;
- `prefers-reduced-motion` respected;
- touch targets of at least 44 px on the phone.
