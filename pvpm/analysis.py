"""Tahap 6: aturan operasi R1-R5, performa, varian, drift, dan konteks eksogen."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .common import LOG, out_dir

RULES = {
    "R1_grid_charge_while_pv": "Baterai diisi dari grid saat PV tersedia",
    "R2_grid_import_soc_not_low": "Impor grid saat SOC tidak rendah",
    "R3_soc_below_min": "SOC di bawah batas bawah",
    "R4_discharge_with_pv_surplus": "Discharge saat PV surplus",
    "R5_grid_import_with_pv_surplus": "Impor grid saat PV surplus",
}


def rule_flags(st: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    r = cfg["rules"]
    surplus = st["pv1power"] > st["outsumw"] + r["pv_surplus_margin_w"]
    return pd.DataFrame({
        "R1_grid_charge_while_pv": (st["batt_mode"] == "Charge (Grid)") & st["pv_on"],
        "R2_grid_import_soc_not_low": st["grid_on"] & ~st["soc_low"],
        "R3_soc_below_min": st["battsoc"] < r["soc_min_limit"] - r.get("soc_tolerance", 0.5),
        "R4_discharge_with_pv_surplus": (st["batt_mode"] == "Discharge") & surplus & st["pv_on"],
        "R5_grid_import_with_pv_surplus": st["grid_on"] & surplus & st["pv_on"],
    }, index=st.index)


def performance_per_case(st: pd.DataFrame) -> dict:
    g = st["grid_on"].to_numpy().astype(bool)
    eps = int((g[1:] & ~g[:-1]).sum() + (1 if len(g) and g[0] else 0))
    pv = st["pv_on"].to_numpy().astype(bool)
    full = st["soc_full"].to_numpy().astype(bool)
    pv_start_to_full = np.nan
    if pv.any():
        i0 = int(np.argmax(pv))
        hit = np.flatnonzero(full[i0:])
        if len(hit):
            pv_start_to_full = float(hit[0])
    return {"grid_import_min": float(g.sum()), "grid_import_episodes": eps,
            "pv_start_to_full_min": pv_start_to_full,
            "high_load_min": float(st["high_load"].sum()), "reached_full": bool(full.any())}


def run(cfg: dict, states: pd.DataFrame, slog: pd.DataFrame, cases: pd.DataFrame,
        conf: pd.DataFrame | None = None) -> None:
    LOG.info("[6/9] Aturan R1-R5, performa, varian, drift")
    od = out_dir(cfg, "analysis")
    st = states.copy()
    st["case"] = "INV" + st.inverter.astype(str) + "_" + st.op_date.astype(str)
    inc = cases[cases.included].set_index("case:concept:name")
    st = st[st.case.isin(inc.index) & st.observed]

    flags = rule_flags(st, cfg)
    flags["case"] = st["case"].values
    flags["inverter"] = st["inverter"].values
    per_case = flags.groupby("case")[list(RULES)].sum().astype(int)
    per_case.to_csv(od / "rule_deviations_per_case.csv", index_label="case")
    k = int(cfg["rules"].get("min_minutes_per_case", 1))
    viol = per_case >= k  # case dihitung melanggar jika durasi pelanggaran >= k menit
    summ = pd.DataFrame({
        "description": pd.Series(RULES),
        "minutes": flags[list(RULES)].sum(),
        "pct_of_minutes": (100 * flags[list(RULES)].mean()).round(2),
        "cases_with_violation": viol.sum(),
        "pct_cases": (100 * viol.mean()).round(1),
    })
    summ.to_csv(od / "rule_deviations_summary.csv", index_label="rule")
    pc = viol.join(inc[["inverter"]])
    (100 * pc.groupby("inverter")[list(RULES)].mean()).round(1).to_csv(
        od / "rule_deviations_pct_cases_by_inverter.csv")
    month = pd.to_datetime(pc.index.str[5:]).to_period("M").astype(str)
    (100 * pc.groupby([pc.inverter, month])[list(RULES)].mean()).round(1).to_csv(
        od / "rule_deviations_pct_cases_by_month.csv")
    LOG.info("\n%s", summ[["pct_cases"]].to_string())

    perf = pd.DataFrame({c: performance_per_case(g) for c, g in st.groupby("case")}).T
    perf = perf.join(inc[["inverter", "is_weekend", "has_gpu_job", "has_compute_job", "context_available"]])
    perf.index.name = "case"
    perf.to_csv(od / "performance_per_case.csv")
    perf["heavy"] = perf.has_gpu_job | perf.has_compute_job
    num = ["grid_import_min", "grid_import_episodes", "pv_start_to_full_min", "high_load_min", "reached_full"]
    perf[num] = perf[num].astype(float)
    with open(od / "performance_by_group.txt", "w", encoding="utf-8") as f:
        for name, keys in [("inverter", ["inverter"]), ("inverter_x_weekend", ["inverter", "is_weekend"]),
                           ("inverter_x_heavy_compute", ["inverter", "heavy"])]:
            sub = perf if name != "inverter_x_heavy_compute" else perf[perf.context_available.astype(bool)]
            f.write(f"== {name}\n{sub.groupby(keys)[num].mean().round(1).to_string()}\n\n")

    # Varian
    seqs = slog.groupby("case:concept:name")["concept:name"].agg(lambda s: " > ".join(s))
    var = seqs.rename("variant").to_frame()
    var["inverter"] = var.index.str[3].astype(int)
    var.to_csv(od / "variant_per_case.csv")
    vc = var.groupby(["inverter", "variant"]).size().rename("n_cases").reset_index()
    vc.sort_values(["inverter", "n_cases"], ascending=[True, False]).to_csv(od / "variants_by_inverter.csv", index=False)
    LOG.info("  varian: %s", var.groupby("inverter").variant.nunique().to_dict())

    # Drift fitness per periode & per bulan, serta pengaruh konteks pada fitness
    if conf is not None and len(conf):
        c = conf[conf.aligned].copy()
        c["month"] = pd.to_datetime(c["op_date"]).dt.to_period("M").astype(str)
        c.groupby(["sop", "inverter", "month"]).fitness.agg(["mean", "count"]).round(3).to_csv(
            od / "drift_fitness_by_month.csv")
        rows = []
        for inv, bps in (cfg.get("drift", {}).get("breakpoints") or {}).items():
            g = c[c.inverter == int(inv)]
            edges = [pd.Timestamp("1900-01-01")] + [pd.Timestamp(b) for b in bps] + [pd.Timestamp("2100-01-01")]
            for a, b in zip(edges[:-1], edges[1:]):
                d = pd.to_datetime(g.op_date)
                gg = g[(d >= a) & (d < b)]
                for sop, h in gg.groupby("sop"):
                    rows.append({"sop": sop, "inverter": inv, "from": a.date(), "to": b.date(),
                                 "n": len(h), "mean_fitness": round(h.fitness.mean(), 3)})
        pd.DataFrame(rows).to_csv(od / "drift_fitness_by_period.csv", index=False)
        c["heavy"] = c.has_gpu_job.astype(bool) | c.has_compute_job.astype(bool)
        c.groupby(["sop", "inverter", "is_weekend", "heavy"]).fitness.agg(["mean", "count"]).round(3).to_csv(
            od / "fitness_by_context.csv")
