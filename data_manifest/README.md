# data_manifest

One `<source>.jsonl` file per data source: relative path inside the private data lake
(`~/DataLake`, override with `DATALAKE_ROOT`), size, SHA-256, rows, first and last bar,
licence key and where the file came from. The data itself is never committed.

- Add files: `python3 scripts/datalake/datalake.py add SOURCE FILE... --dest SUBDIR --origin TEXT --licence-key KEY`
- Re-check hashes: `python3 scripts/datalake/datalake.py verify`
- Guard against tracked vendor data: `python3 scripts/datalake/datalake.py guard`

The 67 `dukascopy.jsonl` rows were checked on 2026-12-04 against the SHA-256 values already
recorded in `data_trust.json`; all 67 match.
