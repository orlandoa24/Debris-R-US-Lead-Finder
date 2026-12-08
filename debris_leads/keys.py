"""API keys and passwords entered on the Settings page.

They're saved in data/keys.env (readable only by this user) and override the server's .env, so an expired
SAM.gov key can be replaced from the iPad. Values are never shown back: only whether one is set, its last
4 characters and when it was saved.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from .config import data_dir, load_env_file

FIELDS = {
    "SAM_API_KEY": "SAM.gov API key",
    "BIDS_IMAP_USER": "Bid mailbox address",
    "BIDS_IMAP_PASSWORD": "Bid mailbox App Password",
    "SMTP_PASSWORD": "Morning email App Password",
    "SARASOTA_COUNTY_ACA_USER": "Sarasota County username",
    "SARASOTA_COUNTY_ACA_PASSWORD": "Sarasota County password",
}
SECRET = {"SAM_API_KEY", "BIDS_IMAP_PASSWORD", "SMTP_PASSWORD", "SARASOTA_COUNTY_ACA_PASSWORD"}


def keys_path() -> Path:
    return data_dir() / "keys.env"


def load_saved() -> int:
    return load_env_file(keys_path(), override=True)


def save(updates: dict[str, str]) -> list[str]:
    """Write non-empty values to keys.env and the running process. Returns the names changed."""
    changed = {k: v.strip() for k, v in updates.items()
               if k in FIELDS and v and v.strip() and v.strip() != os.environ.get(k, "")}
    if not changed:
        return []
    path = keys_path()
    current: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                current[k.strip()] = v.strip()
    current.update(changed)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("# Saved by the Settings page.\n" + "".join(f"{k}={v}\n" for k, v in current.items()),
                   encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.environ.update(changed)
    return list(changed)


def describe(name: str, saved_on: str | None = None) -> str:
    v = os.environ.get(name, "")
    if not v:
        return "not set"
    shown = f"ends in …{v[-4:]}" if name in SECRET else v
    return f"set ({shown}{', saved ' + saved_on if saved_on else ''})"


def mark_saved(conn, names: list[str], today: date | None = None) -> None:
    from . import db
    for n in names:
        db.kv_set(conn, f"key_saved:{n}", (today or date.today()).isoformat())


def saved_on(conn, name: str) -> str | None:
    from . import db
    return db.kv_get(conn, f"key_saved:{name}")
