---
name: NACH HUD
description: The conversation with a local AI, set as a lexicon page in warm dark.
colors:
  ground: "#1b1916"
  ground-2: "#221f1b"
  ground-3: "#2a2621"
  ink: "#ece4d6"
  ink-2: "#c4b8a6"
  ink-3: "#a3978a"
  rule: "#3b352e"
  rule-2: "#544b41"
  amber: "#d4a259"
  amber-2: "#e6bb7a"
  amber-ink: "#1b1916"
  verm: "#d9694c"
  emerald: "#6eb48c"
  sepia: "#b48a62"
typography:
  display:
    fontFamily: "Old Standard TT, Iowan Old Style, Palatino Linotype, Palatino, serif"
    fontSize: "clamp(2.6rem, 6vw, 4.2rem)"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.02em"
  headline:
    fontFamily: "Old Standard TT, Iowan Old Style, Palatino Linotype, Palatino, serif"
    fontSize: "1.7rem"
    fontWeight: 700
    lineHeight: 1.2
  title:
    fontFamily: "Old Standard TT, Iowan Old Style, Palatino Linotype, Palatino, serif"
    fontSize: "1.5rem"
    fontWeight: 700
    lineHeight: 1.25
  body:
    fontFamily: "Old Standard TT, Iowan Old Style, Palatino Linotype, Palatino, serif"
    fontSize: "1.0625rem"
    fontWeight: 400
    lineHeight: 1.62
    fontFeature: "\"kern\", \"liga\", \"onum\""
  citation:
    fontFamily: "Old Standard TT, Iowan Old Style, Palatino Linotype, Palatino, serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Schibsted Grotesk, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.72rem"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "0.16em"
  data:
    fontFamily: "Schibsted Grotesk, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "\"tnum\""
  mono:
    fontFamily: "ui-monospace, SF Mono, Menlo, monospace"
    fontSize: "0.78rem"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  control: "1px"
  inset: "2px"
  indicator: "50%"
spacing:
  u: "12px"
  plate: "18px"
  gap: "48px"
  measure: "66ch"
components:
  button-primary:
    backgroundColor: "{colors.amber}"
    textColor: "{colors.amber-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "0.45rem 1.15rem"
    height: "2.6rem"
  button-primary-hover:
    backgroundColor: "{colors.amber-2}"
  button-secondary:
    backgroundColor: "{colors.ground-3}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.45rem 1.15rem"
    height: "2.6rem"
  button-quiet:
    textColor: "{colors.ink-2}"
    rounded: "{rounded.control}"
    padding: "0.45rem 0.6rem"
    height: "2.6rem"
  plate:
    backgroundColor: "{colors.ground-2}"
    padding: "18px 18px 16px"
  composer-input:
    backgroundColor: "{colors.ground-2}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.8rem 1rem"
  chip:
    backgroundColor: "{colors.ground-2}"
    textColor: "{colors.ink-2}"
    padding: "0.25rem 0.25rem 0.25rem 0.6rem"
---

# Design System: NACH HUD

## Overview

**Creative North Star: "The Lexicon Page"**

The HUD is a nineteenth-century dictionary page printed in warm dark. Each request is a headword, NACH's reply is the definition, set at a fixed measure, and everything NACH did is the entry's apparatus: numbered senses for plan steps, tool evidence, "See also" for recalled memory, and errata for corrections. Around the entries, a shoulder index lists the session's headwords, a guide-word head rule names the range in view, and engraved plates show the machine's state.

The page is quiet and ruled, not lit. Ivory serif ink on an unlit-page ground carries the reading. A small spaced sans carries labels and data. Hairline rules and double-ruled frames do the structural work that shadows and fills do elsewhere. Amber is the only accent, and it marks what is happening now and the primary action. Every other colour is a state. The world refuses chat bubbles, the sci-fi dashboard, neon, gradients and decorative motion.

**Key Characteristics:**
- Serif reading voice (Old Standard TT) with a spaced-caps sans for labels and data (Schibsted Grotesk), both self-hosted.
- Structure comes from hairline rules, double rules and offset outlines. There are no shadows and no rounded cards.
- Amber means "now" or "the primary act". Vermilion, emerald and sepia mean state.
- A three-column page: shoulder index, entries at 66ch and a column of plates.
- Motion is a page passing (a short vertical clip-reveal), and it only ever reports state.

