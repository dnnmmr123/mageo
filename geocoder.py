"""Обратное геокодирование, кеширование, фильтрация и поиск дубликатов для mageo."""

from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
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


def parse_iso_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_filter_boundary(value: str, is_end: bool = False) -> datetime:
    raw = value.strip()
    if len(raw) == 10 and raw.count("-") == 2:
        suffix = "T23:59:59+00:00" if is_end else "T00:00:00+00:00"
        raw = raw + suffix
    dt = parse_iso_timestamp(raw)
    if dt is None:
        raise ValueError(f"Некорректная дата фильтра: {value}")
    return dt


def filter_by_date_range(
    records: list[dict[str, Any]],
    from_date: str | None = None,
    to_date: str | None = None,
) -> list[dict[str, Any]]:
    if not from_date and not to_date:
        return list(records)
    start_dt = _parse_filter_boundary(from_date, is_end=False) if from_date else None
    end_dt = _parse_filter_boundary(to_date, is_end=True) if to_date else None

    result: list[dict[str, Any]] = []
    for rec in records:
        ts = parse_iso_timestamp(rec.get("timestamp_utc"))
        if ts is None:
            continue
        if start_dt and ts < start_dt:
            continue
        if end_dt and ts > end_dt:
            continue
        result.append(rec)
    return result


def parse_lat_lon(value: str) -> tuple[float, float]:
    parts = [p.strip() for p in value.split(",")]
    if len(parts) != 2:
        raise ValueError(f"Ожидается формат 'lat,lon', получено: {value}")
    lat = float(parts[0])
    lon = float(parts[1])
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError(f"Координаты вне допустимого диапазона: {lat}, {lon}")
    return lat, lon


def filter_by_radius(
    records: list[dict[str, Any]],
    center_lat: float,
    center_lon: float,
    radius_km: float,
) -> list[dict[str, Any]]:
    if radius_km < 0:
        raise ValueError("Радиус не может быть отрицательным")
    result: list[dict[str, Any]] = []
    for rec in records:
        if not rec.get("has_gps"):
            continue
        lat, lon = rec.get("latitude"), rec.get("longitude")
        if lat is None or lon is None:
            continue
        dist = haversine_km(center_lat, center_lon, float(lat), float(lon))
        if dist <= radius_km:
            enriched = dict(rec)
            enriched["distance_km"] = round(dist, 3)
            result.append(enriched)
    result.sort(key=lambda r: r["distance_km"])
    return result


def find_coordinate_duplicates(
    records: list[dict[str, Any]],
    tolerance_m: float = 15.0,
) -> dict[str, Any]:
    """Группирует записи с GPS, находящиеся ближе tolerance_m метров друг от друга."""
    tolerance_km = max(tolerance_m, 0.0) / 1000.0
    gps_indices = [
        i
        for i, r in enumerate(records)
        if r.get("has_gps") and r.get("latitude") is not None and r.get("longitude") is not None
    ]

    visited: set[int] = set()
    groups: list[dict[str, Any]] = []
    group_counter = 0

    for idx in gps_indices:
        if idx in visited:
            continue
        base = records[idx]
        b_lat, b_lon = float(base["latitude"]), float(base["longitude"])
        cluster = [idx]
        visited.add(idx)

        for other_idx in gps_indices:
            if other_idx in visited:
                continue
            other = records[other_idx]
            o_lat, o_lon = float(other["latitude"]), float(other["longitude"])
            if haversine_km(b_lat, b_lon, o_lat, o_lon) <= tolerance_km:
                cluster.append(other_idx)
                visited.add(other_idx)

        if len(cluster) > 1:
            group_counter += 1
            group_id = f"dup-{group_counter:03d}"
            files = [records[i]["file"] for i in cluster]
            for i in cluster:
                records[i]["duplicate_group"] = group_id
            groups.append(
                {
                    "group_id": group_id,
                    "count": len(cluster),
                    "center": {"latitude": b_lat, "longitude": b_lon},
                    "files": files,
                }
            )
        else:
            records[idx]["duplicate_group"] = None

    return {
        "tolerance_m": tolerance_m,
        "duplicate_groups_count": len(groups),
        "duplicated_files_count": sum(g["count"] for g in groups),
        "groups": groups,
    }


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
        self.cache_path.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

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
    user_agent: str = "mageo/0.3 (github.com/local/mageo)",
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
