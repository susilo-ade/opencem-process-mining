"""Ringkasan hasil ke output/RINGKASAN.md (tabel-tabel utama untuk paper)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .common import LOG, out_dir


def _tbl(path: Path, **kw) -> str:
    if not path.exists():
        return f"_(belum ada: {path.name})_\n"
    df = pd.read_csv(path, **kw)
    return df.to_markdown(index=False) + "\n"


def run(cfg: dict) -> Path:
    od = out_dir(cfg)
    parts = ["# Ringkasan pipeline process mining + RPA\n",
             f"Konfigurasi: `{cfg.get('_config_path', '')}`  \n"
             f"Periode: {cfg['period']['start']} s/d {cfg['period']['end']}\n"]
    sections = [
        ("Kualitas model discovery", od / "pm4py" / "model_quality.csv", {}),
        ("Conformance terhadap SOP PV-first (as-is)", od / "pm4py" / "conformance_summary_by_inverter.csv", {}),
        ("Pelanggaran aturan R1-R5", od / "analysis" / "rule_deviations_summary.csv", {}),
        ("Pelanggaran per inverter (% case)", od / "analysis" / "rule_deviations_pct_cases_by_inverter.csv", {}),
        ("Drift fitness per periode", od / "analysis" / "drift_fitness_by_period.csv", {}),
        ("Evaluasi RPA: as-is vs bot C (SOP PV-first)", od / "simulation" / "comparison_asis_vs_C.csv", {}),
        ("Uji Wilcoxon berpasangan: fitness PV-first as-is vs C", od / "simulation" / "wilcoxon_pv_first.csv", {}),
    ]
    for title, p, kw in sections:
        parts.append(f"\n## {title}\n\n{_tbl(p, **kw)}")
    perf = od / "analysis" / "performance_by_group.txt"
    if perf.exists():
        parts.append("\n## Performa per kelompok\n\n```\n" + perf.read_text(encoding="utf-8") + "```\n")
    out = od / "RINGKASAN.md"
    out.write_text("".join(parts), encoding="utf-8")
    LOG.info("Ringkasan ditulis ke %s", out)
    return out
