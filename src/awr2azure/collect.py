"""Collect a Profile from a live Oracle database with python-oracledb (thin mode, no client install).

Default mode reads V$ views only (V$SYSMETRIC_HISTORY keeps about the last hour, per minute), which
does not need the Diagnostics Pack. `--awr-days N` reads DBA_HIST_SYSMETRIC_SUMMARY instead, which
does: only use it if your database is licensed for it.
"""

from __future__ import annotations

import math

from .profile import Profile

METRICS = {
    "CPU Usage Per Sec": ("db_cpu_cores", 1 / 100),  # centiseconds of CPU per second -> cores
    "Database Time Per Sec": ("db_time_per_sec", 1 / 100),
    "Physical Read Total IO Requests Per Sec": ("read_iops", 1),
    "Physical Write Total IO Requests Per Sec": ("write_iops", 1),
    "Physical Read Total Bytes Per Sec": ("read_mbps", 1 / 1_000_000),
    "Physical Write Total Bytes Per Sec": ("write_mbps", 1 / 1_000_000),
    "Current Logons Count": ("sessions", 1),
}


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    k = max(0, math.ceil(0.95 * len(v)) - 1)
    return v[k]


def _one(cur, sql: str, default=None):
    try:
        cur.execute(sql)
        row = cur.fetchone()
        return row[0] if row and row[0] is not None else default
    except Exception:  # noqa: BLE001 - a missing view or privilege must not stop the collection
        return default


def collect(conn, awr_days: int | None = None) -> Profile:
    cur = conn.cursor()
    p = Profile(source="awr-history" if awr_days else "live-v$")
    p.db_version = _one(cur, "SELECT version_full FROM v$instance") or _one(cur, "SELECT version FROM v$instance")
    p.host_cpus = _one(cur, "SELECT value FROM v$osstat WHERE stat_name = 'NUM_CPUS'")
    sga = _one(cur, "SELECT SUM(value) FROM v$sga")
    pga = _one(cur, "SELECT value FROM v$pgastat WHERE name = 'maximum PGA allocated'")
    size = _one(cur, "SELECT SUM(bytes) FROM dba_segments")
    p.sga_gib = float(sga) / 1024**3 if sga else None
    p.pga_gib = float(pga) / 1024**3 if pga else None
    p.db_size_gib = float(size) / 1024**3 if size else None

    names = ", ".join(f"'{n}'" for n in METRICS)
    if awr_days:
        sql = (f"SELECT metric_name, maxval FROM dba_hist_sysmetric_summary "
               f"WHERE metric_name IN ({names}) AND begin_time > SYSDATE - {int(awr_days)}")
        p.notes.append(f"peaks are the max hourly value over {awr_days} days of AWR history (needs Diagnostics Pack)")
    else:
        sql = None
        for view in ("v$sysmetric_history", "v$con_sysmetric_history"):
            probe = _one(cur, f"SELECT COUNT(*) FROM {view} WHERE group_id = 2", 0)
            if probe:
                sql = f"SELECT metric_name, value FROM {view} WHERE group_id = 2 AND metric_name IN ({names})"
                p.notes.append(f"peaks are the 95th percentile of per-minute samples in {view} (about the last hour)")
                break
    samples: dict[str, list[float]] = {}
    if sql:
        try:
            cur.execute(sql)
            for name, val in cur:
                samples.setdefault(name, []).append(float(val or 0))
        except Exception as e:  # noqa: BLE001
            p.notes.append(f"could not read metrics: {e}")
    for name, (attr, scale) in METRICS.items():
        vals = samples.get(name)
        if vals:
            setattr(p, attr, round((max(vals) if awr_days else _p95(vals)) * scale, 4))
        else:
            p.notes.append(f"no samples for '{name}'")
    if not awr_days:
        p.notes.append("one hour is a short window: collect during your busiest hour, or use --awr-days if licensed")
    return p
