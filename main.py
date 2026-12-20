#!/usr/bin/env python3
"""mageo — CLI для извлечения, обогащения и экспорта геоданных из фотографий."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from exporters import compute_summary, write_csv, write_geojson, write_gpx, write_kml
from extractor import SUPPORTED_EXTENSIONS, extract_geo
from geocoder import compute_bounding_box, enrich_records_with_geocoding


def collect_files(target: Path, recursive: bool = True) -> list[Path]:
    if target.is_file():
        return [target]
    if target.is_dir():
        iterator = target.rglob("*") if recursive else target.glob("*")
        return sorted(
            p for p in iterator if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        )
    return []


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mageo",
        description="Мульти-источниковое извлечение геоданных из фотографий.",
    )
    parser.add_argument("target", type=Path, help="Файл или папка с фотографиями")
    parser.add_argument("--no-recursive", action="store_true", help="Не обходить подпапки")
    parser.add_argument("--only-gps", action="store_true", help="Оставить только записи с GPS")
    parser.add_argument(
        "--sources",
        type=str,
        default="pillow,exifread,exiftool,xmp-text",
        help="Список источников через запятую",
    )
    parser.add_argument("--reverse", action="store_true", help="Обратное геокодирование (Nominatim)")
    parser.add_argument(
        "--cache-file",
        type=Path,
        default=Path(".mageo_geocode_cache.json"),
        help="Путь к кешу геокодирования",
    )
    parser.add_argument("--json", action="store_true", help="Вывести JSON в stdout")
    parser.add_argument("--geojson", type=Path, help="Сохранить GeoJSON")
    parser.add_argument("--kml", type=Path, help="Сохранить KML")
    parser.add_argument("--csv", type=Path, help="Сохранить CSV")
    parser.add_argument("--gpx", type=Path, help="Сохранить GPX")
    parser.add_argument("--summary", action="store_true", help="Показать сводку и bounding box")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    files = collect_files(args.target, recursive=not args.no_recursive)
    if not files:
        print(f"Поддерживаемые файлы не найдены: {args.target}", file=sys.stderr)
        return 1

    requested_sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    records = [extract_geo(path, sources=requested_sources).to_dict() for path in files]

    if args.only_gps:
        records = [r for r in records if r.get("has_gps")]

    if args.reverse:
        enrich_records_with_geocoding(records, cache_path=args.cache_file)

    if args.geojson:
        write_geojson(records, args.geojson)
    if args.kml:
        write_kml(records, args.kml)
    if args.csv:
        write_csv(records, args.csv)
    if args.gpx:
        write_gpx(records, args.gpx)

    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return 0

    for item in records:
        if item["has_gps"]:
            line = (
                f"{item['file']} -> {item['latitude']}, {item['longitude']} "
                f"[{item['source']}]"
            )
            if item.get("altitude_m") is not None:
                line += f" alt={item['altitude_m']}m"
            if item.get("location"):
                line += f" | {item['location']}"
            print(line)
        else:
            print(f"{item['file']} -> нет GPS ({item['error']})")

    if args.summary:
        summary = compute_summary(records)
        bbox = compute_bounding_box(records)
        print("\n--- Сводка ---")
        print(json.dumps({"summary": summary, "bbox": bbox}, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
