"""Profile -> Azure Database for PostgreSQL Flexible Server recommendation. Every step is recorded."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from importlib import resources

from .profile import Profile


@dataclass
class Assumptions:
    target_cpu_util: float = 0.65  # leave headroom: size so the peak lands at 65% of vCores
    peak_factor_for_averages: float = 1.5  # an AWR report is an average; assume peaks 1.5x higher
    cpu_engine_factor: float = 1.0  # Oracle CPU second -> PostgreSQL CPU second; workload-dependent, test it
    memory_factor: float = 1.0  # RAM >= (SGA + PGA) x factor
    storage_growth: float = 1.3  # 30% headroom on the data size
    iops_headroom: float = 1.25
    min_storage_gib: int = 32
    high_availability: bool = False  # zone-redundant HA doubles compute and storage
    allow_burstable: bool = False  # Burstable is not for production; off unless asked


@dataclass
class Recommendation:
    sku: dict
    tier: str
    storage_gib: int
    storage_iops: int
    storage_type: str
    monthly_compute_usd: float
    monthly_storage_usd: float
    monthly_total_usd: float
    needs: dict
    steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    alternatives: list[dict] = field(default_factory=list)


def load_catalog(path: str | None = None) -> dict:
    if path:
        return json.loads(open(path).read())
    return json.loads(resources.files("awr2azure.data").joinpath("catalog_eastus.json").read_text())


def _storage_for(size_gib: float, iops: float, tiers: list[list[int]]) -> tuple[int, int, str | None]:
    for gib, inc in tiers:
        if gib >= size_gib and inc >= iops:
            return gib, inc, None
    gib, inc = tiers[-1]
    return gib, inc, f"needs {iops:,.0f} IOPS; Premium SSD tops out at {inc:,} — consider Premium SSD v2"


def _v2_cost(size_gib: float, iops: float, mbps: float, v2: dict) -> tuple[int, float, str]:
    gib = max(32, math.ceil(size_gib), math.ceil(iops / v2["iops_per_gib"]))
    free_iops = next(f for lim, f in v2["free_iops"] if gib <= lim)
    free_mbps = next(f for lim, f in v2["free_mbps"] if gib <= lim)
    extra_iops = max(0, math.ceil(iops) - free_iops)
    extra_mbps = max(0, math.ceil(mbps) - free_mbps)
    cost = gib * v2["usd_per_gib_month"] + extra_iops * v2["usd_per_iops_month"] + extra_mbps * v2["usd_per_mbps_month"]
    return gib, cost, (f"{gib:,} GiB, {free_iops:,} IOPS included + {extra_iops:,} extra, "
                       f"{free_mbps} MB/s included + {extra_mbps} extra")


def size(profile: Profile, a: Assumptions | None = None, catalog: dict | None = None) -> Recommendation:
    a = a or Assumptions()
    cat = catalog or load_catalog()
    steps: list[str] = []
    warnings: list[str] = []

    # CPU
    if profile.db_cpu_cores is None:
        raise ValueError("profile has no DB CPU figure; cannot size compute")
    cpu = profile.db_cpu_cores
    if profile.db_cpu_is_average:
        steps.append(f"DB CPU {cpu:.2f} cores is an average over the AWR window; x{a.peak_factor_for_averages} for peaks")
        cpu *= a.peak_factor_for_averages
    vcores_needed = cpu * a.cpu_engine_factor / a.target_cpu_util
    steps.append(
        f"vCores needed = {cpu:.2f} peak cores x {a.cpu_engine_factor} engine factor / "
        f"{a.target_cpu_util:.0%} target = {vcores_needed:.2f}"
    )
    if profile.host_cpus and profile.db_cpu_cores and profile.db_cpu_cores > profile.host_cpus * 0.8:
        warnings.append("Oracle host CPU was near saturation; real demand may be higher than measured")

    # Memory
    mem = ((profile.sga_gib or 0) + (profile.pga_gib or 0)) * a.memory_factor
    if not mem:
        warnings.append("no SGA/PGA figures; memory not used to pick the size")
    else:
        steps.append(f"RAM needed = (SGA {profile.sga_gib or 0:.1f} + PGA {profile.pga_gib or 0:.1f} GiB) x {a.memory_factor}"
                     f" = {mem:.1f} GiB")

    # Storage + IOPS
    data = profile.db_size_gib
    if data is None:
        warnings.append("no database size; storage assumes the 32 GiB minimum — pass --db-size-gib")
        data = 0.0
    iops = (profile.iops or 0) * (a.peak_factor_for_averages if profile.db_cpu_is_average else 1.0) * a.iops_headroom
    need_storage = max(a.min_storage_gib, data * a.storage_growth)
    st_gib, st_iops, st_warn = _storage_for(need_storage, iops, cat["premium_ssd_tiers"])
    if st_warn:
        warnings.append(st_warn)
    steps.append(f"Storage = max({a.min_storage_gib}, {data:.0f} GiB x {a.storage_growth}) = {need_storage:.0f} GiB; "
                 f"IOPS needed = {iops:,.0f} -> Premium SSD {st_gib:,} GiB ({st_iops:,} IOPS)")
    cap_only, _, _ = _storage_for(need_storage, 0, cat["premium_ssd_tiers"])
    if st_gib > cap_only:
        steps.append(f"storage raised from {cap_only:,} to {st_gib:,} GiB for IOPS, not capacity "
                     f"(Premium SSD v2 or IOPS scaling may be cheaper)")

    mbps = (profile.mbps or 0) * (a.peak_factor_for_averages if profile.db_cpu_is_average else 1.0) * a.iops_headroom
    pssd_cost = st_gib * cat["storage_usd_per_gib_month"]
    v2 = cat.get("premium_ssd_v2")
    use_v2 = False
    if v2 and not a.allow_burstable:
        v2_gib, v2_cost, v2_desc = _v2_cost(need_storage, iops, mbps, v2)
        steps.append(f"Premium SSD: {st_gib:,} GiB = ${pssd_cost:,.2f}/month. "
                     f"Premium SSD v2: {v2_desc} = ${v2_cost:,.2f}/month")
        if v2_cost < pssd_cost:
            use_v2 = True
            st_gib, st_iops = v2_gib, max(math.ceil(iops), next(f for lim, f in v2["free_iops"] if v2_gib <= lim))
            steps.append("Premium SSD v2 is cheaper here (check it is offered in your region)")
            warnings.append("Premium SSD v2: no long-term backups; changing to or from Premium SSD later needs a "
                            "point-in-time restore or a replica, not an online switch")
            warnings[:] = [w for w in warnings if "Premium SSD v2" not in w]
    storage_month = v2_cost if use_v2 else pssd_cost
    cap_key = "max_iops_ssd_v2" if use_v2 else "max_iops_premium_ssd"
    cap_limit = 80000 if use_v2 else 20000

    # Pick the cheapest SKU that fits every need
    tiers = ["GeneralPurpose", "MemoryOptimized"] + (["Burstable"] if a.allow_burstable else [])
    fits = []
    for s in cat["skus"]:
        if s["tier"] not in tiers:
            continue
        if s["vcores"] < vcores_needed or s["memory_gib"] < mem or (s.get(cap_key) or 0) < min(iops, cap_limit):
            continue
        fits.append(s)
    if not fits:
        raise ValueError(f"no single SKU fits {vcores_needed:.1f} vCores / {mem:.0f} GiB / {iops:,.0f} IOPS")
    fits.sort(key=lambda s: (s["usd_per_hour"], s["vcores"]))
    best = fits[0]
    ha = 2 if a.high_availability else 1
    hours = cat["hours_per_month"]
    compute = best["usd_per_hour"] * hours * ha
    storage = storage_month * ha
    steps.append(f"Cheapest fit: {best['name']} ({best['vcores']} vCores, {best['memory_gib']} GiB, "
                 f"{best[cap_key]:,} IOPS cap on {'Premium SSD v2' if use_v2 else 'Premium SSD'}) at ${best['usd_per_hour']}/h")
    if best["tier"] == "Burstable":
        warnings.append("Burstable is designed for dev/test; Microsoft does not recommend it for production")

    alts = []
    for s in fits[1:4]:
        alts.append({"sku": s["name"], "tier": s["tier"], "vcores": s["vcores"], "memory_gib": s["memory_gib"],
                     "monthly_total_usd": round(s["usd_per_hour"] * hours * ha + storage, 2)})

    return Recommendation(
        sku=best,
        tier=best["tier"],
        storage_gib=st_gib,
        storage_iops=st_iops,
        storage_type="Premium SSD v2" if use_v2 else "Premium SSD",
        monthly_compute_usd=round(compute, 2),
        monthly_storage_usd=round(storage, 2),
        monthly_total_usd=round(compute + storage, 2),
        needs={"vcores": round(vcores_needed, 2), "memory_gib": round(mem, 1), "storage_gib": round(need_storage),
               "iops": round(iops)},
        steps=steps,
        warnings=warnings + profile.notes,
        alternatives=alts,
    )


def to_markdown(p: Profile, r: Recommendation, cat: dict, a: Assumptions) -> str:
    out = [
        "# Azure Database for PostgreSQL sizing",
        "",
        f"**{r.sku['name']}** ({r.tier}, {r.sku['vcores']} vCores, {r.sku['memory_gib']} GiB) + "
        f"**{r.storage_gib:,} GiB {r.storage_type}** ({r.storage_iops:,} IOPS)"
        f"{' with zone-redundant HA' if a.high_availability else ''}: "
        f"**${r.monthly_total_usd:,.2f}/month** pay-as-you-go "
        f"(compute ${r.monthly_compute_usd:,.2f} + storage ${r.monthly_storage_usd:,.2f}).",
        "",
        f"Prices: {cat['region']}, {cat['currency']}, retrieved {cat['retrieved']} from the Azure Retail Prices API. "
        "Reserved capacity, backups beyond the free allowance, and network egress are not included.",
        "",
        "## What was measured",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]
    def fmt(v, unit=""):
        return "—" if v is None else f"{v:,.2f}{unit}"
    for label, v, u in [
        ("DB CPU (busy cores)" + (" — window average" if p.db_cpu_is_average else " — peak"), p.db_cpu_cores, ""),
        ("Host CPUs", p.host_cpus, ""),
        ("Read IOPS", p.read_iops, ""), ("Write IOPS", p.write_iops, ""),
        ("Read MB/s", p.read_mbps, ""), ("Write MB/s", p.write_mbps, ""),
        ("SGA", p.sga_gib, " GiB"), ("PGA", p.pga_gib, " GiB"), ("Database size", p.db_size_gib, " GiB"),
    ]:
        out.append(f"| {label} | {fmt(v, u)} |")
    out += ["", f"Source: `{p.source}`" + (f", Oracle {p.db_version}" if p.db_version else ""), "", "## How it was sized", ""]
    out += [f"1. {s}" for s in r.steps]
    if r.alternatives:
        out += ["", "## Next cheapest options that also fit", "", "| SKU | Tier | vCores | GiB | $/month |", "|---|---|---:|---:|---:|"]
        out += [f"| {x['sku']} | {x['tier']} | {x['vcores']} | {x['memory_gib']} | {x['monthly_total_usd']:,.2f} |"
                for x in r.alternatives]
    if r.warnings:
        out += ["", "## Read before you buy", ""] + [f"- {w}" for w in r.warnings]
    out += ["", "This is a starting point. Load-test the target with your real workload before committing."]
    return "\n".join(out) + "\n"
