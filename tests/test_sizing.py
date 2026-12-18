from pathlib import Path

import pytest

from awr2azure.awr import parse_report
from awr2azure.profile import Profile
from awr2azure.sizing import Assumptions, load_catalog, size

FIX = Path(__file__).parent / "fixtures"


def test_parse_text_report():
    p = parse_report((FIX / "awr_sample.txt").read_text())
    assert p.db_cpu_cores == 6.2 and p.read_iops == 8412.5 and p.write_iops == 1903.1
    assert p.read_mbps == 131.4 and p.db_version == "19.0.0.0.0"
    assert p.sga_gib == pytest.approx(40.0) and p.pga_gib == pytest.approx(10.0)
    assert p.db_cpu_is_average


def test_parse_html_load_profile():
    html = """<table><tr><th></th><th>Per Second</th><th>Per Transaction</th></tr>
    <tr><td>DB CPU(s):</td><td>2.5</td><td>0.1</td></tr>
    <tr><td>Read IO requests:</td><td>1,200.0</td><td>3.1</td></tr>
    <tr><td>Write IO requests:</td><td>300.0</td><td>0.9</td></tr></table>
    <table><tr><th>CPUs</th><th>Cores</th><th>Sockets</th><th>Memory (GB)</th></tr>
    <tr><td>16</td><td>8</td><td>1</td><td>128</td></tr></table>
    <table><tr><th>Parameter Name</th><th>Begin value</th></tr>
    <tr><td>sga_target</td><td>8G</td></tr><tr><td>pga_aggregate_target</td><td>2048M</td></tr></table>"""
    p = parse_report(html)
    assert p.db_cpu_cores == 2.5 and p.read_iops == 1200 and p.host_cpus == 16
    assert p.sga_gib == 8 and p.pga_gib == 2


def test_small_workload_picks_small_server():
    p = Profile(source="live-v$", db_cpu_cores=0.5, read_iops=300, write_iops=100, sga_gib=4, pga_gib=1, db_size_gib=50)
    r = size(p)
    assert r.sku["vcores"] == 2 and r.tier in ("GeneralPurpose", "MemoryOptimized")
    assert r.monthly_total_usd < 300


def test_memory_drives_memory_optimized():
    p = Profile(source="live-v$", db_cpu_cores=1.0, read_iops=500, sga_gib=48, pga_gib=8, db_size_gib=200)
    r = size(p)
    assert r.tier == "MemoryOptimized" and r.sku["memory_gib"] >= 56


def test_iops_heavy_prefers_ssd_v2():
    p = parse_report((FIX / "awr_sample.txt").read_text())
    p.db_size_gib = 1800
    r = size(p, Assumptions(high_availability=True))
    assert r.storage_type == "Premium SSD v2"
    pssd_only = load_catalog()
    pssd_only.pop("premium_ssd_v2")
    r2 = size(p, Assumptions(high_availability=True), pssd_only)
    assert r2.storage_type == "Premium SSD" and r2.monthly_total_usd > r.monthly_total_usd * 2


def test_burstable_only_when_allowed():
    p = Profile(source="live-v$", db_cpu_cores=0.1, read_iops=20, sga_gib=1, pga_gib=0.5, db_size_gib=5)
    assert size(p).tier != "Burstable"
    assert size(p, Assumptions(allow_burstable=True)).tier == "Burstable"


def test_no_cpu_is_an_error():
    with pytest.raises(ValueError):
        size(Profile(source="awr-report"))


def test_catalog_is_consistent():
    c = load_catalog()
    for s in c["skus"]:
        assert s["vcores"] > 0 and s["memory_gib"] > 0 and s["usd_per_hour"] > 0
    assert c["premium_ssd_tiers"] == sorted(c["premium_ssd_tiers"])
