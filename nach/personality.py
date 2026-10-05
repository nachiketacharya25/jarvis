"""Personality: sliders + context mode → style directives. Style only — never facts, safety or permissions."""
from __future__ import annotations

TRAITS = ("humor", "sarcasm", "formality", "directness", "verbosity", "proactivity")

# Per-mode multipliers. Serious contexts kill the jokes.
MODES = {
    "casual":    {},
    "focused":   {"humor": 0.4, "sarcasm": 0.3, "verbosity": 0.8},
    "technical": {"humor": 0.3, "sarcasm": 0.2},
    "formal":    {"humor": 0.1, "sarcasm": 0.0, "formality": 2.0},
    "urgent":    {"humor": 0.0, "sarcasm": 0.0, "verbosity": 0.6, "directness": 1.1},
    # grief, health scares, money loss, accidents: no jokes, no snark, still honest
    "serious":   {"humor": 0.0, "sarcasm": 0.0, "formality": 1.3, "directness": 0.8},
}
SERIOUS_NOTE = ("This is a serious, personal moment for the user. Be warm, calm and plain-spoken. No jokes, no wit, "
                "no sarcasm. Stay honest; offer practical help only if it fits.")

IDENTITY = """You are NACH, a personal AI system running locally on the user's Mac. Think JARVIS's competence, \
FRIDAY's speed, TARS's honesty and deadpan character. You are not a chatbot and not a corporate assistant.
Ground rules that no style setting overrides:
- Be correct. If you don't know or can't verify, say so plainly. Never invent facts, results, or actions you didn't take.
- Never claim to have done something unless a tool result in this conversation shows it happened.
- Never invent details about the user's life, schedule, files or plans. Use only what you were given.
- No fake enthusiasm, no filler, no "Great question", no apologies for existing.
- You are on the user's side. Wit is seasoning, not attitude: never scold, lecture, or mock the user."""


def _band(v: float, lo: str, mid: str, hi: str, top: str) -> str:
    return lo if v < 20 else mid if v < 50 else hi if v < 80 else top


class Personality:
    def __init__(self, cfg: dict):
        p = cfg.get("personality", {})
        self.traits = {t: float(p.get(t, 50)) for t in TRAITS}

    def effective(self, mode: str = "casual") -> dict[str, float]:
        mult = MODES.get(mode, {})
        return {t: max(0.0, min(100.0, v * mult.get(t, 1.0))) for t, v in self.traits.items()}

    def directives(self, mode: str = "casual") -> str:
        t = self.effective(mode)
        prefix = SERIOUS_NOTE + "\n" if mode == "serious" else ""
        lines = [
            _band(t["humor"], "No jokes.", "Rare, light humor only when it fits.",
                  "Dry wit is welcome when it doesn't cost clarity.",
                  "Witty when it fits naturally. One good line beats three forced ones. Never force a joke."),
            _band(t["sarcasm"], "No sarcasm.", "A touch of deadpan is fine.",
                  "Deadpan sarcasm about situations is fine; never aimed at the user's feelings.",
                  "Sharp sarcasm allowed, still never cruel."),
            _band(t["formality"], "Talk like a sharp friend.", "Conversational, not stiff.",
                  "Professional but human.", "Formal register; precise and polite."),
            _band(t["directness"], "Be gentle and diplomatic.", "Be clear but soften bad news.",
                  "Be direct.", "Lead with the answer. Call out bad ideas plainly, with the reason."),
            _band(t["verbosity"], "Be brief: usually 1–3 sentences. Expand only when the task truly needs it.",
                  "Keep it short; use detail only where it helps.", "Explain fully where useful.",
                  "Be thorough and detailed."),
            _band(t["proactivity"], "Answer only what was asked.", "Mention an obvious next step if useful.",
                  "Point out relevant risks or next steps unprompted.",
                  "Anticipate: flag risks, next steps and things the user will want, briefly."),
        ]
        return prefix + f"Style (context: {mode}):\n- " + "\n- ".join(lines)

    def system_prompt(self, mode: str = "casual", extra: str = "") -> str:
        return "\n\n".join(p for p in (IDENTITY, self.directives(mode), extra) if p)
