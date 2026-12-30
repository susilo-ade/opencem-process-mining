"""Tahap 5: conformance checking terhadap SOP PV-first (alignment)."""
from __future__ import annotations

import pandas as pd

from .common import LOG, out_dir
from .pmtools import align_parallel, alignment_table, log_fitness, sample_cases
from .sop import SOPS, export_sops, sop_alphabet


def check(df: pd.DataFrame, sop_name: str, cfg: dict, nets: dict | None = None) -> tuple[pd.DataFrame, dict]:
    cc = cfg["conformance"]
    if nets is None:
        from .sop import sop_petri
        _, net, im, fm = sop_petri(sop_name)
    else:
        net, im, fm = nets[sop_name]
    d = df
    if cc.get("project_to_sop_alphabet", True):
        d = df[df["concept:name"].isin(sop_alphabet(sop_name))]
    res = align_parallel(d, net, im, fm, cc["workers"], cc["timeout_per_trace_s"])
    return alignment_table(res), log_fitness(res)


def deviations_by_activity(tab: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for col, kind in [("log_moves", "log move"), ("model_moves", "model move")]:
        for r in tab.dropna(subset=[col]).itertuples():
            for a in str(getattr(r, col)).split("; "):
                if a:
                    rows.append({"inverter": r.inverter, "type": kind, "activity": a})
    if not rows:
        return pd.DataFrame(columns=["inverter", "type", "activity", "count"])
    return (pd.DataFrame(rows).value_counts().rename("count").reset_index()
            .sort_values(["inverter", "count"], ascending=[True, False]))


def run(cfg: dict, slog: pd.DataFrame, cases: pd.DataFrame) -> pd.DataFrame:
    LOG.info("[5/9] Conformance checking terhadap SOP PV-first")
    od = out_dir(cfg, "pm4py")
    nets = export_sops(cfg)
    df = sample_cases(slog, cfg["conformance"]["sample_traces"])
    meta = cases.set_index("case:concept:name")
    all_tabs, summ = [], []
    for name in SOPS:
        LOG.info("  %s", name)
        tab, fit = check(df, name, cfg, nets)
        tab = tab.join(meta[["inverter", "op_date", "is_weekend", "has_gpu_job", "has_compute_job"]], on="case")
        tab["sop"] = name
        all_tabs.append(tab)
        tab[~tab.aligned].to_csv(od / f"conformance_skipped_{name}.csv", index=False)
        deviations_by_activity(tab).to_csv(od / f"conformance_deviations_{name}.csv", index=False)
        for inv, g in tab.groupby("inverter"):
            ok = g[g.aligned]
            summ.append({"sop": name, "inverter": inv, "n_cases": len(g), "n_aligned": len(ok),
                         "mean_fitness": round(ok.fitness.mean(), 3),
                         "pct_perfect_fit": round(100 * (ok.fitness >= 0.9999).mean(), 1),
                         "mean_log_moves": round(ok.n_log_moves.mean(), 2),
                         "mean_model_moves": round(ok.n_model_moves.mean(), 2)})
        summ.append({"sop": name, "inverter": "all", "n_cases": len(tab),
                     "n_aligned": int(tab.aligned.sum()), "mean_fitness": fit["fitness_align"]})
    per_case = pd.concat(all_tabs, ignore_index=True)
    per_case.to_csv(od / "conformance_per_case.csv", index=False)
    s = pd.DataFrame(summ)
    s.to_csv(od / "conformance_summary_by_inverter.csv", index=False)
    LOG.info("\n%s", s.to_string(index=False))
    return per_case
