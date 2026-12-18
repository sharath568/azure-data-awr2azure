"""A workload profile: the handful of numbers sizing needs, wherever they came from."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field


@dataclass
class Profile:
    source: str  # "awr-report", "live-v$", "awr-history"
    db_version: str | None = None
    host_cpus: float | None = None  # logical CPUs on the Oracle host
    db_cpu_cores: float | None = None  # peak (or avg for an AWR report) DB CPU seconds per second = busy cores
    db_cpu_is_average: bool = False  # True for a single AWR report: it averages the snapshot window
    db_time_per_sec: float | None = None  # average active sessions
    read_iops: float | None = None
    write_iops: float | None = None
    read_mbps: float | None = None
    write_mbps: float | None = None
    sga_gib: float | None = None
    pga_gib: float | None = None
    db_size_gib: float | None = None
    sessions: float | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def iops(self) -> float | None:
        if self.read_iops is None and self.write_iops is None:
            return None
        return (self.read_iops or 0) + (self.write_iops or 0)

    @property
    def mbps(self) -> float | None:
        if self.read_mbps is None and self.write_mbps is None:
            return None
        return (self.read_mbps or 0) + (self.write_mbps or 0)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text: str) -> Profile:
        return cls(**json.loads(text))