## Colors

The palette is a warm charcoal page with ivory ink in three strengths, two rule weights, one amber accent and three state inks.

### Primary
- **Lamp Amber** (amber): the current thing and the primary action. Used for the Ask button, the selected nav item's underline, the live index row and its dot, the running step number, the working line, the streaming caret, focus rings, the text caret and the frame of a pending consent plate. **Lit Amber** (amber-2) is its hover state only. **Amber Ink** (amber-ink) is the text colour on an amber fill.

### Tertiary (state inks)
- **Vermilion** (verm): failure, denial, danger and the restricted level. Used for a failed status dot, a failed step's strike-through, an urgent notice title, a dropped connection, the Deny button, a level-5 consent frame and "deny" in the permission log.
- **Engraver's Emerald** (emerald): something succeeded or is resident. Used for an ok status dot, a model held in memory and "allow" in the permission log.
- **Sepia** (sepia): something was held back, and load. Used for the hatch strokes of the memory meter and the reason line of a held or batched notice.

### Neutral
- **Unlit Page** (ground): the page, the sticky bars and the drawer.
- **Plate Ground** (ground-2): plate interiors, the composer, the search field, chips and code.
- **Control Ground** (ground-3): the fill of secondary buttons and disabled primary buttons.
- **Ivory Ink** (ink): headwords, definitions and values.
- **Faded Ink** (ink-2): citations, secondary text and plate titles.
- **Pale Ink** (ink-3): metadata, labels, plate numbers and placeholders. It still meets AA on the ground.
- **Hairline** (rule): row dividers and the outer line of a double frame.
- **Strong Hairline** (rule-2): the inner line of a double frame, the double head rule, the composer's top rule and slider tracks.

### Named Rules
**The Lamp Rule.** Amber is only for what is happening now or for the one primary action in view. If nothing is running and there is no action, no amber shows except the fleuron in the wordmark.

**The State Ink Rule.** Vermilion, emerald and sepia always encode a state. They are never used for a heading, an ornament or emphasis. If a new state needs a colour, map it to one of these meanings, or use ink weight instead.

## Typography

**Display Font:** Old Standard TT (with Iowan Old Style, Palatino), at weights 400, 400 italic and 700
**Body Font:** Old Standard TT
**Label/Data Font:** Schibsted Grotesk (with system-ui), at weights 400 to 700
**Mono:** ui-monospace (with SF Mono, Menlo), for tool arguments and code

**Character:** A high-contrast Didone-era dictionary serif carries everything the user reads. A compact grotesk in spaced capitals carries everything the user scans.

### Hierarchy
- **Display** (700, clamp(2.6rem, 6vw, 4.2rem), 1): only for the empty-state front matter "NACH *n.*".
- **Headline** (700, 1.7rem, 1.2): view titles (Trace, Memory, Jobs, Settings).
- **Title** (700, 1.5rem, 1.25): entry headwords, which are the user's requests. The trace detail heading uses 1.28rem and the consent question 1.15rem.
- **Body** (400, 1.0625rem, 1.62, old-style figures): definitions, at a maximum measure of 66ch.
- **Citation** (italic 400, 1rem, 1.5): guide words, citations, grammar lines, notes and empty-state copy. Italic serif is the system's aside voice.
- **Label** (Schibsted 600, 0.72rem, 0.16em tracking, uppercase): plate titles, nav links, section titles and the index heading.
- **Data** (Schibsted 400 to 600, 0.72 to 0.86rem, tabular numerals): readouts, rows, timers, durations and table cells.

### Named Rules
**The Two Voices Rule.** Serif is for what is read: requests, replies, reasons and questions. Sans is for what is scanned: labels, values, levels and times. Numbers in data are always tabular.

**The Headword Rule.** Headwords are serif and sentence case, written in the user's own words. In the shoulder index they are clamped to two lines, and the live dot sits outside the clamp box rather than in the text.

## Layout

