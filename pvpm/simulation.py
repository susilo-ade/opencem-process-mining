"""Tahap 8-9: evaluasi bot RPA (skenario C) di simulator OpenCEM + re-mining vs SOP PV-first.

Pertanyaan penelitian: apakah bot RPA meningkatkan fitness terhadap SOP PV-first
dibanding operasi as-is?

  as-is : event log nyata dari Fase 1 (data terukur)
  C     : bot tanpa konteks; prediksi beban dari riwayat; planner meminimalkan biaya

Beban dan PV diputar ulang dari data terukur (states_1min); baterai = BatteryLinear;
grid = GridPriced dengan tarif TOU dari config. Setiap hari pukul decision_hour bot
membuat rencana 24 jam memakai riwayat terukur sampai jam itu (tanpa kebocoran data).
Kedua log diabstraksi dengan aturan yang sama dan dicek terhadap SOP PV-first pada
inverter dan hari yang sama, lalu dibandingkan berpasangan (Wilcoxon signed-rank).
"""
from __future__ import annotations

import copy
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .abstraction import sensor_log, states_to_events
from .analysis import RULES, rule_flags
from .common import LOG, out_dir, tou_price
from .preprocess import add_state_flags
from .rpa import Executor, Notifier, RPABot

SOP = "sop_pv_first"


def import_opencem(cfg: dict):
    src = Path(cfg["paths"]["simulator_src"]).resolve()
    if src.exists() and str(src) not in sys.path:
        sys.path.insert(0, str(src))
    try:
        from opencem import clock, interfaces, linear, simulator  # noqa: F401
    except ImportError as exc:
        raise ImportError("Simulator OpenCEM tidak ditemukan. Jalankan: bash scripts/setup_simulator.sh "
                          f"(dicari di {src})") from exc
    return clock, interfaces, linear, simulator


def build_components(ic, lin):
    I = ic  # noqa: N806

    class ReplaySource(I.PowerSource):
        def __init__(self, arr):
            self.arr, self.k = arr, 0

        def step(self, step_ticks, *a, **k):
            v = float(self.arr[min(self.k, len(self.arr) - 1)])
            self.k += 1
            return I.PowerSourceStepResult(voltage_v=0.0, current_a=0.0, power_w=v)

    class ReplayLoad(I.Load):
        def __init__(self, arr):
            self.arr, self.k = arr, 0

        def step(self, step_ticks, *a, **k):
            v = float(self.arr[min(self.k, len(self.arr) - 1)])
            self.k += 1
            return I.LoadStepResult(current_a=v / 230.0, voltage_v=230.0, power_apparent_va=v, power_active_w=v)

    class InverterScheduled(I.Inverter):
        """PV-first + jadwal: pada jam terjadwal, grid melayani sisa beban (baterai ditahan)
        dan/atau mengisi baterai dengan daya grid_charge_w sampai soc_target."""

        def __init__(self, clock, schedule_fn, min_soc, max_soc, soc_target, own_load_w,
                     ec=1.0, ed=1.0, pv_guard_w=20.0):
            self.clock, self.schedule_fn = clock, schedule_fn
            self.min_soc, self.max_soc, self.soc_target = min_soc, max_soc, soc_target
            self.own, self.ec, self.ed = own_load_w, ec, ed
            self.pv_guard_w = pv_guard_w  # pengaman: tidak mengisi dari grid jika PV aktual menyala
            self.split = (0.0, 0.0)  # (pv->baterai W, grid->baterai W) untuk pelabelan sumber charge

        def step(self, step_ticks, inp, *a, **k):
            t = self.clock
            self.clock = self.clock.advance(step_ticks)
            pv = inp.last_power_source_step.power_w
            load = inp.last_load_step.power_active_w + self.own
            soc = inp.last_battery_result.soc
            v = inp.last_battery_result.voltage_v or 51.2
            gc_w, hold = self.schedule_fn(t)
            pv_sur = max(pv - load, 0.0)
            rem = max(load - pv, 0.0)
            if gc_w > 0 or hold:
                g_bat = gc_w if (gc_w > 0 and soc < self.soc_target and pv < self.pv_guard_w) else 0.0
                p_bat = pv_sur if soc < self.max_soc else 0.0
                self.split = (p_bat, g_bat)
                mode = I.BatteryStepMode.CHARGE if (g_bat + p_bat) > 0 else I.BatteryStepMode.IDLE
                cur = (g_bat + p_bat) * self.ec / v
                grid = rem + g_bat
                return I.InverterStepResult(I.BatteryStepInput(mode, cur), I.GridStepInput(grid, grid), pv)
            # PV-first biasa (sama dengan InverterPVFirst)
            if rem <= 0:
                if soc >= self.max_soc:
                    self.split = (0.0, 0.0)
                    return I.InverterStepResult(I.BatteryStepInput(I.BatteryStepMode.IDLE, 0.0),
                                                I.GridStepInput(0.0, 0.0), load)
                self.split = (pv_sur, 0.0)
                return I.InverterStepResult(I.BatteryStepInput(I.BatteryStepMode.CHARGE, pv_sur * self.ec / v),
                                            I.GridStepInput(0.0, 0.0), pv)
            self.split = (0.0, 0.0)
            if soc > self.min_soc:
                return I.InverterStepResult(I.BatteryStepInput(I.BatteryStepMode.DISCHARGE, rem / self.ed / v),
                                            I.GridStepInput(0.0, 0.0), pv)
            return I.InverterStepResult(I.BatteryStepInput(I.BatteryStepMode.IDLE, 0.0),
                                        I.GridStepInput(rem, rem), pv)

    return ReplaySource, ReplayLoad, InverterScheduled


