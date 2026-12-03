---
name: NACH HUD
description: A presence, not a dashboard. A Living Core of hairline light is the stage, and the conversation happens inside its light.
colors:
  ground: "#070e14"
  ground-canvas: "#061520"
  ground-2: "#0c1720"
  ground-3: "#12202b"
  ink: "#eaf2f6"
  ink-2: "#a3b3bf"
  ink-3: "#788c9c"
  rule: "rgb(158 200 222 / 0.14)"
  rule-2: "rgb(158 200 222 / 0.28)"
  cyan: "#5fcdf2"
  ice: "#c4f0ff"
  signal-live: "#62e2f5"
  signal-idle: "#8fb7c8"
  amber: "#f2b45a"
  amber-hover: "#f6c477"
  amber-ink: "#1b1306"
  coral: "#f2896f"
typography:
  wordmark:
    fontFamily: "Mona Sans Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(0.90625rem, 1.2vw, 1.15625rem)"
    fontWeight: 400
    letterSpacing: "0.63em"
    fontVariation: "'wdth' 87.5"
  display:
    fontFamily: "Mona Sans Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(1.75rem, 2.4vw, 2.375rem)"
    fontWeight: 400
    letterSpacing: "-0.015em"
  headline:
    fontFamily: "Mona Sans Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(1.125rem, 1.628vw, 1.625rem)"
    fontWeight: 400
    lineHeight: 1.42
    letterSpacing: "-0.012em"
  title:
    fontFamily: "Mona Sans Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(1.0625rem, 1.3vw, 1.3125rem)"
    fontWeight: 500
    lineHeight: 1.35
  body:
    fontFamily: "Mona Sans Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(0.9375rem, 1.263vw, 1.25rem)"
    fontWeight: 420
    lineHeight: 1.4
  ui:
    fontFamily: "Mona Sans Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "clamp(0.84375rem, 1.04vw, 1rem)"
    fontWeight: 400
  label:
    fontFamily: "Mona Sans Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 500
  data:
    fontFamily: "Red Hat Mono Variable, ui-monospace, SF Mono, Menlo, monospace"
    fontSize: "clamp(0.75rem, 0.9vw, 0.875rem)"
    fontWeight: 400
rounded:
  xs: "4px"
  sm: "6px"
  md: "8px"
  lg: "12px"
  composer-phone: "14px"
  sheet-phone: "16px"
  pill: "999px"
spacing:
  edge: "clamp(16px, 1.5625vw, 28px)"
  column: "min(42.2vw, 676px)"
  topbar: "clamp(48px, 3.39vw, 56px)"
  strip: "clamp(50px, 3.65vw, 60px)"
  turn-gap: "clamp(36px, 3.3vw, 52px)"
  page: "min(1120px, calc(100vw - 48px))"
components:
  button-primary:
    backgroundColor: "{colors.amber}"
    textColor: "{colors.amber-ink}"
    rounded: "{rounded.sm}"
    padding: "0 18px"
    height: "40px"
  button-primary-hover:
    backgroundColor: "{colors.amber-hover}"
  button-ghost:
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "0 18px"
    height: "40px"
  button-text:
    textColor: "{colors.ink-2}"
    padding: "0 10px"
    height: "40px"
  button-cyan:
    textColor: "{colors.ice}"
    rounded: "{rounded.sm}"
    padding: "0 18px"
    height: "40px"
  consent-block:
    backgroundColor: "{colors.ground-2}"
    textColor: "{colors.ink}"
    typography: "{typography.title}"
    rounded: "{rounded.md}"
    padding: "20px 22px 18px"
  composer:
    textColor: "{colors.ink}"
    height: "60px"
    width: "min(62.8vw, 1000px)"
  instrument-strip:
    textColor: "{colors.ink-2}"
    typography: "{typography.data}"
    height: "{spacing.strip}"
  top-bar:
    textColor: "{colors.ink-2}"
    typography: "{typography.ui}"
    height: "{spacing.topbar}"
  sheet:
    backgroundColor: "{colors.ground-2}"
    textColor: "{colors.ink}"
    width: "min(440px, 92vw)"
  palette:
    backgroundColor: "{colors.ground-2}"
    rounded: "{rounded.lg}"
    width: "min(640px, 92vw)"
  suggestion:
    textColor: "{colors.ink-2}"
    rounded: "{rounded.pill}"
    padding: "8px 14px"
  field:
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "44px"
  tab-bar-active:
    textColor: "{colors.ice}"
