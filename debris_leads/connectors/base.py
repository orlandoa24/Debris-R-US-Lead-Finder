from __future__ import annotations

import glob
import logging
import os
import random
import time
from typing import Any

from ..models import RawPermit

log = logging.getLogger(__name__)

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")

# Third-party trackers on the portals that we never need (faster, fewer failures).
BLOCKED_HOSTS = ("walkme.com", "datadoghq", "google-analytics", "googletagmanager", "doubleclick", "hotjar")


def chromium_executable() -> str | None:
    env = os.environ.get("CHROMIUM_PATH")
    if env:
        return env
    hits = sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux64/chrome"))
    return hits[-1] if hits else None


class Connector:
    """Base class. Subclasses implement list_records() and (optionally) fetch_detail()."""

    needs_detail_for_category = False   # True if list rows lack a description (detail page needed to classify)
    uses_browser = True
    supports_refresh = False             # True if fetch_detail() also returns the current status

    def __init__(self, key: str, scfg: dict[str, Any], cfg: dict[str, Any]):
        self.key = key
        self.scfg = scfg
        self.cfg = cfg
        self.label = scfg.get("label", key)
        self._pw = None
        self.browser = None
        self.context = None
        self.since = None                    # set by the pipeline: oldest application date worth walking back to

    # -- browser lifecycle --------------------------------------------------------------
    def __enter__(self):
        if self.uses_browser:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            exe = chromium_executable()
            self.browser = self._pw.chromium.launch(
                headless=os.environ.get("HEADFUL") != "1",
                **({"executable_path": exe} if exe else {}))
            self.context = self.browser.new_context(accept_downloads=True, user_agent=USER_AGENT,
                                                    locale="en-US", timezone_id="America/New_York",
                                                    viewport={"width": 1366, "height": 900})
            self.context.route("**/*", self._route)
        return self

    def __exit__(self, *exc):
        try:
            if self.browser:
                self.browser.close()
        finally:
            if self._pw:
                self._pw.stop()
        return False

    @staticmethod
    def _route(route):
        url = route.request.url
        if any(h in url for h in BLOCKED_HOSTS) or route.request.resource_type in ("image", "font", "media"):
            return route.abort()
        return route.continue_()

    def polite_pause(self, lo: float = 0.8, hi: float = 2.0) -> None:
        time.sleep(random.uniform(lo, hi))

    # -- interface ----------------------------------------------------------------------
    def list_records(self) -> list[RawPermit]:
        raise NotImplementedError

    def fetch_detail(self, rp: RawPermit) -> RawPermit | None:
        return None
