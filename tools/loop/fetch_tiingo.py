"""Fetch missing panel tickers from Tiingo into data/stage_a/.

Tiingo free tier = 50 requests/hour and returns the rate-limit error as an
HTTP 200 body starting with "Error:". This script detects that, sleeps to the
next hour boundary, and resumes. Resumable across restarts.
"""
import csv
import os
import time
import urllib.error
import urllib.request

TOKEN = "4fcd9ea2abc5f7ab8341fd268654ca4d302bd116"
ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
STAGE_A = os.path.join(ROOT, "data", "stage_a")
MEMBERSHIP = os.path.join(ROOT, "data", "refs", "membership.csv")
LOG = os.path.join(ROOT, "results", "tiingo_fetch.log")
START = "2015-01-01"
END = "2025-12-30"
HDR = "date,open,high,low,close,volume,adjclose"


def log(msg):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def missing():
    have = {f[:-4] for f in os.listdir(STAGE_A) if f.endswith(".csv")}
    want, seen = [], set()
    with open(MEMBERSHIP, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            t = row["ticker"].strip().replace(".", "-")
            if not t or t in have or t in seen:
                continue
            if row["start_date"] > END:
                continue
            if row["end_date"] and row["end_date"] < "2017-01-03":
                continue
            seen.add(t)
            want.append(t)
    return want


def get(t):
    url = ("https://api.tiingo.com/tiingo/daily/%s/prices?startDate=%s&endDate=%s"
           "&format=csv&resampleFreq=daily" % (t, START, END))
    req = urllib.request.Request(
        url, headers={"Authorization": "Token " + TOKEN,
                      "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8")


def convert(raw):
    lines = raw.strip().splitlines()
    if len(lines) < 2:
        return None
    out, n = [HDR], 0
    for r in csv.DictReader(lines):
        try:
            out.append("%s,%.6f,%.6f,%.6f,%.6f,%d,%.6f" % (
                r["date"], float(r["adjOpen"]), float(r["adjHigh"]),
                float(r["adjLow"]), float(r["adjClose"]),
                int(float(r["adjVolume"])), float(r["adjClose"])))
            n += 1
        except (KeyError, ValueError):
            continue
    return "\n".join(out) + "\n" if n >= 150 else None


def sleep_to_next_hour():
    now = time.time()
    nxt = (now // 3600 + 1) * 3600 + 45
    wait = nxt - now
    log("rate limited, sleeping %.0fs to next hour" % wait)
    time.sleep(wait)


def main():
    todo = missing()
    log("=== missing=%d ===" % len(todo))
    ok = fail = 0
    for i, t in enumerate(todo, 1):
        dest = os.path.join(STAGE_A, t + ".csv")
        if os.path.exists(dest) and os.path.getsize(dest) > 5000:
            continue
        done = False
        for _ in range(8):
            try:
                raw = get(t)
                if raw.lstrip().startswith("Error"):
                    sleep_to_next_hour()
                    continue
                body = convert(raw)
                if body is None:
                    log("[%d/%d] %s EMPTY" % (i, len(todo), t))
                    fail += 1
                    done = True
                    break
                with open(dest, "w", encoding="utf-8", newline="") as f:
                    f.write(body)
                ok += 1
                log("[%d/%d] %s ok %d" % (i, len(todo), t, body.count("\n") - 1))
                done = True
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    log("[%d/%d] %s 404" % (i, len(todo), t))
                    fail += 1
                    done = True
                    break
                if e.code == 429:
                    sleep_to_next_hour()
                    continue
                log("[%d/%d] %s HTTP %d" % (i, len(todo), t, e.code))
                time.sleep(15)
            except Exception as e:  # noqa: BLE001
                log("[%d/%d] %s ERR %s" % (i, len(todo), t, type(e).__name__))
                time.sleep(10)
        if not done:
            fail += 1
        time.sleep(1.0)
    log("=== DONE ok=%d fail=%d ===" % (ok, fail))


if __name__ == "__main__":
    main()