---

# Design System: NACH HUD

## Overview

**Creative North Star: "The Living Core"**

NACH is a presence, not a dashboard. A WebGL2 sphere of icy-cyan hairline filaments, the Core, is the only light source on a cool blue-black charcoal continuum with faint vertical banding and a soft vignette. The conversation sits inside the Core's dark interior: a single centred reading column, no bubbles, no cards. When nothing is happening the Core is almost dormant. When NACH works it brightens, flows and fans out. When NACH needs a decision, its interior turns amber and the consent block takes the stage.

Everything else is quiet: cool off-white ink, 1px hairlines, and data set in mono only where it is data. State is carried by line form (solid, dashed, struck, doubled), so it reads without relying on hue. The chrome (top bar, composer) is translucent and blurred, so the Core's glow passes through it but its line detail does not. Detail is always one step deep: the activity trail opens the steps, and the steps link to Trace.

The build rejects the chat-bubble column, the card-grid AI dashboard and sci-fi HUD rings.

**Key Characteristics:**
- One light source (the Core) on a charcoal continuum.
- Icy cyan means live, amber means needs you, coral means failed. Nothing else is coloured.
- State is line form: solid done, dashed and animated running, struck failed, doubled amber waiting.
- Hairlines, not boxes, on the stage. The pending consent block is the only bordered container there.
- Mona Sans for words, Red Hat Mono for data. Sizes are fluid in vw, measured from the comp.
- Reduced motion still gets one distinct still frame per Core state.

## Colors

A cool, nearly monochrome blue-black world. The only colour is the Core's light, plus two signal hues.

### Primary
- **Core Cyan** (cyan): the live colour. Used for running trail items, the focus ring, the text caret, the composer's focus edge, the active mic, slider ranges and selected rows. In the shader, the Core's filaments are cyan with an ice heart.
- **Ice** (ice): the brightest ink. Used for links, inline code, the send arrow, the phone's active tab, positive outcomes ("allow", "ok") and the active job state. It is ice rather than white, so the brightest marks still belong to the Core.

### Secondary
- **Needs-You Amber** (amber): reserved for "needs you". It appears in the Core's interior in the needs state, on the consent block's edge and primary button, on the status dot, on the doubled waiting rule, on hot notice counts, on urgent-notice dots and on waterfall wait bars. Text on amber is **Amber Ink** (amber-ink).

### Tertiary
- **Fault Coral** (coral): used only briefly. It marks failed trail items, failed steps and runs, deny records, a missing model in the strip, a level-5 consent edge, and the Core's short error flicker.

### Neutral
- **Charcoal Continuum** (ground, ground-canvas): the page ground. The CSS ground sits behind the canvas, and the shader paints ground-canvas with a vignette from 0.78 to 1.0 plus vertical banding.
- **Deep Panel** (ground-2): the solid ground of sheets, the palette and the pending consent block.
- **Raised Panel** (ground-3): reserved tonal step.
- **Ink, Ink 2, Ink 3** (ink, ink-2, ink-3): primary text, secondary text (user lines, trail, meta) and tertiary text (timings, placeholders, captions).
- **Hairline, Hairline Strong** (rule, rule-2): 1px dividers. Use rule for structure and rule-2 for separators that must be seen, such as trail ticks, composer edges and ghost borders.
- **Signal Live, Signal Idle** (signal-live, signal-idle): status-dot fills only.

