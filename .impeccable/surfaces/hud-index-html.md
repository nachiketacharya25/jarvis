---
version: 1
slug: "hud-index-html"
primary_target: "hud/index.html"
related_targets: []
---

# NACH HUD — surface brief

Scope: `hud/` (single-page client of NACH Core). Mode: **Operate** (conversation-first). User: the Mac's owner, talking to NACH as his main interface; sometimes on his phone over Wi-Fi.
Task: talk (text/voice), watch what NACH is doing and why, answer permission prompts fast, check jobs/notices/memory, explain any request.
Constraints: no build step, offline fonts, server-side redaction, voice only on the Mac (localhost), permission prompts time out to deny.

## Direction contract
THESIS: The conversation is set like a nineteenth-century lexicon, rendered in warm dark: each request is a headword, NACH's reply is the definition at a fixed measure, and everything NACH did is the entry's apparatus (numbered senses for plan steps, evidence notes, "see also" for recalled memory, struck-and-replaced errata for corrections). This refuses the chat-bubble column and the sci-fi dashboard.
OWN-WORLD: The ground is the dark of an unlit page (#1b1916) with ivory ink (#ece4d6), engraved hairline rules and double-rule frames, and a drawn fleuron. Old Standard TT is the serif voice; Schibsted Grotesk takes small spaced caps and data. Amber (#d4a259) marks only what is happening now and the primary action. All other colour is quarantined inside bordered plates, and load is drawn as engraved hatch density.
STORY: The user asks and watches the entry set itself: the definition streams in and the apparatus accrues beneath it. Consent arrives as a plate inside the entry. The guide words and the shoulder index show where they are in the session, and the plates show what the machine is doing.
FIRST VIEWPORT: There are three columns. On the left is a shoulder index of the session's headwords, with the current range ruled. In the centre, a head rule carries guide words (the first and last request in view) around a small NACH masthead, with entries below at 66 characters and the composer pinned at the column's foot (Ask in amber, Voice secondary). On the right is a column of plates: Plate I System (resident model, RAM as hatch density), Plate II Activity (live tool and plan rows that change in place), Plate III Notices, Plate IV Jobs. On a phone this becomes one column, with plates in a drawer and a bottom navigation bar.
FORM: Lexicon Page (rw-lexicon-shoulder-and-plate) — challenger chosen by user in round 2 (roll seed 3da40c46, reroll 1). Signature interaction: guide words recomputed from the entries in view as you scroll; entry apparatus sets line by line as the trace streams. Motion grammar: a page passing (short vertical clip-reveal), never a fade.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

## Unresolved
- Phone voice needs HTTPS (deferred).
