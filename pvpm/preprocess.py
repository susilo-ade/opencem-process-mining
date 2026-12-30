"""Tahap 1: preprocessing data sensor menjadi deret 1 menit per inverter + flag state.

Keluaran: output/states_1min.pkl (internal, cepat) dan output/states_1min.csv.gz
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .common import LOG, local_day_bounds, out_dir, read_measurements

VALUE_COLS = ["battvolt", "battcurr", "battsoc", "battchgpower", "linechgcurr",
              "pvchgcurr", "pv1power", "outsumw", "linepowerw_a", "temper1"]


def resample_inverter(df: pd.DataFrame, cfg: dict, s: pd.Timestamp, e: pd.Timestamp) -> pd.DataFrame:
    rule = cfg["preprocess"]["resample"]
    g = df.set_index("ts")[VALUE_COLS].resample(rule)
    mean = g.mean()
    count = df.set_index("ts")["battsoc"].resample(rule).count()
    idx = pd.date_range(s, e, freq=rule, inclusive="left")
    mean = mean.reindex(idx)
    observed = count.reindex(idx).fillna(0) > 0
    lim = int(cfg["preprocess"]["ffill_limit_min"])
    mean = mean.ffill(limit=lim)
    mean["observed"] = observed.values
    mean.index.name = "ts"
    return mean


def hysteresis(x: pd.Series, on: float, off: float, above: bool = True) -> np.ndarray:
    """Flag on/off dengan histeresis (versi vektor, tanpa loop Python).
    above=True: menyala jika x>=on, padam jika x<=off; nilai di antaranya/NaN mempertahankan state."""
    v = x.to_numpy(dtype=float)
    st = np.full(len(v), np.nan)
    if above:
        st[v >= on] = 1.0
        st[v <= off] = 0.0
    else:
        st[v <= on] = 1.0
        st[v >= off] = 0.0
    return pd.Series(st).ffill().fillna(0.0).to_numpy().astype(bool)


def debounce(labels: np.ndarray, min_len: int) -> np.ndarray:
    """Gabungkan run yang lebih pendek dari min_len ke run sebelumnya (hapus flapping)."""
    if min_len <= 1 or len(labels) == 0:
        return labels
    lab = np.asarray(labels).copy()
    for _ in range(3):  # beberapa putaran cukup untuk menstabilkan
        change = np.r_[True, lab[1:] != lab[:-1]]
        starts = np.flatnonzero(change)
        ends = np.r_[starts[1:], len(lab)]
        changed = False
        for k, (a, b) in enumerate(zip(starts, ends)):
            if b - a < min_len and k > 0:
                lab[a:b] = lab[a - 1]
                changed = True
        if not changed:
            break
    return lab


def add_state_flags(st: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Tambahkan flag state (pv_on, grid_on, high_load, batt_mode, soc_full, soc_low)."""
    a = cfg["abstraction"]
    db = a["debounce_min"]
    st = st.copy()
    st["pv_on"] = debounce(hysteresis(st["pv1power"], a["pv_on_w"], a["pv_off_w"]), db["pv"])
    st["grid_on"] = debounce(hysteresis(st["linepowerw_a"], a["grid_on_w"], a["grid_off_w"]), db["grid"])
    st["high_load"] = debounce(hysteresis(st["outsumw"], a["high_load_on_w"], a["high_load_off_w"]), db["load"])
    st["soc_full"] = hysteresis(st["battsoc"], a["soc_full_on"], a["soc_full_off"])
    st["soc_low"] = hysteresis(st["battsoc"], a["soc_low_on"], a["soc_low_off"], above=False)

    cur = st["battcurr"].to_numpy(dtype=float)
    line = st["linechgcurr"].fillna(0).to_numpy(dtype=float)
    pvc = st["pvchgcurr"].fillna(0).to_numpy(dtype=float)
    grid_on = st["grid_on"].to_numpy()
    mode = np.full(len(st), "Idle", dtype=object)
    charge = cur <= a["batt_charge_a"]
    # sumber pengisian: arus pengisian dari line vs PV; fallback ke flag grid/pv
    from_grid = (line > pvc) | ((line == pvc) & grid_on & ~st["pv_on"].to_numpy())
    mode[charge & from_grid] = "Charge (Grid)"
    mode[charge & ~from_grid] = "Charge (PV)"
    mode[cur >= a["batt_discharge_a"]] = "Discharge"
    mode[np.isnan(cur)] = None
    mode = pd.Series(mode).ffill().fillna("Idle").to_numpy()
    st["batt_mode"] = debounce(mode, db["batt"])
    return st


def run(cfg: dict, start: str | None = None, end: str | None = None) -> pd.DataFrame:
    s, e = local_day_bounds(cfg, start, end)
    LOG.info("[1/9] Preprocessing %s .. %s", s.date(), (e - pd.Timedelta(days=1)).date())
    raw = read_measurements(cfg, start, end)
    LOG.info("  %d baris measurement dibaca", len(raw))
    parts = []
    for inv in cfg["inverters"]:
        d = raw[raw.inverter == inv]
        if d.empty:
            LOG.warning("  inverter %s tidak punya data di rentang ini", inv)
            continue
        st = resample_inverter(d, cfg, s, e)
        st = add_state_flags(st, cfg)
        st["inverter"] = inv
        st["op_date"] = st.index.date
        parts.append(st.reset_index())
    states = pd.concat(parts, ignore_index=True)
    od = out_dir(cfg)
    states.to_pickle(od / "states_1min.pkl")
    if cfg["preprocess"].get("export_csv", True):
        states.to_csv(od / "states_1min.csv.gz", index=False,
                      compression={"method": "gzip", "compresslevel": 1})
    LOG.info("  states_1min: %d menit x %d inverter", len(states) // max(1, len(parts)), len(parts))
    return states


def load_states(cfg: dict) -> pd.DataFrame:
    return pd.read_pickle(out_dir(cfg) / "states_1min.pkl")
