"""Tahap 7: bot RPA penjadwal pengisian grid (skenario C, tanpa konteks).

Tujuan bot adalah biaya listrik minimum. Kepatuhan terhadap SOP PV-first TIDAK dijadikan
batasan, tetapi diukur sebagai hasil (re-mining di tahap simulasi).

Alur satu kali jalan (default pukul 16:00 waktu lokal):
  1. LoadForecaster  : prediksi beban per jam (profil median hari kerja/akhir pekan x jam)
     PVForecaster    : prediksi PV per jam (persistence 7 hari)
  2. Planner         : tentukan jam & daya pengisian dari grid (aturan atau LP)
  3. Executor        : dry_run (JSON) | simulator | modbus
  4. Logger          : event "Schedule Set" ke output/rpa/bot_event_log.csv
  5. Fallback        : jika gagal -> tanpa jadwal grid (inverter berperilaku PV-first)
                       + notifikasi operator
"""
from __future__ import annotations

import json
import traceback
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .common import LOG, out_dir, tou_price


# ---------------------------------------------------------------------------
# 1. Prediksi
# ---------------------------------------------------------------------------
def hourly(states_inv: pd.DataFrame, col: str) -> pd.Series:
    s = states_inv.set_index("ts")[col]
    return s.resample("1h").mean()


