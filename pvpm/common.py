"""Utilitas bersama: konfigurasi, logging, path, dan pembacaan data OpenCEM."""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

LOG = logging.getLogger("pvpm")

MEAS_COLS = [
    "read_ts", "inverter", "battvolt", "battcurr", "battsoc", "battchgpower",
    "linechgcurr", "pvchgcurr", "pv1power", "outsumw", "linepowerw_a", "temper1",
]


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )


def load_config(path: str | os.PathLike) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["_config_path"] = str(Path(path).resolve())
    return cfg


def out_dir(cfg: dict, *parts: str) -> Path:
    p = Path(cfg["paths"]["output_dir"], *parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def local_day_bounds(cfg: dict, start: str | None = None, end: str | None = None):
    tz = cfg["timezone"]
    s = pd.Timestamp(start or str(cfg["period"]["start"]), tz=tz)
    e = pd.Timestamp(end or str(cfg["period"]["end"]), tz=tz) + pd.Timedelta(days=1)
    return s, e


# ---------------------------------------------------------------------------
# Measurements
# ---------------------------------------------------------------------------
def _partitions_for_range(folder: Path, s_utc: pd.Timestamp, e_utc: pd.Timestamp) -> list[Path]:
    """Pilih file YYYY-MM-a/b.csv yang beririsan dengan rentang waktu (UTC)."""
    files = []
    for f in sorted(folder.glob("*.csv")):
        m = re.match(r"(\d{4})-(\d{2})(?:-([ab]))?$", f.stem)
        if not m:
            files.append(f)
            continue
        y, mo, half = int(m.group(1)), int(m.group(2)), m.group(3)
        first = pd.Timestamp(year=y, month=mo, day=1, tz="UTC")
        last = first + pd.offsets.MonthEnd(0) + pd.Timedelta(days=1)
        if half == "a":
            last = first + pd.Timedelta(days=15)
        elif half == "b":
            first = first + pd.Timedelta(days=15)
        if first <= e_utc and last >= s_utc:
            files.append(f)
    return files


def fix_battcurr(x: pd.Series) -> pd.Series:
    """battcurr disimpan sebagai int16 x 0.1; nilai >= 3276.8 adalah bilangan negatif
    yang terbaca sebagai unsigned (mis. 6553.5 = -0.1). Negatif = charge."""
    x = pd.to_numeric(x, errors="coerce")
    return x.where(x < 3276.8, x - 6553.6)


def _read_csv_fast(f: Path) -> pd.DataFrame:
    """Baca kolom yang dipakai saja; pyarrow (multithread) jika terpasang."""
    with open(f, encoding="utf-8") as fh:
        header = fh.readline().strip().split(",")
    cols = [c for c in MEAS_COLS if c in header]
    import importlib.util
    if importlib.util.find_spec("pyarrow") is not None:
        df = pd.read_csv(f, usecols=cols, engine="pyarrow")
    else:
        df = pd.read_csv(f, usecols=cols, low_memory=False)
    for c in cols:
        if c != "read_ts":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def read_measurements(cfg: dict, start: str | None = None, end: str | None = None) -> pd.DataFrame:
    s, e = local_day_bounds(cfg, start, end)
    folder = Path(cfg["paths"]["data_dir"], "measurements")
    files = _partitions_for_range(folder, s.tz_convert("UTC") - pd.Timedelta(days=1),
                                  e.tz_convert("UTC") + pd.Timedelta(days=1))
    if not files:
        raise FileNotFoundError(f"Tidak ada file measurement untuk {s.date()}..{e.date()} di {folder}")
    frames = []
    for f in files:
        LOG.info("  membaca %s", f.name)
        frames.append(_read_csv_fast(f))
    df = pd.concat(frames, ignore_index=True)
    for c in MEAS_COLS:
        if c not in df.columns:
            df[c] = np.nan
        elif c != "read_ts":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df["battcurr"] = fix_battcurr(df["battcurr"])
    df["ts"] = pd.to_datetime(df["read_ts"], unit="s", utc=True).dt.tz_convert(cfg["timezone"])
    df = df[(df.ts >= s) & (df.ts < e) & df.inverter.isin(cfg["inverters"])]
    df = df.drop_duplicates(["inverter", "read_ts"]).sort_values(["inverter", "ts"])
    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------
_RE_INV = re.compile(r'"inverter"\s*:\s*(\d+)')
_RE_SRC = re.compile(r'"source"\s*:\s*"([^"]+)"')


def _parse_value(v: str) -> dict:
    try:
        j = json.loads(v)
        if isinstance(j, dict):
            return j
    except Exception:
        pass
    out = {"textual_description": str(v)}
    m = _RE_INV.search(str(v))
    if m:
        out["inverter"] = int(m.group(1))
    m = _RE_SRC.search(str(v))
    if m:
        out["source"] = m.group(1)
    return out


def read_context(cfg: dict) -> pd.DataFrame:
    """Baca semua partisi konteks, buang duplikat (file bulanan = gabungan a+b)."""
    folder = Path(cfg["paths"]["data_dir"], "context")
    files = sorted(folder.glob("*.csv"))
    if not files:
        LOG.warning("Folder konteks kosong: %s", folder)
        return pd.DataFrame(columns=["id", "recorded", "start", "end", "inverter", "source",
                                     "task_type", "effort", "text", "kind"])
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True).drop_duplicates("id")
    parsed = df["value"].map(_parse_value)
    tz = cfg["timezone"]
    ccfg = cfg["context"]
    out = pd.DataFrame({
        "id": df["id"].values,
        "recorded": pd.to_datetime(df["recorded"], unit="s", utc=True).dt.tz_convert(tz).values,
        "start": pd.to_datetime(df["start"], unit="s", utc=True).dt.tz_convert(tz).values,
        "end": pd.to_datetime(df["end"], unit="s", utc=True).dt.tz_convert(tz).values,
        "inverter": [p.get("inverter") for p in parsed],
        "source": [p.get("source", "unknown") for p in parsed],
        "task_type": [str(p.get("task_type", "")) for p in parsed],
        "effort": [str(p.get(ccfg["effort_field"], "")).lower() for p in parsed],
        "text": [str(p.get("textual_description", "")) for p in parsed],
    })
    for c in ["recorded", "start", "end"]:
        out[c] = pd.to_datetime(out[c], utc=True).dt.tz_convert(tz)
    out["inverter"] = pd.to_numeric(out["inverter"], errors="coerce")
    kw = [k.lower() for k in ccfg["gpu_keywords"]]

    def kind(row) -> str:
        src = str(row.source).lower()
        if "manual" in src:
            return "Manual Note"
        blob = f"{row.task_type} {row.text}".lower()
        return "GPU Job" if any(k in blob for k in kw) else "Compute Job"

    out["kind"] = out.apply(kind, axis=1)
    out["effort_w"] = out["effort"].map(ccfg["effort_weights"]).fillna(0.6)
    return out.sort_values("start").reset_index(drop=True)


def context_max_date(ctx: pd.DataFrame):
    if ctx.empty:
        return None
    return ctx["end"].max().date()


def tou_price(cfg: dict, ts: pd.DatetimeIndex) -> np.ndarray:
    """Harga per kWh untuk tiap timestamp lokal sesuai konfigurasi tarif."""
    t = cfg["tariff"]
    hours = ts.hour
    base = t["flat_price_per_kwh"]
    r = t["ratios"]
    price = np.full(len(ts), base * r["flat"], dtype=float)
    price[np.isin(hours, t["peak_hours"])] = base * r["peak"]
    price[np.isin(hours, t["valley_hours"])] = base * r["valley"]
    cp = t.get("critical_peak", {})
    if cp.get("enabled"):
        m = np.isin(ts.month, cp["months"]) & np.isin(hours, cp["hours"])
        price[m] = base * r["peak"] * (1 + cp["uplift"])
    return price
