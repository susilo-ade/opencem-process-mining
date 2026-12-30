"""Alat bantu PM4Py: alignment paralel dengan batas waktu per trace, metrik kualitas.

Optimasi kecepatan:
- Satu pool proses dipakai ulang untuk semua alignment dalam satu run (di Windows,
  membuat proses baru mahal karena tiap proses mengimpor pm4py dari awal).
- Petri net dikirim sekali ke tiap worker, bukan bersama setiap trace.
- Trace dengan urutan aktivitas sama (varian) hanya di-align sekali.
- Penjadwalan dinamis, trace terpanjang dulu, agar semua core tetap sibuk.
"""
from __future__ import annotations

import atexit
import os
import time
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from .common import LOG

_POOL: ProcessPoolExecutor | None = None
_POOL_N = 0
_NETS: dict = {}          # cache di sisi worker: key -> (net, im, fm)


def resolve_workers(value) -> int:
    """'auto' -> jumlah worker sesuai CPU & RAM; angka -> dipakai apa adanya."""
    if value not in (None, "auto", 0, "0"):
        return max(1, int(value))
    logical = os.cpu_count() or 2
    n = max(1, logical - 2)            # sisakan 2 thread untuk OS & proses utama
    try:
        import psutil
        free_gb = psutil.virtual_memory().available / 2**30
        n = min(n, max(1, int((free_gb - 1.5) / 0.45)))  # ~0,45 GB per worker pm4py
    except Exception:
        pass
    return max(1, min(n, 10))


def get_pool(workers: int) -> ProcessPoolExecutor | None:
    global _POOL, _POOL_N
    if workers <= 1:
        return None
    if _POOL is None or _POOL_N != workers:
        shutdown_pool()
        _POOL = ProcessPoolExecutor(max_workers=workers)
        _POOL_N = workers
        LOG.info("    pool alignment: %d proses", workers)
    return _POOL


def shutdown_pool():
    global _POOL
    if _POOL is not None:
        _POOL.shutdown(cancel_futures=True)
        _POOL = None


atexit.register(shutdown_pool)


def to_event_log(df: pd.DataFrame):
    from pm4py.objects.conversion.log import converter as log_converter
    d = df[["case:concept:name", "concept:name", "time:timestamp"]].copy()
    d["time:timestamp"] = pd.to_datetime(d["time:timestamp"], utc=True)
    d = d.sort_values(["case:concept:name", "time:timestamp"], kind="stable")
    return log_converter.apply(d, variant=log_converter.Variants.TO_EVENT_LOG)


def _align_one(net_key, net_blob, activities: tuple, timeout: float):
    """Dijalankan di worker: align satu varian (urutan aktivitas)."""
    import pickle
    from pm4py.algo.conformance.alignments.petri_net import algorithm as alignments
    from pm4py.objects.log.obj import Event, EventLog, Trace
    if net_key not in _NETS:
        _NETS.clear()  # hanya simpan net terakhir agar memori worker kecil
        _NETS[net_key] = pickle.loads(net_blob)
    net, im, fm = _NETS[net_key]
    trace = Trace([Event({"concept:name": a}) for a in activities])
    # PM4Py membatasi waktu per trace ke min(trace, 0,5 x sisa waktu total);
    # total dibuat 2x+ agar batas efektif per trace = timeout
    params = {"max_align_time_trace": timeout, "max_align_time": 2 * timeout + 1}
    try:
        return alignments.apply(EventLog([trace]), net, im, fm, parameters=params)[0]
    except Exception:
        return None


