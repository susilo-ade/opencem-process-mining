#!/usr/bin/env python3
"""Unduh partisi dataset OpenCEM (CSV) dari GitHub ke folder data/.

  python scripts/download_data.py                       # semua partisi (~855 MB)
  python scripts/download_data.py --from 2025-10 --to 2026-01
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

API = "https://api.github.com/repos/OpenCEM-platform/opencem-dataset/contents/data/{}"
RAW = "https://raw.githubusercontent.com/OpenCEM-platform/opencem-dataset/main/data/{}/{}"


def list_files(kind: str) -> list[str]:
    with urllib.request.urlopen(API.format(kind), timeout=60) as r:
        return sorted(x["name"] for x in json.load(r) if x["name"].endswith(".csv"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default="data")
    ap.add_argument("--from", dest="frm", default="0000-00", help="YYYY-MM (inklusif)")
    ap.add_argument("--to", default="9999-99", help="YYYY-MM (inklusif)")
    a = ap.parse_args()
    for kind in ["measurements", "context"]:
        out = Path(a.dest, kind)
        out.mkdir(parents=True, exist_ok=True)
        for name in list_files(kind):
            ym = name[:7]
            if kind == "measurements" and not (a.frm <= ym <= a.to):
                continue
            target = out / name
            if target.exists() and target.stat().st_size > 0:
                print(f"ada   {kind}/{name}")
                continue
            print(f"unduh {kind}/{name}")
            urllib.request.urlretrieve(RAW.format(kind, name), target)


if __name__ == "__main__":
    main()
