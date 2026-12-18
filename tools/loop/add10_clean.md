Addendum 10 — the dispersion overlay (the first overlay that wins)

`tools/loop/crash_lab.py` (4 detectors) + `tools/loop/disp_final.py` (robustness).
Both write json to `results/`.

**The 2025 momentum crash is a correlation event, and cross-sectional dispersion
sees it.** Signal: cross-sectional std of 20-day returns across the member
universe, z-scored against its own trailing 252 days. When z is high, gross is
cut. Applied as a per-day multiplier on the realised 2.50x return series, shifted
one day (decide at j, earn at j+1).

| rule | CAGR | Sharpe | maxDD | 2025 DD | trig | surv(3000) |
|---|---|---|---|---|---|---|
| 2.50x p=1.0 baseline | 51.25% | 1.233 | −39.15% | −38.67% | — | 81.8% |
| z > 1.5, floor 0.00 | 55.44% | 1.326 | −29.96% | −29.41% | 8.3% | 88.5% |
| z > 1.5, floor 0.25 | 54.50% | 1.309 | −30.53% | −29.99% | 8.3% | 87.3% |
| **expanding q0.90, floor 0.00** | **57.39%** | **1.368** | **−31.00%** | **−27.03%** | 10.6% | **90.1%** |
| expanding q0.90, floor 0.25 | 56.00% | 1.343 | −29.42% | −28.87% | 10.6% | 88.6% |
| expanding q0.95, floor 0.00 | 53.54% | 1.283 | −37.83% | −37.35% | 4.9% | 85.4% |

**The expanding-quantile version is the honest one and it is also the better
one.** The threshold at any date is the 90th percentile of the z series using
only data up to that date (min 252 obs), so no in-sample level is used. It beats
the fixed z>1.5 version on CAGR, Sharpe and survival, and loses 1.0pp on maxDD.
q0.95 is too rare (4.9% of days) and misses the 2025 window entirely.

Robustness of the winner (expanding q0.90, floor 0.00, n_boot=3000):
h1 60.65%/1.435, h2 **54.19%/1.302** (baseline h2 Sharpe 1.068), h2 maxDD
**−27.60%** (baseline −39.15%), LOO 45.30–67.56% all positive, plan pays all 8
payments (final $1,201,112, low $502,796), bootstrap median $1,944,217 and
**p10 $5,113 instead of $0** — the first config in this project where the worst
decile is not a total wipeout.

**The other three detectors all lose.** Trailing 15d realised beta of the book to
SPY triggers 60.6% of days at th=1.5 and destroys CAGR (best 43.38%/1.197/
−31.99%, −7.9pp). Trailing 10d book-minus-SPY return: best 52.05%/1.247/−36.19%,
no DD improvement. Fast-vote minus slow-vote spread is discrete (−1/0/+1) so all
thresholds capture the same set; best 39.38%/1.168/−32.53%, −11.9pp CAGR.

**What is left.** The 2025 crash is handled (−38.67% → −27.03%). The binding
episode is now a slow multi-month bleed at −31.00%, where the vote decays from
0.82 to 0.18 while the book grinds down. That is the open problem, and it is the
subject of `results/HANDOFF_CHATGPT_2.md` (rewritten: it now says dispersion is
solved and asks for non-dispersion mechanisms).
