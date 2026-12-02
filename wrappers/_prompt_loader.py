"""Shared external prompt and production-preset loader for studio wrappers."""

import json
import os
import re
from pathlib import Path
from typing import Any

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "private" / "prompts"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


def load_prompt_config(name: str, env_var: str, defaults: dict[str, Any]) -> dict[str, Any]:
    """Load private wrapper prompt config if present, falling back to generic defaults."""
    explicit = os.getenv(env_var, "").strip()
    candidates = [Path(explicit).expanduser()] if explicit else [PROMPTS_DIR / f"{name}.json"]
    for path in candidates:
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return _deep_merge(defaults, loaded)
            except Exception:
                pass
    return defaults


def render_template(template: str, variables: dict[str, Any]) -> str:
    """Single-pass `{key}` placeholder substitution without evaluating arbitrary braces."""
    return re.sub(
        r"\{([a-z0-9_]+)\}",
        lambda m: str(variables[m.group(1)]) if m.group(1) in variables else m.group(0),
        template,
    )
