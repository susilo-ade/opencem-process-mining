"""Tahap 2: event abstraction berbasis aturan + event konteks -> event log (CSV & XES).

Case ID  = INV{inverter}_{tanggal lokal}  (1 hari operasi = 1 trace)
Aktivitas sensor: PV Start/Peak/Stop, Battery Charge (PV)/(Grid), Battery Discharge,
                  Battery Idle, Battery Full, SOC Low, Grid Import Start/End,
                  High Load Start/End
Aktivitas konteks: GPU Job Start/End, Compute Job Start/End, Manual Note
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .common import LOG, context_max_date, out_dir, read_context

SENSOR_ACTIVITIES = [
    "PV Start", "PV Peak", "PV Stop", "Battery Charge (PV)", "Battery Charge (Grid)",
    "Battery Discharge", "Battery Idle", "Battery Full", "SOC Low",
    "Grid Import Start", "Grid Import End", "High Load Start", "High Load End",
]
# Urutan event yang jatuh pada menit yang sama: akhir episode dulu, lalu pemicu
# (SOC Low -> Grid Import Start -> PV Start), baru perubahan mode baterai.
TIE_ORDER = {
    "PV Stop": 0, "Grid Import End": 1, "High Load End": 2,
    "SOC Low": 10, "Grid Import Start": 11, "PV Start": 12, "High Load Start": 13,
    "Battery Charge (PV)": 20, "Battery Charge (Grid)": 20, "Battery Discharge": 20,
    "Battery Idle": 20, "Battery Full": 30, "PV Peak": 31,
}
BATT_ACT = {"Charge (PV)": "Battery Charge (PV)", "Charge (Grid)": "Battery Charge (Grid)",
            "Discharge": "Battery Discharge", "Idle": "Battery Idle"}


def _rising(flag: np.ndarray) -> np.ndarray:
    f = flag.astype(bool)
    return np.flatnonzero(f[1:] & ~f[:-1]) + 1


def _falling(flag: np.ndarray) -> np.ndarray:
    f = flag.astype(bool)
    return np.flatnonzero(~f[1:] & f[:-1]) + 1


def states_to_events(st: pd.DataFrame, case_id: str, inverter: int, cfg: dict) -> list[dict]:
    """Ubah state per menit SATU case (satu hari) menjadi daftar event."""
    st = st.reset_index(drop=True)
    if st.empty:
        return []
    ts = st["ts"]
    ev: list[dict] = []

    def add(i: int, act: str, synthetic: bool = False, **extra):
        r = st.iloc[i]
        ev.append({
            "case:concept:name": case_id, "concept:name": act, "time:timestamp": ts.iloc[i],
            "lifecycle:transition": "complete", "inverter": inverter, "source": "sensor",
            "synthetic": synthetic, "soc": r.get("battsoc"), "pv_w": r.get("pv1power"),
            "grid_w": r.get("linepowerw_a"), "load_w": r.get("outsumw"),
            "batt_a": r.get("battcurr"), "temp_c": r.get("temper1"), **extra,
        })

    # Mode baterai: event awal (sintetis) + setiap perubahan mode
    mode = st["batt_mode"].to_numpy()
    if cfg["abstraction"].get("synthetic_initial_event", True):
        add(0, BATT_ACT.get(mode[0], "Battery Idle"), synthetic=True)
    for i in np.flatnonzero(mode[1:] != mode[:-1]) + 1:
        add(i, BATT_ACT.get(mode[i], "Battery Idle"))

    for flag, on_act, off_act in [("pv_on", "PV Start", "PV Stop"),
                                  ("grid_on", "Grid Import Start", "Grid Import End"),
                                  ("high_load", "High Load Start", "High Load End")]:
        f = st[flag].to_numpy().astype(bool)
        # episode yang sudah berjalan saat 00:00 / masih berjalan saat 23:59 diberi
        # event batas sintetis agar setiap episode dalam trace punya Start dan End
        if f[0] and cfg["abstraction"].get("synthetic_initial_event", True):
            add(0, on_act, synthetic=True)
        for i in _rising(f):
            add(i, on_act)
        for i in _falling(f):
            add(i, off_act)
        if f[-1] and cfg["abstraction"].get("synthetic_initial_event", True):
            add(len(f) - 1, off_act, synthetic=True)

    for i in _rising(st["soc_full"].to_numpy()):
        add(i, "Battery Full")
    for i in _rising(st["soc_low"].to_numpy()):
        add(i, "SOC Low")

    pv_on = st["pv_on"].to_numpy().astype(bool)
    pv = st["pv1power"].where(pv_on).to_numpy(dtype=float)
    if pv_on.any() and not np.isnan(pv).all():
        add(int(np.nanargmax(pv)), "PV Peak")

    ev.sort(key=lambda e: (e["time:timestamp"], TIE_ORDER.get(e["concept:name"], 50)))
    return ev


def context_episodes(ctx: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Gabungkan record konteks yang berdekatan (per inverter & jenis) menjadi episode."""
    if ctx.empty:
        return ctx.assign(n_records=[])
    gap = pd.Timedelta(minutes=cfg["context"]["merge_gap_min"])
    rows = []
    for (inv, kind), g in ctx.dropna(subset=["inverter"]).groupby(["inverter", "kind"]):
        g = g.sort_values("start")
        cur = None
        for r in g.itertuples():
            if cur is not None and r.start <= cur["end"] + gap:
                cur["end"] = max(cur["end"], r.end)
                cur["n_records"] += 1
                cur["effort_sum"] += r.effort_w
                cur["texts"].append(r.text)
                cur["recorded"] = min(cur["recorded"], r.recorded)
            else:
                if cur is not None:
                    rows.append(cur)
                cur = {"inverter": int(inv), "kind": kind, "start": r.start, "end": r.end,
                       "recorded": r.recorded, "n_records": 1, "effort_sum": r.effort_w,
                       "texts": [r.text]}
        if cur is not None:
            rows.append(cur)
    ep = pd.DataFrame(rows)
    if ep.empty:
        return ep
    ep["effort_mean"] = ep["effort_sum"] / ep["n_records"]
    ep["context_text"] = [
        (t[0][:200] + (f" (+{len(t) - 1} log lain)" if len(t) > 1 else "")) for t in ep["texts"]
    ]
    return ep.drop(columns=["texts", "effort_sum"])


