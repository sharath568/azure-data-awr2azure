"""Parse an Oracle AWR report (HTML or text) into a Profile.

Reads the Load Profile "Per Second" column, the host CPU count, memory figures and init.ora
parameters when present. Anything missing stays None and is listed in profile.notes.
"""

from __future__ import annotations

import html as htmllib
import re

from .profile import Profile

LOAD_KEYS = {
    "DB Time(s)": "db_time_per_sec",
    "DB CPU(s)": "db_cpu_cores",
    "Read IO requests": "read_iops",
    "Write IO requests": "write_iops",
    "Read IO (MB)": "read_mbps",
    "Write IO (MB)": "write_mbps",
}
NUM = r"(-?[\d,]*\.?\d+)"


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _rows_html(text: str) -> list[list[str]]:
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        cells = [htmllib.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
        if cells:
            rows.append(cells)
    return rows


def _rows_text(text: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        m = re.match(r"\s*([A-Za-z][^:]{1,40}):\s+(.*)$", line)
        if m:
            rows.append([m.group(1).strip() + ":"] + m.group(2).split())
    return rows


def _gib(value: float, unit: str) -> float:
    unit = unit.upper()
    return value / {"K": 1024**2, "M": 1024, "G": 1, "T": 1 / 1024}.get(unit[:1], 1024**3)


def _param_bytes(v: str) -> float | None:
    m = re.match(r"^\s*([\d,]+)\s*([KMGT]?)\s*$", v, re.I)
    if not m:
        return None
    n = _num(m.group(1))
    return n * {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}[m.group(2).upper()]


def parse_report(text: str) -> Profile:
    is_html = "<table" in text.lower()
    rows = _rows_html(text) if is_html else _rows_text(text)
    p = Profile(source="awr-report", db_cpu_is_average=True)

    for r in rows:
        label = r[0].rstrip(":").strip()
        if label in LOAD_KEYS and len(r) > 1 and getattr(p, LOAD_KEYS[label]) is None:
            vals = [c for c in r[1:] if re.fullmatch(NUM, c)]
            if vals:
                setattr(p, LOAD_KEYS[label], _num(vals[0]))  # first numeric column = Per Second

    # Host CPU count: header row "CPUs | Cores | Sockets | Memory (GB)" followed by the values row.
    for i, r in enumerate(rows):
        if r[:1] == ["CPUs"] or ("CPUs" in r and "Cores" in r):
            nxt = rows[i + 1] if i + 1 < len(rows) else []
            idx = r.index("CPUs")
            if idx < len(nxt) and re.fullmatch(NUM, nxt[idx] or ""):
                v = _num(nxt[idx])
                if v > 0:
                    p.host_cpus = v
            break

    # Release
    for i, r in enumerate(rows):
        if "Release" in r and i + 1 < len(rows):
            nxt = rows[i + 1]
            idx = r.index("Release")
            cand = [c for c in nxt if re.fullmatch(r"\d+\.\d+(\.\d+)*", c)]
            if cand:
                p.db_version = cand[0]
            elif idx < len(nxt):
                p.db_version = nxt[idx] or None
            break

    if p.db_version is None:
        i = text.find("Release")
        m = re.search(r"\b(\d{1,2}\.\d+\.\d+\.\d+\.\d+)\b", text[i:i + 2000] if i >= 0 else text)
        if m:
            p.db_version = m.group(1)

    # Memory Statistics (12c+): "SGA use (MB):" and "PGA use (MB):" with Begin/End columns
    for r in rows:
        label = r[0].rstrip(":").strip()
        vals = [c for c in r[1:] if re.fullmatch(NUM, c)]
        if label == "SGA use (MB)" and vals:
            p.sga_gib = max(_num(v) for v in vals) / 1024
        if label == "PGA use (MB)" and vals:
            p.pga_gib = max(_num(v) for v in vals) / 1024

    # init.ora parameters as a fallback for memory sizes
    params = {r[0].strip().lower(): r[1] for r in rows if len(r) >= 2 and re.fullmatch(r"[a-z_]+", r[0].strip())}
    if p.sga_gib is None:
        for k in ("sga_target", "sga_max_size", "memory_target"):
            b = _param_bytes(params.get(k, ""))
            if b:
                p.sga_gib = b / 1024**3
                p.notes.append(f"SGA taken from init.ora {k}")
                break
    if p.pga_gib is None:
        b = _param_bytes(params.get("pga_aggregate_target", ""))
        if b:
            p.pga_gib = b / 1024**3
            p.notes.append("PGA taken from init.ora pga_aggregate_target")

    for f in ("db_cpu_cores", "read_iops", "write_iops", "sga_gib", "host_cpus", "db_size_gib"):
        if getattr(p, f) is None:
            p.notes.append(f"{f} not found in the report")
    p.notes.append(
        "An AWR report averages its whole snapshot window, so peaks are hidden. Pick the busiest "
        "hour's snapshots, or use `awr2azure collect` for per-minute peaks."
    )
    return p