class LoadForecaster:
    """Beban per jam = median profil (hari kerja/akhir pekan x jam) dari riwayat."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.profile = None
        self.fallback_w = 0.0

    def fit(self, hist: pd.DataFrame, t0: pd.Timestamp):
        days = self.cfg["bot"]["history_days"]
        h = hourly(hist[(hist.ts < t0) & (hist.ts >= t0 - pd.Timedelta(days=days))], "outsumw").dropna()
        if len(h) < 48:
            raise ValueError("riwayat beban terlalu sedikit untuk prediksi")
        df = pd.DataFrame({"load": h})
        df["wk"] = df.index.dayofweek >= 5
        df["hour"] = df.index.hour
        self.profile = df.groupby(["wk", "hour"])["load"].median()
        self.fallback_w = float(df["load"].median())
        return self

    def _base(self, t: pd.Timestamp) -> float:
        return float(self.profile.get((t.dayofweek >= 5, t.hour), self.fallback_w))

    def predict(self, hours: pd.DatetimeIndex) -> np.ndarray:
        return np.maximum(np.array([self._base(t) for t in hours]), 0)


class PVForecaster:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.profile = None

    def fit(self, hist: pd.DataFrame, t0: pd.Timestamp):
        days = self.cfg["bot"]["pv_history_days"]
        h = hourly(hist[(hist.ts < t0) & (hist.ts >= t0 - pd.Timedelta(days=days))], "pv1power").dropna()
        self.profile = h.groupby(h.index.hour).mean() if len(h) else pd.Series(dtype=float)
        return self

    def predict(self, hours: pd.DatetimeIndex) -> np.ndarray:
        return np.array([float(self.profile.get(t.hour, 0.0)) for t in hours])


# ---------------------------------------------------------------------------
# 2. Perencana
# ---------------------------------------------------------------------------
@dataclass
class Plan:
    inverter: int
    decision_time: str
    hours: list = field(default_factory=list)
    load_fc_w: list = field(default_factory=list)
    pv_fc_w: list = field(default_factory=list)
    price: list = field(default_factory=list)
    grid_charge_w: list = field(default_factory=list)
    hold_battery: list = field(default_factory=list)
    soc_start: float = 0.0
    soc_target: float = 0.95
    expected_deficit_kwh: float = 0.0
    planned_grid_charge_kwh: float = 0.0
    planner: str = "rule"
    fallback: bool = False
    reason: str = ""

    def schedule_at(self, t: pd.Timestamp) -> tuple[float, bool]:
        """(daya pengisian grid W, tahan baterai?) untuk waktu t."""
        if not self.hours:
            return 0.0, False
        k = int((t - pd.Timestamp(self.hours[0])).total_seconds() // 3600)
        if 0 <= k < len(self.hours):
            return float(self.grid_charge_w[k]), bool(self.hold_battery[k])
        return 0.0, False

    def windows(self) -> list[str]:
        out, cur = [], None
        for h, w in zip(self.hours, self.grid_charge_w):
            if w > 0 and cur is None:
                cur = [h, h, w]
            elif w > 0:
                cur[1] = h
            elif cur is not None:
                out.append(cur)
                cur = None
        if cur is not None:
            out.append(cur)
        return [f"{pd.Timestamp(a):%m-%d %H:00}-{pd.Timestamp(b) + pd.Timedelta(hours=1):%H:00} @{w:.0f} W"
                for a, b, w in out]


def _battery_walk(e0, pv, load, gc, cfg):
    """Simulasi energi baterai per jam (kWh) dengan PV-first + pengisian grid gc (W).
    Mengembalikan defisit (kWh beban yang harus dari grid) per jam dan energi per jam."""
    b = cfg["battery"]
    cap = b["capacity_kwh"]
    emin, emax = cap * b["min_soc"], cap * b["max_soc"]
    ec, ed = b["charge_efficiency"], b["discharge_efficiency"]
    own = b["inverter_own_load_w"]
    e = e0
    deficit, energy = np.zeros(len(pv)), np.zeros(len(pv))
    for t in range(len(pv)):
        net = (pv[t] - load[t] - own) / 1000.0
        if gc[t] > 0:
            add = min(gc[t] / 1000.0 * ec + max(net, 0) * ec, emax - e)
            e += max(add, 0)
            deficit[t] = max(-net, 0)
        elif net >= 0:
            e = min(e + net * ec, emax)
        else:
            need = -net / ed
            take = min(need, max(e - emin, 0))
            e -= take
            deficit[t] = (need - take) * ed
        energy[t] = e
    return deficit, energy


def plan_rule(pv, load, price, e0, cfg) -> tuple[np.ndarray, np.ndarray, float, str]:
    b, bot = cfg["battery"], cfg["bot"]
    cap = b["capacity_kwh"]
    gc = np.zeros(len(pv))
    deficit, _ = _battery_walk(e0, pv, load, gc, cfg)
    total_def = float(deficit.sum())
    if total_def <= 1e-6:
        return gc, gc > 0, total_def, "tidak ada defisit: baterai + PV cukup, tidak perlu grid"
    first = int(np.argmax(deficit > 0))
    def_price = float(np.average(price[deficit > 0], weights=deficit[deficit > 0]))
    loss = b["charge_efficiency"] * b["discharge_efficiency"]
    pv_on = cfg["abstraction"]["pv_on_w"]
    cand = [t for t in range(len(pv)) if pv[t] < pv_on and price[t] / loss < def_price]
    # pengisian hanya berguna sebelum/selama jam defisit; urutkan termurah lalu terawal
    cand = sorted([t for t in cand if t <= max(first, np.flatnonzero(deficit > 0)[-1])],
                  key=lambda t: (price[t], t))
    need = total_def * (1 + bot["safety_margin"]) / b["discharge_efficiency"]
    room = cap * (bot["soc_target"] - b["min_soc"])
    need = min(need, room)
    per_h = b["max_grid_charge_w"] / 1000.0 * b["charge_efficiency"]
    for t in cand:
        if need <= 0:
            break
        take = min(per_h, need)
        gc[t] = take / b["charge_efficiency"] * 1000.0
        need -= take
    if not gc.any():
        return gc, gc > 0, total_def, (f"defisit {total_def:.2f} kWh, tetapi tidak ada jam yang lebih murah "
                                       f"dari jam defisit (harga {def_price:.2f}); tetap PV-first")
    return gc, gc > 0, total_def, (f"defisit {total_def:.2f} kWh mulai jam ke-{first}; isi dari grid "
                                   f"pada {int((gc > 0).sum())} jam termurah")


def plan_lp(pv, load, price, e0, cfg) -> tuple[np.ndarray, np.ndarray, float, str]:
    """LP sesuai persamaan (3) paper OpenCEM, per jam, dengan nilai energi akhir."""
    from scipy.optimize import linprog
    b = cfg["battery"]
    T = len(pv)
    cap = b["capacity_kwh"]
    ec, ed = b["charge_efficiency"], b["discharge_efficiency"]
    L = (np.asarray(load) + b["inverter_own_load_w"]) / 1000.0
    P = np.asarray(pv) / 1000.0
    # variabel per t: gl, gb, pb, pl, bl, cu  (kWh dalam jam itu) lalu E_1..E_T
    nv = 6 * T + T
    idx = lambda k, t: 6 * t + k  # noqa: E731
    eidx = lambda t: 6 * T + t  # noqa: E731
    c = np.zeros(nv)
    for t in range(T):
        c[idx(0, t)] = price[t]
        c[idx(1, t)] = price[t]
        c[idx(5, t)] = 1e-4
    # sisa energi di akhir horizon dinilai dengan harga rata-rata (dipakai hari berikutnya)
    vterm = float(np.mean(price)) * ec * ed
    c[eidx(T - 1)] = -vterm
    Aeq, beq = [], []
    for t in range(T):
        r = np.zeros(nv); r[idx(3, t)] = 1; r[idx(4, t)] = 1; r[idx(0, t)] = 1
        Aeq.append(r); beq.append(L[t])
        r = np.zeros(nv); r[idx(3, t)] = 1; r[idx(2, t)] = 1; r[idx(5, t)] = 1
        Aeq.append(r); beq.append(P[t])
        r = np.zeros(nv); r[eidx(t)] = 1; r[idx(2, t)] = -ec; r[idx(1, t)] = -ec; r[idx(4, t)] = 1 / ed
        if t > 0:
            r[eidx(t - 1)] = -1
        Aeq.append(r); beq.append(e0 if t == 0 else 0.0)
    bounds = []
    pv_on_kw = cfg["abstraction"]["pv_on_w"] / 1000.0
    for t in range(T):
        # R1 (juga berlaku di SOP PV-first): tidak mengisi baterai dari grid saat PV aktif
        gb_max = 0.0 if P[t] >= pv_on_kw else b["max_grid_charge_w"] / 1000.0
        bounds += [(0, None), (0, gb_max), (0, None), (0, None), (0, None), (0, None)]
    bounds += [(cap * b["min_soc"], cap * b["max_soc"])] * T
    res = linprog(c, A_eq=np.array(Aeq), b_eq=np.array(beq), bounds=bounds, method="highs")
    if not res.success:
        raise RuntimeError(f"LP gagal: {res.message}")
    x = res.x
    gb = np.array([x[idx(1, t)] for t in range(T)]) * 1000.0
    gl = np.array([x[idx(0, t)] for t in range(T)])
    bl = np.array([x[idx(4, t)] for t in range(T)])
    gb[gb < 1.0] = 0.0
    # tahan baterai hanya jika LP sengaja memakai grid murah untuk beban (bukan karena baterai habis)
    hold = (gl > 1e-3) & (bl < 1e-3) & (P < L) & (np.asarray(price) < float(np.mean(price)))
    deficit, _ = _battery_walk(e0, pv, load, np.zeros(T), cfg)
    return gb, hold, float(deficit.sum()), f"LP: biaya optimum {res.fun:.3f}, grid->baterai {gb.sum() / 1000:.2f} kWh"


# ---------------------------------------------------------------------------
# 3-4. Eksekusi, pencatatan, notifikasi
# ---------------------------------------------------------------------------
class Notifier:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        n = cfg["bot"]["notify"]
        self.path = Path(n["log_file"])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.webhook = n.get("webhook_url") or ""

    def send(self, msg: str):
        line = f"{pd.Timestamp.now(tz=self.cfg['timezone']):%Y-%m-%d %H:%M:%S} | {msg}"
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        LOG.warning("NOTIFIKASI: %s", msg)
        if self.webhook:
            try:
                req = urllib.request.Request(self.webhook, data=json.dumps({"text": line}).encode(),
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=10)
            except Exception as exc:
                LOG.warning("webhook gagal: %s", exc)


class Executor:
    """dry_run: tulis JSON. simulator: tidak melakukan apa-apa (rencana dibaca simulator).
    modbus: tulis jendela pengisian ke inverter (butuh peta register di config)."""

    def __init__(self, cfg: dict, mode: str | None = None):
        self.cfg = cfg
        self.mode = mode or cfg["bot"]["executor"]

    def apply(self, plan: Plan) -> str:
        d = out_dir(self.cfg, "rpa", "schedules")
        p = d / f"INV{plan.inverter}_{pd.Timestamp(plan.decision_time):%Y-%m-%d_%H%M}.json"
        with open(p, "w", encoding="utf-8") as f:
            json.dump(asdict(plan), f, indent=1, default=str)
        if self.mode in ("dry_run", "simulator"):
            return str(p)
        if self.mode == "modbus":
            return self._modbus(plan)
        raise ValueError(f"executor tidak dikenal: {self.mode}")

    def _modbus(self, plan: Plan) -> str:
        m = self.cfg["bot"]["modbus"]
        regs = m.get("registers") or {}
        need = ["charge_start_hour", "charge_end_hour", "grid_charge_current_a"]
        if not all(k in regs and regs[k] for k in need):
            raise RuntimeError("peta register Modbus belum diisi di config.yaml (bot.modbus.registers)")
        try:
            from pymodbus.client import ModbusSerialClient
        except ImportError as exc:
            raise RuntimeError("pymodbus belum terpasang: pip install pymodbus") from exc
        win = [i for i, w in enumerate(plan.grid_charge_w) if w > 0]
        start_h = pd.Timestamp(plan.hours[win[0]]).hour if win else 0
        end_h = (pd.Timestamp(plan.hours[win[-1]]).hour + 1) % 24 if win else 0
        amps = int(round(max(plan.grid_charge_w) / 51.2)) if win else 0
        cli = ModbusSerialClient(port=m["port"], baudrate=m["baudrate"])
        if not cli.connect():
            raise RuntimeError(f"tidak bisa terhubung ke {m['port']}")
        try:
            for key, val in [("charge_start_hour", start_h), ("charge_end_hour", end_h),
                             ("grid_charge_current_a", amps)]:
                cli.write_register(regs[key], val, slave=m["unit_id"])
        finally:
            cli.close()
        return f"modbus: jendela {start_h:02d}-{end_h:02d}, {amps} A"


def log_event(cfg: dict, plan: Plan, result: str) -> None:
    p = out_dir(cfg, "rpa") / "bot_event_log.csv"
    t = pd.Timestamp(plan.decision_time)
    row = pd.DataFrame([{
        "case:concept:name": f"INV{plan.inverter}_{t.date()}",
        "concept:name": "Schedule Set (fallback)" if plan.fallback else "Schedule Set",
        "time:timestamp": t, "inverter": plan.inverter, "source": "rpa_bot",
        "windows": " | ".join(plan.windows()) or "-", "soc_start": round(plan.soc_start, 3),
        "soc_target": plan.soc_target, "expected_deficit_kwh": round(plan.expected_deficit_kwh, 3),
        "planned_grid_charge_kwh": round(plan.planned_grid_charge_kwh, 3),
        "planner": plan.planner, "reason": plan.reason,
        "executor_result": result,
    }])
    row.to_csv(p, mode="a", header=not p.exists(), index=False)


# ---------------------------------------------------------------------------
# Bot
# ---------------------------------------------------------------------------
class RPABot:
    def __init__(self, cfg: dict, executor: Executor | None = None,
                 notifier: Notifier | None = None, write_log: bool = True):
        self.cfg = cfg
        self.exe = executor or Executor(cfg)
        self.notify = notifier or Notifier(cfg)
        self.write_log = write_log

    def plan(self, inverter: int, t0: pd.Timestamp, hist: pd.DataFrame, soc_now: float | None = None,
             planner: str | None = None) -> Plan:
        cfg, bot = self.cfg, self.cfg["bot"]
        planner = planner or bot["planner"]
        hours = pd.date_range(t0.floor("h"), periods=bot["horizon_h"], freq="1h")
        h_inv = hist[hist.inverter == inverter] if "inverter" in hist else hist
        if soc_now is None:
            last = h_inv[h_inv.ts <= t0]["battsoc"].dropna()
            soc_now = float(last.iloc[-1]) / 100 if len(last) else bot["soc_target"]
        cap = cfg["battery"]["capacity_kwh"]
        price = tou_price(cfg, hours)
        try:
            load = LoadForecaster(cfg).fit(h_inv, t0).predict(hours)
            pv = PVForecaster(cfg).fit(h_inv, t0).predict(hours)
            fn = plan_lp if planner == "lp" else plan_rule
            gc, hold, deficit, reason = fn(pv, load, price, soc_now * cap, cfg)
            p = Plan(inverter, str(t0), [str(h) for h in hours], load.round(1).tolist(), pv.round(1).tolist(),
                     price.round(4).tolist(), gc.round(1).tolist(), [bool(x) for x in hold], soc_now,
                     bot["soc_target"], deficit, float(gc.sum() / 1000.0), planner, False, reason)
        except Exception as exc:
            p = self.fallback_plan(inverter, t0, hours, price, soc_now, exc)
        return p

    def fallback_plan(self, inverter, t0, hours, price, soc_now, exc) -> Plan:
        """Tanpa jadwal grid: inverter kembali ke perilaku PV-first."""
        bot = self.cfg["bot"]
        gc = np.zeros(len(hours))
        self.notify.send(f"INV{inverter} {t0}: bot tidak memasang jadwal grid (PV-first) karena: {exc}")
        LOG.debug("%s", traceback.format_exc())
        return Plan(inverter, str(t0), [str(h) for h in hours], [], [], price.round(4).tolist(),
                    gc.tolist(), [False] * len(hours), soc_now, bot["soc_target"], 0.0,
                    0.0, "fallback", True, f"fallback (PV-first): {exc}")

    def run(self, inverter: int, t0: pd.Timestamp, hist: pd.DataFrame, **kw) -> Plan:
        p = self.plan(inverter, t0, hist, **kw)
        try:
            result = self.exe.apply(p)
        except Exception as exc:
            result = f"GAGAL: {exc}"
            self.notify.send(f"INV{inverter} {t0}: eksekusi jadwal gagal: {exc}")
        if self.write_log:
            log_event(self.cfg, p, result)
        return p