### Named Rules
**The One Light Rule.** The Core is the only light source. Surfaces never glow by themselves. The one sanctioned glow is the status dot's halo, which encodes live state; its detector exception is recorded in `.impeccable/config.json`.

**The Amber Is Attention Rule.** Amber appears only when NACH is waiting on the user. The phone's active tab is ice, not amber. Don't use amber for emphasis, brand or hover.

**The Brief Coral Rule.** Coral marks a failure on the item that failed, and the Core's error state lasts 1.6s. Don't use coral for warnings or emphasis.

## Typography

**Display Font:** Mona Sans Variable (ui-sans-serif, system-ui)
**Body Font:** Mona Sans Variable
**Label/Mono Font:** Red Hat Mono Variable (ui-monospace, SF Mono, Menlo)

**Character:** A modern grotesk set at reading weight with slight negative tracking, next to a soft, humanist mono that only ever carries data. The wordmark is the one stretched voice: semi-condensed and widely tracked.

### Hierarchy
- **Wordmark** (400, semi-condensed width 87.5%, tracking 0.63em, with the same negative right margin): "NACH" in the top bar only.
- **Display** (400, clamp up to 2.375rem): page headings for Trace, Memory, Jobs and Settings. The empty-state greeting is one step smaller (clamp 1.5–2.125rem).
- **Headline** (400, 1.628vw, line-height 1.42): NACH's reply. It is the largest running text on Talk.
- **Title** (500, 1.3vw): the consent question, sheet and settings headings (1.125rem), and the Trace request (400, 1.7vw).
- **Body** (420, 1.263vw, line-height 1.4): the user's line, which is quieter (ink-2) and smaller than the reply. Page body is 0.9375–1.0625rem.
- **UI** (1.04vw): the status word, ⌘K hint and nav (weight 460, 0.99vw).
- **Label** (0.8125rem, 500 when it is a heading): table heads, detail headings and captions. Always sentence case.
- **Data** (Red Hat Mono, 0.9vw): the activity trail, instrument strip, tool names, timings, paths, consent target, IDs and table timestamps.

### Named Rules
**The Mono Is Data Rule.** Red Hat Mono is only for machine facts: tool names, models, timings, paths, sizes and counts. Never use it as decoration, for labels or for headings.

**The Measured Scale Rule.** Talk sizes are fluid in vw, derived from the approved comp's cap heights: reply 1.628vw, user line 1.263vw, data 0.9vw. Each is clamped in rem. Keep the ratios when adding text to the stage.

## Layout

The app shell is a fixed three-row grid: top bar (topbar), stage, instrument strip (strip). The Core's canvas sits behind it, fixed, at z-index 0. On Talk, the shell lets pointer events through to the Core except on its own children.

- **Stage (desktop):** the Core's radius is min(40% of height, 27% of width), centred at 45.9% height, with a slight horizontal stretch on wide screens. The reading column (min(42.2vw, 676px)) is centred inside the shell and vertically centred when short. A reading band (column + 220px) darkens behind the column and masks out at the top and bottom. Once the conversation overflows (`data-dense`), the band deepens to a stronger vertical gradient. The scroller fades in 64px at the top and fades out above the composer.
- **Composer:** absolutely positioned 24px above the strip on the shell's lower edge, width min(62.8vw, 1000px).
- **Turn rhythm:** turn-gap between turns. User line, then the reply, 12–24px below, then the trail, 10–16px below.
- **Ambient placement:** on the other views, the Core retreats to the top-right (centre 90%/14%, dimmed to 0.34, no heart) and pages scroll in a 1120px container with a hairline-ruled page head. Trace and Settings use two-column splits (340px list + detail; 1.25fr / 1fr).
- **Phone (≤960px):** one column (100vw − 40px). The Core holds a header band under the top bar (radius min(24vw, 100px), mirrored by `--core-band`), and its light fades out below the band. The scroller starts beneath the band. The nav, strip and ⌘K are hidden. A 64px bottom tab bar (plus safe-area inset) replaces them. Sheets become bottom sheets, and consent actions become a 2-column grid with a full-width 48px primary.

