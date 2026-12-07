# Debris R Us: Permit Lead Finder

Finds **roof, addition, alteration, remodel, kitchen and bathroom permits that are still in the
approval pipeline** (applied, in plan review, ready to issue) across the Palmetto → Venice service
area. It turns each one into a scored lead with the contractor's phone, a recommended dumpster size,
an estimated price based on your rates, and ready-to-send call, text and email scripts.

The point: reach the contractor **before** the permit issues and before they've thought about a
dumpster. When a tracked permit flips to *Ready to Issue* or *Issued*, it moves to the **Call now**
list, because that's the week they'll order a can.

---

## What's in it

| Page | What it does |
|---|---|
| **Dashboard** | Hot-lead count, *Call now* list (permits that just moved to ready-to-issue/issued), fleet availability vs. demand, follow-ups due, storm alerts, source health |
| **Leads** | Every in-progress permit, scored 0–100. Filter by job type, stage, portal, CRM status; search; export CSV |
| **Lead page** | Description, job value, review steps, contractor (tap-to-call), recommended size + quote breakdown, *why this score*, call/text/email scripts, CRM notes & follow-up date, "Won it? Book the can" |
| **Contractors** | Leaderboard of who's pulling the most remodel/roof permits: your **standing-account** targets. Track prospect → customer |
| **Bids** | Government solicitations and private bid requests in one pipeline (new → bidding → submitted → won/lost), due-date countdowns, a per-bid paperwork checklist, a cost-based **bid calculator**, private projects and builder accounts pulled from the permit data. See [Bids](#bids-government-and-private) |
| **Fleet** | Your 4×10, 15×20, 13×30: on rent, booked, available, and how many hot leads want each size. Flags overdue pickups |
| **Quote** | Price calculator using your rates ($350/$450/$550, tons included, $85/ton, $15/day) |
| **Import** | Upload any permit CSV (Palmetto, Venice, public-records responses) |
| **Sources** | Run scrapes on demand, see run history, re-score after editing settings |

### Data sources

| Jurisdiction | Portal | Status |
|---|---|---|
| Manatee County (unincorporated: Palmetto/Ellenton/Parrish/Bradenton/Lakewood Ranch areas) | Accela Citizen Access `MANATEE` | ✅ **Working**, tested live. Includes *temporary* applications (`26TMP-…`) that haven't even been submitted yet |
| City of Bradenton | Accela Citizen Access `BRADENTON` | ✅ **Working**, tested live (date-range search + CSV export) |
| City of Sarasota | Mitchell Humphrey FTG portal | ✅ **Working**, tested live. Detail pages include work description, $ value, contractor, owner and each review department's status |
| Sarasota County (unincorporated: Osprey, Nokomis, Siesta, east county, etc.) | Accela Citizen Access `SARASOTACO` | 🔑 **Needs a free Citizen Access login.** Register at <https://aca-prod.accela.com/SARASOTACO>, put the login in `.env`, set `enabled: true`. Same code as Manatee/Bradenton, but the logged-in search wasn't tested |
| City of Venice | CentralSquare eTRAKiT | 🧪 **Experimental.** Search requires a free public account; code written against the observed login form but not tested end-to-end. Fallback: export to CSV → Import page |
| City of Palmetto | BS&A Online | 📄 **CSV import** (no open date search). Small volume; a monthly public-records request works too |
| Longboat Key, Anna Maria, Holmes Beach, Bradenton Beach | various | 📄 CSV import |

> Sarasota County is the biggest market in the area, so registering that free account is the single most valuable setup step.

---

## Quick start (your own computer)

Needs Python 3.11+.

```bash
git clone <this repo> && cd Debris-R-US-Lead-Finder
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
cp config.example.yaml config.yaml                      # edit phone number, yard location, ZIPs
cp .env.example .env                                    # optional: logins, email password
python -m debris_leads scrape                           # first run takes ~20–40 min (reads detail pages)
python -m debris_leads serve                            # open http://127.0.0.1:8000
```

Daily use: `python -m debris_leads daily` scrapes, checks the weather and sends the email digest.
Schedule it with cron or Windows Task Scheduler for about 6am, or use Docker below, which schedules itself.

## Run it 24/7 (Docker on any small VPS, ~$6/mo)

```bash
cp config.example.yaml config.yaml && cp .env.example .env   # set DASHBOARD_PASSWORD!
docker compose up -d --build
```

The container serves the dashboard on port 8000 and scrapes at 6:15am and 1:15pm Eastern
(`SCRAPE_TIMES` in `.env`). Data lives in `./data/leads.db` (SQLite: back it up).

---

## Bids (government and private)

The **Bids** page tracks work you bid on rather than call on.

**Government bids** come from three places:

| Source | How | Setup |
|---|---|---|
| Federal (SAM.gov) | Official API: Florida opportunities under waste/site-work NAICS codes, plus titles with dumpster/debris/hauling words | Free key: sam.gov → Account Details → Public API Key → `SAM_API_KEY` in `.env`, then `bids.sam.enabled: true` |
| County, city and school bids | **Bid-alert emails.** Sarasota County and the City of Sarasota post on OpenGov (behind a bot check), Manatee County and Venice on DemandStar (login), Sarasota schools on Bonfire. All of them email free alerts to registered vendors | Make a mailbox just for bids (a Gmail works), register on each portal listed on the Bids page with commodity codes for roll-off / waste hauling / debris / demolition, point the alerts at that mailbox, set `BIDS_IMAP_USER` / `BIDS_IMAP_PASSWORD` (Gmail: app password), then `bids.inbox.enabled: true` |
| Anything else | Add by hand (newspaper legal ads, a call from a buyer) | — |

**Private bids:**
- **GC invitations** from BuildingConnected, PlanHub, ConstructConnect and similar arrive through the same mailbox. Make a free subcontractor profile on each and list your trade as dumpster / waste hauling.
- **Private projects from permits:** big commercial, new construction and demolition jobs already in the permit data. These are months of hauling. Pitch the GC a service agreement.
- **Builder accounts:** production builders pulling several new-home permits. Each lot needs a can, so offer a per-lot price.

**Fit score.** Each bid is marked either *We bid this* (roll-off, debris, hauling, cleanup: you're the prime) or *Pitch the bidders* (a roofing or renovation job: get the plan-holders list and call those GCs, then call the winner). The score goes up for your service area and a workable deadline.

**Bid calculator.** Bids are won on price per pull, so it works from your **costs**: truck time, disposal per ton and container wear. It adds your margin, then shows:
- price per pull, overage per ton and price per cubic yard
- the contract total and profit
- truck hours per week against your 2 trucks
- warnings when a contract ties up too many cans

Set your real costs under `costs:` in `config.yaml`, especially `disposal_per_ton`.

`python -m debris_leads bids` checks SAM.gov and the mailbox now. The daily run and the Docker scheduler do it automatically, and the morning digest lists new bids and bids due within 7 days.

> The email parser is pattern-based and was written without real alert samples, since each portal's layout differs. Anything it can't parse still lands in the list with its subject and link. Forward a few real alerts after you register and the patterns can be tightened. The SAM.gov client hasn't been run against the live API yet; it needs your key.

---

## How a permit becomes a lead

1. **Scrape.** Each portal is searched for recent building records. Later runs only walk back a few
   days past the last run, and older tracked leads are re-checked for status changes.
2. **Job type.** Description, record type and work type are matched against keyword rules
   (`debris_leads/classify.py`): roof, addition, kitchen, bathroom, remodel, alteration, plus
   bonus types demolition and storm/water damage. New construction is off by default (builders
   usually have hauling contracts); turn it on in `config.yaml`. Trade-only permits (A/C, electrical,
   windows, fences, pools, solar…) are excluded.
3. **Stage.** Each portal's status text is mapped to *Applied/intake → In review → Ready to issue →
   Issued → Closed*. Only the first three (plus unknown) are leads.
4. **Service area.** The ZIP must be in your list (Palmetto 34221 … Venice 34285/34292/34293).
   Distance from the yard is estimated from ZIP centroids.
5. **Estimate** (`debris_leads/estimate.py`). Roofs use squares (parsed from the description or the
   portal's "Number of Squares" field) × material weight: shingle ~250 lb/sq, tile ~950 lb/sq, metal
   ~120 lb/sq. Interiors scale with job value. The result is the size, number of hauls, tons, days and an
   all-in price using your rates.
6. **Score** (`debris_leads/scoring.py`) out of 100: job type, stage (ready-to-issue highest),
   how recently applied, job value, distance, whether there's a phone number, repeat contractor,
   owner-builder.

Every rule is plain Python with comments. After editing `config.yaml` (prices, ZIPs, which
categories count, category weights), click **Re-score everything** on the Sources page.

---

## Lead-generation playbook (ideas built in, and more to add)

**Built in**
- **"Call now" status alerts.** The second touch: the day a permit you've been tracking goes
  *Ready to Issue / Payment Due / Pending Notice of Commencement / Issued*.
- **Temporary applications.** Manatee & Bradenton show `TMP` records: homeowners/contractors who've
  *started* an online application. That's the earliest public signal there is.
- **Contractor leaderboard.** Roofers and remodelers with 3+ permits in the pipeline are worth an
  account pitch (priority drops, monthly invoicing, a can waiting the day each permit issues). One
  busy roofer is worth 20 one-off rentals.
- **Owner-builders** get a score bump: homeowners pulling their own permit have no hauler relationship.
- **Storm watch.** NWS alerts for Sarasota/Manatee. After a hurricane or tropical storm, roof and
  water-damage permits surge 2–6 weeks later. Pre-position 20s/30s and call roofers early.
- **Fleet vs. demand.** Warns when hot leads want more 20s or 30s than you have free.
- **Morning email digest** with new hot leads, call-now permits and follow-ups due.

**Worth adding next**
1. **Register the Sarasota County account** (above): the largest single source.
2. **Code enforcement cases** (junk/debris, unsafe structure, hoarding): cleanout leads. Manatee and
   Bradenton expose an *Enforcement* module on the same Accela portals; add a source with
   `module: Enforcement`.
3. **New home sales.** Sarasota & Manatee Property Appraiser sales data: homes 25+ years old that
   just sold get renovated within ~90 days. Mail the new owner a "moving-in cleanout / remodel
   dumpster" postcard.
4. **New contractor licenses.** Florida DBPR publishes licensee lists. New roofing and general
   contractors in Sarasota/Manatee don't have a hauler yet.
5. **Property managers, HOAs and realtors** for estate cleanouts and turnovers: a standing-account
   pitch similar to contractors.
6. **Google Business Profile + reviews.** Ask every won lead for a review; "dumpster rental Sarasota"
   search is where homeowners go.

### Outreach rules of the road
Contractor phone numbers here come from public permit records. Calls and emails to businesses are
generally fine. **Marketing text messages** to cell phones fall under the TCPA and Florida's
telemarketing law (FTSA). Get consent before texting a number that isn't clearly a business line,
honor opt-outs, and check the Do-Not-Call list. When in doubt, call.

---

## Development

```bash
pip install -r requirements-dev.txt
pytest -q
```

```
debris_leads/
  connectors/   accela.py, sarasota_city.py, etrakit.py, csv_import.py   (one per portal type)
  classify.py   job type + pipeline stage rules
  estimate.py   dumpster size / tonnage / price
  scoring.py    0–100 lead score
  pipeline.py   scrape → classify → estimate → score → store (+ status-change events)
  queries.py    dashboard queries
  web/          FastAPI app + templates
  storm.py      NWS alerts     digest.py  email     scheduler.py  Docker scheduler
```

Scrapers are polite: one browser, a pause between pages, trackers and images blocked, and only
in-progress candidates get their detail page opened. Portal layouts change from time to time. If a
source starts failing, the Sources page shows the error, and the parser for that portal is a single file.
