"""Service-area and distance helpers (no external geocoder needed: ZIP centroids)."""
from __future__ import annotations

import math
import re

# Approximate ZIP centroids for the Palmetto–Venice corridor and nearby edges.
ZIP_CENTROIDS: dict[str, tuple[float, float, str]] = {
    "34221": (27.548, -82.555, "Palmetto"),
    "34222": (27.537, -82.505, "Ellenton"),
    "34219": (27.575, -82.415, "Parrish"),
    "34201": (27.403, -82.470, "University Park"),
    "34202": (27.410, -82.390, "Lakewood Ranch"),
    "34203": (27.450, -82.528, "Bradenton"),
    "34205": (27.484, -82.583, "Bradenton"),
    "34207": (27.438, -82.580, "Bradenton"),
    "34208": (27.488, -82.520, "Bradenton"),
    "34209": (27.470, -82.640, "Bradenton"),
    "34210": (27.440, -82.625, "Bradenton"),
    "34211": (27.450, -82.380, "Lakewood Ranch"),
    "34212": (27.497, -82.410, "Bradenton"),
    "34215": (27.470, -82.685, "Cortez"),
    "34216": (27.530, -82.730, "Anna Maria"),
    "34217": (27.490, -82.705, "Holmes Beach"),
    "34228": (27.390, -82.640, "Longboat Key"),
    "34243": (27.400, -82.530, "Sarasota"),
    "34229": (27.190, -82.485, "Osprey"),
    "34230": (27.336, -82.537, "Sarasota"),
    "34231": (27.270, -82.515, "Sarasota"),
    "34232": (27.325, -82.470, "Sarasota"),
    "34233": (27.285, -82.475, "Sarasota"),
    "34234": (27.370, -82.540, "Sarasota"),
    "34235": (27.365, -82.495, "Sarasota"),
    "34236": (27.330, -82.552, "Sarasota"),
    "34237": (27.337, -82.515, "Sarasota"),
    "34238": (27.240, -82.470, "Sarasota"),
    "34239": (27.310, -82.520, "Sarasota"),
    "34240": (27.350, -82.380, "Sarasota"),
    "34241": (27.255, -82.405, "Sarasota"),
    "34242": (27.260, -82.545, "Siesta Key"),
    "34251": (27.360, -82.160, "Myakka City"),
    "34272": (27.140, -82.455, "Laurel"),
    "34274": (27.140, -82.460, "Nokomis"),
    "34275": (27.140, -82.455, "Nokomis"),
    "34284": (27.100, -82.450, "Venice"),
    "34285": (27.095, -82.445, "Venice"),
    "34292": (27.090, -82.360, "Venice"),
    "34293": (27.050, -82.400, "Venice"),
    "34223": (26.980, -82.355, "Englewood"),
    "34224": (26.920, -82.300, "Englewood"),
    "34286": (27.075, -82.200, "North Port"),
    "34287": (27.050, -82.240, "North Port"),
    "34288": (27.055, -82.130, "North Port"),
    "34289": (27.090, -82.130, "North Port"),
    "34291": (27.110, -82.200, "North Port"),
}

CITY_TO_ZIP = {v[2].upper(): k for k, v in ZIP_CENTROIDS.items()}

_ZIP_RE = re.compile(r"\b(3\d{4})(?:-\d{4})?\b")


def extract_zip(*texts: str | None) -> str | None:
    for t in texts:
        if not t:
            continue
        m = _ZIP_RE.findall(t)
        if m:
            return m[-1]
    return None


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def road_miles_from_yard(zip_code: str | None, yard_lat: float, yard_lon: float) -> float | None:
    """Rough driving distance: straight line × 1.25."""
    if not zip_code or zip_code not in ZIP_CENTROIDS:
        return None
    lat, lon, _ = ZIP_CENTROIDS[zip_code]
    return round(haversine_miles(yard_lat, yard_lon, lat, lon) * 1.25, 1)


def in_service_area(zip_code: str | None, allowed_zips: list[str], default_if_unknown: bool) -> bool:
    if zip_code:
        return zip_code in allowed_zips
    return default_if_unknown