def context_events(ep: pd.DataFrame, cfg: dict) -> list[dict]:
    ev = []
    for r in ep.itertuples():
        case = f"INV{r.inverter}_{r.start.date()}"
        day_end = (r.start.normalize() + pd.Timedelta(days=1) - pd.Timedelta(minutes=1))
        end = min(r.end, day_end)
        base = {"case:concept:name": case, "lifecycle:transition": "complete",
                "inverter": r.inverter, "source": "context", "synthetic": False,
                "context_text": r.context_text, "duration_min": (r.end - r.start).total_seconds() / 60,
                "effort": r.effort_mean}
        if r.kind == "Manual Note":
            ev.append({**base, "concept:name": "Manual Note", "time:timestamp": r.start})
            continue
        ev.append({**base, "concept:name": f"{r.kind} Start", "time:timestamp": r.start})
        ev.append({**base, "concept:name": f"{r.kind} End", "time:timestamp": end})
    return ev


def build_cases(states: pd.DataFrame, ep: pd.DataFrame, ctx_max, cfg: dict) -> pd.DataFrame:
    g = states.groupby(["inverter", "op_date"])
    cases = g["observed"].mean().rename("coverage").reset_index()
    cases["case:concept:name"] = "INV" + cases.inverter.astype(str) + "_" + cases.op_date.astype(str)
    d = pd.to_datetime(cases.op_date)
    cases["weekday"] = d.dt.day_name()
    cases["is_weekend"] = d.dt.dayofweek >= 5
    cases["context_available"] = (cases.op_date <= ctx_max) if ctx_max else False
    for kind, col in [("GPU Job", "has_gpu_job"), ("Compute Job", "has_compute_job")]:
        keys = set()
        if not ep.empty:
            for r in ep[ep.kind == kind].itertuples():
                keys.add(f"INV{r.inverter}_{r.start.date()}")
        cases[col] = cases["case:concept:name"].isin(keys)
    cases["included"] = cases.coverage >= cfg["preprocess"]["coverage_min"]
    cols = ["case:concept:name", "inverter", "op_date", "weekday", "is_weekend",
            "context_available", "has_gpu_job", "has_compute_job", "coverage", "included"]
    return cases[cols]


def write_xes(log: pd.DataFrame, path) -> None:
    import pm4py
    df = log.copy()
    df["time:timestamp"] = pd.to_datetime(df["time:timestamp"], utc=True)
    df = df.astype({c: "string" for c in ["context_text"] if c in df.columns})
    pm4py.write_xes(df, str(path), case_id_key="case:concept:name")


def run(cfg: dict, states: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    LOG.info("[2/9] Event abstraction (rule-based) + event konteks")
    ev: list[dict] = []
    for (inv, day), st in states.groupby(["inverter", "op_date"], sort=True):
        ev.extend(states_to_events(st, f"INV{inv}_{day}", int(inv), cfg))
    ctx = read_context(cfg)
    ep = context_episodes(ctx, cfg)
    if not ep.empty:
        days = set(zip(states.inverter, states.op_date))
        ep = ep[[(r.inverter, r.start.date()) in days for r in ep.itertuples()]]
        ev.extend(context_events(ep, cfg))
    log = pd.DataFrame(ev).sort_values(["case:concept:name", "time:timestamp"], kind="stable")
    cases = build_cases(states, ep, context_max_date(ctx), cfg)
    od = out_dir(cfg)
    log.to_csv(od / "event_log.csv", index=False)
    cases.to_csv(od / "cases.csv", index=False)
    if not ep.empty:
        ep.to_csv(od / "context_episodes.csv", index=False)
    try:
        write_xes(log, od / "event_log.xes")
    except Exception as exc:  # XES opsional, CSV tetap jadi sumber utama
        LOG.warning("  gagal menulis XES: %s", exc)
    LOG.info("  %d event, %d case (%d masuk analisis, coverage >= %.0f%%)", len(log),
             len(cases), cases.included.sum(), 100 * cfg["preprocess"]["coverage_min"])
    return log, cases


def sensor_log(log: pd.DataFrame, cases: pd.DataFrame) -> pd.DataFrame:
    """Event sensor saja untuk case yang masuk analisis (dipakai discovery & conformance)."""
    inc = set(cases.loc[cases.included, "case:concept:name"])
    x = log[(log.source == "sensor") & log["case:concept:name"].isin(inc)].copy()
    x["time:timestamp"] = pd.to_datetime(x["time:timestamp"], utc=True)
    return x
