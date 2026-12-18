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


DELTA_STATS = {
    "physical read total IO requests": "read_iops",
    "physical write total IO requests": "write_iops",
    "physical read total bytes": "read_mbps",
    "physical write total bytes": "write_mbps",
}


def _counters(cur) -> dict[str, float]:
    out: dict[str, float] = {}
    cur.execute("SELECT stat_name, value FROM v$sys_time_model WHERE stat_name IN ('DB CPU', 'DB time')")
    for n, v in cur:
        out[n] = float(v)
    names = ", ".join(f"'{n}'" for n in DELTA_STATS)
    cur.execute(f"SELECT name, value FROM v$sysstat WHERE name IN ({names})")
    for n, v in cur:
        out[n] = float(v)
    return out


def _delta_sample(cur, p: Profile, seconds: int) -> None:
    """No metric history (fresh instance, or a PDB without it): measure the counters twice."""
    import time

    try:
        a = _counters(cur)
        t0 = time.monotonic()
        time.sleep(seconds)
        b = _counters(cur)
        dt = time.monotonic() - t0
    except Exception as e:  # noqa: BLE001
        p.notes.append(f"delta sampling failed: {e}")
        return
    if "DB CPU" in a and "DB CPU" in b:
        p.db_cpu_cores = round((b["DB CPU"] - a["DB CPU"]) / 1e6 / dt, 4)  # microseconds -> cores
    if "DB time" in a and "DB time" in b:
        p.db_time_per_sec = round((b["DB time"] - a["DB time"]) / 1e6 / dt, 4)
    for stat, attr in DELTA_STATS.items():
        if stat in a and stat in b:
            v = (b[stat] - a[stat]) / dt
            setattr(p, attr, round(v / 1_000_000 if attr.endswith("mbps") else v, 4))
    p.db_cpu_is_average = True
    p.notes.append(f"no metric history found; averaged V$SYS_TIME_MODEL / V$SYSSTAT over a {seconds}-second sample "
                   "(treated as an average, so the peak factor applies)")


def collect(conn, awr_days: int | None = None, sample_seconds: int = 30) -> Profile:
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
        # Per-minute samples. In a 23ai PDB the rows sit in V$CON_SYSMETRIC_HISTORY under a different
        # group_id than in a non-CDB, so match on the ~60 s interval instead of the group.
        sql = None
        for view in ("v$sysmetric_history", "v$con_sysmetric_history"):
            probe = _one(cur, f"SELECT COUNT(*) FROM {view} WHERE intsize_csec BETWEEN 5000 AND 7000 "
                              f"AND metric_name = 'CPU Usage Per Sec'", 0)
            if probe:
                sql = (f"SELECT metric_name, value FROM {view} WHERE intsize_csec BETWEEN 5000 AND 7000 "
                       f"AND metric_name IN ({names})")
                p.notes.append(f"peaks are the 95th percentile of {probe} per-minute samples in {view}")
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
    if p.db_cpu_cores is None and not awr_days and sample_seconds:
        _delta_sample(cur, p, sample_seconds)
    for name, (attr, _) in METRICS.items():
        if getattr(p, attr) is None:
            p.notes.append(f"no value for '{name}'")
    if not awr_days:
        p.notes.append("one hour is a short window: collect during your busiest hour, or use --awr-days if licensed")
    return p
