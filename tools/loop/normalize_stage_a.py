"""Normalise every stage_a file to the adjusted-price convention.

load_panel() reads close/high/low/volume and ignores adjclose. The original
354 files store split+dividend-adjusted prices in `close` (AAPL 2015-01-02 =
24.15, not the raw 109.33). Files added later by the Yahoo puller store RAW
prices in `close` and adjusted in `adjclose`, so a 4:1 split reads as a -75%
return and poisons every momentum signal.

This rescales any file where close != adjclose so that close == adjclose,
scaling high/low by the same factor and volume by its inverse. Idempotent.
"""
import glob
import os

import numpy as np
import pandas as pd

ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
STAGE = os.path.join(ROOT, "data", "stage_a")


def main():
    changed, clean, skipped = [], [], []
    for path in sorted(glob.glob(os.path.join(STAGE, "*.csv"))):
        t = os.path.basename(path)[:-4]
        df = pd.read_csv(path)
        need = {"date", "open", "high", "low", "close", "volume", "adjclose"}
        if not need.issubset(df.columns):
            skipped.append((t, "cols"))
            continue
        c = df["close"].astype(float)
        a = df["adjclose"].astype(float)
        if (c <= 0).any() or (a <= 0).any():
            skipped.append((t, "nonpositive"))
            continue
        f = a / c
        if np.allclose(f, 1.0, atol=1e-9):
            clean.append(t)
            continue
        df["open"] = df["open"].astype(float) * f
        df["high"] = df["high"].astype(float) * f
        df["low"] = df["low"].astype(float) * f
        df["close"] = a
        df["volume"] = (df["volume"].astype(float) / f).round()
        df.to_csv(path, index=False, float_format="%.6f")
        changed.append(t)

    print("changed=%d already_clean=%d skipped=%d" % (len(changed), len(clean), len(skipped)))
    print("changed sample:", changed[:20])
    if skipped:
        print("skipped:", skipped[:20])


if __name__ == "__main__":
    main()
