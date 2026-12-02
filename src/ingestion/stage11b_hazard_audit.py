#!/usr/bin/env python3
"""FromNCharge 0.11B: historical hazard content validation."""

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
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"
AUDIT = TABLES / "stage11a_historical_hazard_sources.json"
OUT = TABLES / "stage11b_hazard_content_audit.json"


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(
            lambda: stream.read(2 * 1024 * 1024), b""
        ):
            h.update(chunk)
    return h.hexdigest()


def source_file(key, field="file"):
    audit = json.loads(
        AUDIT.read_text(encoding="utf-8")
    )["sources"][key]

    relative = audit.get(field)

    if not relative:
        raise ValueError("Missing source path: " + key)

    path = ROOT / relative

    hash_field = (
        "source_sha256"
        if field == "source_file"
        else "sha256"
    )

    expected = audit.get(hash_field)

    if (
        not path.is_file()
        or not expected
        or sha256(path) != expected
    ):
        raise ValueError(
            "Source checksum mismatch: " + key
        )

    return path


def audit_usgs(city):
    path = source_file("usgs_" + city)

    payload = json.loads(
        path.read_text(encoding="utf-8")
    )

    features = payload["features"]
    months = Counter()

    magnitudes = []
    ge25 = 0
    ge40 = 0
    valid_year = 0
    invalid_dates = 0

    for feature in features:
        prop = feature.get("properties") or {}

        magnitude = prop.get("mag")

        if (
            isinstance(magnitude, (float, int))
            and math.isfinite(magnitude)
        ):
            magnitudes.append((
                float(magnitude),
                feature.get("id", "")
            ))

            ge25 += int(magnitude >= 2.5)
            ge40 += int(magnitude >= 4.0)

        try:
            stamp = datetime.fromtimestamp(
                float(prop["time"]) / 1000,
                tz=timezone.utc
            )

            months[
                stamp.strftime("%Y-%m")
            ] += 1

            valid_year += int(
                stamp.year == 2025
            )

        except (
            KeyError, ValueError,
            TypeError, OSError, OverflowError
        ):
            invalid_dates += 1

    magnitudes.sort(reverse=True)

    return {
        "status": (
            "AUDITED"
            if valid_year == len(features)
            and not invalid_dates
            else "DATES_NEED_REVIEW"
        ),
        "event_count": len(features),
        "valid_2025_dates": valid_year,
        "invalid_dates": invalid_dates,
        "magnitude_ge_2_5": ge25,
        "magnitude_ge_4_0": ge40,
        "largest_magnitudes":
            magnitudes[:5],
        "monthly_distribution":
            dict(sorted(months.items())),
        "interpretation":
            "Earthquake observations, not damage or outages",
    }


def audit_noaa():
    path = source_file(
        "noaa_usa", "source_file"
    )

    counts = Counter()
    zones = Counter()
    types = Counter()
    examples = []

    output = TABLES / (
        "stage11b_noaa_2025_washington_zones.csv"
    )
    temporary = Path(str(output) + ".part")

    fields = [
        "EVENT_ID", "EPISODE_ID",
        "STATE", "CZ_TYPE",
        "CZ_FIPS", "CZ_NAME",
        "EVENT_TYPE",
        "BEGIN_DATE_TIME",
        "END_DATE_TIME",
        "BEGIN_LAT", "BEGIN_LON",
        "END_LAT", "END_LON",
        "DAMAGE_PROPERTY",
    ]

    try:
        with gzip.open(
            path, "rt",
            encoding="utf-8-sig",
            errors="replace",
            newline=""
        ) as source, temporary.open(
            "w", encoding="utf-8",
            newline=""
        ) as destination:

            reader = csv.DictReader(source)

            required = {
                "EVENT_ID",
                "STATE",
                "CZ_TYPE",
                "CZ_NAME",
                "EVENT_TYPE",
            }

            if not required.issubset(
                reader.fieldnames or []
            ):
                raise ValueError(
                    "Unexpected NOAA CSV structure"
                )

            writer = csv.DictWriter(
                destination,
                fieldnames=fields
            )
            writer.writeheader()

            for row in reader:
                counts["national_rows"] += 1

                state = (
                    row.get("STATE") or ""
                ).strip().upper()

                kind = (
                    row.get("CZ_TYPE") or ""
                ).strip().upper()

                name = (
                    row.get("CZ_NAME") or ""
                ).strip().upper()

                event = (
                    row.get("EVENT_TYPE") or ""
                ).strip()

                if state not in (
                    "WASHINGTON", "CALIFORNIA"
                ):
                    continue

                counts[
                    state + "_ALL"
                ] += 1

                counts[
                    state + "_" + kind
                ] += 1

                types[
                    (state, event)
                ] += 1

                if kind == "Z":
                    zones[
                        (state, name)
                    ] += 1

                if (
                    state == "WASHINGTON"
                    and kind == "C"
                    and name == "KING"
                ):
                    counts[
                        "WASHINGTON_KING_COUNTY"
                    ] += 1

                if (
                    state == "CALIFORNIA"
                    and kind == "C"
                    and name == "SAN FRANCISCO"
                ):
                    counts[
                        "CALIFORNIA_SF_COUNTY"
                    ] += 1

                if (
                    state == "WASHINGTON"
                    and kind == "Z"
                ):
                    writer.writerow({
                        field: row.get(field, "")
                        for field in fields
                    })

                    if re.search(
                        r"\b(KING|SEATTLE|PUGET)\b",
                        name
                    ):
                        counts[
                            "WA_ZONE_NAME_KEYWORD_MATCHES"
                        ] += 1

                        if len(examples) < 10:
                            examples.append({
                                "zone": name,
                                "event_type": event,
                                "event_id":
                                    row.get("EVENT_ID")
                            })

        temporary.replace(output)

    finally:
        temporary.unlink(missing_ok=True)

    washington_zones = [
        {
            "zone": name,
            "events": count,
        }
        for (state, name), count
        in zones.most_common()
        if state == "WASHINGTON"
    ][:15]

    washington_types = [
        {
            "event_type": event,
            "events": count,
        }
        for (state, event), count
        in types.most_common()
        if state == "WASHINGTON"
    ][:15]

    return {
        "status": "COUNTY_AND_ZONE_AUDITED",
        "counts": dict(counts),
        "washington_top_zones":
            washington_zones,
        "washington_event_types":
            washington_types,
        "zone_keyword_examples": examples,
        "zone_csv": str(
            output.relative_to(ROOT)
        ),
        "zone_csv_sha256": sha256(output),
        "geographical_limitation":
            "Forecast-zone events are not assigned to "
            "Seattle or King County automatically",
    }


