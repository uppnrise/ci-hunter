from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class AppConfig:
    repo: str | None = None
    min_delta_pct: float | None = None
    baseline_strategy: str | None = None
    db: str | None = None
    timings_run_limit: int | None = None
    min_history: int | None = None
    history_window: int | None = None
    format: str | None = None
    dry_run: bool | None = None
    pr_number: int | None = None
    commit: str | None = None
    branch: str | None = None
    output_file: str | None = None
    no_comment: bool | None = None
    change_point_window: int | None = None
    change_point_min_delta_pct: float | None = None


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path)
    data = _load_yaml(config_path)
    return AppConfig(
        repo=data.get("repo"),
        min_delta_pct=_get_float(data, "min_delta_pct"),
        baseline_strategy=data.get("baseline_strategy"),
        db=data.get("db"),
        timings_run_limit=_get_int(data, "timings_run_limit"),
        min_history=_get_int(data, "min_history"),
        history_window=_get_int(data, "history_window"),
        format=data.get("format"),
        dry_run=_get_bool(data, "dry_run"),
        pr_number=_get_int(data, "pr_number"),
        commit=data.get("commit"),
        branch=data.get("branch"),
        output_file=data.get("output_file"),
        no_comment=_get_bool(data, "no_comment"),
        change_point_window=_get_int(data, "change_point_window"),
        change_point_min_delta_pct=_get_float(data, "change_point_min_delta_pct"),
    )


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(path)
    content = path.read_text(encoding="utf-8")
    if not content.strip():
        return {}
    data = yaml.safe_load(content)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Config YAML must be a mapping")
    return data


def _get_float(data: dict[str, Any], key: str) -> float | None:
    if key not in data or data[key] is None:
        return None
    return float(data[key])


def _get_int(data: dict[str, Any], key: str) -> int | None:
    if key not in data or data[key] is None:
        return None
    return int(data[key])


def _get_bool(data: dict[str, Any], key: str) -> bool | None:
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "yes", "1", "on"}:
            return True
        if normalized in {"false", "no", "0", "off"}:
            return False
    raise ValueError(f"Invalid boolean value for {key}: {value!r}")
