"""iPad app shell: sign-in, home-screen manifest, Settings page, backups, schedule."""
import yaml
from fastapi.testclient import TestClient

from debris_leads import db


def test_login_required_when_password_set(cfg, monkeypatch):
    from debris_leads.web.app import app
    monkeypatch.setenv("DASHBOARD_PASSWORD", "correct horse")
    c = TestClient(app)
    r = c.get("/leads", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert c.get("/api/quote?size=10", follow_redirects=False).status_code == 401
    for open_path in ["/login", "/manifest.webmanifest", "/sw.js", "/static/style.css", "/healthz"]:
        assert c.get(open_path).status_code == 200, open_path
    r = c.post("/login", data={"password": "nope", "next": "/leads"}, follow_redirects=False)
    assert "error=1" in r.headers["location"]
    r = c.post("/login", data={"password": "correct horse", "next": "/leads"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/leads"
    assert c.get("/leads").status_code == 200                     # cookie kept by the client
    assert c.post("/login", data={"password": "correct horse", "next": "//evil.example"},
                  follow_redirects=False).headers["location"] == "/"
    monkeypatch.setenv("DASHBOARD_PASSWORD", "changed")            # new password signs devices out
    assert c.get("/leads", follow_redirects=False).status_code == 303


def test_manifest_and_icons(cfg):
    from debris_leads.web.app import app
    c = TestClient(app)
    m = c.get("/manifest.webmanifest").json()
    assert m["display"] == "standalone" and m["start_url"] == "/"
    for icon in m["icons"]:
        assert c.get(icon["src"]).status_code == 200
    page = c.get("/").text
    assert 'rel="manifest"' in page and "apple-touch-icon" in page and "Updated" in page


def test_settings_save_writes_data_config(cfg, tmp_path, monkeypatch):
    from debris_leads.config import load_config
    from debris_leads.web.app import app
    c = TestClient(app)
    assert c.get("/settings").status_code == 200
    target = tmp_path / "data_config.yaml"
    monkeypatch.setattr("debris_leads.web.app.settings_path", lambda: target)
    r = c.post("/settings", data={"business.phone": "(941) 555-0123", "costs.disposal_per_ton": "65",
                                   "costs.truck_hour": "$110", "size.20.price": "475", "fleet.30": "14",
                                   "schedule.times": "06:00, 14:30, bogus", "digest.to": "a@example.com, b@example.com",
                                   "business.expected_win_rate": "30"},
               follow_redirects=False)
    assert r.status_code == 303
    saved = yaml.safe_load(target.read_text())
    assert saved["business"]["phone"] == "(941) 555-0123" and saved["business"]["expected_win_rate"] == 0.3
    assert saved["costs"]["truck_hour"] == 110 and saved["costs"]["disposal_per_ton"] == 65
    assert saved["pricing"]["sizes"][20]["price"] == 475 and saved["fleet"][30] == 14
    assert saved["schedule"]["times"] == ["06:00", "14:30"]
    assert saved["digest"]["to"] == ["a@example.com", "b@example.com"] and saved["digest"]["enabled"] is False
    monkeypatch.setenv("DEBRIS_CONFIG", str(target))
    load_config.cache_clear()
    assert load_config()["pricing"]["sizes"][20]["price"] == 475
    assert "bids" in load_config()      # sections missing from the saved file come from the example


def test_backup_and_schedule(cfg, monkeypatch):
    from debris_leads.config import data_dir
    from debris_leads.scheduler import backup_db, schedule_times
    from debris_leads.web.app import app
    with db.session() as conn:
        conn.execute("INSERT INTO kv(k, v, updated) VALUES ('x', '1', 'now')")
    path = backup_db()
    assert (data_dir() / "backups").exists() and path.endswith(".db")
    r = TestClient(app).get("/backup")
    assert r.status_code == 200 and r.content[:15] == b"SQLite format 3"
    assert schedule_times({"schedule": {"times": ["07:00"]}}) == ["07:00"]
    assert schedule_times({}) == ["06:15", "13:15"]
    monkeypatch.setenv("SCRAPE_TIMES", "05:30,12:00")
    assert schedule_times({"schedule": {"times": ["07:00"]}}) == ["05:30", "12:00"]


def test_env_file_loader(tmp_path, monkeypatch):
    from debris_leads.config import load_env_file
    f = tmp_path / ".env"
    f.write_text('# comment\nDL_T_A=plain value\nDL_T_B="quoted"\nDL_T_EMPTY=\nexport DL_T_C=x=y\nDL_T_SET=new\n')
    monkeypatch.setenv("DL_T_SET", "old")
    for k in ("DL_T_A", "DL_T_B", "DL_T_C", "DL_T_EMPTY"):
        monkeypatch.delenv(k, raising=False)
    load_env_file(f)
    import os
    assert os.environ["DL_T_A"] == "plain value" and os.environ["DL_T_B"] == "quoted"
    assert os.environ["DL_T_C"] == "x=y" and os.environ["DL_T_SET"] == "old" and "DL_T_EMPTY" not in os.environ
    for k in ("DL_T_A", "DL_T_B", "DL_T_C"):
        monkeypatch.delenv(k)