def _fill(arr: pd.Series, ts: pd.Series) -> np.ndarray:
    prof = arr.groupby(ts.dt.hour).median()
    out = arr.copy()
    miss = out.isna()
    out[miss] = ts[miss].dt.hour.map(prof)
    return out.fillna(0).to_numpy(dtype=float)


def simulate(cfg: dict, st_inv: pd.DataFrame, inv: int) -> tuple[pd.DataFrame, list]:
    """Simulasi bot C untuk satu inverter pada periode simulation.start..end."""
    ck, ic, lin, simmod = import_opencem(cfg)
    Clock = ck.Clock  # noqa: N806
    sc, b, bot_cfg = cfg["simulation"], cfg["battery"], cfg["bot"]
    tz = cfg["timezone"]
    s0 = pd.Timestamp(str(sc["start"]), tz=tz)
    s1 = pd.Timestamp(str(sc["end"]), tz=tz) + pd.Timedelta(days=1)
    st_inv = st_inv.sort_values("ts")
    win = st_inv[(st_inv.ts >= s0) & (st_inv.ts < s1)].reset_index(drop=True)
    if win.empty:
        raise ValueError(f"INV{inv}: tidak ada data states di periode simulasi; jalankan preprocessing untuk periode ini")
    step_s = int(sc["step_s"])
    win = win.set_index("ts").resample(f"{step_s}s").mean(numeric_only=True).reset_index()
    pv_arr, load_arr = _fill(win["pv1power"], win["ts"]), _fill(win["outsumw"], win["ts"])
    ts = win["ts"]

    ReplaySource, ReplayLoad, InverterScheduled = build_components(ic, lin)
    clock = Clock.from_seconds(ts.iloc[0].timestamp())
    first_soc = st_inv[st_inv.ts >= s0]["battsoc"].dropna()
    soc0 = float(first_soc.iloc[0]) / 100 if len(first_soc) else 0.9
    battery = lin.BatteryLinear(clock, initial_soc=soc0, capacity_j=b["capacity_kwh"] * 3.6e6,
                                charge_efficiency=b["charge_efficiency"],
                                discharge_efficiency=b["discharge_efficiency"])
    hrs = pd.date_range(s0, s1, freq="1h")
    price = tou_price(cfg, hrs)
    grid = lin.GridPriced(clock, price_schedule=[(t.timestamp(), float(p)) for t, p in zip(hrs, price)])

    plans: list = []
    state = {"plan": None}

    def sched(t):
        p = state["plan"]
        if p is None:
            return 0.0, False
        return p.schedule_at(pd.Timestamp(t.to_seconds(), unit="s", tz="UTC").tz_convert(tz))

    inverter = InverterScheduled(clock, sched, b["min_soc"], b["max_soc"], bot_cfg["soc_target"],
                                 b["inverter_own_load_w"], b["charge_efficiency"], b["discharge_efficiency"],
                                 cfg["abstraction"]["pv_off_w"])
    sim = simmod.Simulator(ReplaySource(pv_arr), battery, ReplayLoad(load_arr), grid, inverter, clock=clock)
    bot = RPABot(cfg, executor=Executor(cfg, "simulator"), notifier=Notifier(cfg), write_log=False)
    dh = int(bot_cfg["decision_hour"])
    n = len(ts)
    rec = {k: np.zeros(n) for k in ["grid_w", "cost", "batt_a", "soc", "pvchg_a", "linechg_a"]}
    t_start = time.time()
    hist = st_inv[["ts", "outsumw", "pv1power", "battsoc", "inverter"]]
    v = 51.2
    for k in range(n):
        t = ts.iloc[k]
        if t.hour == dh and t.minute == 0 and t.second == 0:
            p = bot.plan(inv, t, hist[hist.ts < t], soc_now=battery.soc())
            state["plan"] = p
            plans.append(p)
        r = sim.step(step_s * 10**9)
        bi = r.inverter.next_battery_input
        sign = -1.0 if bi.mode == ic.BatteryStepMode.CHARGE else (1.0 if bi.mode == ic.BatteryStepMode.DISCHARGE else 0.0)
        rec["grid_w"][k] = r.inverter.next_grid_input.power_demand_active_w
        rec["cost"][k] = getattr(r.grid, "cost", 0.0)
        rec["batt_a"][k] = sign * bi.current_a
        rec["soc"][k] = battery.soc() * 100
        rec["pvchg_a"][k], rec["linechg_a"][k] = inverter.split[0] / v, inverter.split[1] / v
    LOG.info("    INV%d bot C: %d langkah dalam %.1f s", inv, n, time.time() - t_start)
    out = pd.DataFrame({
        "ts": ts, "pv1power": pv_arr, "outsumw": load_arr, "linepowerw_a": rec["grid_w"],
        "battcurr": rec["batt_a"], "battsoc": rec["soc"], "cost": rec["cost"],
        "pvchgcurr": rec["pvchg_a"], "linechgcurr": rec["linechg_a"], "battvolt": v,
        "battchgpower": 0.0, "temper1": np.nan, "observed": True, "inverter": inv,
    })
    out["op_date"] = out.ts.dt.date
    return out, plans


