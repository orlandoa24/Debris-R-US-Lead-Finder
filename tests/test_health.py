import os
import stat
from datetime import datetime, timedelta

import yaml
from fastapi.testclient import TestClient

from debris_leads import db, health, keys, scheduler

KEYVARS = list(keys.FIELDS)


def _clean_env(monkeypatch):
    for k in KEYVARS:
        monkeypatch.delenv(k, raising=False)


def _run(conn, source, ok, finished, msg=""):
    conn.execute("INSERT INTO runs(source, started, finished, ok, message) VALUES (?,?,?,?,?)",
                 (source, finished, finished, int(ok), msg))


def test_keys_save_describe_and_override(monkeypatch, tmp_path):
    _clean_env(monkeypatch)
    monkeypatch.setenv("SAM_API_KEY", "old-key-0000")                       # e.g. from .env
    changed = keys.save({"SAM_API_KEY": " new-key-1234 ", "BIDS_IMAP_USER": "bids@example.com", "NOT_A_KEY": "x"})
    assert sorted(changed) == ["BIDS_IMAP_USER", "SAM_API_KEY"]
    assert os.environ["SAM_API_KEY"] == "new-key-1234"
    assert stat.S_IMODE(keys.keys_path().stat().st_mode) == 0o600
    assert keys.save({"SAM_API_KEY": "new-key-1234", "BIDS_IMAP_PASSWORD": ""}) == []   # unchanged / blank: kept
    assert keys.describe("SAM_API_KEY", "2026-12-08") == "set (ends in …1234, saved 2026-12-08)"
    assert keys.describe("BIDS_IMAP_USER") == "set (bids@example.com)" and keys.describe("SMTP_PASSWORD") == "not set"
    monkeypatch.setenv("SAM_API_KEY", "old-key-0000")                       # a restart reads .env first...
    keys.load_saved()
    assert os.environ["SAM_API_KEY"] == "new-key-1234"                       # ...then the saved key wins


def test_health_checks(cfg, monkeypatch):
    _clean_env(monkeypatch)
    now = datetime(2026, 12, 8, 9, 0)
    cfg = {**cfg, "bids": {**cfg["bids"], "sam": {"enabled": True, "registration_expires": "2026-12-20"},
                           "inbox": {"enabled": False}}}
    with db.session() as conn:
        assert health.issues(conn, cfg, now) == [] or all("SAM.gov" in h["text"] or "disk" in h["text"]
                                                         for h in health.issues(conn, cfg, now))
        old = (now - timedelta(hours=30)).isoformat(timespec="seconds")
        _run(conn, "manatee_county", True, old)
        for i in range(3):
            _run(conn, "city_of_sarasota", False, old, "Timeout 30000ms exceeded")
        texts = [h["text"] for h in health.issues(conn, cfg, now)]
        assert any(t.startswith("No new permit data for 30 hours") for t in texts)
        assert any("City of Sarasota" in t and "failed its last 3" in t and "Timeout" in t for t in texts)
        assert any("SAM.gov (federal bids) is turned on but" in t for t in texts)
        assert any("registration expires on Dec 20, 2026" in t for t in texts)

        monkeypatch.setenv("SAM_API_KEY", "k-1234")
        keys.mark_saved(conn, ["SAM_API_KEY"], (now - timedelta(days=85)).date())
        assert any("API key expires around Dec 13" in h["text"] for h in health.issues(conn, cfg, now))
        keys.mark_saved(conn, ["SAM_API_KEY"], (now - timedelta(days=95)).date())
        h = [h for h in health.issues(conn, cfg, now) if "API key" in h["text"]][0]
        assert h["level"] == "error" and "probably expired" in h["text"]
        _run(conn, "city_of_sarasota", True, now.isoformat(timespec="seconds"))
        texts = [h["text"] for h in health.issues(conn, cfg, now)]
        assert not any("No new permit data" in t or "failed its last" in t for t in texts)


def test_banner_digest_and_settings_keys(cfg, monkeypatch, tmp_path):
    _clean_env(monkeypatch)
    from debris_leads import digest
    from debris_leads.config import load_config
    from debris_leads.web.app import app
    target = tmp_path / "data_config.yaml"
    monkeypatch.setattr("debris_leads.web.app.settings_path", lambda: target)
    with db.session() as conn:
        _run(conn, "manatee_county", True, (datetime.now() - timedelta(days=3)).isoformat(timespec="seconds"))
    c = TestClient(app)
    for url in ("/leads", "/", "/bids", "/settings"):
        page = c.get(url).text
        assert "Needs attention" in page and "No new permit data for 3 days" in page, url
    with db.session() as conn:
        _, text, body = digest.build(conn, load_config())
    assert "NEEDS ATTENTION: No new permit data" in text and "Needs attention" in body

    r = c.post("/settings", data={"keys_section": "1", "bids.sam.enabled": "on", "key.SAM_API_KEY": "abcd-9876",
                                   "bids.sam.registration_expires": "2027-11-30",
                                   "key.BIDS_IMAP_USER": "bids@example.com", "key.BIDS_IMAP_PASSWORD": "abcd efgh ijkl mnop",
                                   "sources.sarasota_county.enabled": "on", "key.SARASOTA_COUNTY_ACA_USER": "srq",
                                   "key.SARASOTA_COUNTY_ACA_PASSWORD": "pw"}, follow_redirects=False)
    assert r.status_code == 303
    saved = yaml.safe_load(target.read_text())
    assert saved["bids"]["sam"]["enabled"] is True and saved["bids"]["inbox"]["enabled"] is False
    assert saved["bids"]["sam"]["registration_expires"] == "2027-11-30"
    assert saved["sources"]["sarasota_county"]["enabled"] is True and saved["digest"]["smtp_user"] == "bids@example.com"
    assert "abcd-9876" not in target.read_text()                             # keys never go in config.yaml
    assert os.environ["BIDS_IMAP_PASSWORD"] == os.environ["SMTP_PASSWORD"] == "abcdefghijklmnop"
    env = keys.keys_path().read_text()
    assert "SAM_API_KEY=abcd-9876" in env and "SARASOTA_COUNTY_ACA_PASSWORD=pw" in env
    monkeypatch.setenv("DEBRIS_CONFIG", str(target))
    load_config.cache_clear()
    s = c.get("/settings").text
    assert "ends in …9876, saved" in s and "abcd-9876" not in s and 'value="bids@example.com"' in s
    assert load_config()["bids"]["sam"]["days"] == 30      # deeper settings missing from the file come from the example


def test_rotate_log(monkeypatch, tmp_path):
    log = tmp_path / "logs" / "app.log"
    monkeypatch.setenv("DEBRIS_LOG_FILE", str(log))
    dups = []
    monkeypatch.setattr(scheduler.os, "dup2", lambda a, b: dups.append(b))
    assert scheduler.rotate_log(force=True) and dups == [1, 2] and log.exists()
    assert scheduler.rotate_log() is False                                   # small: nothing to do
    log.write_bytes(b"x" * (scheduler.LOG_MAX_BYTES + 1))
    assert scheduler.rotate_log() is True
    assert (tmp_path / "logs" / "app.log.1").stat().st_size > scheduler.LOG_MAX_BYTES and log.stat().st_size == 0
    monkeypatch.delenv("DEBRIS_LOG_FILE")
    assert scheduler.rotate_log(force=True) is False
