"""Model router: hard filters (capabilities, context, availability, RAM) then a scored trade-off
between quality and speed driven by task complexity. Policies in config add soft preferences."""
from __future__ import annotations

from .models import ModelError, Models
from .types import REQUIRED_CAPS, Cap, Intent, Route


class Router:
    def __init__(self, cfg: dict, models: Models):
        self.cfg = cfg.get("router", {})
        self.models = models

    def route(self, intent: Intent, est_tokens: int = 0, needs: set[Cap] | None = None) -> Route:
        policy = self.cfg.get("policy", {}).get(intent.kind.value, {})
        c = max(0.0, min(1.0, intent.complexity))
        if c < policy.get("min_complexity", 0.0):
            policy = {}          # e.g. "reasoning" about a unit conversion doesn't deserve a thinking model
        hard = REQUIRED_CAPS[intent.kind] | (needs or set())
        soft = {Cap(x) for x in policy.get("require", [])}
        notes: list[str] = []

        def eligible(req: set[Cap]) -> tuple[list[str], list[str]]:
            ok, skipped = [], []
            for k, s in self.models.specs.items():
                if not req <= s.caps:
                    continue
                if not self.models.is_available(k):
                    skipped.append(f"{k}:unavailable")
                elif s.context < est_tokens * 1.15 + 1024:
                    skipped.append(f"{k}:context<{est_tokens}")
                else:
                    ok.append(k)
            return ok, skipped

        # Policy `require` caps rank first; models with only the hard caps stay on as fallbacks.
        keys, skipped = eligible(hard)
        if not keys:
            raise ModelError("unavailable", f"no available model has {_caps(hard)} "
                                            f"(skipped: {', '.join(skipped) or 'none configured'})")
        tier1 = {k for k in keys if soft <= self.models.specs[k].caps}
        if soft and not tier1:
            notes.append(f"relaxed policy require={_caps(soft)}")

        # RAM: prefer models that fit now; if none fit, keep the smallest so we degrade, not die.
        min_free = self.cfg.get("min_free_ram_gb", 1.5)
        fitting = [k for k in keys if self.models.fits(k, min_free)]
        if not fitting:
            fitting = [min(keys, key=lambda k: self.models.specs[k].ram_gb)]
            notes.append("low RAM: fell back to smallest model")
        elif len(fitting) < len(keys):
            notes.append(f"RAM excluded {sorted(set(keys) - set(fitting))}")

        qw, sw, bonus = self.cfg.get("quality_weight", 1.0), self.cfg.get("speed_weight", 0.6), self.cfg.get("prefer_bonus", 0.25)
        warm = self.cfg.get("resident_bonus", 0.08)
        prefer = policy.get("prefer", [])
        scores = {}
        for k in fitting:
            s = self.models.specs[k]
            # Unrequested reasoning costs latency; don't pick a thinking model for chit-chat by accident.
            penalty = 0.2 if Cap.REASONING in s.caps and intent.kind != "reasoning" and c < 0.6 else 0.0
            # Swapping models costs a ~3s reload on 16 GB (D13): break near-ties toward what's already loaded.
            resident = warm if s.id in self.models.loaded.get(s.runtime, {}) else 0.0
            scores[k] = round(qw * s.quality * c + sw * s.speed * (1 - c) + (bonus if k in prefer else 0)
                              + resident - penalty, 4)
        order = sorted(fitting, key=lambda k: (k not in tier1, -scores[k]))
        reason = (f"{intent.kind.value} c={c:.2f} needs={_caps(hard | soft)} → {order[0]}"
                  + (f" | skipped {', '.join(skipped)}" if skipped else "")
                  + (f" | {'; '.join(notes)}" if notes else ""))
        return Route(candidates=order, reason=reason, scores=scores)


def _caps(caps: set[Cap]) -> str:
    return "+".join(sorted(c.value for c in caps))