def align_parallel(df: pd.DataFrame, net, im, fm, workers=2, timeout: float = 600.0):
    """Alignment per trace. Trace yang melebihi batas waktu -> None (dicatat)."""
    import pickle
    d = df.sort_values(["case:concept:name", "time:timestamp"], kind="stable")
    seqs = d.groupby("case:concept:name", sort=False)["concept:name"].agg(tuple)
    variants = sorted(set(seqs), key=len, reverse=True)     # terpanjang dulu
    workers = resolve_workers(workers)
    blob = pickle.dumps((net, im, fm))
    key = (id(net), len(blob))
    t0 = time.time()
    pool = get_pool(workers) if len(variants) > 1 else None
    if pool is None:
        res_v = {v: _align_one(key, blob, v, timeout) for v in variants}
    else:
        futs = {v: pool.submit(_align_one, key, blob, v, timeout) for v in variants}
        res_v = {v: f.result() for v, f in futs.items()}
    LOG.info("    alignment %d trace (%d varian unik, %d proses) selesai dalam %.1f s",
             len(seqs), len(variants), max(1, workers), time.time() - t0)
    return {case: res_v[s] for case, s in seqs.items()}


def alignment_table(results: dict) -> pd.DataFrame:
    rows = []
    for case, r in results.items():
        if r is None:
            rows.append({"case": case, "fitness": None, "cost": None, "aligned": False})
            continue
        lm, mm = [], []
        for (log_lbl, mod_lbl) in r["alignment"]:
            if log_lbl != ">>" and mod_lbl == ">>":
                lm.append(log_lbl)
            elif log_lbl == ">>" and mod_lbl not in (">>", None):
                mm.append(mod_lbl)
        rows.append({"case": case, "fitness": round(r["fitness"], 4), "cost": r["cost"],
                     "aligned": True, "n_log_moves": len(lm), "n_model_moves": len(mm),
                     "log_moves": "; ".join(lm), "model_moves": "; ".join(mm)})
    return pd.DataFrame(rows)


def log_fitness(results: dict) -> dict:
    from pm4py.algo.evaluation.replay_fitness.variants import alignment_based
    ok = [r for r in results.values() if r is not None]
    if not ok:
        return {"avg_trace_fitness_align": None, "pct_fit_traces_align": None, "fitness_align": None}
    ev = alignment_based.evaluate(ok)
    return {"avg_trace_fitness_align": round(ev["averageFitness"], 3),
            "pct_fit_traces_align": round(ev["percentage_of_fitting_traces"], 3),
            "fitness_align": round(ev["log_fitness"], 3)}


def model_quality(df: pd.DataFrame, net, im, fm, workers, timeout: float) -> dict:
    import pm4py
    from pm4py.algo.evaluation.generalization import algorithm as gen_alg
    from pm4py.algo.evaluation.simplicity import algorithm as simp_alg
    t0 = time.time()
    log = to_event_log(df)
    tbr = pm4py.fitness_token_based_replay(log, net, im, fm)
    prec = pm4py.precision_token_based_replay(log, net, im, fm)
    res = align_parallel(df, net, im, fm, workers, timeout)
    q = {
        "places": len(net.places), "transitions": len(net.transitions), "arcs": len(net.arcs),
        "fitness_tbr": round(tbr["log_fitness"], 3),
        "pct_fit_traces_tbr": round(tbr["perc_fit_traces"], 3),
        "precision_tbr": round(prec, 3),
        "n_traces_aligned": sum(r is not None for r in res.values()),
        "n_traces_skipped": sum(r is None for r in res.values()),
        **log_fitness(res),
        "generalization": round(gen_alg.apply(log, net, im, fm), 3),
        "simplicity": round(simp_alg.apply(net), 3),
        "seconds": round(time.time() - t0, 1),
    }
    return q, res


def sample_cases(df: pd.DataFrame, n_per_inverter: int, seed: int = 0) -> pd.DataFrame:
    if not n_per_inverter:
        return df
    keep = []
    for _, g in df.groupby("inverter"):
        cs = pd.Series(g["case:concept:name"].unique())
        keep += cs.sample(min(n_per_inverter, len(cs)), random_state=seed).tolist()
    return df[df["case:concept:name"].isin(keep)]
