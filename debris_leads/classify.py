"""Decide what kind of job a permit is, and where it sits in the approval pipeline.

Everything here is plain regex over the permit's record type + description so it's easy to
tune: if a lead is mis-labelled, add a word to the right pattern below.
"""
from __future__ import annotations

import re

# --------------------------------------------------------------------------------------
# Job categories
# --------------------------------------------------------------------------------------

# Record types that are never dumpster leads on their own (trade-only permits).
EXCLUDED_RECORD_TYPES = re.compile(
    r"electrical|mechanical|plumbing|\bsolar\b|fence|pool|spa\b|\bsign\b|generator|"
    r"ac change|a/c change|door and window|windows? and doors?|tent\b|antenna|fire (alarm|sprinkler|"
    r"hydrant|pump|standpipe|suppression|hood|bidirectional|system|control)|irrigation|driveway|"
    r"tank\b|backflow|tree removal|vending|license|refund|extension|temporary certificate|"
    r"right of way|right-of-way|special event|encroachment|franchise|erosion|"
    r"temp use|exemption|re-?review|revision|condo milestone|master plan|miscellaneous request",
    re.I,
)

# A description that is clearly only trade work (no tear-out) even if the record type is generic.
TRADE_ONLY = re.compile(
    r"^\W*(?:replace|install|change ?out|new)?\s*(?:(?:the|an?|existing|front|rear|back|side)\s+){0,3}(?:a/?c|hvac|condenser|air handler|water heater|"
    r"generator|solar|electrical service|service upgrade|panel|meter|gas line|fence|pool heater|"
    r"screen enclosure|rescreen|(?:bay |picture |sliding (?:glass )?)?windows?|(?:sliding (?:glass )?|entry |front )?doors?|shutters?|garage door|ductwork|duct work)\b[^.;]{0,60}$",
    re.I,
)

CATEGORY_PATTERNS: dict[str, re.Pattern[str]] = {
    "demolition": re.compile(
        r"\b(?:complete|total|entire|full)\s+(?:demolition|demo|tear[- ]?down)\b|\bdemolish|\btear[- ]?down\b|"
        r"\bdemo(?:lition)?\s+(?:and\s+(?:removal|disposal)\s+)?(?:of\s+)?(?:the\s+|an?\s+)?(?:existing\s+)?"
        r"(?:[\w-]+\s+){0,2}(?:house|home|sfr|residence|structure|building|mobile home|trailer|garage|shed|"
        r"duplex|single[- ]family|lanai|carport|pool enclosure)\b|^\W*demo(?:lition)?\b",
        re.I,
    ),
    "addition": re.compile(
        r"\baddition\b|\badd(?:ing)? (?:a |an |new )?(?:\d+ ?(?:sf|sq\.? ?ft)\s+)?(?:room|bedroom|bathroom|"
        r"garage|lanai|master suite|suite|second story|2nd story|story|sunroom|in-law)|"
        r"\badd(?:ing)?\s+(?:approx\.?\s*)?[\d,]{3,}\s*(?:sq|sf|square)|"
        r"\bexpand(?:ing)? (?:the )?(?:existing )?(?:kitchen|living|home|house|master|garage|room|footprint)|"
        r"\benclose (?:the )?(?:existing )?(?:lanai|porch|garage|patio)|\bgarage conversion\b|"
        r"\bconvert(?:ing)? (?:the )?(?:existing )?(?:garage|lanai|porch|carport)",
        re.I,
    ),
    "roof": re.compile(
        r"\bre-?roof|\broof(?:ing)?\b(?! ?top)(?! ?mount)(?!-mount)|\bshingles?\b|\btear[- ]?off\b|"
        r"\bunderlayment\b|\bmod(?:ified)? bit|\btpo\b",
        re.I,
    ),
    "kitchen": re.compile(r"\bkitchens?\b|\bcabinets?\b|\bcounter ?tops?\b", re.I),
    "bathroom": re.compile(
        r"\bbath(?:room)?s?\b|\bshowers?\b|\btub\b|\bvanit(?:y|ies)\b|\bmaster bath", re.I
    ),
    "remodel": re.compile(
        r"\bremodel|\brenovat|\bgut\b|\binterior demo|\brehab|\brefurbish|\bupdate interior|"
        r"\bwhole house|\bdrywall\b|\bflooring\b|\bbuild[- ]?out\b|\btenant improvement|\bwhite box",
        re.I,
    ),
    "alteration": re.compile(r"\balteration|\balter\b|\balterations/repairs|\binterior (?:non[- ]?structural|changes)", re.I),
    "storm_damage": re.compile(
        r"\bstorm[- ]damage|\bhurricane[- ]?damage|\bdamaged? (?:by|in|from|during) (?:the )?(?:hurricane|storm|flood|fire)|"
        r"\b(?:after|post)[- ]?(?:the )?(?:hurricane|storm)|\bhurricane (?:ian|milton|helene|debby|idalia)\b|"
        r"\bhurricane damaged|\bwind damage|\bwater damage|\bflood(?:ed|ing)? damage|\bfire damage|"
        r"\bmold (?:remediation|removal|damage)|\bwater intrusion|\bpost disaster|\bstorm (?:repair|restoration)",
        re.I,
    ),
    "new_construction": re.compile(
        r"\bnew (?:\d+[- ]stor(?:y|ies) )?(?:sfr|single[- ]family|residence|home|construction|townhome|townhouse|duplex|"
        r"building|metal building|villa|commercial building|build\b)|"
        r"\bconstruct(?:ion of)? (?:a |an )?new\b(?! (?:interior |non[- ]?bearing )?(?:partitions?|walls?|ceilings?|finishes|"
        r"doors?|windows?|stairs?|ramps?|decks?|cabinets?|counters?|soffits?|storefronts?))|"
        r"\bnew single family|\bnew construction of|\bconstruction of an? (?:approximately )?[\d,]+[- ]square[- ]f(?:oo|ee)t\b|"
        r"\bpre-?engineered(?: [\w-]+){0,4} building|"
        r"\b(?:build|construct)\b(?:(?!existing)[^.;]){0,40}\bsingle[- ]family\b(?:(?!existing)[^.;]){0,40}\b(?:home|house|residence|dwelling)\b",
        re.I,
    ),
}

