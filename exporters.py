"""Экспорт координат и сводной статистики в GeoJSON, KML, CSV и GPX."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape


def compute_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    with_gps = [r for r in records if r.get("has_gps")]
    sources = Counter(r.get("source") or "none" for r in with_gps)
    altitudes = [float(r["altitude_m"]) for r in with_gps if r.get("altitude_m") is not None]
    dup_groups = {r.get("duplicate_group") for r in with_gps if r.get("duplicate_group")}

    return {
        "total_files": total,
        "files_with_gps": len(with_gps),
        "files_without_gps": total - len(with_gps),
        "gps_coverage_pct": round((len(with_gps) / total * 100.0), 1) if total else 0.0,
        "sources": dict(sources),
        "altitude_min_m": min(altitudes) if altitudes else None,
        "altitude_max_m": max(altitudes) if altitudes else None,
        "duplicate_groups": len(dup_groups),
        "duplicated_files": sum(1 for r in with_gps if r.get("duplicate_group")),
    }


def write_geojson(records: list[dict[str, Any]], output_path: Path) -> None:
    features = []
    for r in records:
        if not r.get("has_gps"):
            continue
        coords = [r["longitude"], r["latitude"]]
        if r.get("altitude_m") is not None:
            coords.append(r["altitude_m"])
        props: dict[str, Any] = {
            "file": r["file"],
            "source": r.get("source"),
            "timestamp_utc": r.get("timestamp_utc"),
            "camera_make": r.get("camera_make"),
            "camera_model": r.get("camera_model"),
            "location": r.get("location"),
            "duplicate_group": r.get("duplicate_group"),
            "warnings": r.get("warnings") or [],
        }
        if "distance_km" in r:
            props["distance_km"] = r["distance_km"]
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": coords},
                "properties": props,
            }
        )
    payload = {"type": "FeatureCollection", "features": features}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_kml(records: list[dict[str, Any]], output_path: Path) -> None:
    placemarks = []
    for r in records:
        if not r.get("has_gps"):
            continue
        name = escape(Path(r["file"]).name)
        desc_parts = [
            p
            for p in [
                r.get("location"),
                r.get("timestamp_utc"),
                f"dup={r['duplicate_group']}" if r.get("duplicate_group") else None,
                f"dist={r['distance_km']}km" if "distance_km" in r else None,
                r.get("source"),
            ]
            if p
        ]
        desc = escape(" | ".join(str(p) for p in desc_parts) or r["file"])
        coords = f"{r['longitude']},{r['latitude']}"
        if r.get("altitude_m") is not None:
            coords += f",{r['altitude_m']}"
        placemarks.append(
            "    <Placemark>\n"
            f"      <name>{name}</name>\n"
            f"      <description>{desc}</description>\n"
            f"      <Point><coordinates>{coords}</coordinates></Point>\n"
            "    </Placemark>"
        )
    kml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2">\n'
        "  <Document>\n"
        + "\n".join(placemarks)
        + "\n  </Document>\n</kml>\n"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(kml, encoding="utf-8")


def write_csv(records: list[dict[str, Any]], output_path: Path) -> None:
    fieldnames = [
        "file",
        "has_gps",
        "source",
        "latitude",
        "longitude",
        "altitude_m",
        "distance_km",
        "duplicate_group",
        "speed_kmh",
        "bearing_deg",
        "timestamp_utc",
        "camera_make",
        "camera_model",
        "location",
        "error",
    ]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for r in records:
            writer.writerow({k: r.get(k) for k in fieldnames})


def write_gpx(records: list[dict[str, Any]], output_path: Path) -> None:
    waypoints = []
    for r in records:
        if not r.get("has_gps"):
            continue
        name = escape(Path(r["file"]).name)
        src = escape(str(r.get("source") or "unknown"))
        ele_xml = f"\n    <ele>{r['altitude_m']}</ele>" if r.get("altitude_m") is not None else ""
        time_xml = f"\n    <time>{escape(str(r['timestamp_utc']))}</time>" if r.get("timestamp_utc") else ""
        waypoints.append(
            f'  <wpt lat="{r["latitude"]}" lon="{r["longitude"]}">'
            f"{ele_xml}{time_xml}\n    <name>{name}</name>\n    <src>{src}</src>\n  </wpt>"
        )
    gpx = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="mageo">\n'
        + "\n".join(waypoints)
        + "\n</gpx>\n"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(gpx, encoding="utf-8")
