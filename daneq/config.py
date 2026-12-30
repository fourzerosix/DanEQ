"""Tiny JSON config store (~/.config/daneq/config.json)."""
from __future__ import annotations

import json
import os
from pathlib import Path


def path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "daneq" / "config.json"


def load() -> dict:
    try:
        cfg = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def number(cfg: dict, key: str, default: float) -> float:
    """A finite number from the config, or the default when it is missing or damaged."""
    try:
        v = float(cfg.get(key, default))
    except (TypeError, ValueError):
        return default
    return v if abs(v) < 1e9 else default


def save(cfg: dict) -> None:
    p = path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass
