#!/usr/bin/env python3
"""Offline integrity check for the public FromNCharge source/evidence release."""
from pathlib import Path
import hashlib, json, sys
ROOT = Path(__file__).resolve().parents[1]
manifest = json.loads((ROOT / 'provenance/file_manifest.json').read_text(encoding='utf-8'))
bad = []
for item in manifest['files']:
    p = ROOT / item['path']
    if not p.is_file():
        bad.append('missing: ' + item['path'])
    elif hashlib.sha256(p.read_bytes()).hexdigest() != item['sha256']:
        bad.append('sha256 mismatch: ' + item['path'])
for rel in manifest['critical_files']:
    if not (ROOT / rel).is_file():
        bad.append('critical file missing: ' + rel)
# Check the independent release checksum inventory, including the manifest itself.
sums_file = ROOT / 'provenance/SHA256SUMS.txt'
if sums_file.exists():
    for line in sums_file.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        digest, sep, rel = line.partition('  ')
        if not sep:
            bad.append('malformed checksum entry: ' + line[:100])
            continue
        file = ROOT / rel
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            bad.append('release checksum mismatch: ' + rel)
else:
    bad.append('missing SHA256SUMS.txt')
print('Expected files:', len(manifest['files']))
print('Exported source path substitutions:', len(manifest['root_substitutions']))
if bad:
    print('CHECK FAILED')
    print('\n'.join(bad))
    sys.exit(1)
print('CHECK PASSED: files and critical artifacts match the manifest.')
print('Scientific model reruns and independent field validation: NOT PERFORMED.')
