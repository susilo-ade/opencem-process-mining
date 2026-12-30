#!/usr/bin/env python3
"""Bot RPA harian (skenario C, tanpa konteks): buat & terapkan jadwal pengisian grid
untuk 24 jam ke depan.

Operasi nyata (cron, waktu lokal Shenzhen):
  0 16 * * *  cd /path/pv-pm-rpa && python bot_daily.py --inverter 1 --executor modbus

Uji ulang pada data historis (tanpa menyentuh inverter):
  python bot_daily.py --inverter 1 --at "2025-12-10 16:00"            # dry_run
  python bot_daily.py --inverter 1 --at "2025-12-10 16:00" --planner lp
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import warnings

sys._pm4py_welcome_shown = True  # matikan banner PM4Py
os.environ.setdefault("PM4PY_SHOW_PROGRESS_BAR", "False")
warnings.filterwarnings("ignore", category=UserWarning, module="pm4py")

import pandas as pd  # noqa: E402

from pvpm.common import load_config, out_dir, setup_logging  # noqa: E402
from pvpm.preprocess import load_states  # noqa: E402
from pvpm.rpa import Executor, RPABot  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--inverter", type=int, default=1)
    ap.add_argument("--at", help="waktu keputusan lokal 'YYYY-MM-DD HH:MM' (default: sekarang)")
    ap.add_argument("--executor", choices=["dry_run", "modbus"], help="override bot.executor")
    ap.add_argument("--planner", choices=["rule", "lp"], help="override bot.planner")
    ap.add_argument("--soc", type=float, help="SOC sekarang (0-1); default: SOC terukur terakhir")
    ap.add_argument("--output", help="folder output pipeline (override paths.output_dir)")
    ap.add_argument("--log-level", default="INFO")
    a = ap.parse_args(argv)

    setup_logging(a.log_level)
    cfg = load_config(a.config)
    if a.output:
        cfg["paths"]["output_dir"] = a.output
        cfg["bot"]["notify"]["log_file"] = os.path.join(a.output, "rpa", "notifications.log")
    tz = cfg["timezone"]
    t0 = pd.Timestamp(a.at, tz=tz) if a.at else pd.Timestamp.now(tz=tz).floor("h")
    try:
        hist = load_states(cfg)
    except FileNotFoundError:
        ap.error("states_1min belum ada. Jalankan dulu: python run_pipeline.py --stages preprocess,abstraction")
    bot = RPABot(cfg, executor=Executor(cfg, a.executor))
    plan = bot.run(a.inverter, t0, hist[hist.ts <= t0], soc_now=a.soc, planner=a.planner)

    print(json.dumps({
        "inverter": plan.inverter, "decision_time": plan.decision_time,
        "soc_start": round(plan.soc_start, 3), "expected_deficit_kwh": round(plan.expected_deficit_kwh, 2),
        "grid_charge_windows": plan.windows(), "planned_grid_charge_kwh": round(plan.planned_grid_charge_kwh, 2),
        "fallback": plan.fallback, "reason": plan.reason,
        "event_log": str(out_dir(cfg, "rpa") / "bot_event_log.csv"),
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
