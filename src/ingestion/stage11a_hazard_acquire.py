#!/usr/bin/env python3
"""FromNCharge Stage 0.11A: public historical hazard evidence, 2025."""

import csv
import gzip
import hashlib
import io
import json
import math
import re
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path("/home/msoylu/alper/FromNCharge")
RAW = ROOT / "data/raw/hazards"
TABLES = ROOT / "results/tables"
REPORT = TABLES / "stage11a_historical_hazard_sources.json"

CITIES = {
    "san_francisco": (
        37.3407, 38.2091, -122.9687, -121.8701
    ),
    "seattle": (
        47.1720, 48.0404, -122.9761, -121.6881
    ),
    "berlin": (
        52.30, 52.70, 13.05, 13.80
    ),
    "london": (
        51.20, 51.75, -0.65, 0.45
    ),
}

NOAA = (
    "https://www.ncei.noaa.gov/pub/data/"
    "swdi/stormevents/csvfiles/"
    "StormEvents_details-ftp_v1.0_d2025_c20260819.csv.gz"
)

DWD = (
    "https://opendata.dwd.de/"
    "climate_environment/CDC/"
    "observations_germany/climate/daily/kl/historical/"
)

EA = (
    "https://environment.data.gov.uk/"
    "api/file/download?"
    "fileDataSetId=766cb094-b392-4bd6-a02e-f60e143f3213"
    "&fileName=Historic_Flood_Warnings.zip"
)


def sha(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(2 * 1024 * 1024), b""
        ):
            h.update(block)

    return h.hexdigest()


def fetch(url, max_bytes=40_000_000):
    request = Request(
        url,
        headers={
            "User-Agent": "FromNCharge-research-0.11A",
            "Accept-Encoding": "identity",
        },
    )

    with urlopen(request, timeout=120) as response:
        data = response.read(max_bytes + 1)

    if len(data) > max_bytes:
        raise ValueError(
            "Source exceeded maximum response size"
        )

    return data


def save_snapshot(path, data, validator=None):
    path.parent.mkdir(
        parents=True, exist_ok=True
    )

    if path.exists():
        if (
            validator is not None
            and not validator(path.read_bytes())
        ):
            raise ValueError(
                "Existing source has invalid structure; "
                "not overwritten"
            )

        return "preserved_existing"

    if validator and not validator(data):
        raise ValueError(
            "Received response has invalid structure"
        )

    tmp = Path(str(path) + ".part")

    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

    return "downloaded"


def is_gzip_csv(data):
    if not data.startswith(b"\x1f\x8b"):
        return False

    try:
        with gzip.GzipFile(
            fileobj=io.BytesIO(data)
        ) as f:
            return b"," in f.read(3000)

    except Exception:
        return False


def is_zip(data):
    return zipfile.is_zipfile(
        io.BytesIO(data)
    )


def usgs_city(city, bounds):
    min_lat, max_lat, min_lon, max_lon = bounds

    base = (
        "https://earthquake.usgs.gov/"
        "fdsnws/event/1/"
    )

    params = {
        "starttime": "2025-01-01",
        "endtime": "2025-12-31T23:59:59",
        "minlatitude": min_lat,
        "maxlatitude": max_lat,
        "minlongitude": min_lon,
        "maxlongitude": max_lon,
        "minmagnitude": "1.0",
        "eventtype": "earthquake",
    }

    result = {
        "source": "USGS FDSN Earthquake Catalog",
        "bbox_latlon": bounds,
        "min_magnitude": 1.0,
        "interpretation":
            "Recorded seismic events, not physical damage",
    }

    count_url = (
        base + "count?" + urlencode(params)
    )

    count = int(
        fetch(
            count_url, 10000
        ).decode("utf-8").strip()
    )

    result["catalog_count_at_query"] = count

    if count > 15000:
        raise ValueError(
            "USGS catalog count too large "
            "for a single query"
        )

    if count == 0:
        result.update({
            "status": "VERIFIED_ZERO_EVENTS",
            "event_count": 0,
            "file": None,
            "source_query": count_url,
        })
        return result

    params.update({
        "format": "geojson",
        "limit": 15000,
        "orderby": "time-asc",
    })

    query_url = (
        base + "query?" + urlencode(params)
    )

    path = (
        RAW / city / "usgs_2025_m1plus.geojson"
    )

    if path.exists():
        data = path.read_bytes()
        action = "preserved_existing"
    else:
        data = fetch(
            query_url, 50_000_000
        )
        action = save_snapshot(
            path, data
        )

    payload = json.loads(data)
    features = payload.get("features")

    if (
        payload.get("type") != "FeatureCollection"
        or not isinstance(features, list)
    ):
        raise ValueError(
            "Unexpected USGS GeoJSON schema"
        )

    ids = [
        feature.get("id")
        for feature in features
    ]

    good = sum(
        1
        for feature in features
        if (
            isinstance(
                feature.get("geometry"), dict
            )
            and feature["geometry"].get("type")
            == "Point"
            and len(
                feature["geometry"].get(
                    "coordinates", []
                )
            ) >= 2
        )
    )

    result.update({
        "status": (
            "COUNT_VERIFIED"
            if (
                len(features) == count
                and len(set(ids)) == len(ids)
            )
            else "COUNT_OR_ID_MISMATCH"
        ),
        "event_count": len(features),
        "unique_ids": len(set(ids)),
        "point_geometries": good,
        "file": str(path.relative_to(ROOT)),
        "sha256": sha(path),
        "download_action": action,
        "source_query": query_url,
    })

    return result


