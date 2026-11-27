"""Load tuning from settings.toml, overridden by the gitignored settings.local.toml."""
from __future__ import annotations

import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _namespace(value: Any) -> Any:
    if isinstance(value, dict):
        return SimpleNamespace(**{k: _namespace(v) for k, v in value.items()})
    return value


def resolve_path(value: str) -> Path:
    """Paths in settings are absolute, or relative to the repository root."""
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def load_settings(root: Path = ROOT) -> SimpleNamespace:
    with open(root / "settings.toml", "rb") as fh:
        data = tomllib.load(fh)
    local = root / "settings.local.toml"
    if local.exists():
        with open(local, "rb") as fh:
            data = _merge(data, tomllib.load(fh))
    return _namespace(data)
