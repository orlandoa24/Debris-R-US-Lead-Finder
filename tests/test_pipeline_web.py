from datetime import date, timedelta

from fastapi.testclient import TestClient

from debris_leads import db, pipeline, queries
from debris_leads.models import RawPermit


def _permit(**kw):
    base = dict(source="manatee_county", record_id="BLD-1", jurisdiction="Manatee County", record_type="Roof Standard",
                status_raw="Pre-Acceptance Review", applied_date=date.today() - timedelta(days=1),
                address="100 EXAMPLE PL PALMETTO 34221", zip="34221", description="REROOF 25 SQUARE SHINGLE",
                job_value=17800, contractor_company="EXAMPLE ROOFING LLC", contractor_phone="9415550101")
    base.update(kw)
    return RawPermit(**base)


def test_upsert_scores_and_tracks_stage_changes(cfg):
    with db.session() as conn:
        pid, outcome = pipeline.upsert(conn, _permit(), cfg)
        assert outcome == "new"
        p = queries.lead(conn, pid)
        assert p["is_lead"] == 1 and p["primary_category"] == "roof" and p["est_size"] == 20
        assert p["contractor_phone"] == "(941) 555-0101"
        assert p["score"] >= 60

        # A later scrape with less data must not wipe what we know.
        pipeline.upsert(conn, _permit(status_raw="Ready to Issue", contractor_phone="", job_value=None), cfg)
        p = queries.lead(conn, pid)
        assert p["stage"] == "ready_to_issue" and p["contractor_phone"] == "(941) 555-0101" and p["job_value"] == 17800
        assert len(queries.call_now(conn)) == 1

        pipeline.upsert(conn, _permit(status_raw="Permit Issued"), cfg)
        p = queries.lead(conn, pid)
        assert p["is_lead"] == 0 and p["stage"] == "issued"
        kinds = [e["kind"] for e in queries.lead_events(conn, pid)]
        assert kinds.count("stage_change") == 2 and "new_lead" in kinds


def test_out_of_area_and_trade_only_are_not_leads(cfg):
    with db.session() as conn:
        pid, _ = pipeline.upsert(conn, _permit(record_id="X1", address="1 A ST NORTH PORT 34287", zip="34287"), cfg)
        assert queries.lead(conn, pid)["is_lead"] == 0
        pid, _ = pipeline.upsert(conn, _permit(record_id="X2", record_type="Residential Electrical Express",
                                               description="replace panel"), cfg)
        assert queries.lead(conn, pid)["is_lead"] == 0


def test_web_pages_render(cfg):
    from debris_leads.web.app import app
    with db.session() as conn:
        pid, _ = pipeline.upsert(conn, _permit(), cfg)
    c = TestClient(app)
    for url in ["/", "/leads", "/leads?category=roof&sort=newest", f"/leads/{pid}", "/contractors", "/fleet",
                "/quote?size=30&tons=4&days=10", "/import", "/runs", "/leads.csv"]:
        r = c.get(url)
        assert r.status_code == 200, url
    assert "EXAMPLE ROOFING" in c.get(f"/leads/{pid}").text
    key = queries.lead(db.connect(), pid)["contractor_key"]
    assert c.get(f"/contractors/{key}").status_code == 200

    r = c.post(f"/leads/{pid}/crm", data={"crm_status": "contacted", "crm_notes": "left vm", "follow_up": "2030-01-01"},
               follow_redirects=False)
    assert r.status_code == 303
    r = c.post(f"/leads/{pid}/book", data={"size": "20", "drop_date": "2030-01-02", "pickup_date": "2030-01-09"},
               follow_redirects=False)
    assert r.status_code == 303
    fleet = c.get("/fleet").text
    assert "EXAMPLE ROOFING" in fleet
    assert c.get("/api/quote?size=10&tons=1.5&days=8").json()["total"] == 350 + 0.5 * 85 + 15


def test_csv_upload(cfg):
    from debris_leads.web.app import app
    c = TestClient(app)
    csv_text = "Permit Number,Status,Date,Address,Description\nP-9,In Review,12/01/2026,5 Palm Ave 34221,Kitchen remodel\n"
    r = c.post("/import", files={"file": ("x.csv", csv_text, "text/csv")}, data={"source": "palmetto"},
               follow_redirects=False)
    assert r.status_code == 303 and "1+new" in r.headers["location"].replace("%20", "+")


def test_digest_and_scheduler(cfg):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from debris_leads import digest
    from debris_leads.scheduler import _next_run

    with db.session() as conn:
        pipeline.upsert(conn, _permit(), cfg)
        subject, text, body = digest.build(conn, cfg)
        assert "1 new leads" in subject and "EXAMPLE ROOFING" in body
        msg = digest.send(conn, cfg)  # email disabled in example config → writes the HTML file only
        assert "written" in msg

    tz = ZoneInfo("America/New_York")
    now = datetime(2026, 12, 4, 7, 0, tzinfo=tz)
    assert _next_run(["06:15", "13:15"], now) == datetime(2026, 12, 4, 13, 15, tzinfo=tz)
    assert _next_run(["06:15"], now) == datetime(2026, 12, 5, 6, 15, tzinfo=tz)
