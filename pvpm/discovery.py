"""Tahap 4: process discovery (Inductive & Heuristic Miner) + kualitas model + DFG."""
from __future__ import annotations

import pandas as pd

from .common import LOG, out_dir
from .pmtools import model_quality, sample_cases, to_event_log


def _save_net(net, im, fm, path_noext):
    import pm4py
    pm4py.write_pnml(net, im, fm, f"{path_noext}.pnml")
    try:
        pm4py.save_vis_petri_net(net, im, fm, f"{path_noext}.png")
    except Exception as exc:
        LOG.warning("  visualisasi dilewati: %s", exc)


def dfg_tables(slog: pd.DataFrame, cfg: dict) -> None:
    import pm4py
    od = out_dir(cfg, "pm4py")
    rows = []
    for inv, g in slog.groupby("inverter"):
        log = to_event_log(g)
        dfg, sa, ea = pm4py.discover_dfg(log)
        d = pd.DataFrame([(a, b, n) for (a, b), n in dfg.items()], columns=["from", "to", "count"])
        d.sort_values("count", ascending=False).to_csv(od / f"dfg_INV{inv}.csv", index=False)
        perf, _, _ = pm4py.discover_performance_dfg(log)
        p = pd.DataFrame([(a, b, v.get("mean", None) / 60 if isinstance(v, dict) else v / 60)
                          for (a, b), v in perf.items()], columns=["from", "to", "mean_min"])
        p.round(1).to_csv(od / f"dfg_performance_INV{inv}.csv", index=False)
        d["inverter"] = inv
        rows.append(d)
        try:
            pm4py.save_vis_dfg(dfg, sa, ea, str(od / f"dfg_INV{inv}.png"))
        except Exception:
            pass
    pd.concat(rows).to_csv(out_dir(cfg, "analysis") / "dfg_by_inverter.csv", index=False)


def run(cfg: dict, slog: pd.DataFrame, klog: pd.DataFrame | None) -> pd.DataFrame:
    import pm4py
    LOG.info("[4/9] Process discovery + kualitas model")
    dc, cc = cfg["discovery"], cfg["conformance"]
    od = out_dir(cfg, "pm4py")
    dfg_tables(slog, cfg)
    logs = {"rule": slog}
    if klog is not None and len(klog):
        logs["kmeans"] = klog
    rows = []
    for lname, df in logs.items():
        df_eval = sample_cases(df, cc["sample_traces"])
        log = to_event_log(df)
        models = {
            f"Inductive Miner (noise={dc['im_noise']})":
                ("inductive", pm4py.discover_petri_net_inductive(log, noise_threshold=dc["im_noise"])),
            f"Heuristic Miner (dep={dc['hm_dependency']})":
                ("heuristic", pm4py.discover_petri_net_heuristics(log, dependency_threshold=dc["hm_dependency"])),
        }
        for mname, (short, (net, im, fm)) in models.items():
            LOG.info("  %s | %s", lname, mname)
            _save_net(net, im, fm, od / f"{lname}_{short}")
            q, _ = model_quality(df_eval, net, im, fm, cc["workers"], cc["timeout_per_trace_s"])
            rows.append({"model": f"{lname} | {mname}", **q})
    mq = pd.DataFrame(rows)
    mq.to_csv(od / "model_quality.csv", index=False)
    LOG.info("\n%s", mq[["model", "fitness_align", "precision_tbr", "generalization", "simplicity"]].to_string(index=False))
    return mq