There is only this one breakpoint in the build.

## Elevation & Depth

Depth is light, not shadow. The Core sits behind everything. Chrome is translucent ground with a backdrop blur (top bar: 50% ground, blur 18px; composer: 50% ground, blur 16px), so depth reads as frosted distance from the light. Text over the light is lifted by a soft dark halo, not a box. Only floating layers that leave the stage (sheets, the palette, the pending consent block) cast a soft, diffuse shadow. There are no hard or offset shadows.

### Shadow Vocabulary
- **Text halo** (`text-shadow: 0 0 1px rgb(2 10 16 / 0.85), 0 0 18px rgb(2 10 16 / 0.75)`): every conversation turn, so text stays legible over the filaments.
- **Consent lift** (`box-shadow: 0 18px 40px -18px rgb(0 0 0 / 0.8), 0 0 0 4px rgb(242 180 90 / 0.06)`): the pending consent block only.
- **Sheet** (`box-shadow: -24px 0 60px -30px rgb(0 0 0 / 0.9)`): side sheets.
- **Palette** (`box-shadow: 0 30px 80px -30px rgb(0 0 0 / 0.95), 0 0 0 1px rgb(0 0 0 / 0.4)`): the ⌘K palette.
- **Status halo** (`box-shadow: 0 0 10px 2px rgb(98 226 245 / 0.65)`, breathing to `0 0 4px 1px` at 0.3 opacity): the live status dot. Amber variant: `0 0 10px 1px rgb(242 180 90 / 0.6)`, steady.

### Named Rules
**The Frosted Chrome Rule.** Bars that overlay the Core are translucent with a backdrop blur, so the glow passes but the line detail doesn't. The instrument strip is the exception: it is a solid band (rgb(5 21 31)), because it carries data.

## Shapes

The form language is the line. 1px hairlines divide everything: page heads, list rows, table rows, the composer's top and bottom edges, the trail's separator ticks and the detail's left rule. Corners are soft and small where an interactive target needs an edge: 6px buttons and chips, 8px icon buttons, fields, consent and code blocks, 12px palette, pill suggestions and filter kinds. On the phone, the composer becomes a 14px-radius bordered capsule and sheets get 16px top corners. Circles are reserved for the Core, the status dot and the slider thumb.

**The Line Form Rule.** State is drawn, not coloured: solid line done, dashed animated line running (6px on, 5px off, 0.9s drift), struck text failed, doubled 1px rule waiting for you. The same grammar applies to trail items, detail steps (12px marks), job state lines (14px) and the waterfall.

## Components

### The Living Core
The signature component. It is the voice control and the state display at once.
- **Render:** WebGL2 filaments with bloom and a hue-preserving tone curve, so the brightest light reads as cyan-white and never blows out. If WebGL is unavailable, an SVG fallback is used on a radial ground (amber when needs, dimmed when offline).
- **States:** offline, idle, listening, hearing, thinking, acting, speaking, needs, error. Each has its own silhouette through `spread` (0.15 = one crisp ring for thinking … 2.6 = layered rings for speaking) and `ripple` (a standing wave for listening and hearing). Idle is nearly dormant (bright 0.36); offline is desaturated (0.2).
- **Motion:** per-uniform exponential springs. Attention arrives fast (amber 5/s, coral 9/s) and calm returns slowly (bright 2.2/s, open 1.6/s). Running tool count nudges `open` and `flow` within bounds. Under reduced motion, a fixed still frame per state.
- **Placement:** stage (desktop Talk), empty (the heart is shown, and it is a click target for voice), header (phone), ambient (other views).

