from datetime import date

import pytest

from debris_leads.classify import classify_categories, classify_stage
from debris_leads.estimate import estimate, quote, roof_material, roof_squares
from debris_leads.geo import extract_zip, road_miles_from_yard


@pytest.mark.parametrize("rt,desc,expected", [
    ("Roof Standard", "REROOF 25 SQUARE ROOF USING GAF SHINGLES", ["roof"]),
    ("Residential", "Master Bathroom Remodel", ["bathroom", "remodel"]),
    ("Residential", "INSTALL KITCHEN CABINETS, MOVING WASHER, DEMO NON LOAD BEARING WALL", ["kitchen"]),
    ("Residential Alteration/Addition", "CONSTRUCT A 220 SF BATH ADDITION", ["addition", "bathroom"]),
    ("Residential Demo", "Demolition of the detached garage", ["demolition"]),
    ("Residential Alteration/Addition", "Replace existing front bay window", []),
    ("Residential Electrical Express", "replace panel", []),
    ("Commercial Alteration/Addition", "Void this", []),
    ("Construction Permit", "Installation of inground swimming pool", []),
    ("Construction Permit", "Install Boat Docks", []),
    ("Construction Permit", "US TENT RENTAL HAS BEEN ASKED TO SET UP A 20X30 TENT AT THE PARK", []),
    ("Construction Permit", "Install New Push Thru Lit Sign Cabinet Direct Mounted to N. Front Wall", []),
    ("Construction Permit", "Addition of 15 fire sprinklers to accommodate new porte cochere", []),
    ("Construction Permit", "Add Pre-Engineered Self Supported Metal Connector Building", ["new_construction"]),
    ("Construction Permit", "Interior alteration to Suite 610. Selective demolition, construction of new partitions, ceilings",
     ["alteration"]),
    ("Commercial", "New 3 story commercial building", ["new_construction"]),
    ("Construction Permit", "Approximately 417 Linear ft of Existing Fabric Canopy Recovers", []),
    ("Construction Permit", "INSTALL NEW COMPOSITE PANEL ROOF SCREEN ENCLOSURE ON EXISTING DECK", ["alteration", "_light"]),
    ("Construction Permit", "To build a 5 bedroom 2 bath single family, concrete block home.", ["new_construction"]),
    ("Construction Permit", "Post-storm repair: reconstruction of exterior walls and roof, demo damaged trusses",
     ["roof", "storm_damage"]),
    ("AC Change Out Residential Express", "change out condenser", []),
    ("Re-Review", "Replace shingle roof with metal", []),
    ("Residential New", "New SFR 2 story 3 bedrooms 2 bath", ["new_construction"]),
    ("Commercial Multi-Family", "Change out like for like. hurricane straps", []),
    ("Building/Zoning Permit / Construction Permit", "Interior remodel", ["remodel"]),
    ("Residential", "Back Porch roof addition", ["addition"]),
    ("Residential", "Remodel primary and guest bathrooms, including demolition of existing fixtures", ["bathroom", "remodel"]),
    ("Residential", "New Build - Single-Family Home / LOT 16 HILLWOOD EXPANSION", ["new_construction"]),
    ("Commercial", "New commercial building plumbing, mechanical, electrical, roofing", ["new_construction"]),
    ("Residential", "Add 900 sq ft to existing house, 250 sq ft will be new bathroom", ["addition", "bathroom"]),
    ("Residential", "MI Homes NCRQD: Single Family Townhome 4 of 4 Shingle Roof, Impact Glass / LOT 104",
     ["new_construction"]),
    ("Roof Standard", "single family residence, reroof, replace existing shingles [39 squares]", ["roof"]),
    ("Demolition", "Complete demolition and removal of existing single family residence", ["demolition"]),
])
def test_categories(rt, desc, expected):
    assert classify_categories(rt, desc) == expected


def test_work_type_field_drives_category():
    assert "alteration" in classify_categories("Construction Permit", "Interior changes", "",
                                               "ALTERATIONS/REPAIRS - RESIDENTIAL")


