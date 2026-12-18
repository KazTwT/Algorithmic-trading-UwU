import json
import sys

d = json.load(open(sys.argv[1]))


def walk(o, p=""):
    if isinstance(o, dict):
        if isinstance(o.get("sharpe"), (int, float)):
            print(f"{p:<40} sh={o['sharpe']:+.3f} "
                  f"cagr={o.get('cagr', 0):+.2%} dd={o.get('dd', 0):+.1%}")
        else:
            for k, v in o.items():
                walk(v, p + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            walk(v, p + f"[{i}]")


walk(d)
