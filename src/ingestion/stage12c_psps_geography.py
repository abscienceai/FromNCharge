#!/usr/bin/env python3
"""FromNCharge 0.12C: PSPS census tract and evidence QC."""

import csv
import hashlib
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"

MANIFEST_A = TABLES / "stage12a_outage_road_evidence.json"
MANIFEST_B = TABLES / "stage12b_infrastructure_repair.json"

REPORT = TABLES / "stage12c_psps_geography_audit.json"
TRACT_CSV = TABLES / "stage12c_psps_2025_tracts.csv"
EVENT_CSV = TABLES / "stage12c_psps_2025_by_event.csv"
EVIDENCE_CSV = TABLES / "stage12c_four_city_evidence_matrix.csv"

SF_FIPS = "06075"
KERN_FIPS = "06029"


def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(
            lambda: stream.read(2 * 1024 * 1024), b""
        ):
            h.update(chunk)
    return h.hexdigest()


def verified_file(path, expected):
    if not path.is_file():
        raise FileNotFoundError(path)
    actual = checksum(path)
    if actual != expected:
        raise ValueError(
            "SHA256 mismatch: " + str(path)
        )
    return actual


def atomic_csv(path, rows, columns):
    temp = Path(str(path) + ".part")
    try:
        with temp.open(
            "w", newline="", encoding="utf-8"
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=columns,
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def numeric(value):
    if value is None or str(value).strip() == "":
        return None
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def normalize_geoid(value):
    if value is None:
        return None, "MISSING"

    if isinstance(value, (int, float)):
        x = float(value)
        if not x.is_integer() or x <= 0:
            return None, "INVALID_NUMERIC"
        raw = str(int(x))
    else:
        raw = str(value).strip()
        if re.fullmatch(r"\d+\.0+", raw):
            raw = raw.split(".")[0]

    if not re.fullmatch(r"\d+", raw):
        return None, "NON_NUMERIC"

    if len(raw) == 10 and raw.startswith("6"):
        return raw.zfill(11), "LEADING_ZERO_RESTORED"

    if len(raw) == 11:
        return raw, "ALREADY_11_DIGITS"

    return None, "UNEXPECTED_LENGTH"


def event_period(value):
    raw = str(value or "").strip()
    parts = re.findall(
        r"\b\d{1,2}/\d{1,2}/\d{4}\b", raw
    )
    if len(parts) != 2:
        return None

    try:
        begin = datetime.strptime(
            parts[0], "%m/%d/%Y"
        ).date()
        end = datetime.strptime(
            parts[1], "%m/%d/%Y"
        ).date()
    except ValueError:
        return None

    if (
        end < begin
        or begin.year != 2025
        or end.year != 2025
    ):
        return None

    return begin.isoformat(), end.isoformat()


def audit_psps(manifest):
    source_info = manifest["tasks"]["cpuc_pge_psps_2025"]
    path = ROOT / source_info["file"]

    verified_file(path, source_info["sha256"])

    wb = load_workbook(
        path, read_only=True, data_only=True
    )

    try:
        ws = wb["Response"]

        row5 = next(ws.iter_rows(
            min_row=5, max_row=5,
            values_only=True
        ))

        expected = [
            "EVENTID", "EVENTPERIOD", "GEOID"
        ]

        if [
            str(row5[i] or "").strip().upper()
            for i in range(3)
        ] != expected:
            raise ValueError(
                "Unexpected CPUC Response headers"
            )

        rows = []
        rejected = []
        counts = Counter()
        geo_modes = Counter()
        events = defaultdict(list)

        for rownum, values in enumerate(
            ws.iter_rows(
                min_row=6, values_only=True
            ), 6
        ):
            cells = list(values)
            cells += [None] * max(0, 6-len(cells))

            event_id = str(
                cells[0] or ""
            ).strip()

            if not event_id:
                counts["empty_event_id_rows"] += 1
                continue

            if not event_id.startswith("PSPS_"):
                counts["non_psps_rows"] += 1
                continue

            counts["psps_source_rows"] += 1

            geoid, mode = normalize_geoid(cells[2])
            geo_modes[mode] += 1

            dates = event_period(cells[1])

            accounts = numeric(cells[3])
            med = numeric(cells[4])
            maximum = numeric(cells[5])

            problems = []

            if geoid is None:
                problems.append("INVALID_GEOID")

            if dates is None:
                problems.append("INVALID_EVENT_PERIOD")

            if accounts is None or accounts < 0:
                problems.append("INVALID_ACCOUNT_COUNT")

            if (
                med is not None and med < 0
            ):
                problems.append("INVALID_MEDIAN_DURATION")

            if (
                maximum is not None and maximum < 0
            ):
                problems.append("INVALID_MAX_DURATION")

            if problems:
                counts["rejected_psps_rows"] += 1
                if len(rejected) < 15:
                    rejected.append({
                        "excel_row": rownum,
                        "event_id": event_id,
                        "geoid_raw": str(cells[2]),
                        "period_raw": str(cells[1]),
                        "problems": problems,
                    })
                continue

            county = geoid[:5]

            record = {
                "source_excel_row": rownum,
                "event_id": event_id,
                "event_begin": dates[0],
                "event_end": dates[1],
                "geoid_11": geoid,
                "county_fips": county,
                "is_san_francisco_county":
                    int(county == SF_FIPS),
                "affected_customer_accounts":
                    int(accounts)
                    if accounts.is_integer()
                    else accounts,
                "reported_median_off_minutes": med,
                "reported_max_off_minutes":
                    maximum,
                "geoid_normalization": mode,
            }

            rows.append(record)
            events[event_id].append(record)
            counts["valid_psps_tract_rows"] += 1

    finally:
        wb.close()

    if not rows:
        raise RuntimeError(
            "No valid PSPS tract records"
        )

    pairs = Counter(
        (r["event_id"], r["geoid_11"])
        for r in rows
    )

    duplicate_pairs = {
        key: count
        for key, count in pairs.items()
        if count > 1
    }

    county_counts = Counter(
        r["county_fips"]
        for r in rows
    )

    event_rows = []

    for event_id, items in sorted(events.items()):
        date_pairs = {
            (r["event_begin"], r["event_end"])
            for r in items
        }

        if len(date_pairs) != 1:
            raise ValueError(
                "Conflicting event periods: " + event_id
            )

        begin, end = next(iter(date_pairs))

        medians = [
            r["reported_median_off_minutes"]
            for r in items
            if r["reported_median_off_minutes"]
            is not None
        ]

        customer_sum = sum(
            r["affected_customer_accounts"]
            for r in items
        )

        event_rows.append({
            "event_id": event_id,
            "event_begin": begin,
            "event_end": end,
            "tract_rows": len(items),
            "distinct_tracts": len(set(
                r["geoid_11"] for r in items
            )),
            "distinct_counties": len(set(
                r["county_fips"] for r in items
            )),
            "county_fips_list": ";".join(sorted(set(
                r["county_fips"] for r in items
            ))),
            "sf_county_tract_rows": sum(
                r["is_san_francisco_county"]
                for r in items
            ),
            "sum_reported_affected_accounts_by_tract":
                customer_sum,
            "median_of_reported_tract_median_minutes":
                statistics.median(medians)
                if medians else "",
        })

    atomic_csv(
        TRACT_CSV, rows, list(rows[0])
    )
    atomic_csv(
        EVENT_CSV, event_rows, list(event_rows[0])
    )

    sf_rows = [
        r for r in rows
        if r["county_fips"] == SF_FIPS
    ]

    kern_rows = [
        r for r in rows
        if r["county_fips"] == KERN_FIPS
    ]

    return {
        "status": (
            "FULLY_AUDITED"
            if not rejected and not duplicate_pairs
            else "AUDITED_WITH_QUALITY_FLAGS"
        ),
        "source_sha256": source_info["sha256"],
        "source_worksheet": "Response",
        "source_counts": dict(counts),
        "geoid_normalization": dict(geo_modes),
        "county_row_counts":
            dict(sorted(county_counts.items())),
        "distinct_psps_events": len(events),
        "distinct_census_tracts": len(set(
            r["geoid_11"] for r in rows
        )),
        "distinct_counties": len(county_counts),
        "san_francisco_county_fips": SF_FIPS,
        "san_francisco_tract_rows": len(sf_rows),
        "san_francisco_distinct_events": len(set(
            r["event_id"] for r in sf_rows
        )),
        "san_francisco_customer_account_tract_event_sum":
            sum(
                r["affected_customer_accounts"]
                for r in sf_rows
            ),
        "kern_county_fips": KERN_FIPS,
        "kern_county_tract_rows": len(kern_rows),
        "example_events": event_rows[:12],
        "rejected_samples": rejected,
        "duplicate_event_tract_pairs":
            len(duplicate_pairs),
        "tract_csv": str(
            TRACT_CSV.relative_to(ROOT)
        ),
        "tract_csv_sha256": checksum(TRACT_CSV),
        "event_csv": str(
            EVENT_CSV.relative_to(ROOT)
        ),
        "event_csv_sha256": checksum(EVENT_CSV),
        "limitations": [
            "PSPS tract data are utility-submitted.",
            "Event periods are not per-tract switch timestamps.",
            "Tract median outage is not charger outage duration.",
            "Affected customer-account sums across events do not represent unique customers.",
            "Tract records do not show which charging stations lost power.",
        ],
    }


def eia_city_baselines(manifest_b):
    item = manifest_b["tasks"]["eia_2025_utility"]
    path = ROOT / item["csv"]
    verified_file(path, item["csv_sha256"])

    wanted = {
        "16868": "Seattle City Light reference",
        "14328": "PG&E broad-service-area reference",
        "15500": "Puget Sound Energy comparison only",
    }

    found = {}

    with path.open(
        newline="", encoding="utf-8-sig"
    ) as handle:
        for row in csv.DictReader(handle):
            utility_id = row["utility_id"]

            if utility_id in wanted:
                if utility_id in found:
                    raise ValueError(
                        "Duplicate EIA utility ID"
                    )

                found[utility_id] = {
                    "label": wanted[utility_id],
                    "name": row["utility_name"],
                    "utility_id": utility_id,
                    "state": row["state"],
                    "saidi_all_min_per_customer_year":
                        float(row[
                            "saidi_all_with_major_days_min_per_year"
                        ]),
                    "saifi_all_per_customer_year":
                        float(row[
                            "saifi_all_with_major_days_per_year"
                        ]),
                    "saidi_without_major_days":
                        float(row[
                            "saidi_without_major_days_min_per_year"
                        ]),
                    "reported_customers":
                        float(row["reported_customers"]),
                }

    if set(found) != set(wanted):
        raise ValueError(
            "Missing required EIA utility record: "
            + str(set(wanted)-set(found))
        )

    return found


def seattle_unparsed(manifest_a):
    item = manifest_a["tasks"]["seattle_road_permits"]
    path = ROOT / item["file"]
    verified_file(path, item["sha256"])

    from sys import path as sys_path
    sys_path.insert(0, str(ROOT / "src/ingestion"))

    from stage12b_repair_and_reliability import parse_day

    bad = []
    total = 0

    with path.open(
        newline="", encoding="utf-8-sig",
        errors="replace"
    ) as handle:
        for row in csv.DictReader(handle):
            total += 1
            a, amode = parse_day(
                row.get("start_date")
            )
            b, bmode = parse_day(
                row.get("end_date")
            )

            if a is None or b is None:
                bad.append({
                    "permit_number":
                        row.get("permit_number", ""),
                    "start_date":
                        row.get("start_date", ""),
                    "end_date":
                        row.get("end_date", ""),
                    "start_parse_mode": amode,
                    "end_parse_mode": bmode,
                })

    return {
        "status": "UNPARSED_ROW_IDENTIFIED",
        "source_rows": total,
        "unparsed_rows": len(bad),
        "examples": bad[:8],
        "2025_complete_historical_inventory":
            False,
    }


def evidence_matrix(psps, eia):
    sf_local = (
        psps["san_francisco_tract_rows"] > 0
    )

    rows = [
        {
            "city": "san_francisco",
            "annual_reliability_source":
                "EIA-861 PG&E utility-wide 2025",
            "annual_saidi_min":
                eia["14328"][
                    "saidi_all_min_per_customer_year"
                ],
            "annual_saifi":
                eia["14328"][
                    "saifi_all_per_customer_year"
                ],
            "city_specific_psps_tract_in_postsr2b":
                int(sf_local),
            "observed_charger_outage_timeline":
                "NOT_ESTABLISHED",
            "observed_disaster_road_closure_timeline":
                "NOT_ESTABLISHED",
        },
        {
            "city": "seattle",
            "annual_reliability_source":
                "EIA-861 City of Seattle utility 2025",
            "annual_saidi_min":
                eia["16868"][
                    "saidi_all_min_per_customer_year"
                ],
            "annual_saifi":
                eia["16868"][
                    "saifi_all_per_customer_year"
                ],
            "city_specific_psps_tract_in_postsr2b":
                "NOT_APPLICABLE",
            "observed_charger_outage_timeline":
                "NOT_ESTABLISHED",
            "observed_disaster_road_closure_timeline":
                "NOT_ESTABLISHED",
        },
        {
            "city": "berlin",
            "annual_reliability_source":
                "2025_CITY_RELEVANT_RELIABILITY_NOT_YET_ACQUIRED",
            "annual_saidi_min": "",
            "annual_saifi": "",
            "city_specific_psps_tract_in_postsr2b":
                "NOT_APPLICABLE",
            "observed_charger_outage_timeline":
                "NOT_ESTABLISHED",
            "observed_disaster_road_closure_timeline":
                "NOT_ESTABLISHED",
        },
        {
            "city": "london",
            "annual_reliability_source":
                "2025_CITY_RELEVANT_RELIABILITY_NOT_YET_ACQUIRED",
            "annual_saidi_min": "",
            "annual_saifi": "",
            "city_specific_psps_tract_in_postsr2b":
                "NOT_APPLICABLE",
            "observed_charger_outage_timeline":
                "NOT_ESTABLISHED",
            "observed_disaster_road_closure_timeline":
                "NOT_ESTABLISHED",
        },
    ]

    atomic_csv(
        EVIDENCE_CSV,
        rows,
        list(rows[0])
    )

    return {
        "file": str(
            EVIDENCE_CSV.relative_to(ROOT)
        ),
        "sha256": checksum(EVIDENCE_CSV),
        "city_count": len(rows),
    }


def main():
    a = json.loads(
        MANIFEST_A.read_text(encoding="utf-8")
    )
    b = json.loads(
        MANIFEST_B.read_text(encoding="utf-8")
    )

    result = {
        "stage": "0.12C",
        "generated_utc":
            datetime.now(timezone.utc).isoformat(),
        "tasks": {},
        "raw_source_files_modified": False,
        "road_graphs_modified": False,
        "synthetic_empirical_records_generated":
            False,
    }

    tasks = [
        (
            "psps_geography",
            lambda: audit_psps(a)
        ),
        (
            "eia_utility_baselines",
            lambda: {
                "status": "REVERIFIED",
                "utilities": eia_city_baselines(b),
            }
        ),
        (
            "seattle_unparsed_permit",
            lambda: seattle_unparsed(a)
        ),
    ]

    for name, task in tasks:
        try:
            result["tasks"][name] = task()
        except Exception as exc:
            result["tasks"][name] = {
                "status": "FAILED",
                "error": (
                    type(exc).__name__
                    + ": " + str(exc)[:350]
                ),
            }

    psps = result["tasks"]["psps_geography"]
    eia = result["tasks"]["eia_utility_baselines"]

    if (
        psps["status"] != "FAILED"
        and eia["status"] == "REVERIFIED"
    ):
        result["evidence_matrix"] = (
            evidence_matrix(
                psps,
                eia["utilities"]
            )
        )

    temp = Path(str(REPORT) + ".part")
    temp.write_text(
        json.dumps(
            result,
            indent=2,
            ensure_ascii=False,
        ) + "\n",
        encoding="utf-8"
    )
    temp.replace(REPORT)


if __name__ == "__main__":
    main()
