"""Intent understanding: cheap signals first, a fast model when the signals are unsure."""
from __future__ import annotations

import json
import logging
import re

from .models import ModelError, Models
from .types import Context, Intent, Message, TaskKind

log = logging.getLogger("nach.intent")

_CODE = re.compile(r"```|Traceback \(most recent|\b(def|class|import|const|function|SyntaxError|TypeError|stack ?trace|"
                   r"refactor|compile|unit tests?|pytest|regex|bug|segfault|\w+\.(py|ts|js|rs|go|swift|java|cpp))\b", re.I)
_ACTION = re.compile(r"^(please\s+)?(open|launch|send|email|message|create|delete|move|rename|download|install|"
                     r"run|search|book|schedule|remind|set|turn|play|click|go to|navigate|fill|post|deploy)\b|"
                     r"\b(on my (mac|computer|screen)|in (the )?browser|in (my )?terminal|in finder)\b", re.I)
_REASON = re.compile(r"\b(why|prove|derive|trade-?offs?|compare|analy[sz]e|evaluate|design|architect|strategy|"
                     r"plan (out|for)|pros and cons|step[- ]by[- ]step|think through|estimate)\b", re.I)
_SMALLTALK = re.compile(r"^(hi|hey|hello|yo|sup|thanks|thank you|ok|okay|cool|nice|good (morning|night|evening)|"
                        r"how are you|what'?s up)\b", re.I)
_SERIOUS = re.compile(r"\b(died|passed away|death|funeral|cancer|diagnos\w*|hospital(i[sz]ed)?|miscarriage|"
                      r"lost my (job|mom|mother|dad|father|wife|husband|partner|friend|pet|dog|cat)|laid off|divorce|"
                      r"break ?up|suicid\w*|self[- ]harm|panic attack|depress\w*|grief|grieving|accident|lost (all|everything)|"
                      r"bankrupt\w*|scammed|stolen)\b", re.I)
_URGENT = re.compile(r"\b(urgent|asap|emergency|right now|immediately|prod(uction)? (is )?down|outage|broken)\b", re.I)
_FORMAL = re.compile(r"\b(dear|regards|sincerely|formal|cover letter|official)\b", re.I)
_TOOLISH = re.compile(r"(~/|/Users/|\./|\b[\w-]+\.(txt|md|pdf|csv|json|py|js|ts|png|jpg|docx|xlsx)\b|https?://|"
                      r"\b(file|files|folder|directory|desktop|downloads|documents|vault|note|notes|obsidian|"
                      r"look up|search for|google|on the web|online|website|latest|news|today'?s|this week'?s|"
                      r"weather|price of|remind me|forget (that|about)|remember (that|this))\b)", re.I)
_STEPS = re.compile(r"\b(then|after that|and also|first|finally|next)\b|\n\s*[-*\d]+[.)]?\s", re.I)


def heuristic(ctx: Context) -> Intent:
    text = ctx.request.text.strip()
    words = len(text.split())
    images = any(a.kind == "image" for a in ctx.request.attachments)
    steps = len(_STEPS.findall(text))
    complexity = min(1.0, 0.1 + words / 150 + steps * 0.12 + text.count("?") * 0.05)
    reasons = []

    if images:
        kind, conf = TaskKind.VISION, 0.95
        reasons.append("image attached")
    elif re.search(r"\b(my screen|on (the|my) screen|screenshot|what am i (looking at|seeing)|this (photo|picture|image))\b", text, re.I):
        kind, conf = TaskKind.VISION, 0.85
        reasons.append("refers to the screen/an image")
    elif _CODE.search(text):
        kind, conf = TaskKind.CODING, 0.8
        reasons.append("code signals")
        complexity = max(complexity, 0.45)
    elif _ACTION.search(text):
        kind, conf = TaskKind.TOOL_USE, 0.6
        reasons.append("action verb")
    elif _REASON.search(text):
        kind, conf = TaskKind.REASONING, 0.6
        reasons.append("reasoning cue")
        complexity = max(complexity, 0.6)
    elif _SMALLTALK.search(text) and words <= 8:
        kind, conf = TaskKind.CONVERSATION, 0.9
        reasons.append("small talk")
        complexity = 0.05
    else:
        kind, conf = TaskKind.CONVERSATION, 0.5 if words > 6 else 0.75
        reasons.append("no strong signal")

    toolish = bool(_TOOLISH.search(text))
    if toolish and kind is TaskKind.CONVERSATION:
        kind, conf = TaskKind.TOOL_USE, 0.75
        reasons.append("tool signal (path/url/files/web)")
    mode = ("serious" if _SERIOUS.search(text) else "urgent" if _URGENT.search(text) else "formal" if _FORMAL.search(text)
            else "technical" if kind is TaskKind.CODING else "focused" if complexity > 0.5 else "casual")
    return Intent(kind=kind, complexity=round(complexity, 2), needs_tools=kind is TaskKind.TOOL_USE or toolish,
                  needs_planning=complexity >= 0.75 or (steps >= 3 and (kind is TaskKind.TOOL_USE or toolish)),
                  mode=mode, confidence=conf, reason="heuristic: " + ", ".join(reasons))


SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": [k.value for k in TaskKind]},
        "complexity": {"type": "number"},
        "needs_tools": {"type": "boolean"},
        "needs_planning": {"type": "boolean"},
        "mode": {"type": "string", "enum": ["casual", "focused", "technical", "formal", "urgent", "serious"]},
    },
    "required": ["kind", "complexity", "needs_tools", "needs_planning", "mode"],
}

PROMPT = """Classify the user's latest request for an assistant's internal router. Return JSON only.
kind: conversation (chat, quick facts) | reasoning (analysis, multi-step thinking) | coding (writing/debugging code) |
      vision (about an image/screen) | tool_use (must act on the computer, web, files, apps, or external services)
complexity: 0.0 trivial .. 1.0 very hard multi-step
needs_tools: true if it requires actions or live data rather than knowledge
needs_planning: true only if it needs several dependent steps
mode: casual | focused | technical | formal | urgent | serious (serious = grief, health, loss: no jokes)"""


class IntentClassifier:
    def __init__(self, cfg: dict, models: Models):
        self.cfg = cfg.get("intent", {})
        self.models = models

    async def classify(self, ctx: Context) -> Intent:
        h = heuristic(ctx)
        # Per-channel override: voice can't afford an extra model call per turn.
        mode = self.cfg.get("channel_modes", {}).get(ctx.request.channel, self.cfg.get("classifier", "hybrid"))
        if mode == "heuristic" or (mode == "hybrid" and h.confidence >= self.cfg.get("confidence_threshold", 0.7)):
            return h
        key = self.cfg.get("model", "fast")
        if key not in self.models.specs or not self.models.is_available(key):
            h.reason += " (classifier model unavailable)"
            return h
        recent = "\n".join(f"{m.role}: {m.content[:300]}" for m in ctx.history[-4:])
        msgs = [Message("system", PROMPT),
                Message("user", (f"Recent conversation:\n{recent}\n\n" if recent else "") + f"Latest request:\n{ctx.request.text}")]
        try:
            r = await self.models.complete(key, msgs, schema=SCHEMA)
            d = json.loads(r.content)
            kind = TaskKind(d["kind"])
            if h.kind is TaskKind.VISION:      # an attached image is a fact, not a guess
                kind = TaskKind.VISION
            mode = h.mode if h.mode in ("urgent", "serious") else d["mode"]   # explicit urgency/grief cues win
            return Intent(kind=kind, complexity=round(max(0.0, min(1.0, float(d["complexity"]))), 2),
                          needs_tools=bool(d["needs_tools"]), needs_planning=bool(d["needs_planning"]),
                          mode=mode, confidence=0.85, reason=f"model:{key} ({h.reason})")
        except (ModelError, json.JSONDecodeError, KeyError, ValueError, TypeError) as e:
            log.warning("intent model failed, using heuristic: %s", e)
            h.reason += f" (model classifier failed: {type(e).__name__})"
            return h
