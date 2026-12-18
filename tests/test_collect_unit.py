"""collect() against a fake cursor: history path, and the delta-sampling fallback."""

from awr2azure import collect as c


class FakeCursor:
    def __init__(self, history: bool, step: list[int]):
        self.history = history
        self.step = step  # mutable counter, bumped between the two delta samples
        self.rows = []

    def execute(self, sql):
        s = sql.lower()
        if "from v$instance" in s:
            self.rows = [("23.26.4.0.0",)]
        elif "num_cpus" in s:
            self.rows = [(4,)]
        elif "from v$sga" in s:
            self.rows = [(2 * 1024**3,)]
        elif "v$pgastat" in s:
            self.rows = [(1024**3,)]
        elif "dba_segments" in s:
            self.rows = [(10 * 1024**3,)]
        elif "count(*)" in s and "sysmetric_history" in s:
            self.rows = [(60 if self.history and "con_" in s else 0,)]
        elif "sysmetric_history" in s:
            self.rows = [("CPU Usage Per Sec", v) for v in range(10, 70)] + [("Physical Read Total IO Requests Per Sec", 500.0)]
        elif "v$sys_time_model" in s:
            k = self.step[0]
            self.rows = [("DB CPU", 1e6 * 2 * k), ("DB time", 1e6 * 3 * k)]
        elif "v$sysstat" in s:
            k = self.step[0]
            self.rows = [("physical read total IO requests", 100.0 * k), ("physical write total IO requests", 10.0 * k),
                         ("physical read total bytes", 1e6 * k), ("physical write total bytes", 0.0)]
            self.step[0] += 1
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)


class FakeConn:
    def __init__(self, history):
        self.c = FakeCursor(history, [1])

    def cursor(self):
        return self.c


def test_history_in_con_view_p95():
    p = c.collect(FakeConn(history=True))
    assert p.db_cpu_cores == 0.66  # p95 of 10..69 centiseconds = 66 -> 0.66 cores
    assert p.read_iops == 500.0 and not p.db_cpu_is_average


def test_delta_fallback(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    times = iter([0.0, 1.0])
    monkeypatch.setattr("time.monotonic", lambda: next(times))
    p = c.collect(FakeConn(history=False), sample_seconds=1)
    assert p.db_cpu_cores == 2.0 and p.read_iops == 100.0 and p.write_iops == 10.0 and p.read_mbps == 1.0
    assert p.db_cpu_is_average