def climate_number(value):
    try:
        n = float(
            str(value).strip().replace(",", ".")
        )

        return (
            n
            if math.isfinite(n) and n > -999
            else None
        )

    except (ValueError, TypeError):
        return None


def audit_dwd():
    path = source_file("dwd_berlin")

    output = TABLES / (
        "stage11b_berlin_tempelhof_daily_2025.csv"
    )

    records = []

    with zipfile.ZipFile(path) as archive:
        members = [
            name for name in archive.namelist()
            if (
                "produkt_klima_tag"
                in name.lower()
                and name.lower().endswith(".txt")
            )
        ]

        if len(members) != 1:
            raise ValueError(
                "DWD daily data file not unique"
            )

        with archive.open(members[0]) as inp:
            reader = csv.DictReader(
                io.TextIOWrapper(
                    inp, encoding="latin-1"
                ),
                delimiter=";"
            )

            for original in reader:
                row = {
                    str(key).strip():
                        str(value or "").strip()
                    for key, value in original.items()
                    if key is not None
                }

                date = row.get("MESS_DATUM", "")

                if not re.fullmatch(
                    r"2025\d{4}", date
                ):
                    continue

                records.append({
                    "date": datetime.strptime(
                        date, "%Y%m%d"
                    ).date().isoformat(),
                    "precipitation_mm":
                        climate_number(
                            row.get("RSK")
                        ),
                    "mean_temp_c":
                        climate_number(
                            row.get("TMK")
                        ),
                    "max_temp_c":
                        climate_number(
                            row.get("TXK")
                        ),
                    "min_temp_c":
                        climate_number(
                            row.get("TNK")
                        ),
                    "quality_level":
                        row.get("QN_4", ""),
                })

    records.sort(
        key=lambda row: row["date"]
    )

    if len({
        row["date"] for row in records
    }) != len(records):
        raise ValueError(
            "Duplicate DWD observation dates"
        )

    fields = [
        "date",
        "precipitation_mm",
        "mean_temp_c",
        "max_temp_c",
        "min_temp_c",
        "quality_level",
    ]

    temporary = Path(str(output) + ".part")

    try:
        with temporary.open(
            "w", encoding="utf-8",
            newline=""
        ) as handle:
            writer = csv.DictWriter(
                handle, fieldnames=fields
            )

            writer.writeheader()
            writer.writerows(records)

        temporary.replace(output)

    finally:
        temporary.unlink(missing_ok=True)

    precipitation = [
        row for row in records
        if row["precipitation_mm"] is not None
    ]

    temperatures = [
        row for row in records
        if row["mean_temp_c"] is not None
    ]

    rainiest = sorted(
        precipitation,
        key=lambda row:
            row["precipitation_mm"],
        reverse=True
    )[:5]

    return {
        "status": (
            "COMPLETE_2025_STATION_SERIES"
            if (
                len(records) == 365
                and len(precipitation) == 365
                and len(temperatures) == 365
            )
            else "INCOMPLETE_STATION_SERIES"
        ),
        "station": "Berlin-Tempelhof 00433",
        "days": len(records),
        "precipitation_days":
            len(precipitation),
        "temperature_days":
            len(temperatures),
        "annual_precipitation_mm": round(
            sum(
                row["precipitation_mm"]
                for row in precipitation
            ), 2
        ),
        "maximum_daily_rainfall_mm": max(
            (
                row["precipitation_mm"]
                for row in precipitation
            ),
            default=None
        ),
        "rainiest_days": [
            {
                "date": row["date"],
                "rain_mm":
                    row["precipitation_mm"]
            }
            for row in rainiest
        ],
        "maximum_temperature_c": max(
            (
                row["max_temp_c"]
                for row in records
                if row["max_temp_c"] is not None
            ),
            default=None
        ),
        "minimum_temperature_c": min(
            (
                row["min_temp_c"]
                for row in records
                if row["min_temp_c"] is not None
            ),
            default=None
        ),
        "quality_levels": dict(Counter(
            row["quality_level"]
            for row in records
        )),
        "csv": str(output.relative_to(ROOT)),
        "csv_sha256": sha256(output),
        "scope": "One meteorological station, not whole Berlin",
    }


