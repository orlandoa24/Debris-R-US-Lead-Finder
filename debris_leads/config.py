"""Loads config.yaml (or config.example.yaml) into a plain dict with typed helpers."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def config_path() -> Path:
    """DEBRIS_CONFIG, else data/config.yaml (what the Settings page saves), else config.yaml, else the example."""
    env = os.environ.get("DEBRIS_CONFIG")
    if env:
        return Path(env)
    for p in (data_dir() / "config.yaml", ROOT / "config.yaml", ROOT / "config.example.yaml"):
        if p.exists():
            return p
    raise FileNotFoundError("No config.yaml or config.example.yaml found")


def settings_path() -> Path:
    """Where the Settings page writes: the active config unless that's the shipped example."""
    p = config_path()
    return data_dir() / "config.yaml" if p.resolve() == (ROOT / "config.example.yaml").resolve() else p


def _normalize(cfg: dict[str, Any]) -> dict[str, Any]:
    # YAML gives int keys for sizes already; make sure of it.
    pricing = cfg.setdefault("pricing", {})
    pricing["sizes"] = {int(k): v for k, v in pricing.get("sizes", {}).items()}
    cfg["fleet"] = {int(k): int(v) for k, v in cfg.get("fleet", {}).items()}
    sa = cfg.setdefault("service_area", {})
    sa["zips"] = [str(z) for z in sa.get("zips", [])]
    cfg.setdefault("lookback_days", 30)
    cfg.setdefault("sources", {})
    cfg.setdefault("categories", {})
    return cfg


def _fill_missing(cfg: dict, defaults: dict) -> None:
    """Add keys that cfg lacks, at any depth. Values cfg already has (lists included) are left alone."""
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = v
        elif isinstance(cfg[k], dict) and isinstance(v, dict):
            _fill_missing(cfg[k], v)


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    path = config_path()
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    # A config.yaml copied before a new feature existed: take the missing settings from the example.
    example = ROOT / "config.example.yaml"
    if path.resolve() != example.resolve() and example.exists():
        with open(example, encoding="utf-8") as fh:
            _fill_missing(cfg, yaml.safe_load(fh) or {})
    return _normalize(cfg)


def load_env_file(path: str | Path | None = None, override: bool = False) -> int:
    """Read KEY=VALUE lines from DEBRIS_ENV_FILE (or ./.env) into os.environ.

    Docker passes .env in itself; the Mac install has nothing else that reads it. Existing variables win
    unless override=True (used for keys saved on the Settings page, which replace older ones).
    """
    p = Path(path or os.environ.get("DEBRIS_ENV_FILE") or ROOT / ".env")
    if not p.is_file():
        return 0
    n = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip().removeprefix("export ").strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if key and val and (override or key not in os.environ):
            os.environ[key] = val
            n += 1
    return n


def data_dir() -> Path:
    d = Path(os.environ.get("DEBRIS_DATA_DIR", ROOT / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d
