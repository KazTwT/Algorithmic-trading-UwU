# Signal Literature Hunt — Long-Only US Large-Cap Momentum

Constraints: daily OHLCV + dated S&P membership only. No fundamentals, order flow, shorting, or options. Book: top-6 EW, weekly rebalance, 1.25x gross, 32% vol target. Current: Sharpe 1.04, CAGR 31.8%, DD -34%, 2017-2025.

Ranked by expected *marginal* Sharpe, not standalone strength.

---

## 1. Frog-in-the-Pan (information discreteness) — confidence 4/5

**Story:** Investors underreact to gradual news, overreact to salient jumps; smooth-accumulation winners keep drifting.

**Formula:** Over t-252..t-21: `ID = sign(PRET) * (%neg - %pos)`, where `%neg`/`%pos` are shares of negative/positive daily returns and `PRET` is the 12-month return. Score = `z(PRET) - z(ID)` (prefer gradual).

**Paper:** Da, Gurun & Warachka (2014), *JFE*. Gradual-news winners beat jumpy-news winners by ~8-10%/yr risk-adjusted, robust to size and book-to-market.

**Corr with 12-1:** ~0.75 — high by construction; alpha is in the residual.

**Adversarial:** It is a *within-momentum* sort, so a refinement rather than a new family. Replication outside the original sample is thinner than the citation count implies, and ID is sensitive to the threshold defining a "positive day." Cheap to compute and mechanically compatible with a top-6 book.

---

## 2. 52-week-high proximity — confidence 4/5

**Story:** Anchoring on the past high makes near-high stocks slow to re-rate; the high suppresses selling.

**Formula:** `PH = max(High[t-252..t])`; `prox = Close[t]/PH`. Score = `z(prox)`.

**Paper:** George & Hwang (2004), *JF*. Near-high minus far-from-high earns ~0.45%/month (~5.4%/yr) raw, and subsumes much of classic 12-1 momentum in cross-sectional regressions.

**Corr with 12-1:** ~0.80-0.85. Disagreement is path-dependence (drawdown from peak) vs endpoint.

**Adversarial:** Because it subsumes momentum, marginal gain in a book already ranking on 12-1 is modest. In a top-6 book it will pick nearly the same names most weeks.

---

## 3. Idiosyncratic volatility filter — confidence 3/5

**Story:** Lottery-like high-idio-vol names are overpriced; low-idio-vol momentum has better risk-adjusted drift.

**Formula:** Regress `r_i - rf` on an equal-weight S&P proxy (built from the membership file) over t-252..t-1; take `sigma(eps)`. Within the top momentum quintile, drop the highest-idio-vol third, or score = `z(PRET) - 0.5*z(sigma_eps)`.

**Paper:** Ang, Hodrick, Xing & Zhang (2006), *JF*. 1-sd rise in idio vol → ~-1.06%/month.

**Corr with 12-1:** ~0.0 to -0.15 — near-orthogonal, which is the appeal.

**Adversarial:** AHXZ is a *short-leg* result; the long-only tilt is much weaker and partly a beta/quality proxy. In a 32%-vol-target book it cuts the names generating return. Risk overlay, not alpha. (Not the banned low-vol standalone — this is momentum-conditional.)

---

## 4. Illiquidity tilt — confidence 3/5

**Story:** Momentum in illiquid names persists because arbitrage capital cannot correct it; costs offset part of it.

**Formula:** `ILLIQ = mean(|r_d| / (Close_d * Volume_d))` over t-252..t-21. Score = `z(PRET) + 0.3*z(log ILLIQ)`, position capped by `1/sqrt(ILLIQ)`.

**Paper:** Amihud (2002), *JFM* — ~0.3-0.5%/month illiquidity premium. Interaction: Lee & Swaminathan (2000), *JF*.

**Corr with 12-1:** ~0.10-0.20.

**Adversarial:** In S&P large caps the illiquidity spread is tiny — almost no cross-sectional dispersion to work with. Ranked mid only because it is free to compute; likely eaten by costs at weekly rebalance.

---

## 5. Same-calendar-month seasonality — confidence 2/5

**Story:** Recurring calendar drift (January tax-loss rebound, "sell in May") creates predictable pockets.

**Formula:** `S = mean(r_{i,m})` for the same calendar month over t-1260..t-21. Score = `z(S)` at low weight.

**Paper:** Heston & Sadka (2008), *JFE* — ~0.3-0.5%/month spread.

**Corr with 12-1:** ~0.05.

**Adversarial:** Weakest credible entry. Needs 5+ years of history per name (kills recent index additions), and the multiple-testing burden across 12 months × many specs is enormous. Has not replicated robustly post-2010. Listed for completeness.

---

## 6. Volume-based attention — confidence 2/5

**Story:** Falling turnover means less attention and more underreaction; rising-volume winners are crowded.

**Formula:** `AT = mean(Volume[t-21..t]) / mean(Volume[t-252..t-21])`. Score = `z(PRET) - 0.4*z(AT)`.

**Paper:** Gervais, Kaniel & Mingelgrin (2001), *JF* — high-volume stocks beat low-volume by ~1-2%/month over the next 20 days.

**Corr with 12-1:** ~0.15.

**Adversarial:** Gervais et al. is a *short-horizon high-volume premium* — the opposite sign of the low-attention story above. That contradiction is the tell: no stable sign in the literature, and the OHLCV-only version is a coin flip. **Rank last, do not test.**

---

## What I would test first

**Frog-in-the-Pan.** It is the only family here that is (a) orthogonal in construction to the *level* of 12-1 momentum while still being a momentum refinement, (b) computable from daily closes alone — no regression, no market proxy, no lookback beyond 12 months, and (c) documented with an effect (~8-10%/yr) large enough to survive the haircut any single study deserves. The 52-week-high measure has a bigger headline number but ~0.85 correlation with what the book already trades, so its marginal contribution is small by construction. Frog-in-the-Pan attacks the *composition* of the momentum leg — which winners you hold, not how much momentum you hold — the only lever left when gross, vol target, and universe are fixed. Test it as a tie-breaker inside existing selection: rank on 12-1, then within the top ~20 prefer the lowest information discreteness. If Sharpe does not move by at least 0.05, the effect is not there for large caps and you should stop.