The module is 12px (u). The page gap is 4u (48px), and spacing is set in multiples of u.

- **Three columns** (>1280px): shoulder index 13rem, entries minmax(0, 66ch + 4rem) and plates 21rem, centred, with a 48px gap. The shoulder and plates are sticky below the 3.5rem top bar and scroll on their own.
- **1280px and below:** the columns narrow to 10.5rem, fluid and 18rem, with a 36px gap.
- **1100px and below:** the shoulder index is hidden, leaving the entries and plates.
- **960px and below:** one column. The plates become a right-hand drawer (min(24rem, 92vw)) opened from the top bar, the top nav gives way to a five-item bottom tab bar (4.25rem high, with safe-area padding), and the composer sits above the tab bar. On Trace and Memory, the plates flow inline below the page.
- **520px and below:** the voice label hides to leave only the orb, and the guide words shrink to 0.88rem.

The guide-word bar is sticky at the top of the centre column. The composer is pinned to the foot of the column. Secondary views use a single wide page (max 64rem) with a view head ruled below in rule-2.

## Elevation & Depth

The system is flat. Depth comes from rules and tonal grounds, not shadows: plates sit on ground-2 inside a double frame, and sticky bars cover content with a solid ground. The only box-shadow fades the content scrolling under the composer into the ground (`0 -18px 18px -14px` ground). It is a mask, not elevation.

**The Engraved Frame Rule.** To lift something off the page, give it a frame, not a shadow: a 1px rule-2 border plus a 1px rule outline offset 3px.

## Shapes

All shapes are square. Controls have a 1px radius. Inline code, pre blocks and icon buttons have a 2px radius. The slider thumb is a square rotated 45° inside an offset outline. Chips and plates have no radius.

**The Round Means State Rule.** Only state indicators are round: the voice orb and its ring, the link-state dot, the At work status dots and the index's live dot. A circular button, avatar or card is out of the system.

**The Double Rule.** A frame is two lines, with a border and an outline offset 2 to 3px. Plates, framed buttons, the composer, the search field and the voice button all use it. The guide-word head rule is a 3px double border in rule-2. Row dividers stay single 1px hairlines in rule.

## Components

### Buttons
- **Shape:** square-framed, with a 1px radius, a 1px border and a 1px outline offset 2px. They are at least 2.6rem tall. Labels are Schibsted 600 at 0.82rem with 0.06em tracking, in sentence case.
- **Primary (Ask, Allow once):** an amber fill with amber-ink text and an amber border and outline. On hover it turns amber-2, and it moves 1px down when active. When disabled it uses the ground-3 fill, ink-3 text and rule frames. There is one per context.
- **Secondary:** a ground-3 fill with ink text, a rule-2 border and a rule outline. On hover the border turns ink-3.
- **Quiet:** no fill and no frame at rest, with ink-2 text. On hover a single rule hairline appears. **Danger** is quiet with vermilion text (Deny).
- **Icon button:** 2.5rem square with a 2px radius. It shows a hairline on hover and contains an inline SVG icon at 1.25rem.

### Chips
- **Style:** attachment chips with a ground-2 fill, a rule-2 border, no radius and Schibsted at 0.8125rem. The remove control is an inline icon.
- **State:** while uploading, a chip shows ink-3 italic text.

### Plates (signature)
- **Frame:** a ground-2 fill, a 1px rule-2 border and a 1px rule outline offset 3px. The padding is 18px 18px 16px, with a 4px margin so the outline clears its neighbours, and 3u between plates.
- **Title:** centred. A small fleuron in ink-3 is followed by the plate number in italic serif ("Plate I."), then the title in spaced sans caps in ink-2. Numbering restarts per view.
- **Content:** readouts (a dt/dd grid with right-aligned values), hairline-divided rows and an italic serif empty line that says what will appear there.

### Consent plate
- A plate set inside the entry it belongs to, framed in amber while pending and in vermilion at level 5. It falls back to rule-2 once resolved.
- The heading is the question in product words, in serif 700 at 1.15rem: "Allow NACH to move something to the Trash?" or "Run this plan?". Directly below it, a plain sans data line reads "Level 3, confirm · denies in 119 s", with a live tabular countdown. Then come the italic reason, the mono arguments (max 9rem tall, scrolling) and the actions: Allow once (primary), Allow for this session (secondary, level 3 tools only) and Deny (danger).
- Once answered, the actions and arguments are removed and the level line states the outcome.