def ops_per_case(st: pd.DataFrame, cfg: dict, step_s: int) -> pd.DataFrame:
    """Metrik operasi per hari. `st` sudah berisi flag state dan kolom `cost`."""
    st = st[st.observed.astype(bool)]
    fl = rule_flags(st, cfg)
    k = int(cfg["rules"].get("min_minutes_per_case", 1))
    g = st.groupby("op_date")
    out = pd.DataFrame({
        "cost": g["cost"].sum(),
        "grid_import_kwh": g["linepowerw_a"].sum() * step_s / 3.6e6,
        "grid_import_min": g["grid_on"].sum() * step_s / 60,
        "grid_charge_kwh": g["linechgcurr"].sum() * 51.2 * step_s / 3.6e6,
        "min_soc": g["battsoc"].min(),
    })
    viol = fl.groupby(st["op_date"]).sum() * step_s / 60 >= k
    for r in RULES:
        out[r.split("_")[0]] = viol[r]
    return out


def activity_counts(tab: pd.DataFrame, lg: pd.DataFrame) -> pd.DataFrame:
    """Penjelas perubahan fitness: episode impor grid & deviasi utama per case."""
    t = tab.set_index("case")
    n_start = lg[lg["concept:name"] == "Grid Import Start"].groupby("case:concept:name").size()
    lm = t["log_moves"].fillna("").str.split("; ")
    mm = t["model_moves"].fillna("").str.split("; ")
    return pd.DataFrame({
        "fitness": t["fitness"],
        "grid_import_episodes": n_start.reindex(t.index).fillna(0).astype(int),
        "lm_grid_import_start": lm.map(lambda x: x.count("Grid Import Start")),
        "mm_soc_low": mm.map(lambda x: x.count("SOC Low")),
        "n_log_moves": t["n_log_moves"], "n_model_moves": t["n_model_moves"],
    })


