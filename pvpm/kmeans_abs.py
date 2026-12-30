"""Tahap 3: event abstraction pembanding dengan k-means (mengikuti ide IoT Miner).

Klaster diberi label otomatis dari centroid (Grid/No grid | mode baterai | PV on/off);
pelabelan ini bisa diganti LLM. Event = perubahan klaster (setelah debounce).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

from .common import LOG, out_dir
from .preprocess import debounce


def label_centroid(c: pd.Series, cfg: dict) -> str:
    a = cfg["abstraction"]
    grid = "Grid" if c["linepowerw_a"] >= a["grid_on_w"] else "No grid"
    if c["battcurr"] <= a["batt_charge_a"]:
        batt = "Charge(Grid)" if grid == "Grid" and c["pv1power"] < a["pv_on_w"] else "Charge(PV)"
    elif c["battcurr"] >= a["batt_discharge_a"]:
        batt = "Discharge"
    else:
        batt = "Idle"
    pv = "PV on" if c["pv1power"] >= a["pv_on_w"] else "PV off"
    return f"{grid} | {batt} | {pv}"


def run(cfg: dict, states: pd.DataFrame, cases: pd.DataFrame) -> pd.DataFrame:
    LOG.info("[3/9] Event abstraction k-means")
    kc = cfg["kmeans"]
    feats = kc["features"]
    inc = set(cases.loc[cases.included, "case:concept:name"])
    st = states.copy()
    st["case"] = "INV" + st.inverter.astype(str) + "_" + st.op_date.astype(str)
    st = st[st.case.isin(inc)].dropna(subset=feats)
    X = st[feats].to_numpy(dtype=float)
    scaler = StandardScaler().fit(X)
    Xs = scaler.transform(X)
    rng = np.random.default_rng(kc["seed"])
    n = min(len(Xs), kc["sample_minutes"])
    fit_idx = rng.choice(len(Xs), n, replace=False)

    elbow = []
    for k in range(kc["k_range"][0], kc["k_range"][1] + 1):
        km = KMeans(n_clusters=k, n_init=5, random_state=kc["seed"]).fit(Xs[fit_idx])
        elbow.append({"k": k, "inertia": round(km.inertia_, 1)})
    km = KMeans(n_clusters=kc["k"], n_init=10, random_state=kc["seed"]).fit(Xs[fit_idx])
    st["cluster"] = km.predict(Xs)
    cent = pd.DataFrame(scaler.inverse_transform(km.cluster_centers_), columns=feats)
    cent["label"] = [f"C{i}: {label_centroid(c, cfg)}" for i, c in cent.iterrows()]
    cent["n_minutes"] = st.cluster.value_counts().reindex(range(kc["k"])).fillna(0).astype(int).values
    cent.index.name = "cluster"

    rows = []
    for case, g in st.groupby("case", sort=True):
        lab = debounce(g["cluster"].to_numpy(), kc["min_run_min"])
        idx = np.r_[0, np.flatnonzero(lab[1:] != lab[:-1]) + 1]
        if len(idx) <= 1:
            continue  # klaster tidak berganti sepanjang hari -> tidak ada event bermakna
        for i in idx:
            rows.append({"case:concept:name": case, "concept:name": cent.loc[lab[i], "label"],
                         "time:timestamp": g["ts"].iloc[i], "inverter": int(g.inverter.iloc[0])})
    klog = pd.DataFrame(rows)
    od = out_dir(cfg, "analysis")
    klog.to_csv(od / "event_log_kmeans.csv", index=False)
    cent.round(1).to_csv(od / "kmeans_centroids.csv")
    pd.DataFrame(elbow).to_csv(od / "kmeans_elbow.csv", index=False)
    ct = pd.crosstab(st["batt_mode"] + " / grid=" + st["grid_on"].astype(str),
                     st["cluster"].map(cent["label"]))
    ct.to_csv(od / "rule_vs_cluster_crosstab.csv")
    LOG.info("  %d event k-means pada %d case", len(klog),
             klog["case:concept:name"].nunique() if len(klog) else 0)
    return klog