TABLE_NS = (
    "{urn:oasis:names:tc:opendocument:"
    "xmlns:table:1.0}"
)

TEXT_NS = (
    "{urn:oasis:names:tc:opendocument:"
    "xmlns:text:1.0}"
)

OFFICE_NS = (
    "{urn:oasis:names:tc:opendocument:"
    "xmlns:office:1.0}"
)


def audit_london_flood_archive():
    path = source_file("ea_london")

    with zipfile.ZipFile(path) as archive:
        ods_files = [
            name for name in archive.namelist()
            if name.lower().endswith(".ods")
        ]

        if len(ods_files) != 1:
            raise ValueError(
                "Flood warning workbook not unique"
            )

        ods_bytes = archive.read(
            ods_files[0]
        )

    sheets = []

    with zipfile.ZipFile(
        io.BytesIO(ods_bytes)
    ) as workbook:

        if "content.xml" not in workbook.namelist():
            raise ValueError(
                "ODS content.xml not found"
            )

        with workbook.open("content.xml") as stream:
            sheet = None
            row_count = 0
            nonempty = 0
            typed_2025 = 0
            samples = []

            iterator = ET.iterparse(
                stream,
                events=("start", "end")
            )

            for event, element in iterator:

                if (
                    event == "start"
                    and element.tag
                    == TABLE_NS + "table"
                ):
                    sheet = element.attrib.get(
                        TABLE_NS + "name",
                        "unnamed"
                    )
                    row_count = 0
                    nonempty = 0
                    typed_2025 = 0
                    samples = []

                elif (
                    event == "end"
                    and element.tag
                    == TABLE_NS + "table-row"
                ):
                    row_count += 1
                    values = []
                    has_2025_date = False

                    for cell in element:
                        if cell.tag not in (
                            TABLE_NS + "table-cell",
                            TABLE_NS + "covered-table-cell"
                        ):
                            continue

                        raw_date = cell.attrib.get(
                            OFFICE_NS + "date-value", ""
                        )

                        if raw_date.startswith("2025-"):
                            has_2025_date = True

                        value = (
                            raw_date
                            or cell.attrib.get(
                                OFFICE_NS + "value", ""
                            )
                        )

                        if not value:
                            value = " ".join(
                                "".join(p.itertext()).strip()
                                for p in cell.iter(
                                    TEXT_NS + "p"
                                )
                            )

                        value = str(value).strip()

                        if value and len(values) < 25:
                            values.append(
                                value[:100]
                            )

                    if values:
                        nonempty += 1

                        if len(samples) < 7:
                            samples.append(
                                values[:20]
                            )

                    typed_2025 += int(
                        has_2025_date
                    )

                    element.clear()

                elif (
                    event == "end"
                    and element.tag
                    == TABLE_NS + "table"
                ):
                    sheets.append({
                        "sheet_name": sheet,
                        "xml_row_elements": row_count,
                        "nonempty_rows": nonempty,
                        "rows_with_2025_typed_date":
                            typed_2025,
                        "sample_rows": samples,
                    })

                    element.clear()

    return {
        "status": "ODS_SCHEMA_INSPECTED",
        "sheets": sheets,
        "verified_2025_london_warning_count": None,
        "reason":
            "London geographical identifiers and "
            "warning issue-date columns must be "
            "identified before filtering",
    }


def main():
    report = {
        "project": "FromNCharge",
        "stage": "0.11B",
        "generated_utc":
            datetime.now(timezone.utc).isoformat(),
        "sources": {},
        "historical_road_closures_verified": False,
        "historical_power_outages_verified": False,
        "synthetic_records_generated": False,
        "raw_sources_modified": False,
    }

    tasks = [
        (
            "usgs_san_francisco",
            lambda: audit_usgs("san_francisco")
        ),
        (
            "usgs_seattle",
            lambda: audit_usgs("seattle")
        ),
        ("noaa_expanded", audit_noaa),
        ("dwd_daily", audit_dwd),
        (
            "london_flood_schema",
            audit_london_flood_archive
        ),
    ]

    for name, task in tasks:
        try:
            result = task()

        except Exception as exc:
            result = {
                "status": "FAILED",
                "error": (
                    f"{type(exc).__name__}: "
                    f"{str(exc)[:300]}"
                )
            }

        report["sources"][name] = result

        OUT.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )

        print(
            "[LIVE]", name, result["status"],
            flush=True
        )


if __name__ == "__main__":
    main()