def wilcoxon_rows(paired: pd.DataFrame) -> pd.DataFrame:
    from scipy.stats import wilcoxon
    rows = []
    for inv, g in [*paired.groupby("inverter"), ("all", paired)]:
        g = g.dropna(subset=["fitness_asis", "fitness_C"])
        d = (g.fitness_C - g.fitness_asis).to_numpy()
        nz = d[d != 0]
        row = {"inverter": inv, "n_days": len(g),
               "median_fitness_asis": round(g.fitness_asis.median(), 3),
               "median_fitness_C": round(g.fitness_C.median(), 3),
               "mean_fitness_asis": round(g.fitness_asis.mean(), 3),
               "mean_fitness_C": round(g.fitness_C.mean(), 3),
               "median_diff_C_minus_asis": round(float(np.median(d)), 3) if len(d) else np.nan,
               "n_C_higher": int((d > 0).sum()), "n_equal": int((d == 0).sum()), "n_C_lower": int((d < 0).sum())}
        if len(nz) >= 5:
            two = wilcoxon(g.fitness_C, g.fitness_asis, zero_method="wilcox", alternative="two-sided")
            one = wilcoxon(g.fitness_C, g.fitness_asis, zero_method="wilcox", alternative="greater")
            from scipy.stats import rankdata
            rk = rankdata(np.abs(nz))
            wp, wm = rk[nz > 0].sum(), rk[nz < 0].sum()
            row.update({"W": float(two.statistic), "p_two_sided": float(two.pvalue),
                        "p_C_greater": float(one.pvalue),
                        "rank_biserial_r": round(float((wp - wm) / (wp + wm)), 3)})
        else:
            row.update({"W": np.nan, "p_two_sided": np.nan, "p_C_greater": np.nan, "rank_biserial_r": np.nan})
        rows.append(row)
    return pd.DataFrame(rows)


def _summary(paired: pd.DataFrame, sfx: str) -> dict:
    c = lambda n: f"{n}_{sfx}"  # noqa: E731
    out = {"n_days": len(paired),
           "mean_fitness": round(paired[c("fitness")].mean(), 3),
           "median_fitness": round(paired[c("fitness")].median(), 3),
           "pct_perfect_fit": round(100 * (paired[c("fitness")] >= 0.9999).mean(), 1),
           "grid_import_episodes_per_day": round(paired[c("grid_import_episodes")].mean(), 2),
           "lm_grid_import_start_per_day": round(paired[c("lm_grid_import_start")].mean(), 2),
           "mm_soc_low_per_day": round(paired[c("mm_soc_low")].mean(), 2),
           "cost_per_day": round(paired[c("cost")].mean(), 3),
           "grid_import_kwh_per_day": round(paired[c("grid_import_kwh")].mean(), 3),
           "grid_import_min_per_day": round(paired[c("grid_import_min")].mean(), 1),
           "grid_charge_kwh_per_day": round(paired[c("grid_charge_kwh")].mean(), 3),
           "min_soc": round(paired[c("min_soc")].min(), 1)}
    for r in RULES:
        k = r.split("_")[0]
        out[f"{k}_pct_cases"] = round(100 * paired[c(k)].astype(float).mean(), 1)
    return out