### Top Bar and Status
- **Style:** a 3-column grid: brand and status, centred nav, ⌘K. Frosted ground with a rule bottom.
- **Status:** a 9px dot and a status word (UI size, ink-2). The dot is bright and steady; only its halo breathes (1.8s) while live. Idle uses signal-idle with no halo. Needs uses amber with a steady halo. Error uses coral. Offline uses ink-3.
- **Nav:** #c2ccd4, weight 460. Hover and current go to ink. The current page carries a 1px ink underline that overhangs by 8px.

### Conversation Turn
- **User line:** body size, ink-2, weight 420, with attachments in ink-3.
- **Reply:** headline size, ink. Bold is 560. Inline code is unfilled ice mono at 0.82em. Code blocks get a filled box (rgb(3 8 12 / 0.7), rule border, 8px radius) so they stay legible over the light. A failed turn drops the reply to ink-2.
- **In progress:** a "doing" line in ink-2 with mono elapsed time, and a 2px ice caret blinking on 1s steps.
- **Motion:** turns rise in (opacity, y 10px, 0.5s ease-out), except when replayed.

### Activity Trail
- **Style:** one line of data (mono, ink-2), with items separated by 1px rule-2 ticks. Each wrapped line's leading tick is clipped away.
- **States:** running is cyan with a dashed animated rule; waiting is amber with a doubled rule ("waiting for you"); failed is coral with struck text and the reason in ink-2. Timings are ink-3.
- **Disclosure:** the whole trail is the button. It expands a detail (left hairline, 16px indent) with steps, tool rows and a link to Trace. The detail height-animates over 0.3s.

### Consent Block
- **Pending:** the only bordered container on the stage. It has a 1px amber edge at 70%, a deep panel ground at 92%, 8px radius and the consent lift. It contains the title question, a meta line (level, mode, timeout), one mono target line, the reason, and "All arguments" behind a `details` disclosure. The actions are an amber primary ("Allow once"), a ghost button and a text "Deny". A level-5 request uses a coral edge.
- **Resolved:** collapses to a hairline-topped record (rule-2 top, no box, title 0.9375rem in ink-2).
- **Motion:** springs in (stiffness 380, damping 30, from y 8 and scale 0.985) and scrolls itself to centre.

### Buttons
- **Shape:** 6px radius, 40px minimum height, 0.9375rem at 500. Press nudges 1px down.
- **Primary:** amber on amber-ink. Only for "needs you" decisions.
- **Cyan:** ice text on 12% cyan with a 35% cyan border. The positive action outside consent (Save, Do it).
- **Ghost:** rule-2 border with ink text. Hover lifts the border to 50% and adds a 5% wash.
- **Text:** ink-2, which goes to ink on hover. **Danger** turns ghost or text coral and arms on the first press ("Cancel for good").

### Composer
- **Desktop:** sits between two rule-2 hairlines with no side edges, on frosted ground. It holds an attach button (with a hairline right divider), a textarea (1.1vw, cyan caret, ink-3 placeholder "Ask NACH, or drop a file"), the mic and send. Focus turns the edges cyan at 45%. A drag over it gives a cyan edge with a 6% wash. The mic is cyan when pressed and ice while speaking. A voice note floats above it in ice with a dark halo.
- **Phone:** a bordered 14px capsule on near-solid ground (94%). Attach and mic move to the right.
- **Attachment chips:** 6px, rule-2 border. Uploading chips use a dashed border, following the line-form rule.

### Instrument Strip
- **Style:** a solid band (rgb(5 21 31)) with a rule top. One line of mono data in #a2b1bc, with 1px rule-2 separators, holding the models, the memory meter, background, notices and jobs.
- **Meter:** a 3px track at 16% with an ink fill that eases over 0.8s.
- **Counts:** Notices and Jobs are buttons that open sheets. A hot count turns amber. A missing model turns coral.

