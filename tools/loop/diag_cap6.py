"""Why does cap=6 under honest labels (32.29) differ from full labels (43.30)?
cap=6 with TOP_N=6 should be a no-op, so labels should not matter at all.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import LABELS, RET, capped_select
from sector_lab import cluster_labels
from lookahead_lab import build2, measure, sel_hist

print("RANK_BUFFER", V8.RANK_BUFFER)

# full labels, cap 6
measure("full cap6", lev=2.50, sel=capped_select(LABELS, 6))
# full labels, cap 99
measure("full cap99", lev=2.50, sel=capped_select(LABELS, 99))

by_year = {}
for y in sorted({d.year for d in RET.index if d >= __import__("pandas").Timestamp(V8.START)}):
    by_year[y] = cluster_labels(RET.loc[:__import__("pandas").Timestamp(f"{y-1}-12-31")], seed=0)
measure("hist cap6", lev=2.50, sel=sel_hist(by_year, 6))
measure("hist cap99", lev=2.50, sel=sel_hist(by_year, 99))

# do the two label dicts even differ?
import collections
for y in (2017, 2021, 2024):
    a = LABELS
    b = by_year[y]
    same = sum(1 for t in a if a.get(t) == b.get(t))
    print(f"{y}: {same}/{len(a)} names share a cluster id with full labels")
