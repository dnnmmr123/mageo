"""Обратное геокодирование, кеширование и пространственные расчёты для mageo."""

from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = math.sin(d_lat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(d_lon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def compute_bounding_box(records: list[dict[str, Any]]) -> dict[str, float] | None:
    pts = [
        (float(r["latitude"]), float(r["longitude"]))
        for r in records
        if r.get("has_gps") and r.get("latitude") is not None and r.get("longitude") is not None
    ]
    if not pts:
        return None
    lats = [p[0] for p in pts]
    lons = [p[1] for p in pts]
    return {
        "min_lat": min(lats),
        "max_lat": max(lats),
        "min_lon": min(lons),
        "max_lon": max(lons),
    }


class GeoCache:
    def __init__(self, cache_path: Path) -> None:
        self.cache_path = cache_path
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def make_key(lat: float, lon: float, precision: int = 3) -> str:
        return f"{round(lat, precision)}:{round(lon, precision)}"

    def get(self, lat: float, lon: float, precision: int = 3) -> dict[str, Any] | None:
        return self._data.get(self.make_key(lat, lon, precision))

    def set(self, lat: float, lon: float, value: dict[str, Any], precision: int = 3) -> None:
        self._data[self.make_key(lat, lon, precision)] = value


def reverse_geocode(
    lat: float,
    lon: float,
    cache: GeoCache | None = None,
    user_agent: str = "mageo/0.2 (github.com/local/mageo)",
    timeout_sec: float = 8.0,
    min_delay_sec: float = 1.05,
) -> dict[str, Any] | None:
    if cache is not None:
        cached = cache.get(lat, lon)
        if cached is not None:
            return cached

    params = urllib.parse.urlencode(
        {
            "format": "jsonv2",
            "lat": f"{lat:.6f}",
            "lon": f"{lon:.6f}",
            "zoom": "14",
            "addressdetails": "1",
        }
    )
    req = urllib.request.Request(
        f"{NOMINATIM_REVERSE_URL}?{params}",
        headers={"User-Agent": user_agent, "Accept-Language": "ru,en"},
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    address = payload.get("address") or {}
    result = {
        "display_name": payload.get("display_name"),
        "country": address.get("country"),
        "country_code": address.get("country_code"),
        "city": address.get("city") or address.get("town") or address.get("village"),
        "state": address.get("state"),
        "road": address.get("road"),
    }

    if cache is not None:
        cache.set(lat, lon, result)
        cache.save()
    time.sleep(min_delay_sec)
    return result


def enrich_records_with_geocoding(
    records: list[dict[str, Any]],
    cache_path: Path,
) -> None:
    cache = GeoCache(cache_path)
    for rec in records:
        if not rec.get("has_gps"):
            continue
        lat, lon = rec.get("latitude"), rec.get("longitude")
        if lat is None or lon is None:
            continue
        try:
            info = reverse_geocode(float(lat), float(lon), cache=cache)
            if info:
                rec["address"] = info
                rec["location"] = info.get("display_name")
        except Exception as exc:
            warnings = rec.setdefault("warnings", [])
            warnings.append(f"geocoder: {exc}")