def _run_bot_inverter(cfg: dict, st_inv: pd.DataFrame, inv: int) -> dict:
    """Simulasi bot C + abstraksi + alignment untuk satu inverter (aman di proses terpisah)."""
    from .conformance import check
    cfg = copy.deepcopy(cfg)
    cfg["conformance"]["workers"] = 1   # di dalam worker: tanpa pool bersarang
    step_s = int(cfg["simulation"]["step_s"])
    t0 = time.time()
    sim, plans = simulate(cfg, st_inv, inv)
    st = add_state_flags(sim, cfg)
    ev = []
    for day, g in st.groupby("op_date"):
        ev += states_to_events(g, f"C_INV{inv}_{day}", inv, cfg)
    lg = pd.DataFrame(ev)
    tab, _ = check(lg, SOP, cfg)
    return {"inverter": inv, "states": st, "plans": plans, "log": lg, "tab": tab,
            "ops": ops_per_case(st, cfg, step_s), "forecast": forecast_eval(plans, st_inv, inv),
            "seconds": round(time.time() - t0, 1)}


def run(cfg: dict, states: pd.DataFrame) -> pd.DataFrame:
    from concurrent.futures import ProcessPoolExecutor
    from .conformance import check, deviations_by_activity
    from .pmtools import resolve_workers
    LOG.info("[8/9] Simulasi bot C di simulator OpenCEM (+ [9/9] re-mining vs SOP PV-first, banding as-is)")
    import_opencem(cfg)  # gagal cepat jika simulator belum terpasang
    sc = cfg["simulation"]
    od = out_dir(cfg, "simulation")
    invs = [int(i) for i in sc.get("inverters", [sc.get("inverter", 1)])]
    step_s = int(sc["step_s"])
    tz = cfg["timezone"]
    t0 = time.time()

    # --- bot C per inverter -----------------------------------------------------------
    parts = {i: states[states.inverter == i].copy() for i in invs}
    n = min(len(invs), resolve_workers(cfg["conformance"]["workers"])) if sc.get("parallel", True) else 1
    if n > 1:
        LOG.info("  %d inverter disimulasikan paralel (%d proses)", len(invs), n)
        with ProcessPoolExecutor(max_workers=n) as ex:
            res = list(ex.map(_run_bot_inverter, [cfg] * len(invs), [parts[i] for i in invs], invs))
    else:
        res = [_run_bot_inverter(cfg, parts[i], i) for i in invs]

    # --- as-is: event log nyata, hari & inverter yang sama -------------------------------
    od0 = out_dir(cfg)
    log = pd.read_csv(od0 / "event_log.csv")
    cases = pd.read_csv(od0 / "cases.csv")
    cases["op_date"] = pd.to_datetime(cases.op_date).dt.date
    d0 = pd.Timestamp(str(sc["start"])).date() + pd.Timedelta(days=int(sc.get("warmup_days", 1)))
    d1 = pd.Timestamp(str(sc["end"])).date()
    sel = cases[cases.included & cases.inverter.isin(invs) & (cases.op_date >= d0) & (cases.op_date <= d1)]
    if sel.empty:
        raise ValueError("tidak ada case as-is (included) di periode simulasi; jalankan abstraction untuk periode ini")
    asis_log = sensor_log(log, cases)
    asis_log = asis_log[asis_log["case:concept:name"].isin(sel["case:concept:name"])]
    LOG.info("  alignment as-is: %d case", sel.shape[0])
    asis_tab, _ = check(asis_log, SOP, cfg)
    asis_cnt = activity_counts(asis_tab, asis_log)
    asis_cnt.index = pd.MultiIndex.from_frame(
        sel.set_index("case:concept:name").loc[asis_cnt.index, ["inverter", "op_date"]])

    st_asis = states[states.inverter.isin(invs)].copy()
    st_asis = st_asis[st_asis.observed.astype(bool)]
    st_asis["cost"] = (st_asis["linepowerw_a"].clip(lower=0) * 60 / 3.6e6
                       * tou_price(cfg, pd.DatetimeIndex(st_asis.ts)))
    asis_ops = pd.concat({i: ops_per_case(g, cfg, 60) for i, g in st_asis.groupby("inverter")},
                         names=["inverter", "op_date"])

    # --- gabung berpasangan ---------------------------------------------------------------
    c_cnt, c_ops, plans, c_logs, c_tabs = [], [], [], [], []
    for r in res:
        cnt = activity_counts(r["tab"], r["log"])
        cnt.index = pd.MultiIndex.from_tuples(
            [(r["inverter"], pd.Timestamp(c.split("_")[-1]).date()) for c in cnt.index],
            names=["inverter", "op_date"])
        c_cnt.append(cnt)
        c_ops.append(pd.concat({r["inverter"]: r["ops"]}, names=["inverter", "op_date"]))
        c_logs.append(r["log"])
        c_tabs.append(r["tab"].assign(inverter=r["inverter"]))
        r["states"].to_pickle(od / f"states_C_INV{r['inverter']}.pkl")
        plans += [{"inverter": p.inverter, "decision_time": p.decision_time,
                   "windows": " | ".join(p.windows()) or "-",
                   "deficit_kwh": round(p.expected_deficit_kwh, 2),
                   "grid_charge_kwh": round(p.planned_grid_charge_kwh, 2),
                   "fallback": p.fallback, "reason": p.reason} for p in r["plans"]]
        LOG.info("  INV%d selesai (%.1f s)", r["inverter"], r["seconds"])
    asis = asis_cnt.join(asis_ops, how="left").add_suffix("_asis")
    botc = pd.concat(c_cnt).join(pd.concat(c_ops), how="left").add_suffix("_C")
    paired = asis.join(botc, how="inner").reset_index().sort_values(["inverter", "op_date"])
    paired.insert(2, "fitness_diff", (paired.fitness_C - paired.fitness_asis).round(4))
    paired.to_csv(od / "fitness_paired_per_case.csv", index=False)

    pd.DataFrame(plans).to_csv(od / "plans_C.csv", index=False)
    pd.concat(c_logs).to_csv(od / "event_log_C.csv", index=False)
    ctab = pd.concat(c_tabs)
    ctab.to_csv(od / "conformance_sop_pv_first_C.csv", index=False)
    deviations_by_activity(ctab).to_csv(od / "conformance_deviations_sop_pv_first_C.csv", index=False)
    atab = asis_tab.assign(inverter=asis_tab.case.str.extract(r"INV(\d+)_", expand=False).astype(int))
    atab.to_csv(od / "conformance_sop_pv_first_asis.csv", index=False)
    deviations_by_activity(atab).to_csv(od / "conformance_deviations_sop_pv_first_asis.csv", index=False)

    # --- ringkasan & uji -------------------------------------------------------------------
    rows = []
    for inv, g in [*paired.groupby("inverter"), ("all", paired)]:
        for sfx, name in [("asis", "as-is"), ("C", "bot C")]:
            row = {"inverter": inv, "log": name, **_summary(g, sfx)}
            if sfx == "C":
                fc = [r["forecast"] for r in res if inv == "all" or r["inverter"] == inv]
                if len(fc) == 1:
                    row.update(fc[0])
            rows.append(row)
    comp = pd.DataFrame(rows)
    comp.to_csv(od / "comparison_asis_vs_C.csv", index=False)
    wil = wilcoxon_rows(paired)
    wil.to_csv(od / "wilcoxon_pv_first.csv", index=False)
    LOG.info("  total evaluasi %.1f s\n%s\n\n%s", time.time() - t0,
             comp.set_index(["inverter", "log"]).T.to_string(), wil.T.to_string())
    return comp


def forecast_eval(plans: list, states: pd.DataFrame, inv: int) -> dict:
    act = states[states.inverter == inv].set_index("ts")["outsumw"].resample("1h").mean()
    err = []
    for p in plans:
        if p.fallback or not p.load_fc_w:
            continue
        idx = pd.DatetimeIndex(pd.to_datetime(p.hours))
        a = act.reindex(idx).to_numpy()
        f = np.asarray(p.load_fc_w)
        ok = ~np.isnan(a)
        err.append(f[ok] - a[ok])
    if not err:
        return {}
    e = np.concatenate(err)
    return {"load_fc_mae_w": round(float(np.mean(np.abs(e))), 1),
            "load_fc_rmse_w": round(float(np.sqrt(np.mean(e ** 2))), 1),
            "n_plans": len(plans), "n_fallback": sum(p.fallback for p in plans)}


