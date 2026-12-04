from __future__ import annotations

from typing import Any

from .base import Connector


def build_connector(key: str, scfg: dict[str, Any], cfg: dict[str, Any]) -> Connector:
    kind = scfg.get("kind")
    if kind == "accela":
        from .accela import AccelaConnector
        return AccelaConnector(key, scfg, cfg)
    if kind == "sarasota_city":
        from .sarasota_city import SarasotaCityConnector
        return SarasotaCityConnector(key, scfg, cfg)
    if kind == "etrakit":
        from .etrakit import ETrakitConnector
        return ETrakitConnector(key, scfg, cfg)
    if kind == "csv":
        from .csv_import import CsvConnector
        return CsvConnector(key, scfg, cfg)
    raise ValueError(f"Unknown source kind {kind!r} for {key}")