def noaa_counties():
    path = (
        RAW / "usa"
        / "noaa_storm_events_details_2025.csv.gz"
    )

    if path.exists():
        action = "preserved_existing"
    else:
        action = save_snapshot(
            path,
            fetch(NOAA, 30_000_000),
            is_gzip_csv,
        )

    if not is_gzip_csv(path.read_bytes()):
        raise ValueError(
            "NOAA source is not a valid gzip CSV"
        )

    totals = Counter()
    counties = Counter()
    types = Counter()
    examples = []

    fields = [
        "EVENT_ID",
        "STATE",
        "CZ_TYPE",
        "CZ_NAME",
        "EVENT_TYPE",
        "BEGIN_DATE_TIME",
        "END_DATE_TIME",
        "BEGIN_LAT",
        "BEGIN_LON",
        "END_LAT",
        "END_LON",
        "DAMAGE_PROPERTY",
    ]

    out = (
        TABLES / "stage11a_us_2025_county_storm_events.csv"
    )
    temp = Path(str(out) + ".part")

    try:
        with gzip.open(
            path,
            "rt",
            encoding="utf-8-sig",
            errors="replace",
            newline="",
        ) as source, temp.open(
            "w",
            newline="",
            encoding="utf-8",
        ) as destination:

            reader = csv.DictReader(source)

            required = {
                "STATE", "CZ_TYPE", "CZ_NAME",
                "EVENT_TYPE", "EVENT_ID"
            }

            if not required.issubset(
                reader.fieldnames or []
            ):
                raise ValueError(
                    "Unexpected NOAA Storm Events schema"
                )

            writer = csv.DictWriter(
                destination,
                fieldnames=fields
            )
            writer.writeheader()

            for row in reader:
                totals[
                    "all_us_2025_source_rows"
                ] += 1

                state = (
                    row.get("STATE") or ""
                ).strip().upper()

                county = (
                    row.get("CZ_NAME") or ""
                ).strip().upper()

                kind = (
                    row.get("CZ_TYPE") or ""
                ).strip().upper()

                city = (
                    "san_francisco"
                    if (
                        state == "CALIFORNIA"
                        and county == "SAN FRANCISCO"
                    )
                    else (
                        "seattle"
                        if (
                            state == "WASHINGTON"
                            and county == "KING"
                        )
                        else None
                    )
                )

                if city and kind == "C":
                    totals[
                        city + "_county_events"
                    ] += 1

                    counties[city] += 1

                    types[
                        (city, row.get("EVENT_TYPE") or "")
                    ] += 1

                    writer.writerow({
                        name: row.get(name, "")
                        for name in fields
                    })

                    if len(examples) < 6:
                        examples.append({
                            "city": city,
                            "id": row.get("EVENT_ID"),
                            "kind": row.get("EVENT_TYPE"),
                        })

        temp.replace(out)

    finally:
        temp.unlink(missing_ok=True)

    return {
        "status": "COUNTY_EVENTS_EXTRACTED",
        "source": "NOAA NCEI Storm Events 2025",
        "note": (
            "County-coded events only (CZ_TYPE=C); "
            "forecast-zone events excluded. "
            "King County is broader than Seattle."
        ),
        "source_file": str(
            path.relative_to(ROOT)
        ),
        "source_sha256": sha(path),
        "source_action": action,
        "source_url": NOAA,
        "counts": dict(totals),
        "selected_by_city": dict(counties),
        "event_types": {
            city + ":" + event_type: count
            for (city, event_type), count
            in types.items()
        },
        "examples": examples,
        "extract_file": str(
            out.relative_to(ROOT)
        ),
        "extract_sha256": sha(out),
    }


