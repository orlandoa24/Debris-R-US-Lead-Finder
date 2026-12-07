from datetime import date, timedelta
from email.message import EmailMessage

from fastapi.testclient import TestClient

from debris_leads import db, pipeline
from debris_leads.bids import inbox, pricing, sam, store
from debris_leads.bids.relevance import score_bid
from debris_leads.models import RawPermit

SOON = (date.today() + timedelta(days=6)).isoformat()


def test_relevance_direct_supplier_and_off_topic(cfg):
    m = score_bid("Roll-Off Container Rental and Hauling Services", "", "Sarasota County", "", "", "", SOON, cfg)
    assert m.match_type == "direct" and m.relevance >= 70
    m = score_bid("Reroofing of Fire Station 12", "", "Manatee County", "", "", "", SOON, cfg)
    assert m.match_type == "supplier" and 30 <= m.relevance < 70
    assert score_bid("Accounting Software Licensing", "", "Sarasota County", "", "", "", SOON, cfg).match_type == ""
    far = score_bid("Debris removal services", "", "Army Corps", "Mobile, AL", "", "", SOON, cfg)
    near = score_bid("Debris removal services", "", "City of Venice", "Venice, FL", "", "", SOON, cfg)
    assert near.relevance > far.relevance
    closed = score_bid("Dumpster rental", "", "City of Sarasota", "", "", "", "2020-01-01", cfg)
    assert closed.relevance == 0


def test_contract_pricing_math(cfg):
    cfg = {**cfg, "costs": {"truck_hour": 100, "disposal_per_ton": 50, "can_day": 4, "service_minutes": 30,
                            "dump_minutes": 30, "avg_mph": 30, "landfill_extra_miles": 0, "margin_pct": 20}}
    r = pricing.price_contract(cfg, size=30, pulls_per_month=4, tons_per_pull=3, months=12, one_way_miles=15)
    # 30 miles @30mph = 1h + 1h on site/landfill = 2h × $100 = 200; disposal 150; can 30d×$4/4 pulls = 30
    assert r["cost_per_pull"] == 380
    assert r["price_per_pull"] == 475            # 380 / 0.8, rounded up to $5
    assert r["total_pulls"] == 48 and r["contract_value"] == 475 * 48
    assert r["price_per_ton_over"] >= 85
    one_off = pricing.price_contract(cfg, size=20, pulls_per_month=3, tons_per_pull=2, months=0, one_way_miles=5)
    assert one_off["total_pulls"] == 3


def test_pricing_warns_when_disposal_unset(cfg):
    assert pricing.costs(cfg)["disposal_per_ton"] == 65
    r = pricing.price_contract({**cfg, "costs": {**cfg["costs"], "disposal_per_ton": 0}})
    assert any("Disposal" in w for w in r["warnings"])


def _mail(sender, subject, html=None, text=None):
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = sender, subject, "Mon, 07 Dec 2026 09:15:00 -0500"
    m["Message-ID"] = f"<{abs(hash(subject))}@example.com>"
    if text:
        m.set_content(text)
    if html:
        m.add_alternative(html, subtype="html") if text else m.set_content(html, subtype="html")
    return m


def test_parse_portal_alert_email():
    msg = _mail("Sarasota County via OpenGov <noreply@opengov.com>",
                "New Solicitation: ITB 27-0042 Roll-Off Container Services for Parks",
                html="<p>Sarasota County has released a new solicitation.</p>"
                     "<p>Project: Roll-Off Container Services for Parks</p>"
                     "<p>Solicitation Number: ITB 27-0042</p>"
                     "<p>Proposal Due Date: December 18, 2026 at 2:00 PM</p>"
                     "<p><a href='https://procurement.opengov.com/portal/scgov/projects/123456'>View Project</a></p>"
                     "<p><a href='https://procurement.opengov.com/unsubscribe'>Unsubscribe</a></p>")
    b = inbox.parse_message(msg)
    assert b.kind == "government" and b.title == "Roll-Off Container Services for Parks"
    assert b.solicitation_no.startswith("ITB 27-0042") or b.solicitation_no == "27-0042"
    assert b.due_at == "2026-12-18T14:00"
    assert b.url == "https://procurement.opengov.com/portal/scgov/projects/123456"
    assert b.agency.startswith("Sarasota County")


def test_parse_private_invite_email():
    msg = _mail("Example Builders <bids@buildingconnected.com>",
                "Invitation to Bid: Lakewood Ranch Medical Office - Dumpsters & Debris Hauling",
                text="Example Builders invites you to bid.\nLocation: Lakewood Ranch, FL\nBids Due: 12/22/2026 5:00 PM\n"
                     "Estimator: Pat Example pat@examplebuilders.com 941-555-0199\n"
                     "View: https://app.buildingconnected.com/opportunities/abc123\n")
    b = inbox.parse_message(msg)
    assert b.kind == "private"
    assert "Lakewood Ranch Medical Office" in b.title
    assert b.due_at == "2026-12-22T17:00" and b.location.startswith("Lakewood Ranch")
    assert b.contact_email == "pat@examplebuilders.com" and b.contact_phone == "941-555-0199"


def test_non_bid_email_ignored():
    assert inbox.parse_message(_mail("friend@example.com", "Lunch Friday?", text="See you at noon")) is None


