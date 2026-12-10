#!/usr/bin/env python3
"""Deterministic runner for the V19 VESPER overnight-gap dispersion CONTROL.

Reproduce the screening kill on the committed free Yahoo snapshots::

    python tools/v19_vesper.py --data '/tmp/v19_stocks/*.csv' --min-names 20
    python tools/v19_vesper.py --data '/tmp/v19_sp1500/*.csv' --min-names 300

Both snapshots are CURRENT SURVIVORS: every number here is survivorship-biased
and NOT investable or promotable until a point-in-time membership file exists.
The 23/5 overnight arms are structural hypotheses; daily OHLC has no 23h tape.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_vesper import VesperConfig, run_vesper  # noqa: E402


def _load(path):
    d = pd.read_csv(path)
    c = list(d.columns)
    body = pd.to_numeric(d[c[5]], errors="coerce").to_numpy(float)
    tail = pd.to_numeric(d[c[6]], errors="coerce").to_numpy(float)
    bm = np.nanmedian(np.abs(body)) if len(body) else 0.0
    tm = np.nanmedian(np.abs(tail)) if len(tail) else 0.0
    if bm >= tm:
        vol_col, adj_col = c[5], c[6]
    else:
        vol_col, adj_col = c[6], c[5]
    out = pd.DataFrame({
        "date": pd.to_datetime(d[c[0]]),
        "open": pd.to_numeric(d[c[1]], errors="coerce"),
        "close": pd.to_numeric(d[c[4]], errors="coerce"),
    }).dropna()
    return out.drop_duplicates("date").sort_values("date").set_index("date")


def load_panel(data_glob):
    opens, closes = {}, {}
    for f in sorted(glob.glob(data_glob)):
        try:
            o = _load(f)
        except Exception:
            continue
        if len(o) < 60:
            continue
        t = os.path.basename(f)[:-4]
        opens[t] = o["open"]
        closes[t] = o["close"]
    return pd.DataFrame(opens), pd.DataFrame(closes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/v19_stocks/*.csv")
    ap.add_argument("--min-names", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    open_px, close_px = load_panel(a.data)
    out = {
        "data_glob": a.data,
        "names": int(open_px.shape[1]),
        "start": str(open_px.index.min().date()),
        "end": str(open_px.index.max().date()),
        "min_names": a.min_names,
        "label": "survivorship-biased control; not promotion evidence",
    }
    for arm in ("intraday", "session"):
        for mult, tag in ((1.0, "1x"), (2.0, "2x")):
            cfg = VesperConfig(arm=arm, min_names=a.min_names, min_book=max(40, a.min_names), cost_mult=mult)
            out[f"{arm}_{tag}"] = run_vesper(open_px, close_px, cfg)
    print(json.dumps(out, indent=2, default=float))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