def haversine(lat1, lon1, lat2, lon2):
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)

    a = (
        math.sin((p1-p2)/2)**2
        + math.cos(p1) * math.cos(p2)
        * math.sin(
            math.radians(lon1-lon2)/2
        )**2
    )

    return 12742.0176 * math.asin(
        min(1.0, math.sqrt(a))
    )


def dwd_berlin():
    metadata_url = (
        DWD + "KL_Tageswerte_Beschreibung_Stationen.txt"
    )

    station_path = (
        RAW / "berlin"
        / "dwd_kl_station_descriptions.txt"
    )

    if station_path.exists():
        station_action = "preserved_existing"
    else:
        station_action = save_snapshot(
            station_path,
            fetch(metadata_url, 4_000_000)
        )

    content = station_path.read_text(
        encoding="latin-1",
        errors="replace"
    )

    stations = {}

    for line in content.splitlines():
        match = re.match(
            r"^\s*(\d{5})\s+(\d{8})\s+(\d{8})"
            r"\s+(-?\d+)\s+([-+\d.]+)"
            r"\s+([-+\d.]+)\s+(.*)$",
            line,
        )

        if not match:
            continue

        (
            sid, start, end,
            height, lat, lon, name
        ) = match.groups()

        lat = float(lat)
        lon = float(lon)

        if (
            start <= "20250101"
            and end >= "20251231"
            and 52.15 <= lat <= 52.85
            and 12.85 <= lon <= 13.95
        ):
            stations[sid] = {
                "name": name.strip(),
                "lat": lat,
                "lon": lon,
                "distance_km": haversine(
                    52.52, 13.405,
                    lat, lon
                )
            }

    if not stations:
        raise ValueError(
            "No full-2025 DWD station metadata "
            "near Berlin"
        )

    index_text = fetch(
        DWD, 4_000_000
    ).decode(
        "utf-8", errors="replace"
    )

    available = re.findall(
        r"tageswerte_KL_(\d{5})_"
        r"(\d{8})_(\d{8})_hist\.zip",
        index_text
    )

    matches = sorted(
        (
            stations[sid]["distance_km"],
            sid, start, end
        )
        for sid, start, end in set(available)
        if (
            sid in stations
            and start <= "20250101"
            and end >= "20251231"
        )
    )

    if not matches:
        raise ValueError(
            "No official DWD daily archive "
            "covering full 2025"
        )

    _, sid, start, end = matches[0]

    filename = (
        f"tageswerte_KL_{sid}_"
        f"{start}_{end}_hist.zip"
    )

    target = RAW / "berlin" / filename

    if target.exists():
        action = "preserved_existing"
    else:
        action = save_snapshot(
            target,
            fetch(
                DWD + filename,
                12_000_000
            ),
            is_zip
        )

    if not is_zip(target.read_bytes()):
        raise ValueError(
            "DWD archive is not a ZIP"
        )

    days = set()
    precipitation_available = 0
    temperature_available = 0

    with zipfile.ZipFile(target) as archive:
        products = [
            name for name in archive.namelist()
            if (
                name.lower().endswith(".txt")
                and "produkt_klima_tag"
                in name.lower()
            )
        ]

        if len(products) != 1:
            raise ValueError(
                "DWD daily climate member "
                "not uniquely identified"
            )

        member_used = products[0]

        with archive.open(
            member_used
        ) as handle:

            decoded = io.TextIOWrapper(
                handle, encoding="latin-1"
            )

            reader = csv.DictReader(
                decoded, delimiter=";"
            )

            for raw_row in reader:
                row = {
                    key.strip(): (
                        value or ""
                    ).strip()
                    for key, value
                    in raw_row.items()
                    if key is not None
                }

                date = row.get(
                    "MESS_DATUM", ""
                )

                if re.fullmatch(
                    r"2025\d{4}", date
                ):
                    if date in days:
                        raise ValueError(
                            "DWD duplicate daily date"
                        )

                    days.add(date)

                    if row.get(
                        "RSK", ""
                    ) not in (
                        "", "-999", "-999.0"
                    ):
                        precipitation_available += 1

                    if row.get(
                        "TMK", ""
                    ) not in (
                        "", "-999", "-999.0"
                    ):
                        temperature_available += 1

    return {
        "status": "HISTORICAL_DAILY_STATION_AUDITED",
        "source": (
            "Deutscher Wetterdienst (DWD) CDC "
            "historical daily climate"
        ),
        "station_id": sid,
        "station_name": stations[sid]["name"],
        "station_lat": stations[sid]["lat"],
        "station_lon": stations[sid]["lon"],
        "distance_to_berlin_center_km": round(
            stations[sid]["distance_km"], 2
        ),
        "year_2025_daily_dates": len(days),
        "precipitation_RSK_days":
            precipitation_available,
        "mean_temperature_TMK_days":
            temperature_available,
        "archive_member": member_used,
        "station_metadata_action": station_action,
        "source_action": action,
        "file": str(target.relative_to(ROOT)),
        "sha256": sha(target),
        "source_url": DWD + filename,
        "note": (
            "Station measurements, not city-wide "
            "storm damage or power outage records"
        ),
    }


