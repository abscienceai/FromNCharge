from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage21l'

SRC = T / 'stage13a_london_fire_roundtrip_geometry.csv'
META = T / 'stage13a_london_mission_energy_envelope.json'

for p in (SRC, META):
    if not p.is_file():
        raise SystemExit('STOP_MISSING: ' + str(p))

def sha256(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()

meta = json.loads(META.read_text(encoding='utf-8'))
source_hash = sha256(SRC)

if source_hash != meta.get('roundtrip_csv_sha256'):
    raise SystemExit('STOP_CANONICAL_HASH_MISMATCH')

def parse_date(raw):
    s = str(raw).strip()
    try:
        return datetime.fromisoformat(
            s.replace('Z', '+00:00')
        ).date()
    except ValueError:
        pass

    for fmt in (
        '%Y-%m-%d',
        '%d/%m/%Y',
        '%m/%d/%Y',
        '%d-%b-%Y'
    ):
        try:
            value = s[:10] if fmt == '%Y-%m-%d' else s
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass

    raise ValueError('UNPARSEABLE_DATE: ' + repr(s))

expected_months = {
    1: 1013, 2: 784, 3: 1266,
    4: 1726, 5: 1828, 6: 1870,
    7: 1864, 8: 1801, 9: 1232,
    10: 1220, 11: 981, 12: 895
}

expected = {
    'train_jan_jun': 8487,
    'validation_jul_sep': 4897,
    'assessment_oct_dec': 3096
}

counts = Counter()
months = Counter()
original = Counter()

phase_incidents = defaultdict(set)
station_counts = defaultdict(Counter)
incidents_by_id = {}

seen_pairs = set()
written = []

with SRC.open(
    newline='', encoding='utf-8-sig'
) as f:
    reader = csv.DictReader(f)
    cols = reader.fieldnames or []

    required = {
        'incident_number',
        'station_name',
        'date',
        'split',
        'observed_outbound_travel_s',
        'roundtrip_distance_m',
        'return_distance_m'
    }

    if not required.issubset(cols):
        raise SystemExit(
            'STOP_REQUIRED_COLUMNS: '
            + repr(required - set(cols))
        )

    for row in reader:
        incident = row['incident_number'].strip()
        station = row['station_name'].strip()

        if not incident or not station:
            raise SystemExit('STOP_EMPTY_IDENTITY')

        pair = (station, incident)

        if pair in seen_pairs:
            raise SystemExit(
                'STOP_DUPLICATE_STATION_INCIDENT: '
                + repr(pair)
            )

        seen_pairs.add(pair)

        day = parse_date(row['date'])

        if day.year != 2025:
            raise SystemExit(
                'STOP_OUT_OF_YEAR: ' + repr(day)
            )

        if day.month <= 6:
            phase = 'train_jan_jun'
        elif day.month <= 9:
            phase = 'validation_jul_sep'
        else:
            phase = 'assessment_oct_dec'

        correct_original = (
            'train'
            if day.month <= 9
            else 'holdout'
        )

        if row['split'] != correct_original:
            raise SystemExit(
                'STOP_SPLIT_DATE_DISAGREEMENT: '
                + repr(pair)
            )

        if (
            incident in incidents_by_id
            and incidents_by_id[incident] != day
        ):
            raise SystemExit(
                'STOP_INCIDENT_CROSSES_DATES: '
                + incident
            )

        incidents_by_id[incident] = day

        counts[phase] += 1
        months[day.month] += 1
        original[row['split']] += 1

        station_counts[station][phase] += 1
        phase_incidents[phase].add(incident)

        written.append({
            **row,
            'temporal_phase': phase,
            'canonical_date': day.isoformat()
        })

if (
    dict(counts) != expected
    or dict(months) != expected_months
):
    raise SystemExit(
        'STOP_MONTH_OR_PHASE_COUNTS: '
        + repr(dict(counts))
    )

if original != Counter({
    'train': 13384,
    'holdout': 3096
}):
    raise SystemExit('STOP_ORIGINAL_SPLIT_COUNTS')

if (
    len(written) != 16480
    or len(incidents_by_id) != 13328
    or len(station_counts) != 101
):
    raise SystemExit('STOP_IDENTITY_COUNTS')

for a in expected:
    for b in expected:
        if (
            a < b
            and phase_incidents[a] & phase_incidents[b]
        ):
            raise SystemExit(
                'STOP_INCIDENT_LEAKAGE: '
                + a + ' / ' + b
            )

if sha256(SRC) != source_hash:
    raise SystemExit('STOP_SOURCE_CHANGED_DURING_READ')

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

manifest = O / (
    'stage21l_temporal_manifest_'
    + stamp + '.csv'
)

station_file = O / (
    'stage21l_station_phase_counts_'
    + stamp + '.csv'
)

report_file = O / (
    'stage21l_temporal_split_audit_'
    + stamp + '.json'
)

with manifest.open(
    'x', newline='', encoding='utf-8'
) as f:
    writer = csv.DictWriter(
        f, fieldnames=list(written[0])
    )
    writer.writeheader()
    writer.writerows(written)

station_rows = [
    {
        'station_name': name,
        **{p: c[p] for p in expected}
    }
    for name, c in sorted(station_counts.items())
]

with station_file.open(
    'x', newline='', encoding='utf-8'
) as f:
    writer = csv.DictWriter(
        f, fieldnames=list(station_rows[0])
    )
    writer.writeheader()
    writer.writerows(station_rows)

report = {
    'stage': '0.21L',
    'status': 'PASS',
    'canonical_source': str(SRC.relative_to(R)),
    'canonical_sha256': source_hash,
    'records': len(written),
    'distinct_incidents': len(incidents_by_id),
    'stations': len(station_counts),
    'phase_pair_counts': dict(counts),
    'phase_distinct_incident_counts': {
        p: len(phase_incidents[p])
        for p in expected
    },
    'monthly_pair_counts': {
        f'2025-{m:02d}': months[m]
        for m in range(1, 13)
    },
    'station_count_min_by_phase': {
        p: min(
            c[p] for c in station_counts.values()
        )
        for p in expected
    },
    'stations_without_phase_records': {
        p: sum(
            c[p] == 0
            for c in station_counts.values()
        )
        for p in expected
    },
    'incident_cross_phase_count': 0,
    'manifest': str(manifest.relative_to(R)),
    'manifest_sha256': sha256(manifest),
    'station_counts_file': str(
        station_file.relative_to(R)
    ),
    'new_optimization_executed': False,
    'original_source_modified': False,
    'assessment_status':
        'Exploratory: prior Oct-Dec holdout results inspected'
}

with report_file.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report,
        f,
        indent=2,
        ensure_ascii=False
    )

print('=' * 70)
print('FROMNCHARGE STAGE 0.21L')
print('THREE-PERIOD TEMPORAL COHORT AUDIT')
print('=' * 70)

print('STATUS: PASS')
print('SOURCE_SHA256: PASS')

print(
    'COHORT_PAIRS:',
    json.dumps(dict(counts))
)

print(
    'UNIQUE_INCIDENTS:',
    json.dumps(
        report['phase_distinct_incident_counts']
    )
)

print(
    'INCIDENT_CROSS_PHASE_COUNT:',
    report['incident_cross_phase_count']
)

print(
    'MINIMUM_PAIRS_PER_STATION:',
    json.dumps(
        report['station_count_min_by_phase']
    )
)

print(
    'STATIONS_WITH_NO_PHASE_RECORDS:',
    json.dumps(
        report['stations_without_phase_records']
    )
)

print('MANIFEST:', manifest.relative_to(R))
print('REPORT:', report_file.relative_to(R))
print('SOURCE_FILES_MODIFIED: NO')
print('STAGE21L_DONE')