# Priority when a permit matches several categories (drives the "primary" label).
PRIORITY = ["demolition", "addition", "roof", "kitchen", "bathroom", "remodel", "alteration",
            "storm_damage", "new_construction"]

RECORD_TYPE_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"roof", re.I), "roof"),
    (re.compile(r"demo", re.I), "demolition"),
    (re.compile(r"alteration/addition|addition", re.I), "alteration"),
    (re.compile(r"siding|soffit|fascia", re.I), "alteration"),
    (re.compile(r"storm|disaster|hurricane", re.I), "storm_damage"),
    (re.compile(r"residential new|commercial new|new construction", re.I), "new_construction"),
]


def classify_categories(record_type: str = "", description: str = "", project_name: str = "",
                        work_type: str = "") -> list[str]:
    """Return job categories ordered by priority. Empty list = not a dumpster lead."""
    rt = record_type or ""
    if EXCLUDED_RECORD_TYPES.search(rt) and not re.search(r"roof|demo|storm|disaster", rt, re.I):
        return []
    text = " ".join(x for x in (description, project_name, work_type) if x)
    found: set[str] = set()
    for cat, pat in CATEGORY_PATTERNS.items():
        if pat.search(text):
            found.add(cat)
    for pat, cat in RECORD_TYPE_HINTS:
        if pat.search(rt):
            found.add(cat)
    desc_text = " ".join(x for x in (description, project_name) if x)
    from_text = {c for c, pat in CATEGORY_PATTERNS.items() if pat.search(desc_text)}
    # Work type field from City of Sarasota, e.g. "ALTERATIONS/REPAIRS - RESIDENTIAL", "ADDITION".
    if work_type:
        if re.search(r"addition", work_type, re.I):
            found.add("addition")
        if re.search(r"alteration|repair", work_type, re.I):
            found.add("alteration")
        if re.search(r"demo", work_type, re.I):
            found.add("demolition")
        if re.search(r"roof", work_type, re.I):
            found.add("roof")
    if re.match(r"^\W*(?:void|test|cancel(?:led)?|duplicate)\b", description or "", re.I):
        return []
    # Signage and fire-protection trade permits: no tear-out debris.
    if re.search(r"channel letters|dimensional letters|sign cabinet|vinyl graphics|monument sign|wall sign|"
                 r"fire sprinklers?|fire alarm|sprinkler heads?|\b(?:temporary |event )?tents?\b", description or "", re.I) and not re.search(
                 r"remodel|renovat|demo|remov|tear|build[- ]?out", description or "", re.I):
        return []
    if description and TRADE_ONLY.search(description) and found <= {"alteration", "remodel"}:
        return []
    # Production builders: "Single Family Townhome 3 of 4 Shingle Roof", Accela "[Type of Work: New]".
    if (re.search(r"\bType of Work: New\b", text) or (
            re.search(r"\bsingle[- ]family (?:townhome|townhouse|residence|home|dwelling)\b", text, re.I)
            and not re.search(r"existing|re-?roof|addition|remodel|alteration|renovat|repair|replace", text, re.I))):
        found.add("new_construction")
    # "Porch roof addition", "roof over lanai": new roof framing, not a tear-off.
    if "roof" in found and "addition" in found and not re.search(r"re-?roof|tear[- ]?off|replace (?:the )?(?:existing )?roof|roof replacement", text, re.I):
        found.discard("roof")
    # A kitchen/bath job doesn't need an extra generic "alteration/remodel" label.
    if found & {"kitchen", "bathroom", "addition"}:
        found.discard("alteration")
    if "new_construction" in found:
        # Kitchens/baths in a new house are part of the build, not separate tear-outs.
        found -= {"kitchen", "bathroom", "remodel", "alteration", "addition"}
        if not re.search(r"re-?roof|tear[- ]?off|replace", text, re.I):
            found.discard("roof")
    tears_out = re.search(r"remov|demo|tear|re-?roof|replace (?:the )?(?:existing )?roof|roof replacement", text, re.I)
    # Aluminum/composite roofs over patios and screen rooms are new structures, not a re-roof tear-off.
    if "roof" in found and not tears_out and re.search(
            r"screen (?:room|enclosure)|pergola|carport|patio (?:cover|roof)|composite (?:panel )?roof|"
            r"insulated (?:roof )?panel|aluminum roof|sun control|shade structure", text, re.I):
        found.discard("roof")
        found.add("alteration")
    # Site work with no tear-out debris: pools, docks, paving, awnings, fences, signs.
    if found <= {"alteration"} and not tears_out and re.search(
            r"\b(?:(?:in-?ground |swimming |new )*pool|spa|boat ?(?:dock|lift)s?|docks?|piers?|seawall|parking lot|paving|"
            r"driveway|awnings?|canop(?:y|ies)|sun control|shade (?:sail|structure)|fence|signs?|flag ?pole|"
            r"generator|solar)\b", text, re.I):
        return []
    # "Alteration" only from a generic work-type field (irrigation, EV charger, backflow…): needs a debris signal.
    if found == {"alteration"} and "alteration" not in from_text and description and not re.search(
            r"remov|demo|tear|gut|renovat|remodel|replac|convert|conversion|drywall|fram(?:e|ing)|reconstruct|"
            r"rebuild|repair|interior|enclos|cabinet|floor", description, re.I):
        return []
    # Pergolas, decks, screen rooms etc. labelled "alteration" with nothing to tear out
    if found == {"alteration"} and re.search(
        r"\b(pergola|deck|screen (room|enclosure)|carport|pavers?|shed|gazebo|dock|boat ?lift|seawall)\b",
        text, re.I) and not re.search(r"remov|demo|tear", text, re.I):
        found.add("_light")
    return [c for c in PRIORITY if c in found] + (["_light"] if "_light" in found else [])


