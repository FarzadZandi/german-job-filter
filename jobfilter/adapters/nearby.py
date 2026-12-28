"""Whether a job's place lies within the person's radius, before its page is read.

The person's places travel in a source address as "Heilbronn~50|Stuttgart~25". A location such as
"Neckarsulm, Baden-Württemberg, DE" is split into its parts, and each part that names a German town is measured.
"""
from __future__ import annotations

import re
from functools import lru_cache

from geopy.distance import geodesic

from ..geography import _resolve_city

Near = tuple[tuple[str, int], ...]
_PARTS = re.compile(r"\s*(?:[;,/|]|\s-\s|\(|\))\s*")


def near_text(places: Near) -> str:
    return "|".join(f"{town}~{radius}" for town, radius in places if town)


def parse_near(text: str) -> Near:
    places = []
    for item in str(text or "").split("|"):
        town, _, radius = item.partition("~")
        if town.strip():
            places.append((town.strip(), int(radius) if radius.strip().isdigit() else 25))
    return tuple(places)


# Labels that portals put around a place ("City Ludwigsburg Country/Region DE"); never read as a town.
_LABELS = {"title", "city", "country", "region", "state", "job", "area", "level", "location", "locations", "standort",
           "standorte", "ort", "land", "de", "germany", "deutschland", "remote", "hybrid"}


def _candidates(part: str) -> list[str]:
    """The part itself, then runs of one to three capitalised words in it, longest first."""
    words = [word for word in re.findall(r"[A-ZÄÖÜ][\wäöüß.\-]*", part) if word.casefold() not in _LABELS]
    runs = [" ".join(words[start:start + size]) for size in (3, 2, 1) for start in range(len(words) - size + 1)]
    return [part, *runs]


@lru_cache(maxsize=4096)
def _point(name: str):
    return _resolve_city(name) if len(name.strip()) > 2 else None


def distance_km(location: str, town: str) -> float | None:
    """The shortest distance between a town named in the location and the given town, or None."""
    start = _point(town)
    if not start:
        return None
    best = None
    for part in _PARTS.split(str(location or "")):
        point = next((found for name in _candidates(part) if (found := _point(name))), None)
        if point:
            km = geodesic((start.latitude, start.longitude), (point.latitude, point.longitude)).km
            best = km if best is None else min(best, km)
    return best


def is_near(location: str, places: Near) -> bool:
    for town, radius in places:
        km = distance_km(location, town)
        if km is not None and km <= radius:
            return True
    return False
