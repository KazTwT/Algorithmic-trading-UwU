"""Uncapped leverage: what does the ensemble actually do at 30-50% vol?"""
import json
import sys

sys.path.insert(0, "tools/loop")
import dd_overlay as D

D.LEV_CAP = 8.0
px = D.load()
out = {}
for kind in ("single", "ens"):
    w = D.base_weights(px, kind)
    for tv in (0.25, 0.35, 0.45, 0.55):
        r = D.simulate(px, w, tv, "none")
        s = D.stats(r)
        out[f"{kind}|{tv}"] = s
        print(f"{kind}|{tv:<5} {s}")
with open("results/dd_overlay_uncapped.json", "w") as f:
    json.dump(out, f, indent=2)