### Inputs / Fields
- **Style:** a ground-2 fill with a 1px rule-2 border and a 1px rule outline offset 3px, a 1px radius, serif text and an italic ink-3 placeholder. The caret is amber.
- **Focus:** the outline turns amber. While a file is dragged over it, the outline becomes a dashed amber line.
- **Range sliders:** a 1px rule-2 track and a diamond thumb with an amber frame.

### Navigation
- **Top bar:** sticky, 3.5rem tall (3.25rem on phones), on the ground with a rule hairline below. On the left is the wordmark "NACH" in serif 700 with 0.32em tracking and an amber fleuron. The view links are label-style in ink-3. The current view is ink with a 1px amber underline. The link state sits at the far right as a dot and a sans word.
- **Bottom tab bar (960px and below):** five equal cells, each with a 1.4rem icon above a 0.7rem caps label. The current tab is amber.
- **Shoulder index:** serif headwords at 0.9rem in ink-2, each clamped to two lines and divided by hairlines. The current entry is amber, with an amber divider below it.

### Guide words
A sticky three-part head rule: the first headword in view in italic serif on the left, a fleuron in the centre and the last headword in view on the right. Both words are truncated with an ellipsis. Below them is a 3px double rule in rule-2. The words are recomputed as the user scrolls.

### Entry apparatus
Below the definition, set in small serif and sans:
- the working line (amber sans, with the elapsed time in tabular ink-3);
- numbered senses for plan steps (the running number is amber, and a failure is struck through in vermilion);
- tool rows (an inline SVG mark, the tool in sans, the level, italic evidence, mono arguments, and the duration drawn as a 2px rule-2 bar whose length is the time);
- a "See also" line;
- an errata line with a caps label.
New rows set in with a 0.42s clip-reveal from the top.

### Hatch meter
A data visualisation, not a texture. A 1.6rem framed strip is filled with 135° sepia hairlines, and the gap between lines encodes free RAM, so denser engraving means less room. A caption beneath it always states the numbers in words.

### Voice button
A framed control containing a 2rem round orb. The orb's ring shows the voice state: listening is an amber ring breathing at 2.4s, hearing is an amber fill, thinking is an amber arc spinning at 1.1s, and speaking is an ivory ring breathing at 1.2s. The button never shows a waveform or glow.

## Do's and Don'ts

### Do:
- **Do** frame new controls and containers with a border plus an offset outline (1px, offset 2 to 3px) and a 1px radius.
- **Do** number a new plate "Plate N." in italic serif, follow it with a spaced sans caps title, and give it an italic empty line that says what will appear there.
- **Do** write headings as questions or statements in product words, with any level, count or timer on a plain sans line beneath.
- **Do** set the user's words and NACH's words in serif, and labels and numbers in Schibsted with tabular figures.
- **Do** draw quantities as length or density (duration bars, the hatch meter) and state the number in words next to them.
- **Do** keep every animation tied to a state change (setting, listening, thinking, speaking, streaming), and let `prefers-reduced-motion` reduce it to an instant change.
- **Do** keep touch targets at least 2.6rem (and 4.25rem in the tab bar), with a visible 2px amber focus outline.

### Don't:
- **Don't** use amber for decoration, headings or secondary actions. It is for "now" and the one primary action.
- **Don't** use vermilion, emerald or sepia except to encode a state.
- **Don't** add shadows, glows, gradients, blur or rounded cards. Depth is a rule, not a shadow.
- **Don't** make a control round. Only state indicators are round.
- **Don't** put a caps kicker or eyebrow above a heading. Caps labels are titles in their own right (plate titles, section titles), not tags above other headings.
- **Don't** use fades or decorative motion. Entries set in with a vertical clip-reveal, and indicators move only while their state is live.
- **Don't** use glyph or emoji icons. Icons are inline SVG symbols drawn with a hairline stroke (mostly 1.5px).
