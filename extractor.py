"""Расширенные источники и нормализация геоданных из изображений и медиафайлов."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import exifread
from PIL import ExifTags, Image

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_ENABLED = True
except Exception:
    HEIF_ENABLED = False

SUPPORTED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".webp",
    ".heic",
    ".heif",
    ".png",
    ".dng",
    ".cr2",
    ".nef",
    ".arw",
}

EXIFTOOL_EXTENSIONS = {".dng", ".cr2", ".nef", ".arw", ".mov", ".mp4", ".m4v", ".heic", ".heif"}


@dataclass
class GeoRecord:
    file: str
    extension: str
    size_bytes: int
    has_gps: bool
    source: str | None = None
    sources_tried: list[str] | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    speed_kmh: float | None = None
    bearing_deg: float | None = None
    timestamp_utc: str | None = None
    camera_make: str | None = None
    camera_model: str | None = None
    location: str | None = None
    address: dict[str, Any] | None = None
    maps: dict[str, str] | None = None
    warnings: list[str] | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def to_float(value: Any) -> float | None:
    if value is None:
        return None
    if hasattr(value, "numerator") and hasattr(value, "denominator"):
        return value.numerator / value.denominator if value.denominator else None
    if hasattr(value, "num") and hasattr(value, "den"):
        return value.num / value.den if value.den else None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if "/" in text:
        parts = text.split("/", 1)
        try:
            den = float(parts[1])
            return float(parts[0]) / den if den else None
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_ref_sign(ref: Any, negative_refs: tuple[str, ...]) -> float:
    raw = str(ref or "").strip().upper()
    if raw in negative_refs or raw.startswith("-"):
        return -1.0
    return 1.0


def dms_to_decimal(dms: Any, ref: Any, negative_refs: tuple[str, ...]) -> float | None:
    if isinstance(dms, (list, tuple)) and len(dms) >= 3:
        deg = to_float(dms[0])
        mins = to_float(dms[1])
        secs = to_float(dms[2])
        if deg is None or mins is None or secs is None:
            return None
        value = abs(deg) + (abs(mins) / 60.0) + (abs(secs) / 3600.0)
    else:
        text = str(dms or "").strip()
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", text)]
        if len(nums) == 1:
            value = abs(nums[0])
        elif len(nums) >= 3:
            value = abs(nums[0]) + abs(nums[1]) / 60.0 + abs(nums[2]) / 3600.0
        else:
            return None

    signed = value * parse_ref_sign(ref, negative_refs)
    return round(signed, 6)


def validate_coordinates(lat: float | None, lon: float | None) -> list[str]:
    warnings: list[str] = []
    if lat is None or lon is None:
        warnings.append("Координаты не определены")
        return warnings
    if not (-90.0 <= lat <= 90.0):
        warnings.append(f"Широта вне диапазона [-90, 90]: {lat}")
    if not (-180.0 <= lon <= 180.0):
        warnings.append(f"Долгота вне диапазона [-180, 180]: {lon}")
    if lat == 0.0 and lon == 0.0:
        warnings.append("Координаты (0, 0) — возможен пустой или сброшенный GPS")
    return warnings


def build_map_links(lat: float, lon: float) -> dict[str, str]:
    return {
        "openstreetmap": f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=16/{lat}/{lon}",
        "google_maps": f"https://maps.google.com/?q={lat},{lon}",
        "yandex_maps": f"https://yandex.ru/maps/?ll={lon},{lat}&z=16&pt={lon},{lat}",
    }


def _normalize_gps_timestamp(date_stamp: Any, time_stamp: Any) -> str | None:
    if not date_stamp or not time_stamp:
        return None
    date_str = str(date_stamp).strip().replace(":", "-")
    if isinstance(time_stamp, (list, tuple)) and len(time_stamp) >= 3:
        h = to_float(time_stamp[0])
        m = to_float(time_stamp[1])
        s = to_float(time_stamp[2])
        if None in (h, m, s):
            return None
        time_str = f"{int(h):02d}:{int(m):02d}:{int(s):02d}"
    else:
        nums = re.findall(r"\d+", str(time_stamp))
        if len(nums) < 3:
            return None
        time_str = f"{int(nums[0]):02d}:{int(nums[1]):02d}:{int(nums[2]):02d}"
    try:
        dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        return dt.isoformat()
    except ValueError:
        return f"{date_str}T{time_str}Z"


def extract_with_pillow(image_path: Path) -> dict[str, Any] | None:
    with Image.open(image_path) as img:
        exif = img.getexif()
        if not exif:
            return None

        camera_make = str(exif.get(ExifTags.Base.Make, "") or "").strip() or None
        camera_model = str(exif.get(ExifTags.Base.Model, "") or "").strip() or None

        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        if not gps_ifd:
            return None

        gps = {ExifTags.GPSTags.get(k, str(k)): v for k, v in gps_ifd.items()}
        lat = dms_to_decimal(gps.get("GPSLatitude"), gps.get("GPSLatitudeRef"), ("S",))
        lon = dms_to_decimal(gps.get("GPSLongitude"), gps.get("GPSLongitudeRef"), ("W",))
        if lat is None or lon is None:
            return None

        altitude = to_float(gps.get("GPSAltitude"))
        if altitude is not None and str(gps.get("GPSAltitudeRef", "0")).strip() in ("1", b"\x01"):
            altitude = -abs(altitude)

        speed = to_float(gps.get("GPSSpeed"))
        speed_ref = str(gps.get("GPSSpeedRef", "K")).strip().upper()
        if speed is not None:
            if speed_ref == "M":
                speed = speed * 1.60934
            elif speed_ref == "N":
                speed = speed * 1.852

        bearing = to_float(gps.get("GPSImgDirection"))
        timestamp_utc = _normalize_gps_timestamp(gps.get("GPSDateStamp"), gps.get("GPSTimeStamp"))

        source_name = "pillow+heif" if (HEIF_ENABLED and image_path.suffix.lower() in {".heic", ".heif"}) else "pillow"
        return {
            "source": source_name,
            "latitude": lat,
            "longitude": lon,
            "altitude_m": round(altitude, 2) if altitude is not None else None,
            "speed_kmh": round(speed, 2) if speed is not None else None,
            "bearing_deg": round(bearing, 2) if bearing is not None else None,
            "timestamp_utc": timestamp_utc,
            "camera_make": camera_make,
            "camera_model": camera_model,
        }


def extract_with_exifread(image_path: Path) -> dict[str, Any] | None:
    with image_path.open("rb") as fh:
        tags = exifread.process_file(fh, details=False)
    if not tags:
        return None

    lat_tag = tags.get("GPS GPSLatitude")
    lat_ref = tags.get("GPS GPSLatitudeRef")
    lon_tag = tags.get("GPS GPSLongitude")
    lon_ref = tags.get("GPS GPSLongitudeRef")
    if not (lat_tag and lat_ref and lon_tag and lon_ref):
        return None

    lat = dms_to_decimal(getattr(lat_tag, "values", lat_tag), lat_ref, ("S",))
    lon = dms_to_decimal(getattr(lon_tag, "values", lon_tag), lon_ref, ("W",))
    if lat is None or lon is None:
        return None

    alt_tag = tags.get("GPS GPSAltitude")
    altitude = to_float(getattr(alt_tag, "values", [None])[0] if alt_tag and getattr(alt_tag, "values", None) else alt_tag)
    alt_ref = tags.get("GPS GPSAltitudeRef")
    if altitude is not None and alt_ref and str(alt_ref).strip() == "1":
        altitude = -abs(altitude)

    make_tag = tags.get("Image Make")
    model_tag = tags.get("Image Model")
    timestamp_utc = _normalize_gps_timestamp(tags.get("GPS GPSDate"), tags.get("GPS GPSTimeStamp"))

    return {
        "source": "exifread",
        "latitude": lat,
        "longitude": lon,
        "altitude_m": round(altitude, 2) if altitude is not None else None,
        "speed_kmh": None,
        "bearing_deg": None,
        "timestamp_utc": timestamp_utc,
        "camera_make": str(make_tag).strip() if make_tag else None,
        "camera_model": str(model_tag).strip() if model_tag else None,
    }


def extract_with_xmp_and_text(image_path: Path) -> dict[str, Any] | None:
    """Резервный парсер XMP/текстовых метаданных (например, в PNG или пересохранённых файлах)."""
    raw_bytes = image_path.read_bytes()
    text = raw_bytes.decode("latin-1", errors="ignore")

    lat_match = re.search(r"<exif:GPSLatitude>([^<]+)</exif:GPSLatitude>", text)
    lon_match = re.search(r"<exif:GPSLongitude>([^<]+)</exif:GPSLongitude>", text)
    if lat_match and lon_match:
        lat = dms_to_decimal(lat_match.group(1), lat_match.group(1), ("S",))
        lon = dms_to_decimal(lon_match.group(1), lon_match.group(1), ("W",))
        if lat is not None and lon is not None:
            return {
                "source": "xmp-text",
                "latitude": lat,
                "longitude": lon,
                "altitude_m": None,
                "speed_kmh": None,
                "bearing_deg": None,
                "timestamp_utc": None,
                "camera_make": None,
                "camera_model": None,
            }

    kv_lat = re.search(r"(?:GPSLatitude|gps_latitude)[\"']?\s*[:=]\s*[\"']?(-?\d+\.\d+)", text, re.I)
    kv_lon = re.search(r"(?:GPSLongitude|gps_longitude)[\"']?\s*[:=]\s*[\"']?(-?\d+\.\d+)", text, re.I)
    if kv_lat and kv_lon:
        return {
            "source": "text-kv",
            "latitude": round(float(kv_lat.group(1)), 6),
            "longitude": round(float(kv_lon.group(1)), 6),
            "altitude_m": None,
            "speed_kmh": None,
            "bearing_deg": None,
            "timestamp_utc": None,
            "camera_make": None,
            "camera_model": None,
        }
    return None


def extract_with_exiftool(image_path: Path, timeout_sec: int = 10) -> dict[str, Any] | None:
    """Внешний источник для RAW/видео/нестандартных контейнеров, если установлен exiftool."""
    exiftool_bin = shutil.which("exiftool")
    if not exiftool_bin:
        return None

    cmd = [
        exiftool_bin,
        "-j",
        "-n",
        "-GPSLatitude",
        "-GPSLongitude",
        "-GPSAltitude",
        "-GPSSpeed",
        "-GPSImgDirection",
        "-GPSDateTime",
        "-Make",
        "-Model",
        str(image_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    payload = json.loads(proc.stdout)
    if not payload or not isinstance(payload, list):
        return None
    item = payload[0]
    lat = to_float(item.get("GPSLatitude"))
    lon = to_float(item.get("GPSLongitude"))
    if lat is None or lon is None:
        return None

    alt = to_float(item.get("GPSAltitude"))
    speed = to_float(item.get("GPSSpeed"))
    bearing = to_float(item.get("GPSImgDirection"))

    return {
        "source": "exiftool",
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "altitude_m": round(alt, 2) if alt is not None else None,
        "speed_kmh": round(speed, 2) if speed is not None else None,
        "bearing_deg": round(bearing, 2) if bearing is not None else None,
        "timestamp_utc": item.get("GPSDateTime"),
        "camera_make": item.get("Make"),
        "camera_model": item.get("Model"),
    }


SOURCE_CHAIN: list[tuple[str, Callable[[Path], dict[str, Any] | None]]] = [
    ("pillow", extract_with_pillow),
    ("exifread", extract_with_exifread),
    ("exiftool", extract_with_exiftool),
    ("xmp-text", extract_with_xmp_and_text),
]


def extract_geo(image_path: Path, sources: list[str] | None = None) -> GeoRecord:
    stat = image_path.stat()
    record = GeoRecord(
        file=str(image_path),
        extension=image_path.suffix.lower(),
        size_bytes=stat.st_size,
        has_gps=False,
        sources_tried=[],
        warnings=[],
    )

    enabled = set(sources) if sources else {name for name, _ in SOURCE_CHAIN}
    parsed: dict[str, Any] | None = None

    for name, fn in SOURCE_CHAIN:
        if name not in enabled:
            continue
        record.sources_tried.append(name)
        try:
            candidate = fn(image_path)
        except Exception as exc:
            record.warnings.append(f"{name}: {exc}")
            continue
        if candidate and candidate.get("latitude") is not None and candidate.get("longitude") is not None:
            parsed = candidate
            break

    if not parsed:
        record.error = "GPS-координаты не найдены ни в одном источнике"
        return record

    lat = float(parsed["latitude"])
    lon = float(parsed["longitude"])
    coord_warnings = validate_coordinates(lat, lon)
    record.warnings.extend(coord_warnings)

    record.has_gps = True
    record.source = parsed.get("source")
    record.latitude = lat
    record.longitude = lon
    record.altitude_m = parsed.get("altitude_m")
    record.speed_kmh = parsed.get("speed_kmh")
    record.bearing_deg = parsed.get("bearing_deg")
    record.timestamp_utc = parsed.get("timestamp_utc")
    record.camera_make = parsed.get("camera_make")
    record.camera_model = parsed.get("camera_model")
    record.maps = build_map_links(lat, lon)
    return record
