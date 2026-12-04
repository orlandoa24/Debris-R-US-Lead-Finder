"""Parsers for the portals, run against synthetic pages shaped like the real ones."""
from debris_leads.connectors.accela import parse_detail_text, parse_professionals
from debris_leads.connectors.csv_import import parse_csv_text
from debris_leads.connectors.sarasota_city import parse_detail, parse_list

ACCELA_DETAIL = """
Record BLD2612-0001:
Roof Standard
Record Status:
Pre-Acceptance Review
Work Location
100 EXAMPLE PL, PALMETTO, 34221 *
Record Details
Licensed Professional:
JANE ROOFER jane@example.com
 EXAMPLE ROOFING LLC
 1 MAIN ST
 BRADENTON, FL, 34205
Home Phone:
9415550101
Mobile Phone:
9415550101
Roofing Contractor CCC1234567
<<Hide Additional Licensed Professionals
1)
Pat Inspector pat@example.com
 SAMPLE INSPECTION LLC
Home Phone:
8135550199
Building Code Administrator BU999
Project Description:
**PP** REROOF 25 SQUARE ROOF USING SHINGLES
More Details
Application Information
ROOF INFORMATION
Applicant Job Value:
17800
Number of Squares:
25
Shingle:
Yes
Tile:
No
Owner Performing Work?:
No
"""


def test_accela_detail_picks_contractor_not_inspector():
    d = parse_detail_text(ACCELA_DETAIL)
    assert d["status"] == "Pre-Acceptance Review"
    assert d["address"].startswith("100 EXAMPLE PL")
    assert d["job_value"] == 17800
    c = d["contractor"]
    assert c["company"] == "EXAMPLE ROOFING LLC"
    assert c["phone"] == "9415550101"
    assert c["license"] == "CCC1234567"
    assert c["email"] == "jane@example.com"
    assert "25 squares" in d["hints"] and "shingle roof" in d["hints"]
    assert "REROOF 25 SQUARE" in d["description"]


def test_blank_field_does_not_swallow_next_label():
    d = parse_detail_text("Record Status:\nIn Review\nType of Work:\nAlteration\nTotal Square Footage:\n"
                          "Number of Bathrooms: 2\n")
    assert d["hints"] == ["Type of Work: Alteration"]


def test_professionals_split():
    pros = parse_professionals(["A ONE a@x.com", "CO ONE", "Home Phone:", "9415550000", "General Contractor CGC1",
                                "1)", "B TWO", "CO TWO", "Building Code Administrator BU222"])
    assert [p["company"] for p in pros] == ["CO ONE", "CO TWO"]
    assert pros[1]["license_type"] == "Building Code Administrator"


COS_LIST = """
<tr class="GeneralGridItem"><td><a id="x_lnk" onclick="return StartLongOp();" href="Inquiry.aspx?source=1&amp;id=abc-123&amp;microapp=c&amp;searchDefaults=%26type">2027-000001</a></td><td style="white-space:nowrap;">Building and Zoning</td><td>Construction Permit</td><td>12/01/2026</td><td>Pending Plan Review</td><td>1 EXAMPLE ST</td>
</tr>
<a href="/permits/SearchResults.aspx?&amp;page=2&amp;pagingCookie=#grid">Next Page</a>
"""

COS_DETAIL = """
Inquiry Results
Application ID:
2027-000001
Permit Number:
Date Applied:
11/09/2026
Date Issued:
Parcel Info
Parcel Address:
1 EXAMPLE ST
City:
SARASOTA
State:
FL
Zip Code:
34236
Owner Information
Name:
SAMPLE OWNER
Address:
1 EXAMPLE ST
Phone:
(941)555-0102
Work Type:
ALTERATIONS/REPAIRS - RESIDENTIAL
Work Description:
Kitchen and bathroom remodel
Total Construction Amt:
45000
Contractor
Primary Contractor Information
City Registration #:
1
State Cert/Reg #:
CGC000001
Name:
SAM BUILDER
Company:
SAMPLE CONSTRUCTION INC
Business Address:
2 MAIN ST
Phone:
(941)555-0103
Review
Administrative
Status:
Pending Plan Review
Received:
10/30/2026
Zoning
Status:
Pending Plan Corrections
Received:
11/06/2026
Powered By
"""


def test_sarasota_city_list():
    rows = parse_list(COS_LIST)
    assert rows == [{"href": "Inquiry.aspx?source=1&id=abc-123&microapp=c&searchDefaults=%26type", "app_id": "2027-000001",
                     "type": "Building and Zoning", "subtype": "Construction Permit", "applied": "12/01/2026",
                     "status": "Pending Plan Review", "address": "1 EXAMPLE ST"}]


def test_sarasota_city_detail():
    d = parse_detail(COS_DETAIL)
    assert d["work_type"] == "ALTERATIONS/REPAIRS - RESIDENTIAL"
    assert d["description"] == "Kitchen and bathroom remodel"
    assert d["value"] == "45000"
    assert d["zip"] == "34236"
    assert d["owner_name"] == "SAMPLE OWNER"
    assert d["contractor_company"] == "SAMPLE CONSTRUCTION INC"
    assert d["contractor_phone"] == "(941)555-0103"
    assert d["contractor_license"] == "CGC000001"
    assert d["permit_no"] == ""
    assert "Zoning: Pending Plan Corrections" in d["review_steps"]


def test_csv_import_maps_headers():
    text = ("Permit #,Status,Applied Date,Site Address,Work Description,Valuation,Contractor,Phone\n"
            "P-1,In Review,12/01/2026,5 Palm Ave Palmetto FL 34221,Reroof 30 squares,\"$21,000\",ABC Roofing,941-555-0104\n")
    recs = parse_csv_text(text, "city_of_palmetto", "City of Palmetto")
    assert len(recs) == 1
    r = recs[0]
    assert r.record_id == "P-1" and r.zip == "34221" and r.job_value == 21000
    assert r.contractor_name == "ABC Roofing" and r.contractor_phone == "941-555-0104"
