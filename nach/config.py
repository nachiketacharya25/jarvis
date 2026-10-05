"""Config: repo defaults deep-merged with ~/.nach/config.toml. Plain dicts, no magic."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

DEFAULTS = Path(__file__).resolve().parent.parent / "config" / "default.toml"


def merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def home(cfg: dict | None = None) -> Path:
    raw = os.environ.get("NACH_HOME") or (cfg or {}).get("nach", {}).get("home", "~/.nach")
    p = Path(raw).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


def load(overrides: dict | None = None) -> dict[str, Any]:
    cfg = tomllib.loads(DEFAULTS.read_text())
    h = home(cfg)
    user = h / "config.toml"
    if user.exists():
        cfg = merge(cfg, tomllib.loads(user.read_text()))
    traits = h / "personality.toml"          # written by `nach personality set`
    if traits.exists():
        cfg = merge(cfg, {"personality": tomllib.loads(traits.read_text())})
    return merge(cfg, overrides or {})


def save_personality(traits: dict) -> Path:
    """Persist personality sliders (simple `key = number` TOML, no writer dependency)."""
    path = home() / "personality.toml"
    path.write_text("".join(f"{k} = {float(v):g}\n" for k, v in sorted(traits.items())))
    return path
