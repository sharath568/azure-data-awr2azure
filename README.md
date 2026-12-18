# azure-data-awr2azure

> Turn an Oracle AWR report (or a live V$ snapshot) into an Azure Database for PostgreSQL size and a monthly cost, with every step of the math shown.

[![CI](https://github.com/sharath568/azure-data-awr2azure/actions/workflows/ci.yml/badge.svg)](https://github.com/sharath568/azure-data-awr2azure/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/sharath568/azure-data-awr2azure)

## Why this exists

"What size Azure server do we need?" is the first question in every Oracle migration. It usually gets answered
by copying the Oracle host's core count, which over-buys CPU, or by a black-box calculator nobody can check.

This tool reads what Oracle actually did — DB CPU, IO requests, SGA/PGA, data size — and shows each step from
those numbers to a SKU, a storage choice and a monthly price, so a DBA can argue with any line of it.

## Two ways in

```bash
pip install awr2azure            # or: pip install -e ".[dev]" from a clone

# 1) From an AWR report you already have (HTML or text). AWR doesn't include data size, so pass it.
awr2azure size awrrpt_1_150_160.html --db-size-gib 400

# 2) From a live database (python-oracledb thin mode, no Oracle client needed)
awr2azure collect --oracle-dsn "system/***@db-host:1521/ORCLPDB1" -o profile.json
awr2azure size profile.json --ha
```

`collect` reads only V$ views by default (per-minute samples from `V$SYSMETRIC_HISTORY`, about the last hour,
95th percentile), which **don't need the Diagnostics Pack**. `--awr-days 30` reads `DBA_HIST_SYSMETRIC_SUMMARY`
for 30 days of hourly peaks — use it only if your database is licensed for the Diagnostics Pack.

## How it sizes

```mermaid
flowchart LR
  A[AWR report or V$ metrics] --> P[Profile<br/>DB CPU, IOPS, MB/s,<br/>SGA, PGA, size]
  P --> C[vCores = peak CPU ÷ 65%]
  P --> M[RAM ≥ SGA + PGA]
  P --> S[Storage = size × 1.3<br/>IOPS × 1.25]
  S --> D{Premium SSD<br/>vs Premium SSD v2<br/>cheaper?}
  C & M & D --> K[Cheapest SKU that fits all three]
  K --> R[sizing.md + sizing.json<br/>with every step]
```

1. **CPU.** Oracle's `DB CPU(s)` per second is the number of cores busy. An AWR report averages its whole window,
   so peaks are taken as 1.5× the average (`--peak-factor`); live collection uses the real 95th percentile.
   vCores = peak ÷ 65% target utilisation (`--target-cpu`), × an Oracle→PostgreSQL factor that defaults to 1.0
   (`--cpu-factor`) — **change it after you've load-tested**, it's workload-dependent.
2. **Memory.** RAM ≥ SGA + PGA. That decides General Purpose (4 GiB/vCore) vs Memory Optimized.
3. **Storage.** Data × 1.3, IOPS × 1.25, then two options are priced: Premium SSD (IOPS grow only with disk size)
   and Premium SSD v2 (IOPS bought separately). The cheaper one wins, and the report says why.
4. **SKU.** The cheapest General Purpose or Memory Optimized SKU that meets vCores, RAM and the SKU's own IOPS cap.
   Burstable is excluded unless you pass `--allow-burstable` (Microsoft doesn't recommend it for production).

Specs and prices ship in [`src/awr2azure/data/catalog_eastus.json`](src/awr2azure/data/catalog_eastus.json):
Ddsv5, Edsv5 and B-series from the
[compute options page](https://learn.microsoft.com/azure/postgresql/compute-storage/concepts-compute) and
East US pay-as-you-go prices from the [Azure Retail Prices API](https://prices.azure.com/api/retail/prices),
both read on 2026-12-18. Use `--catalog` for another region or newer prices.

## Results

**A real Oracle 19c Enterprise Edition AWR report** (published publicly by Franck Pachot; not redistributed here):
DB CPU 0.4 cores, 599 read IOPS, SGA 7.8 GiB, PGA 2.9 GiB; data size assumed 400 GiB.

| | Premium SSD only | Tool's pick |
|---|---|---|
| Server | E2ds_v5 (2 vCores, 16 GiB) | E2ds_v5 |
| Storage | 1,024 GiB (520 rounded up to the next disk tier) | 520 GiB Premium SSD v2 |
| Monthly | $300.26 | **$242.30** |

**An IO-heavy workload** ([`tests/fixtures/awr_sample.txt`](tests/fixtures/awr_sample.txt), a **hand-written**
AWR-format fixture — the numbers are invented): 6.2 DB CPU cores, 10,300 IOPS, 50 GiB SGA+PGA, 1.8 TiB data, zone-redundant HA.

| | Premium SSD only | Tool's pick |
|---|---|---|
| Server | D16ds_v5 (16 vCores, 64 GiB) | D16ds_v5 |
| Storage | **32 TiB** — the only Premium SSD size with ~20k IOPS | 2,340 GiB Premium SSD v2, 7,342 extra IOPS |
| Monthly | $9,615.45 | **$2,910.92** |

That second case is the one worth knowing about: on Premium SSD, IOPS come with disk size, so an IO-heavy Oracle
database can end up paying for 14× the storage it needs. The full report, with every step, is in
[`docs/sample-sizing-fixture.md`](docs/sample-sizing-fixture.md).

**Tested on real Oracle:** CI starts Oracle Database Free 23ai, runs some work, collects with `awr2azure collect`,
and sizes it end to end (see the `oracle` job and its run summary).

## Limits

- One AWR report is an average; pick the busiest hour, or collect live during it.
- The CPU factor between Oracle and PostgreSQL is not 1.0 for every workload: PL/SQL-heavy code moved to PL/pgSQL,
  or parallel query, can change it a lot. Treat the result as a starting point and load-test.
- RAC: run it per instance and add them up; the tool doesn't merge instances yet.
- Prices are pay-as-you-go; reserved capacity (1 or 3 years) is much cheaper. Backups beyond the free allowance
  and egress aren't included.
- Premium SSD v2 has its own limits (no long-term backups; switching storage types later needs a restore or a
  replica) and isn't in every region.

## Prior art and how this differs

- **Microsoft's [Database Migration Assessment for Oracle](https://learn.microsoft.com/azure-data-studio/extensions/database-migration-assessment-for-oracle-extension)**
  (Azure Data Studio) gave target sizing from AWR data; it was retired on December 15, 2024.
- **Microsoft's [Oracle to PostgreSQL migration tooling](https://learn.microsoft.com/azure/postgresql/development/vs-code-extension/oracle-migration)**
  in the PostgreSQL extension for VS Code is the current way to assess and convert schemas and code — use it for that.
  This tool fills the sizing-and-cost gap: small, scriptable, explain-every-line, runnable in CI from just an AWR report.
- **[jkstill/awr-html-extract](https://github.com/jkstill/awr-html-extract)** — extracts AWR HTML sections to CSV.

## Contributing

Good first issues: more regions in the catalog (a `refresh-prices` command using the Retail Prices API),
RAC multi-instance merge, Ddsv6/Edsv6 SKUs, reserved-capacity pricing. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Related

Part of a series on moving Oracle to Azure PostgreSQL and putting AI on real data without breaking it:
[oracle2pg-toolkit](https://github.com/sharath568/azure-data-oracle2pg-toolkit) ·
[pg-index-advisor](https://github.com/sharath568/azure-data-pg-index-advisor) ·
[pg-guarded-mcp](https://github.com/sharath568/azure-data-pg-guarded-mcp)

## License

MIT
