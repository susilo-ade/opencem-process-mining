#!/usr/bin/env python3
"""Pipeline lengkap: process mining data sensor OpenCEM -> bot RPA (C) -> simulasi -> re-mining vs SOP PV-first.

Contoh:
  python run_pipeline.py                                   # semua tahap
  python run_pipeline.py --stages preprocess,abstraction   # tahap tertentu
  python run_pipeline.py --start 2025-12-01 --end 2025-12-31 --sample 30
  python run_pipeline.py --stages simulate,report          # hanya evaluasi RPA

Tahap: preprocess, abstraction, kmeans, discovery, conformance, analysis, simulate, report
"""
from __future__ import annotations

import argparse
import os
import sys
import warnings
import time

sys._pm4py_welcome_shown = True  # matikan banner PM4Py
os.environ.setdefault("PM4PY_SHOW_PROGRESS_BAR", "False")
warnings.filterwarnings("ignore", category=UserWarning, module="pm4py")

import pandas as pd  # noqa: E402

from pvpm import abstraction, analysis, conformance, discovery, kmeans_abs, preprocess, report, simulation  # noqa: E402
from pvpm.common import LOG, load_config, out_dir, setup_logging  # noqa: E402

ALL = ["preprocess", "abstraction", "kmeans", "discovery", "conformance", "analysis", "simulate", "report"]


def _ensure_fixed_hashseed() -> None:
    """Heuristic Miner PM4Py bergantung pada urutan set Python. PYTHONHASHSEED dikunci ke 0
    agar hasil bisa direproduksi; jika belum, skrip dijalankan ulang sekali dengan seed itu."""
    if os.environ.get("PYTHONHASHSEED") != "0":
        import subprocess
        env = dict(os.environ, PYTHONHASHSEED="0")
        sys.exit(subprocess.call([sys.executable, *sys.argv], env=env))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--stages", default="all", help="daftar tahap dipisah koma, atau 'all'")
    ap.add_argument("--start", help="tanggal lokal awal (override period.start)")
    ap.add_argument("--end", help="tanggal lokal akhir (override period.end)")
    ap.add_argument("--sample", type=int, help="jumlah trace sampel per inverter untuk alignment (0 = semua)")
    ap.add_argument("--workers", help="jumlah proses paralel ('auto' atau angka)")
    ap.add_argument("--timeout", type=int, help="batas waktu alignment per trace (detik)")
    ap.add_argument("--sim-start", help="awal periode simulasi (override simulation.start)")
    ap.add_argument("--sim-end", help="akhir periode simulasi (override simulation.end)")
    ap.add_argument("--sim-inverter", help="inverter yang disimulasikan, dipisah koma (override simulation.inverters)")
    ap.add_argument("--planner", choices=["rule", "lp"], help="perencana bot (override bot.planner)")
    ap.add_argument("--output", help="folder output (override paths.output_dir)")
    ap.add_argument("--log-level", default="INFO")
    a = ap.parse_args(argv)

    setup_logging(a.log_level)
    cfg = load_config(a.config)
    if a.start:
        cfg["period"]["start"] = a.start
    if a.end:
        cfg["period"]["end"] = a.end
    if a.sample is not None:
        cfg["conformance"]["sample_traces"] = a.sample
    if a.workers:
        cfg["conformance"]["workers"] = a.workers if a.workers == "auto" else int(a.workers)
    if a.timeout:
        cfg["conformance"]["timeout_per_trace_s"] = a.timeout
    if a.sim_start:
        cfg["simulation"]["start"] = a.sim_start
    if a.sim_end:
        cfg["simulation"]["end"] = a.sim_end
    if a.sim_inverter:
        cfg["simulation"]["inverters"] = [int(x) for x in str(a.sim_inverter).split(",")]
    if a.planner:
        cfg["bot"]["planner"] = a.planner
    if a.output:
        cfg["paths"]["output_dir"] = a.output
        cfg["bot"]["notify"]["log_file"] = os.path.join(a.output, "rpa", "notifications.log")
    stages = ALL if a.stages == "all" else [s.strip() for s in a.stages.split(",")]
    bad = [s for s in stages if s not in ALL]
    if bad:
        ap.error(f"tahap tidak dikenal: {bad}. Pilihan: {ALL}")

    od = out_dir(cfg)
    from pvpm.pmtools import resolve_workers
    LOG.info("CPU: %s thread logis -> %d proses paralel", os.cpu_count(),
             resolve_workers(cfg["conformance"]["workers"]))
    t0 = time.time()
    states = log = cases = klog = conf = None

    def need_states():
        nonlocal states
        if states is None:
            states = preprocess.load_states(cfg)
        return states

    def need_log():
        nonlocal log, cases
        if log is None:
            log = pd.read_csv(od / "event_log.csv")
            cases = pd.read_csv(od / "cases.csv")
            cases["op_date"] = pd.to_datetime(cases.op_date).dt.date
        return log, cases

    if "preprocess" in stages:
        states = preprocess.run(cfg)
    if "abstraction" in stages:
        log, cases = abstraction.run(cfg, need_states())
        cases["op_date"] = pd.to_datetime(cases.op_date).dt.date
    if "kmeans" in stages:
        lg, cs = need_log()
        klog = kmeans_abs.run(cfg, need_states(), cs)
    if "discovery" in stages:
        lg, cs = need_log()
        if klog is None:
            p = od / "analysis" / "event_log_kmeans.csv"
            klog = pd.read_csv(p) if p.exists() else None
        discovery.run(cfg, abstraction.sensor_log(lg, cs), klog)
    if "conformance" in stages:
        lg, cs = need_log()
        conf = conformance.run(cfg, abstraction.sensor_log(lg, cs), cs)
    if "analysis" in stages:
        lg, cs = need_log()
        if conf is None:
            p = od / "pm4py" / "conformance_per_case.csv"
            conf = pd.read_csv(p) if p.exists() else None
        analysis.run(cfg, need_states(), abstraction.sensor_log(lg, cs), cs, conf)
    if "simulate" in stages:
        simulation.run(cfg, need_states())
    if "report" in stages:
        report.run(cfg)
    LOG.info("Selesai dalam %.1f menit. Hasil di %s", (time.time() - t0) / 60, od.resolve())
    return 0


if __name__ == "__main__":
    _ensure_fixed_hashseed()
    sys.exit(main())
