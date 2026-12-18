# Changelog

## 0.1.0 — 2026-12-18
- `parse`: Oracle AWR report (HTML or text) -> profile (Load Profile per-second figures, host CPUs, SGA/PGA, release).
- `collect`: live Oracle via python-oracledb thin mode; V$SYSMETRIC_HISTORY p95 by default (no Diagnostics Pack),
  `--awr-days` for DBA_HIST (licensed databases only).
- `size`: vCores, RAM, storage and IOPS with every step written out; Premium SSD vs Premium SSD v2 costed;
  cheapest fitting Ddsv5/Edsv5 SKU; HA option; alternatives.
- Catalog: Ddsv5, Edsv5, B-series specs and East US prices (read 2026-12-18).
- CI collects from a real Oracle Database Free 23ai container and sizes it.
