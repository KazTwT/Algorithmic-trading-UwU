"""Pick the universe and the day list for the order-flow pull.

Universe: the most liquid S&P 500 names by median dollar volume in the sample
window, because odd-lot flow is only meaningful where there is flow.

Days: a contiguous recent stretch, so the join to the cached daily panel is clean.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "stage_a"
OUT = ROOT / "data" / "orderflow"

START = "2024-01-02"
END = "2024-06-28"
N_NAMES = 25


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for p in sorted(CACHE.glob("*.csv")):
        try:
            df = pd.read_csv(p)
            df["date"] = pd.to_datetime(df["date"], errors="coerce", utc=True)
            df["date"] = df["date"].dt.tz_localize(None)
            df = df.dropna(subset=["date"])
        except Exception:  # noqa: BLE001
            continue
        df = df[(df["date"] >= START) & (df["date"] <= END)]
        if len(df) < 100:
            continue
        dv = (df["close"] * df["volume"]).median()
        rows.append((p.stem, float(dv), len(df)))

    rows.sort(key=lambda r: -r[1])
    universe = [r[0] for r in rows[:N_NAMES]]
    print(f"{len(rows)} candidates, taking top {len(universe)} by median $volume")
    for t, dv, n in rows[:N_NAMES]:
        print(f"  {t:6s} ${dv/1e6:8.1f}M/day  {n} sessions")

    # trading days from the most liquid name's own calendar
    ref = pd.read_csv(CACHE / f"{universe[0]}.csv")
    ref["date"] = pd.to_datetime(ref["date"], errors="coerce", utc=True)
    ref["date"] = ref["date"].dt.tz_localize(None)
    ref = ref[(ref["date"] >= START) & (ref["date"] <= END)].dropna(subset=["date"])
    days = [d.strftime("%Y-%m-%d") for d in ref["date"]]

    (OUT / "universe.json").write_text(json.dumps(universe, indent=2))
    (OUT / "days.json").write_text(json.dumps(days, indent=2))
    print(f"\n{len(days)} sessions {days[0]} .. {days[-1]}")
    print(f"stock-days to pull: {len(universe) * len(days)}")


if __name__ == "__main__":
    main()
