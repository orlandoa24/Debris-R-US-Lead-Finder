"""Loads config.yaml (or config.example.yaml) into a plain dict with typed helpers."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def config_path() -> Path:
    env = os.environ.get("DEBRIS_CONFIG")
    if env:
        return Path(env)
    for name in ("config.yaml", "config.example.yaml"):
        p = ROOT / name
        if p.exists():
            return p
    raise FileNotFoundError("No config.yaml or config.example.yaml found")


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


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    path = config_path()
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    # A config.yaml copied before a new feature existed: take that feature's section from the example.
    example = ROOT / "config.example.yaml"
    if path.resolve() != example.resolve() and example.exists():
        with open(example, encoding="utf-8") as fh:
            for k, v in (yaml.safe_load(fh) or {}).items():
                cfg.setdefault(k, v)
    return _normalize(cfg)


def data_dir() -> Path:
    d = Path(os.environ.get("DEBRIS_DATA_DIR", ROOT / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d
