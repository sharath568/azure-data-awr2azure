# Azure Database for PostgreSQL sizing

**D16ds_v5** (GeneralPurpose, 16 vCores, 64 GiB) + **2,340 GiB Premium SSD v2** (19,342 IOPS) with zone-redundant HA: **$2,910.92/month** pay-as-you-go (compute $2,079.04 + storage $831.88).

Prices: eastus, USD, retrieved 2026-12-18 from the Azure Retail Prices API. Reserved capacity, backups beyond the free allowance, and network egress are not included.

## What was measured

| Metric | Value |
|---|---:|
| DB CPU (busy cores) — window average | 6.20 |
| Host CPUs | — |
| Read IOPS | 8,412.50 |
| Write IOPS | 1,903.10 |
| Read MB/s | 131.40 |
| Write MB/s | 28.70 |
| SGA | 40.00 GiB |
| PGA | 10.00 GiB |
| Database size | 1,800.00 GiB |

Source: `awr-report`, Oracle 19.0.0.0.0

## How it was sized

1. DB CPU 6.20 cores is an average over the AWR window; x1.5 for peaks
1. vCores needed = 9.30 peak cores x 1.0 engine factor / 65% target = 14.31
1. RAM needed = (SGA 40.0 + PGA 10.0 GiB) x 1.0 = 50.0 GiB
1. Storage = max(32, 1800 GiB x 1.3) = 2340 GiB; IOPS needed = 19,342 -> Premium SSD 32,767 GiB (20,000 IOPS)
1. storage raised from 4,096 to 32,767 GiB for IOPS, not capacity (Premium SSD v2 or IOPS scaling may be cheaper)
1. Premium SSD: 32,767 GiB = $3,768.21/month. Premium SSD v2: 2,340 GiB, 12,000 IOPS included + 7,342 extra, 500 MB/s included + 0 extra = $415.94/month
1. Premium SSD v2 is cheaper here (check it is offered in your region)
1. Cheapest fit: D16ds_v5 (16 vCores, 64 GiB, 25,600 IOPS cap on Premium SSD v2) at $1.424/h

## Next cheapest options that also fit

| SKU | Tier | vCores | GiB | $/month |
|---|---|---:|---:|---:|
| E16ds_v5 | MemoryOptimized | 16 | 128 | 3,751.88 |
| E20ds_v5 | MemoryOptimized | 20 | 160 | 4,481.88 |
| D32ds_v5 | GeneralPurpose | 32 | 128 | 4,989.96 |

## Read before you buy

- host_cpus not found in the report
- An AWR report averages its whole snapshot window, so peaks are hidden. Pick the busiest hour's snapshots, or use `awr2azure collect` for per-minute peaks.

This is a starting point. Load-test the target with your real workload before committing.