def test_sam_parse():
    o = {"noticeId": "abc", "title": "Debris Removal", "solicitationNumber": "W912-27-Q-0001",
         "fullParentPathName": "DEPT OF DEFENSE.DEPT OF THE ARMY", "postedDate": "2026-12-01",
         "type": "Combined Synopsis/Solicitation", "responseDeadLine": "2026-12-20T14:00:00-05:00",
         "naicsCode": "562119", "typeOfSetAsideDescription": "Total Small Business Set-Aside (FAR 19.5)",
         "placeOfPerformance": {"city": {"name": "Palmetto"}, "state": {"code": "FL"}, "zip": "34221"},
         "pointOfContact": [{"fullName": "A Buyer", "email": "buyer@example.mil", "phone": "555"}],
         "description": "https://api.sam.gov/prod/opportunities/v1/noticedesc?noticeid=abc",
         "uiLink": "https://sam.gov/opp/abc/view"}
    b = sam.parse_opportunity(o)
    assert b.due_at == "2026-12-20T14:00" and b.location == "Palmetto, FL, 34221" and b.description == ""
    assert b.agency == "DEPT OF DEFENSE › DEPT OF THE ARMY" and b.naics == "562119"


def test_store_keeps_user_fields_and_pages_render(cfg):
    from debris_leads.web.app import app
    b = store.Bid(source="sam", external_id="x1", title="Dumpster rental services", agency="City of Bradenton",
                  due_at=SOON)
    with db.session() as conn:
        bid_id, outcome = store.upsert(conn, b, cfg)
        assert outcome == "new"
        store.update(conn, bid_id, status="bidding", notes="pre-bid Tuesday")
        store.upsert(conn, store.Bid(source="sam", external_id="x1", title="Dumpster rental services",
                                     agency="City of Bradenton", due_at=SOON), cfg)
        got = store.get(conn, bid_id)
        assert got["status"] == "bidding" and got["notes"] == "pre-bid Tuesday" and len(got["checklist"]) > 10
        assert store.upsert(conn, store.Bid(source="sam", external_id="x2", title="Janitorial supplies"), cfg)[1] == "skipped"
        pipeline.upsert(conn, RawPermit(source="city_of_sarasota", record_id="C-1", jurisdiction="City of Sarasota",
                                        record_type="Commercial", status_raw="Pending Plan Review",
                                        applied_date=date.today(), address="1 MAIN ST SARASOTA 34236", zip="34236",
                                        description="New 3 story commercial building", job_value=2_000_000,
                                        contractor_company="EXAMPLE GC INC"), cfg)
        assert store.private_projects(conn, cfg)[0]["est_pulls"] == 50

    c = TestClient(app)
    for url in ["/bids", "/bids?kind=private", "/bids?show=all&all=1", f"/bids/{bid_id}", "/bids/calc",
                f"/bids/{bid_id}?pulls_per_month=8", "/"]:
        assert c.get(url).status_code == 200, url
    assert "EXAMPLE GC INC" in c.get("/bids?kind=private").text
    assert "Dumpster rental services" in c.get("/").text          # due-soon card on the dashboard
    r = c.post("/bids", data={"title": "Apartment build hauling", "kind": "private", "agency": "Example GC"},
               follow_redirects=False)
    new_id = int(r.headers["location"].rsplit("/", 1)[1])
    assert c.post(f"/bids/{new_id}/checklist", data={"c0": "on", "new_item": "Call estimator"},
                  follow_redirects=False).status_code == 303
    assert c.post(f"/bids/{new_id}/price", data={"size": 30, "pulls_per_month": 6, "tons_per_pull": 3, "months": 10,
                                                 "one_way_miles": 12, "cans_on_site": 2, "margin_pct": 25},
                  follow_redirects=False).status_code == 303
    with db.session() as conn:
        nb = store.get(conn, new_id)
    assert nb["checklist"][0]["done"] and nb["checklist"][-1]["item"] == "Call estimator"
    assert nb["our_price"] == nb["pricing"]["contract_value"] > 0


def test_sam_one_search_a_day(cfg, monkeypatch):
    """Keys get only 10 requests/day: one paged Florida search, once a day, from just before the last check."""
    from debris_leads.bids import run as bids_run
    calls = []

    def fake_get(params, key):
        calls.append(dict(params))
        rows = [{"noticeId": f"n{params['offset'] + i}", "title": "Roll-off dumpster rental" if i == 0 else "IT support",
                 "responseDeadLine": SOON} for i in range(1000 if params["offset"] == 0 else 5)]
        return {"totalRecords": 1005, "opportunitiesData": rows}

    monkeypatch.setattr(sam, "_get", fake_get)
    monkeypatch.setenv("SAM_API_KEY", "dummy")
    cfg = {**cfg, "bids": {**cfg["bids"], "sam": {"enabled": True, "days": 30}, "inbox": {"enabled": False}}}
    with db.session() as conn:
        r = bids_run.run_bids(conn, cfg)[0]
        assert len(calls) == 2 and calls[1]["offset"] == 1000 and "ncode" not in calls[0]
        assert r["fetched"] == 1005 and r["new"] == 2          # only the dumpster notices are kept
        assert bids_run.run_bids(conn, cfg) == []              # already checked today: no requests
        assert len(calls) == 2
        conn.execute("UPDATE runs SET started='2026-11-30T06:15:00' WHERE source='bids_sam'")
        bids_run.run_bids(conn, cfg)
        assert calls[-1]["postedFrom"] == "11/28/2026"         # two days before the last good check
