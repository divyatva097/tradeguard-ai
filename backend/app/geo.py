"""Tiny offline geo helper: country centroids and great-circle distance.

Good enough for an impossible-travel check; no external GeoIP service needed.
"""
from __future__ import annotations

import math

# ISO-3166 alpha-2 -> (latitude, longitude) of an approximate centroid.
COUNTRY_CENTROIDS: dict[str, tuple[float, float]] = {
    "US": (39.8, -98.6),
    "CA": (56.1, -106.3),
    "MX": (23.6, -102.5),
    "BR": (-14.2, -51.9),
    "GB": (54.0, -2.0),
    "IE": (53.4, -8.2),
    "FR": (46.6, 2.2),
    "DE": (51.2, 10.4),
    "NL": (52.1, 5.3),
    "CH": (46.8, 8.2),
    "ES": (40.4, -3.7),
    "IT": (42.8, 12.6),
    "SE": (62.0, 15.0),
    "PL": (52.0, 19.1),
    "TR": (39.0, 35.2),
    "RU": (61.5, 105.3),
    "AE": (24.0, 54.0),
    "IN": (21.0, 78.0),
    "CN": (35.9, 104.2),
    "HK": (22.3, 114.2),
    "SG": (1.35, 103.8),
    "JP": (36.2, 138.3),
    "KR": (36.5, 127.9),
    "AU": (-25.3, 133.8),
    "ZA": (-30.6, 22.9),
    "NG": (9.1, 8.7),
    "IR": (32.4, 53.7),
    "KP": (40.3, 127.5),
    "CU": (21.5, -79.0),
}

HOME_COUNTRIES = [
    "US", "GB", "DE", "FR", "NL", "SG", "JP", "AU", "CA", "BR",
    "IN", "AE", "CH", "ES", "IT", "SE", "PL", "KR", "HK", "ZA",
]


def distance_km(country_a: str, country_b: str) -> float:
    """Great-circle distance between two country centroids (0 if unknown)."""
    a = COUNTRY_CENTROIDS.get((country_a or "").upper())
    b = COUNTRY_CENTROIDS.get((country_b or "").upper())
    if not a or not b or a == b:
        return 0.0
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))