def london_floods():
    path = (
        RAW / "london"
        / "ea_historic_flood_warnings.zip"
    )

    if path.exists():
        action = "preserved_existing"
    else:
        action = save_snapshot(
            path,
            fetch(EA, 20_000_000),
            is_zip
        )

    if not is_zip(path.read_bytes()):
        raise ValueError(
            "Environment Agency response is not ZIP"
        )

    with zipfile.ZipFile(path) as archive:
        items = [
            {
                "name": item.filename,
                "size_bytes": item.file_size,
            }
            for item in archive.infolist()
            if not item.is_dir()
        ]

        if not items:
            raise ValueError(
                "Flood warnings archive is empty"
            )

    return {
        "status": "HISTORIC_ARCHIVE_ACQUIRED",
        "source": (
            "Environment Agency "
            "Historic Flood Warnings"
        ),
        "download_action": action,
        "file": str(path.relative_to(ROOT)),
        "sha256": sha(path),
        "members": items[:15],
        "member_count": len(items),
        "source_url": EA,
        "year_2025_london_events_parsed": False,
        "note": (
            "Flood warnings are not observed "
            "road closures or power outages"
        ),
    }


def main():
    RAW.mkdir(
        parents=True, exist_ok=True
    )
    TABLES.mkdir(
        parents=True, exist_ok=True
    )

    report = {
        "project": "FromNCharge",
        "stage": "0.11A",
        "created_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "observed_road_closures_established": False,
        "historical_power_outages_established": False,
        "synthetic_empirical_records_created": False,
        "sources": {},
    }

    tasks = [
        (
            "usgs_" + city,
            lambda city=city, bounds=bounds:
                usgs_city(city, bounds)
        )
        for city, bounds in CITIES.items()
    ]

    tasks.extend([
        ("noaa_usa", noaa_counties),
        ("dwd_berlin", dwd_berlin),
        ("ea_london", london_floods),
    ])

    for name, task in tasks:
        try:
            data = task()

        except Exception as exc:
            data = {
                "status": "FAILED",
                "error": (
                    f"{type(exc).__name__}: {exc}"
                )[:320]
            }

        report["sources"][name] = data

        temporary = Path(
            str(REPORT) + ".part"
        )

        temporary.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2
            ) + "\n",
            encoding="utf-8"
        )

        temporary.replace(REPORT)

        print(
            f"[LIVE] {name}: {data['status']}",
            flush=True
        )


if __name__ == "__main__":
    main()
