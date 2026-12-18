"""Runs only when ORACLE_DSN is set (CI starts Oracle Database Free 23ai in a container)."""

import os

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("ORACLE_DSN"), reason="needs ORACLE_DSN")


def test_collect_and_size_real_oracle():
    import oracledb

    from awr2azure.collect import collect
    from awr2azure.sizing import size

    user, rest = os.environ["ORACLE_DSN"].split("/", 1)
    pwd, dsn = rest.split("@", 1)
    with oracledb.connect(user=user, password=pwd, dsn=dsn) as conn:
        cur = conn.cursor()
        # make some real work so the metrics are not all zero
        cur.execute("SELECT COUNT(*) FROM all_objects a, (SELECT LEVEL l FROM dual CONNECT BY LEVEL <= 20)")
        cur.fetchone()
        p = collect(conn)
    print(p.to_json())
    assert p.db_version and p.db_version.startswith("23")
    assert p.host_cpus and p.host_cpus >= 1
    assert p.sga_gib and p.sga_gib > 0
    assert p.db_size_gib and p.db_size_gib > 0
    assert p.db_cpu_cores is not None, p.notes
    r = size(p)
    assert r.sku["name"] and r.monthly_total_usd > 0
