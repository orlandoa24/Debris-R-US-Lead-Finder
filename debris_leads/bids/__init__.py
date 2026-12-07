"""Bids: government solicitations and private bid requests for roll-off / debris work.

Where bids come from:
  sam.py      SAM.gov official API (federal), free key in SAM_API_KEY
  inbox.py    bid-alert emails from OpenGov, DemandStar, BidNet, Bonfire, BuildingConnected, PlanHub...
              (most county/city portals need a login or block bots, but all of them email free alerts)
  store.py    manual entries, and private commercial projects found in the permit data
"""