### Sheets and Palette
- **Sheet:** the deep panel at the right edge (440px) with a rule-2 left border. The head has a 1.125rem/500 title. Rows are hairline-divided (notices, jobs, readouts with mono values). It slides 28px in over 0.34s and out over 0.2s. On the phone it becomes a bottom sheet (82vh max, 16px top corners, 40px slide up).
- **Palette:** ⌘K, centred at 14vh, 640px, 12px radius. The input is 1.0625rem over a rule. Items are 8px rows, and the selected item gets a 10% cyan wash with a cyan icon. Hints are mono. It fades and scales in over 0.24s.
- **Overlay:** rgb(2 6 9 / 0.55), fading. Everything is driven by Radix `data-state`, and it leaves faster than it arrives.

### Page Views (Trace, Memory, Jobs, Settings)
- **Trace:** a request list (selected row: cyan left rule and 7% cyan wash), the request title, mono meta, a numbered "why" list with mono counters, and a waterfall (a hairline track with bars: cyan for tools, ice for models, dashed amber for waits, coral for failures). Measures sit under hairline tops, events go in a ruled table, and the audit log uses ice for allow and coral for deny.
- **Memory:** a field (44px, 8px, rule-2, cyan focus), pill filter kinds (pressed: cyan 55% border and 8% wash), and hairline-ruled memories with mono meta and ice kind.
- **Jobs:** a ruled table with state lines (solid active in ice, dashed paused, ink-3 for done or cancelled). On the phone, rows become 2-column stacks.
- **Settings:** trait sliders (2px track, cyan range, 16px ice thumb with a cyan ring), radio cards (8px, cyan when checked), a pairing QR block and a hairline permission list.

### Empty State
The Core alone, with its heart shown, as a 220px circular voice target. Below it are a centred greeting (1.5–2.125rem, 400, balanced), an ink-2 line, and pill suggestions (rule-2 border, translucent ground; hover gives a cyan edge and wash). One thing owns the viewport.

### Tab Bar (phone)
Five equal tabs, each a 22px line icon over a 0.75rem label, 64px tall plus safe area. The bar has a near-solid ground (96%) and a rule top. Tabs are ink-2; the active tab is **ice**.

### Icons
One authored line set: a 24px grid, 1.5px stroke and round joins, as inline SVG. They are 20–22px in chrome and 16–18px in rows.

## Do's and Don'ts

### Do:
- **Do** let the Core be the only light. Signal state through Core params (`spread`, `ripple`, `amber`, `coral`) before adding UI.
- **Do** draw state as line form: solid for done, dashed and animated for running, struck for failed, a doubled amber rule for waiting.
- **Do** set every tool name, model, timing, path and count in Red Hat Mono at the data size. Set everything else in Mona Sans.
- **Do** keep stage text on the text halo, and let the reading band deepen under `data-dense` rather than adding panels.
- **Do** keep detail one step deep: trail, then detail, then Trace; one consent target line, then "All arguments".
- **Do** use frosted translucent ground (blur 16–18px) for chrome over the Core, and a solid band for the data strip.
- **Do** give every new Core state its own silhouette, so the still frame under reduced motion is distinct.
- **Do** honour `prefers-reduced-motion`: animations drop to 0.01ms, the caret stops, and the Core freezes on its still frame.

### Don't:
- **Don't** use amber for anything except "needs you". The phone's active tab is ice.
- **Don't** box content on the stage. Use hairlines. The pending consent block and code blocks are the only filled or bordered containers in the conversation.
- **Don't** fill inline code. It is ice mono on the ground.
- **Don't** use mono for labels, headings or decoration.
- **Don't** add chat bubbles, card grids or HUD rings and reticles.
- **Don't** make the status dot itself pulse. Only its halo breathes.
- **Don't** add hard or offset shadows. Depth is light, blur and soft diffuse lift.
- **Don't** leave coral on screen after an error has passed. It marks the failed item only.
