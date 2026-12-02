# Local path redactions in public source copies

The builder replaced the known research-server project root with `.` and anonymized any additional absolute Linux user-home prefix as `__REDACTED_LOCAL_HOME__`. These changes affect **only exported copies**, not the research server originals.

The placeholder is intentionally **not a functioning file path**. Any affected script needs manual data-path configuration and fresh scientific replay before it can be claimed reproducible.

The `provenance/file_manifest.json` records original and exported SHA256 values, as well as which files were altered.

## Additional home-prefix redactions

- `src/ingestion/stage09c_energy_linkage.py`: 1 occurrence(s)