def test_generic_work_type_needs_debris_signal():
    wt = "ALTERATIONS/REPAIRS - COMMERCIAL"
    assert classify_categories("Construction Permit", "4 zone irrigation system connected to shallow well", "", wt) == []
    assert classify_categories("Construction Permit", "Install 48a ev charger hardwired outside", "", wt) == []
    assert "alteration" in classify_categories("Construction Permit", "Replace interior drywall in various areas", "", wt)


def test_light_jobs_are_flagged():
    cats = classify_categories("Construction Permit", "Installation of a new screen enclosure on an existing deck", "",
                               "ALTERATIONS/REPAIRS - RESIDENTIAL")
    assert "_light" in cats


@pytest.mark.parametrize("status,stage", [
    ("Pre-Acceptance Review", "pre_submittal"),
    ("Awaiting Required Documents", "pre_submittal"),
    ("New", "pre_submittal"),
    ("Pending Pre-Pay", "pre_submittal"),
    ("Pending Plan Review", "in_review"),
    ("Revisions Required", "in_review"),
    ("Plan Disapproved", "in_review"),
    ("Payment Received", "in_review"),
    ("Ready to Issue", "ready_to_issue"),
    ("Payment Due", "ready_to_issue"),
    ("Pending Commencement Notice", "ready_to_issue"),
    ("Permit Issued", "issued"),
    ("Pending Inspection", "issued"),
    ("Permit Extension Approved", "issued"),
    ("Closed-CC Issued", "closed"),
    ("Canceled", "closed"),
    ("Withdrawn", "closed"),
    ("Pending Closure", "closed"),
])
def test_stages(status, stage):
    assert classify_stage(status) == stage


def test_temp_record_is_pre_submittal():
    assert classify_stage("", "26TMP-093010") == "pre_submittal"
    assert classify_stage("", "BLD2612-0001") == "unknown"


def test_roof_squares_parsing():
    assert roof_squares("REROOF 25 SQUARE ROOF", None)[0] == 25
    assert roof_squares("Exposed Fastener Metal 17sq Roofnado", None)[0] == 17
    assert roof_squares("2500 SQ FT reroof", None)[0] == 25
    assert roof_squares("Tile Roof Replacement FL9777 SQ26 Pitch 4/12", None)[0] == 26
    assert roof_squares("Squares: 31", None)[0] == 31
    assert roof_squares("reroof", 13000)[0] == 20  # value / $650
    assert roof_material("Tile Roof Replacement") == "tile"
    assert roof_material("5v metal roof") == "metal"
    assert roof_material("modified bitumen") == "flat"


def test_roof_estimate_and_price(cfg):
    e = estimate(["roof"], "REROOF 25 SQUARE ROOF USING GAF SHINGLES", 17800, cfg["pricing"])
    assert e.size == 20 and e.hauls == 1
    # 25 sq × 250 lb = 3.1 t → 1.5 billable extra tons on a 20 (2 t included)
    assert e.quote == 450 + 1.5 * 85


def test_tile_roof_needs_multiple_hauls(cfg):
    e = estimate(["roof"], "Tile roof replacement 30 squares", None, cfg["pricing"])
    assert e.hauls >= 3
    assert any("Tile" in n for n in e.notes)


def test_bathroom_is_a_ten(cfg):
    e = estimate(["bathroom"], "Master bathroom remodel", 25000, cfg["pricing"])
    assert e.size == 10 and e.quote == 350


def test_addition_is_a_thirty_with_extra_days(cfg):
    e = estimate(["addition"], "Room addition", 90000, cfg["pricing"])
    assert e.size == 30
    assert e.days == 21
    assert e.quote > 550


def test_quote_calculator(cfg):
    q = quote(30, 4.5, 10, cfg["pricing"])
    assert q["total"] == 550 + 1.5 * 85 + 3 * 15


def test_geo():
    assert extract_zip("12006 TEXOMA CT PARRISH 34219") == "34219"
    assert extract_zip("219 10TH Ave W, BRADENTON FL 34205-1234") == "34205"
    d = road_miles_from_yard("34285", 27.3364, -82.5307)
    assert 15 < d < 25