# --------------------------------------------------------------------------------------
# Pipeline stage
# --------------------------------------------------------------------------------------

STAGES = ["pre_submittal", "in_review", "ready_to_issue", "issued", "closed", "unknown"]
ACTIVE_STAGES = {"pre_submittal", "in_review", "ready_to_issue", "unknown"}

STAGE_LABELS = {
    "pre_submittal": "Applied / intake",
    "in_review": "In plan review",
    "ready_to_issue": "Ready to issue",
    "issued": "Issued",
    "closed": "Closed / dead",
    "unknown": "Unknown",
}

_CLOSED = re.compile(
    r"cancel|void|withdr|expire|denied|revoked|closed|closure|final|complete|c\.?o\.? issued|"
    r"certificate of (occupancy|completion)|inactive|abandon|not required|refund|disapproved", re.I)
_EXTENSION = re.compile(r"extension", re.I)
_READY = re.compile(r"ready to issue|ready for issu|pending issu|awaiting issu|approved|to be issued|"
                    r"issuance|ready for pick|payment due|fees? due|awaiting payment|pay fees|invoiced", re.I)
_ISSUED = re.compile(r"issued|^active|inspection|under construction|in construction|work in progress|"
                     r"permitted|open permit", re.I)
_REVIEW = re.compile(r"review|revision|correction|more info|additional info|resubmit|re-?submittal|"
                     r"routing|routed|accepted|in process|processing|hold|reviewing|comments|"
                     r"pending plan|plans? check|zoning|payment received", re.I)
_PRE = re.compile(r"^new$|submitted|received|pre-?acceptance|awaiting required|incomplete|application|"
                  r"intake|pre-?pay|temporary|pending|draft|saved|^open$|applied", re.I)


def classify_stage(status: str | None, record_id: str = "") -> str:
    s = (status or "").strip()
    if not s:
        # Accela "temporary" records (e.g. 26TMP-093010) are applications still being filled out.
        return "pre_submittal" if re.search(r"TMP", record_id or "", re.I) else "unknown"
    if re.search(r"pre-?acceptance|awaiting required|pre-?pay", s, re.I):
        return "pre_submittal"
    if re.search(r"disapproved|contractor action|applicant action|on hold", s, re.I):
        return "in_review"
    if re.search(r"commencement", s, re.I):
        return "ready_to_issue"   # approved; waiting on Notice of Commencement before issuance
    if re.search(r"pending inspection|certificate issue|pending final", s, re.I):
        return "issued"
    if _CLOSED.search(s):
        return "closed"
    if _EXTENSION.search(s):
        return "issued"
    if _READY.search(s):
        return "ready_to_issue"
    if _ISSUED.search(s):
        return "issued"
    if _REVIEW.search(s):
        return "in_review"
    if _PRE.search(s):
        return "pre_submittal"
    return "unknown"
