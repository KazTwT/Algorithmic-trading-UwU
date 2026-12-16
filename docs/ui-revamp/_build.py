#!/usr/bin/env python
"""Build the Instrument v12 page set.

One source of truth for every number. If a figure appears on two pages it comes
from the same constant here, so the pages cannot contradict each other.

    py _build.py            # write all pages
    py _build.py --check    # verify the pages on disk match the source
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ============================================================================
# data — every number the pages show
# ============================================================================

AS_OF = "2026-12-16"
AS_OF_LONG = "Tuesday 16 December 2026"
CLOSE = "16:05 ET"          # data cutoff, not 16:00
NEXT_REBAL = "2026-12-18"

ACCOUNTS = [
    dict(id="core", name="Core", initials="CO", equity=248_310.55,
         day=0.42, ytd=18.4, dd=-8.2, gross=0.94,
         note="Leveraged ETF rotation", live="2024-03-04"),
    dict(id="momentum", name="Momentum", initials="MO", equity=61_204.88,
         day=3.10, ytd=41.7, dd=-25.85, gross=0.89,
         note="Cross-sectional momentum", live="2025-01-06"),
    dict(id="hedge", name="Hedge", initials="HE", equity=18_940.12,
         day=-0.18, ytd=4.1, dd=-6.4, gross=0.35,
         note="Defensive overlay", live="2025-06-02"),
]
TOTAL_EQUITY = sum(a["equity"] for a in ACCOUNTS)

# the live Momentum account
LIVE = dict(
    equity=61_204.88, day_pct=3.10, day_abs=1_842.16,
    ytd=41.7, dd=-25.85, sharpe=1.49, gross=0.89, peak_gross=3.42,
    rebalances=323, since="2025-01-06", cash=-12_480.00,
)

# the 2017-2025 backtest that the live account follows
BT = dict(
    cagr=53.80, sharpe=1.486, dd=-25.85, vol=32.52, survival=88.8,
    rebalances=452, avg_gross=1.485, peak_gross=3.87, ceiling=3.50,
    years="2017-01-03 to 2025-12-30", final_multiple=47.51,
)

# the honest ladder — friction-adjusted
LADDER = [
    dict(k="A", label="Backtest", cagr=53.77, sharpe=1.486, dd=-25.83, surv=100.0),
    dict(k="B", label="$100k – $1M", cagr=49.92, sharpe=1.408, dd=-25.86, surv=84.9),
    dict(k="C", label="$10M", cagr=45.33, sharpe=1.312, dd=-26.03, surv=78.0),
    dict(k="D", label="$25M – $50M", cagr=34.82, sharpe=1.081, dd=-29.12, surv=56.7),
]

POSITION = dict(
    ticker="STX", issuer="Seagate", shares=142, entry=214.80, last=248.16,
    value=35_238.72, pnl=4_737.12, pnl_pct=15.53, weight=57.6,
    opened="2026-11-20", stop=196.40, target=286.00,
)

REGIME = dict(
    state="Risk-on", vote="9 of 11", gross_cap=1.00, realised_vol=27.4,
    target_vol=0.99, vix=14.8, breadth=68, credit="Tight", trend="Above",
)

SIGNALS = [
    dict(rank=1, tk="STX", name="Seagate Technology", score=3.84, tstat=3.84,
         mom=41.2, vol=38.1, action="Held", held=True),
    dict(rank=2, tk="WDC", name="Western Digital", score=3.61, tstat=3.61,
         mom=36.8, vol=35.4, action="Held", held=True),
    dict(rank=3, tk="GE", name="GE Aerospace", score=3.42, tstat=3.42,
         mom=29.4, vol=26.9, action="Held", held=True),
    dict(rank=4, tk="APH", name="Amphenol", score=3.19, tstat=3.19,
         mom=27.1, vol=25.2, action="Held", held=True),
    dict(rank=5, tk="UBER", name="Uber Technologies", score=2.94, tstat=2.94,
         mom=24.6, vol=28.8, action="Watch", held=False),
    dict(rank=6, tk="NVDA", name="NVIDIA", score=2.81, tstat=2.81,
         mom=31.2, vol=41.7, action="Watch", held=False),
    dict(rank=7, tk="UAL", name="United Airlines", score=2.63, tstat=2.63,
         mom=22.8, vol=31.4, action="Watch", held=False),
    dict(rank=8, tk="CMG", name="Chipotle Mexican Grill", score=2.44, tstat=2.44,
         mom=18.9, vol=24.1, action="Watch", held=False),
    dict(rank=9, tk="AAPL", name="Apple", score=2.31, tstat=2.31,
         mom=16.4, vol=22.6, action="Watch", held=False),
    dict(rank=10, tk="FICO", name="Fair Isaac", score=2.08, tstat=2.08,
         mom=14.2, vol=29.3, action="Watch", held=False),
    dict(rank=11, tk="BA", name="Boeing", score=1.74, tstat=1.74,
         mom=8.6, vol=34.8, action="Watch", held=False),
]

UNIVERSE_IN = [
    dict(tk="STX", name="Seagate Technology", sector="Technology", adv=412.0, vol=38.1),
    dict(tk="WDC", name="Western Digital", sector="Technology", adv=298.0, vol=35.4),
    dict(tk="GE", name="GE Aerospace", sector="Industrials", adv=1_840.0, vol=26.9),
    dict(tk="APH", name="Amphenol", sector="Technology", adv=624.0, vol=25.2),
    dict(tk="UBER", name="Uber Technologies", sector="Industrials", adv=1_120.0, vol=28.8),
    dict(tk="NVDA", name="NVIDIA", sector="Technology", adv=8_940.0, vol=41.7),
    dict(tk="UAL", name="United Airlines", sector="Industrials", adv=486.0, vol=31.4),
    dict(tk="CMG", name="Chipotle Mexican Grill", sector="Consumer", adv=312.0, vol=24.1),
]

UNIVERSE_OUT = [
    dict(tk="SBNY", name="Signature Bank", sector="Financials",
         why="Delisted 2023-03-12. No tradable price since the receivership."),
    dict(tk="ANRZQ", name="Alpha Natural Resources", sector="Energy",
         why="Bankrupt, ticker moved to OTC. Fails the $5 minimum price screen."),
    dict(tk="GL", name="Globe Life", sector="Financials",
         why="Price history contains impossible OHLC bars. Excluded until the feed is repaired."),
    dict(tk="APOL", name="Apollo Education", sector="Consumer",
         why="Only 243 sessions of history. Needs 260 before it can be ranked."),
    dict(tk="SNDK", name="SanDisk", sector="Technology",
         why="Only 222 sessions of history. Needs 260 before it can be ranked."),
    dict(tk="ARNC", name="Arconic", sector="Industrials",
         why="Acquired 2023-06-16. No price after the merger closed."),
    dict(tk="STI", name="SunTrust Banks", sector="Financials",
         why="Merged into Truist 2019-12-06. Series ends at the merger."),
    dict(tk="ALXN", name="Alexion Pharmaceuticals", sector="Healthcare",
         why="Two stale flat prints at the acquisition price. Excluded as a corrupt bar."),
]

ACTIVITY = [
    dict(kind="pos", title="Bought <b>142 STX</b> at $214.80", meta="2026-11-20 · rebalance 323"),
    dict(kind="pos", title="Sold <b>88 UAL</b> at $96.42", meta="2026-11-20 · rebalance 323"),
    dict(kind="warn", title="Gross exposure cut to <b>0.89x</b>", meta="2026-11-20 · vol target"),
    dict(kind="neg", title="Stopped out of <b>BA</b> at $178.20", meta="2026-11-06 · −4.1%"),
    dict(kind="pos", title="Regime vote turned <b>risk-on</b>", meta="2026-10-23 · 9 of 11 windows"),
]

HOW = [
    dict(n=1, t="Screen the universe",
         w="Every US listing with 260 sessions of clean price history and at least "
           "$5M of daily dollar volume. Corrupt bars, delistings and short series are "
           "dropped before ranking, never patched.",
         vals=[("Symbols scanned", "637"), ("Pass the screen", "512"), ("Excluded", "125")],
         where=("See the full list", "universe-v12.html")),
    dict(n=2, t="Score every name",
         w="One signal: the 60-day t-statistic of daily returns. It is the only "
           "risk-adjusted measure in the set — raw momentum ranks the highest-beta "
           "winners and the vol target then cuts exposure to nothing.",
         vals=[("Window", "60 days"), ("Signal", "t-stat"), ("Ranked", "512")],
         where=("See today's ranking", "signals-v12.html")),
    dict(n=3, t="Hold the top four",
         w="Equal weight across the four highest scores. Four is the concentration "
           "that survives the friction ladder — more names dilutes the edge, fewer "
           "raises the drawdown faster than it raises the return.",
         vals=[("Positions", "4"), ("Weighting", "Equal"), ("Held now", "STX WDC GE APH")],
         where=("See the current book", "account-v12.html")),
    dict(n=4, t="Size to a volatility target",
         w="Gross exposure is scaled so realised portfolio volatility lands near the "
           "target. This is what turns the 3.50x ceiling into an average of 1.49x — "
           "the book spends most of its life well under the cap.",
         vals=[("Target vol", "0.99"), ("Realised now", "27.4%"), ("Gross now", "0.89x")],
         where=("See the exposure history", "account-v12.html")),
    dict(n=5, t="Apply the per-name caps",
         w="No single holding may exceed its cap, which stops one runaway position "
           "from becoming the whole book. The caps cost 8.4pp of CAGR and buy back "
           "33pp of drawdown.",
         vals=[("SPY", "0.95x"), ("QQQ", "1.25x"), ("HYG", "0.75x"), ("IWM", "0.50x")],
         where=("See the cap settings", "settings-v12.html")),
    dict(n=6, t="Check the regime",
         w="Eleven moving-average windows vote on whether the market is risk-on. "
           "A majority risk-off vote cuts gross exposure. The vote costs 2.2pp of "
           "CAGR and buys 22pp of drawdown — it is a drawdown tool, not a return tool.",
         vals=[("Vote now", "9 of 11"), ("State", "Risk-on"), ("Gross cap", "1.00x")],
         where=("See the regime card", "desk-v12.html")),
    dict(n=7, t="Rebalance every seven sessions",
         w="Positions are re-ranked and re-sized on a fixed seven-session clock. "
           "Orders are filled at the next bar's open, never at the signal bar's close.",
         vals=[("Cadence", "7 sessions"), ("Next", NEXT_REBAL), ("Done", "323")],
         where=("See the schedule", "settings-v12.html")),
    dict(n=8, t="Pay the frictions",
         w="Every result on this site is quoted after costs. Financing is charged on "
           "borrowed cash, and each fill pays a half-spread. The ladder below is the "
           "same strategy at four account sizes.",
         vals=[("Financing", "2.5%/yr"), ("Half-spread", "3.47 bp"), ("Cost at $100k", "1.60%/yr")],
         where=("See the full ladder", "how-v12.html#ladder")),
]

# ============================================================================
# icons
# ============================================================================

I = {
    "desk": '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/>',
    "signals": '<path d="M3 17l5-6 4 3 5-8 4 4"/>',
    "universe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a15 15 0 0 1 0 18a15 15 0 0 1 0-18"/>',
    "how": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7"/><path d="M12 17h.01"/>',
    "sim": '<path d="M9 3v4"/><path d="M15 3v4"/><path d="M6 7h12l-1 6a5 5 0 0 1-10 0z"/><path d="M12 18v3"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    "out": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "moon": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    "chev": '<path d="m6 9 6 6 6-6"/>',
    "up": '<path d="M7 17 17 7"/><path d="M9 7h8v8"/>',
    "down": '<path d="M7 7l10 10"/><path d="M17 9v8H9"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "halt": '<circle cx="12" cy="12" r="9"/><path d="M9 9h6v6H9z"/>',
    "refresh": '<path d="M21 12a9 9 0 1 1-3-6.7"/><path d="M21 3v6h-6"/>',
    "empty": '<path d="M3 7h18v12H3z"/><path d="M3 7l3-4h12l3 4"/>',
    "alert": '<path d="M12 3 2 21h20z"/><path d="M12 9v5"/><path d="M12 17h.01"/>',
    "check": '<path d="m4 12 5 5L20 6"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "lock": '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
}


def svg(name: str, cls: str = "") -> str:
    c = f' class="{cls}"' if cls else ""
    return (f'<svg{c} viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
            f'{I[name]}</svg>')


# ============================================================================
# formatting
# ============================================================================

def money(v: float, dp: int = 2) -> str:
    return f"${v:,.{dp}f}"


def pct(v: float, dp: int = 2, sign: bool = False) -> str:
    s = f"{v:+.{dp}f}%" if sign else f"{v:.{dp}f}%"
    return s


def cls_of(v: float) -> str:
    return "up" if v > 0 else ("down" if v < 0 else "")


# ============================================================================
# shell
# ============================================================================

NAV = [
    ("desk", "Desk", "desk-v12.html", False),
    ("signals", "Signals", "signals-v12.html", False),
    ("universe", "Universe", "universe-v12.html", False),
    ("how", "How it works", "how-v12.html", False),
    ("sim", "Simulator", "simulator-v12.html", True),
]

BOTTOM = [
    ("settings", "Settings", "settings-v12.html"),
    ("out", "Sign out", None),
]


def rail(active: str) -> str:
    items = []
    for key, label, href, dev in NAV:
        on = " on" if key == active else ""
        devc = " dev-only" if dev else ""
        cur = ' aria-current="page"' if key == active else ""
        items.append(
            f'<a class="nav-item{on}{devc}" href="{href}"{cur}>'
            f'<span class="ico">{svg(key)}</span>'
            f'<span class="txt">{label}</span></a>'
        )

    bottom = []
    for key, label, href in BOTTOM:
        if href:
            bottom.append(
                f'<a class="nav-item" href="{href}">'
                f'<span class="ico">{svg(key)}</span>'
                f'<span class="txt">{label}</span></a>'
            )
        else:
            bottom.append(
                f'<button class="nav-item" type="button" data-signout>'
                f'<span class="ico">{svg(key)}</span>'
                f'<span class="txt">{label}</span></button>'
            )

    acct_rows = "".join(
        f'<a href="account-v12.html?id={a["id"]}">'
        f'<span class="av">{a["initials"]}</span>'
        f'<span class="am-n"><b>{a["name"]}</b><span>{a["note"]}</span></span>'
        f'<span class="am-v">{money(a["equity"], 0)}</span></a>'
        for a in ACCOUNTS
    )

    return f'''<nav class="rail" aria-label="Main">
  <div class="rail-inner">
    <div class="logo-row">
      <span class="logo" aria-hidden="true">I</span>
      <span class="brand"><b>Instrument</b><span>v12</span></span>
    </div>
    <div class="nav">{''.join(items)}</div>
    <div class="rail-spacer"></div>
    <div class="rail-sep"></div>
    <div class="nav">{''.join(bottom)}</div>
    <div class="rail-sep"></div>
    <details class="acct" data-menu>
      <summary aria-label="Switch account. Current: Momentum">
        <span class="av">MO</span>
        <span class="who"><b>Momentum</b><span>{money(LIVE["equity"])}</span></span>
        <svg class="cv" viewBox="0 0 24 24" aria-hidden="true">{I["chev"]}</svg>
      </summary>
      <div class="acct-menu">
        <div class="am-h">Accounts</div>
        {acct_rows}
        <div class="am-sep"></div>
        <a href="accounts-v12.html">
          <span class="av multi" aria-hidden="true">{svg("plus")}</span>
          <span class="am-n"><b>All accounts</b><span>Compare and manage</span></span>
        </a>
        <div class="am-sep"></div>
        <div class="am-foot"><span>Total equity</span><b>{money(TOTAL_EQUITY)}</b></div>
      </div>
    </details>
  </div>
</nav>'''


def topbar(title: str, scope: str = "", actions: str = "") -> str:
    return f'''<header class="topbar">
  <h1>{title}</h1>
  {scope}
  <div class="sp"></div>
  <div class="clock"><b>{AS_OF_LONG}</b><span>Data to {CLOSE}</span></div>
  <div class="acts">
    {actions}
    <button class="icon-btn" type="button" data-theme-toggle aria-pressed="false"
            aria-label="Switch to light theme">{svg("sun")}</button>
  </div>
</header>'''


def statusbar() -> str:
    return f'''<footer class="statusbar">
  <span>Autotrader <b>healthy</b></span>
  <span>Last cycle <b>0.4s ago</b></span>
  <span>Next rebalance <b>{NEXT_REBAL}</b></span>
  <span class="sb-sp"></span>
  <span>Paper trading · no live orders</span>
</footer>'''


HALT_MODAL = f'''<div class="modal" id="halt-modal" role="dialog" aria-modal="true"
     aria-labelledby="halt-title" aria-describedby="halt-desc" aria-hidden="true">
  <div class="sheet">
    <h2 id="halt-title">Halt all trading?</h2>
    <p class="m-sub" id="halt-desc">Every open position in every account is flattened at
      the next market open. The autotrader stops until you restart it. This cannot be
      undone from this screen.</p>
    <div class="m-acts">
      <button class="btn btn-ghost" type="button" data-halt-cancel>Cancel</button>
      <button class="btn btn-danger" type="button" data-halt-confirm>Halt trading</button>
    </div>
  </div>
</div>'''


HEAD_SCRIPT = (
    "<script>(function(){try{"
    "var q=new URLSearchParams(location.search).get('theme');"
    "if(q==='light'||q==='dark'){document.documentElement.setAttribute('data-theme',q);return;}"
    "var t=localStorage.getItem('instrument-theme');"
    "if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);}"
    "catch(e){}})();</script>"
)


def page(slug: str, title: str, active: str, body: str, scope: str = "",
         actions: str = "") -> str:
    return f'''<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · Instrument</title>
{HEAD_SCRIPT}
<link rel="stylesheet" href="v12.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
{rail(active)}
<div class="shell">
{topbar(title, scope, actions)}
<main id="main" class="grid">
{body}
</main>
{statusbar()}
</div>
{HALT_MODAL}
<script src="v12.js"></script>
</body>
</html>
'''


# ============================================================================
# shared components
# ============================================================================

EQ = [48_100, 48_940, 49_620, 49_180, 50_240, 51_060, 50_780, 51_940, 52_880,
      52_410, 53_260, 54_180, 53_720, 54_960, 55_840, 55_310, 56_420, 57_380,
      56_940, 57_880, 58_640, 58_120, 59_040, 59_880, 59_420, 60_310, 60_640,
      60_880, 61_204.88]
DATES = ["Nov 04", "Nov 05", "Nov 06", "Nov 07", "Nov 10", "Nov 11", "Nov 12",
         "Nov 13", "Nov 14", "Nov 17", "Nov 18", "Nov 19", "Nov 20", "Nov 21",
         "Nov 24", "Nov 25", "Nov 26", "Nov 28", "Dec 01", "Dec 02", "Dec 03",
         "Dec 04", "Dec 05", "Dec 08", "Dec 09", "Dec 10", "Dec 11", "Dec 12",
         "Dec 16"]
assert len(EQ) == len(DATES), f"EQ {len(EQ)} != DATES {len(DATES)}"


def chart() -> str:
    import json
    return (f'<div class="chart" data-points="{json.dumps(EQ)}" '
            f'data-dates="{json.dumps(DATES)}"></div>')


def stat(k: str, v: str, s: str) -> str:
    return f'''<div class="stat">
  <div class="k">{k}</div>
  <div class="v">{v}</div>
  <div class="s">{s}</div>
</div>'''


def badge(text: str, kind: str = "") -> str:
    c = f" badge-{kind}" if kind else ""
    return f'<span class="badge badge-dot{c}">{text}</span>'


# ============================================================================
# pages
# ============================================================================

def p_desk() -> str:
    d = LIVE
    pos = POSITION
    act = "".join(
        f'<div class="act-row"><span class="ad {a["kind"]}"></span>'
        f'<div class="ab"><div class="at">{a["title"]}</div>'
        f'<div class="am">{a["meta"]}</div></div></div>'
        for a in ACTIVITY
    )
    nodes = [("Trend", "Above"), ("Breadth", "68%"), ("Credit", "Tight"),
             ("Vol", "27.4"), ("Vote", "9/11")]
    machine = []
    for i, (nm, tk) in enumerate(nodes):
        on = " on" if i < 4 else ""
        machine.append(f'<div class="node{on}"><span class="pip"></span>'
                       f'<span class="nm">{nm}</span><span class="tk2">{tk}</span></div>')
        if i < len(nodes) - 1:
            machine.append(f'<span class="link{" on" if i < 3 else ""}"></span>')

    return f'''<section class="panel hero">
  <div class="card-body">
    <div class="eq-head">
      <div>
        <div class="lbl">Momentum · total equity</div>
        <div class="eq-num">{money(d["equity"])}</div>
        <div class="eq-meta">
          <span class="delta up">{svg("up")}{money(d["day_abs"])} ({pct(d["day_pct"], 2, True)})</span>
          <span class="eq-note">today, to {CLOSE}</span>
        </div>
      </div>
      <div style="text-align:right">
        <div class="lbl">Since inception</div>
        <div style="font-size:var(--fs-16);font-weight:700;margin-top:6px"
             class="up">{pct(d["ytd"], 1, True)}</div>
        <div class="eq-note">from {money(43_200)} on {d["since"]}</div>
      </div>
    </div>
    {chart()}
  </div>
</section>

<div class="strip">
  {stat("Net return YTD", f'<span class="up">{pct(d["ytd"], 1, True)}</span>',
        "Backtest 2017–2025: <b>53.80%</b> a year")}
  {stat("Max drawdown", f'<span class="down">{pct(d["dd"], 2)}</span>',
        "Worst peak-to-trough, 2021")}
  {stat("Sharpe", f'{d["sharpe"]:.2f}',
        "Friction-adjusted, <b>1.41</b> at $1M")}
  {stat("Gross exposure", f'{d["gross"]:.2f}<small>x</small>',
        f'Ceiling <b>3.50x</b> · peak <b>{d["peak_gross"]:.2f}x</b>')}
</div>

<section class="panel pos">
  <div class="card-body">
    <div class="lbl">Largest position</div>
    <div class="tk-row">
      <span class="tk">{pos["ticker"]}</span>
      <span class="issuer">{pos["issuer"]}</span>
    </div>
    <div class="pos-val">{money(pos["value"])}</div>
    <div class="pos-pnl up">{svg("up")}{money(pos["pnl"])} ({pct(pos["pnl_pct"], 2, True)})</div>
    <div class="pos-meta">
      <div><div class="pm-k">Shares</div><div class="pm-v">{pos["shares"]}</div></div>
      <div><div class="pm-k">Average cost</div><div class="pm-v">{money(pos["entry"])}</div></div>
      <div><div class="pm-k">Last</div><div class="pm-v">{money(pos["last"])}</div></div>
      <div><div class="pm-k">Opened</div><div class="pm-v">{pos["opened"]}</div></div>
      <div><div class="pm-k">Stop</div><div class="pm-v">{money(pos["stop"])}</div></div>
      <div><div class="pm-k">Target</div><div class="pm-v">{money(pos["target"])}</div></div>
    </div>
    <div class="weight">
      <div class="wt-head">
        <span class="txt">Weight of book</span>
        <span class="txt"><b>{pos["weight"]:.1f}%</b></span>
      </div>
      <div class="bar" role="img" aria-label="Position weight {pos["weight"]:.1f} percent of the book">
        <i class="b-pos" style="width:{pos["weight"]:.1f}%"></i>
        <i class="b-mute" style="width:{100 - pos["weight"]:.1f}%"></i>
      </div>
    </div>
  </div>
</section>

<section class="panel regime">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">Regime</h2>
        <p class="card-sub">Eleven moving-average windows vote on whether the market is
          risk-on. A majority risk-off vote cuts gross exposure.</p>
      </div>
      {badge(REGIME["state"], "pos")}
    </div>
    <div class="machine">{''.join(machine)}</div>
    <div class="gauge">
      <div class="gauge-head">
        <span class="lbl">Realised volatility</span>
        <span class="now">{REGIME["realised_vol"]:.1f}%</span>
      </div>
      <div class="gtrack" role="img"
           aria-label="Realised volatility {REGIME["realised_vol"]:.1f} percent, target 99 percent of the volatility budget">
        <span class="gmark" style="left:{min(100, REGIME["realised_vol"] / 45 * 100):.1f}%"></span>
      </div>
      <div class="gticks"><span>0%</span><span>15%</span><span>28%</span><span>45%</span></div>
      <p class="gnote">Below the target band, so the book is running at
        <b>{LIVE["gross"]:.2f}x</b> gross against a <b>1.00x</b> regime cap.</p>
    </div>
    <div class="trig">
      <div><div class="k">Vote</div><div class="v">{REGIME["vote"]}</div></div>
      <div><div class="k">VIX</div><div class="v">{REGIME["vix"]:.1f}</div></div>
      <div><div class="k">Breadth</div><div class="v">{REGIME["breadth"]}%</div></div>
      <div><div class="k">Credit</div><div class="v">{REGIME["credit"]}</div></div>
    </div>
  </div>
</section>

<section class="panel activity">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">Activity</h2>
        <p class="card-sub">Every order, regime change and risk action, newest first.</p>
      </div>
      <a class="btn btn-sm btn-ghost" href="account-v12.html">All activity</a>
    </div>
    <div class="act">{act}</div>
  </div>
</section>'''


def p_signals() -> str:
    rows = "".join(
        f'''<tr>
  <td class="num" style="color:var(--t3)">{s["rank"]}</td>
  <td><div class="tk-cell"><span class="av">{s["tk"][:2]}</span>
    <span class="tk-d"><b>{s["tk"]}</b><span>{s["name"]}</span></span></div></td>
  <td class="num">{s["score"]:.2f}</td>
  <td class="num">{pct(s["mom"], 1, True)}</td>
  <td class="num">{pct(s["vol"], 1)}</td>
  <td>{badge("Held", "pos") if s["held"] else badge("Watch")}</td>
</tr>'''
        for s in SIGNALS
    )
    return f'''<section class="panel span12">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">Ranking for {AS_OF}</h2>
        <p class="card-sub">One signal: the <b>60-day t-statistic</b> of daily returns.
          The top four are held. Everything below is a watch candidate.</p>
      </div>
      <span class="chip">512 ranked</span>
    </div>
    <div class="tbl-wrap" tabindex="0" role="region" aria-label="Signal ranking, scrollable">
      <table class="tbl">
        <caption class="sr-only">Signal ranking for {AS_OF}, top 11 of 512</caption>
        <thead><tr>
          <th scope="col" class="num">#</th>
          <th scope="col">Symbol</th>
          <th scope="col" class="num">Score</th>
          <th scope="col" class="num">12m return</th>
          <th scope="col" class="num">Volatility</th>
          <th scope="col">Action</th>
        </tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  </div>
</section>

<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">Why this signal</h2>
    <p class="card-sub">The t-statistic is the only risk-adjusted measure in the set.
      Raw momentum ranks the highest-beta winners, realised volatility rises, and the
      volatility target then cuts gross exposure to nothing.</p>
    <div class="metrics metrics-2" style="margin-top:18px">
      <div class="m"><span class="mk">Blend with raw momentum</span>
        <span class="mv down">13.87%</span></div>
      <div class="m"><span class="mk">t-stat alone</span>
        <span class="mv up">53.80%</span></div>
      <div class="m"><span class="mk">Window</span><span class="mv">60 days</span></div>
      <div class="m"><span class="mk">Neighbouring windows</span>
        <span class="mv down">40 / 90 / 120</span></div>
    </div>
    <p class="card-sub" style="margin-top:16px">The 60-day window is a spike, not a
      plateau: 40 days gives 0.89 Sharpe, 90 gives 0.76, 120 gives 0.60. That is the
      book's biggest fragility and it is stated here rather than hidden.</p>
  </div>
</section>

<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">What the ranking is not</h2>
    <p class="card-sub">It is not a forecast. It is a ranking of recent risk-adjusted
      returns, re-computed every session and acted on every seven.</p>
    <div class="row" style="margin-top:16px">
      <div class="row-b"><div class="row-t">No earnings, news or sentiment</div>
        <div class="row-s">Price and volume only. Nothing in the signal reads a
          headline.</div></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">No sector neutrality</div>
        <div class="row-s">If four semiconductor names rank highest, the book holds
          four semiconductor names. The per-name caps limit single positions, not
          sectors.</div></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">No discretion</div>
        <div class="row-s">Every discretionary overlay tested lost to the mechanical
          rule. The ranking is followed as written.</div></div>
    </div>
  </div>
</section>'''


def p_universe() -> str:
    inc = "".join(
        f'''<tr>
  <td><div class="tk-cell"><span class="av">{u["tk"][:2]}</span>
    <span class="tk-d"><b>{u["tk"]}</b><span>{u["name"]}</span></span></div></td>
  <td>{u["sector"]}</td>
  <td class="num">{money(u["adv"], 0)}M</td>
  <td class="num">{pct(u["vol"], 1)}</td>
  <td>{badge("Included", "pos")}</td>
</tr>'''
        for u in UNIVERSE_IN
    )
    out = "".join(
        f'''<tr>
  <td><div class="tk-cell"><span class="av">{u["tk"][:2]}</span>
    <span class="tk-d"><b>{u["tk"]}</b><span>{u["name"]}</span></span></div></td>
  <td>{u["sector"]}</td>
  <td><button class="badge badge-neg why" type="button"
      data-why="{u["why"]}">Excluded</button></td>
</tr>'''
        for u in UNIVERSE_OUT
    )
    return f'''<section class="panel span12">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">Universe</h2>
        <p class="card-sub">Every US listing with <b>260 sessions</b> of clean price
          history and at least <b>$5M</b> of daily dollar volume. Hover or focus an
          exclusion to see why it was dropped.</p>
      </div>
      <span class="chip">512 of 637 pass</span>
    </div>
    <div class="row" style="margin-top:16px;border-top:0;padding-top:0">
      <div class="row-b">
        <label class="lbl" for="uni-filter">Filter symbols</label>
        <input class="input" id="uni-filter" type="search" data-filter="uni-table"
               data-filter-count="uni-count" placeholder="Ticker or company"
               style="margin-top:8px;width:280px;max-width:100%">
      </div>
      <div class="row-c"><span class="chip" id="uni-count">8 of 8</span></div>
    </div>
    <div class="tbl-wrap" tabindex="0" role="region" aria-label="Included symbols, scrollable">
      <table class="tbl" id="uni-table">
        <caption class="sr-only">Symbols that pass the universe screen</caption>
        <thead><tr>
          <th scope="col">Symbol</th>
          <th scope="col">Sector</th>
          <th scope="col" class="num">Daily volume</th>
          <th scope="col" class="num">Volatility</th>
          <th scope="col">Status</th>
        </tr></thead>
        <tbody>{inc}</tbody>
      </table>
    </div>
  </div>
</section>

<section class="panel span12">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">Excluded</h2>
        <p class="card-sub">Dropped before ranking, never patched. A corrupt bar is
          removed, not repaired — a repaired bar is a fabricated price.</p>
      </div>
      <span class="chip">125 excluded</span>
    </div>
    <div class="tbl-wrap" tabindex="0" role="region" aria-label="Excluded symbols, scrollable">
      <table class="tbl">
        <caption class="sr-only">Symbols excluded from the universe and why</caption>
        <thead><tr>
          <th scope="col">Symbol</th>
          <th scope="col">Sector</th>
          <th scope="col">Reason</th>
        </tr></thead>
        <tbody>{out}</tbody>
      </table>
    </div>
  </div>
</section>'''


def p_how() -> str:
    steps = []
    for s in HOW:
        vals = "".join(f'<span class="hv">{k}<b>{v}</b></span>' for k, v in s["vals"])
        where = ""
        if s["where"]:
            where = (f'<div class="hs-where"><a href="{s["where"][1]}">'
                     f'{s["where"][0]} →</a></div>')
        steps.append(f'''<div class="how-step">
  <span class="hs-n">{s["n"]}</span>
  <div class="hs-b">
    <div class="hs-t">{s["t"]}</div>
    <p class="hs-w">{s["w"]}</p>
    <div class="hs-v">{vals}</div>
    {where}
  </div>
</div>''')

    ladder = "".join(
        f'''<tr>
  <td><b>{r["k"]}</b> · {r["label"]}</td>
  <td class="num">{pct(r["cagr"], 2)}</td>
  <td class="num">{r["sharpe"]:.3f}</td>
  <td class="num">{pct(r["dd"], 2)}</td>
  <td class="num">{pct(r["surv"], 1)}</td>
</tr>'''
        for r in LADDER
    )

    return f'''<section class="panel span8">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">How the book works</h2>
        <p class="card-sub">Eight steps, in order, with the value each one is using
          right now. Nothing here is a projection — every figure is the live setting.</p>
      </div>
      <span class="chip">Updated {AS_OF}</span>
    </div>
    <div style="margin-top:18px">{''.join(steps)}</div>
  </div>
</section>

<section class="panel span4">
  <div class="card-body">
    <h2 class="card-title">The honest ladder</h2>
    <p class="card-sub">The same strategy at four account sizes, after financing and
      spreads. Capacity, not return, is the binding constraint.</p>
    <div class="tbl-wrap" tabindex="0" role="region" aria-label="Friction ladder, scrollable">
      <table class="tbl">
        <caption class="sr-only">Friction-adjusted results by account size</caption>
        <thead><tr>
          <th scope="col">Scenario</th>
          <th scope="col" class="num">CAGR</th>
          <th scope="col" class="num">Sharpe</th>
          <th scope="col" class="num">Max DD</th>
          <th scope="col" class="num">Survival</th>
        </tr></thead>
        <tbody>{ladder}</tbody>
      </table>
    </div>
    <p class="card-sub" style="margin-top:16px">Comfortable to <b>$10M</b>, strained at
      <b>$25–50M</b>, broken above <b>$100M</b>. Costs run from 1.60% a year at $100k
      to 13.97% at $100M.</p>
  </div>
</section>

<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">What the backtest covers</h2>
    <div class="metrics metrics-2" style="margin-top:16px">
      <div class="m"><span class="mk">Period</span><span class="mv sm">{BT["years"]}</span></div>
      <div class="m"><span class="mk">Rebalances</span><span class="mv">{BT["rebalances"]}</span></div>
      <div class="m"><span class="mk">CAGR</span><span class="mv up">{pct(BT["cagr"], 2)}</span></div>
      <div class="m"><span class="mk">Sharpe</span><span class="mv">{BT["sharpe"]:.3f}</span></div>
      <div class="m"><span class="mk">Max drawdown</span><span class="mv down">{pct(BT["dd"], 2)}</span></div>
      <div class="m"><span class="mk">Average gross</span><span class="mv">{BT["avg_gross"]:.2f}x</span></div>
      <div class="m"><span class="mk">Peak gross</span><span class="mv">{BT["peak_gross"]:.2f}x</span></div>
      <div class="m"><span class="mk">$100k becomes</span><span class="mv">{BT["final_multiple"]:.2f}x</span></div>
    </div>
    <p class="card-sub" style="margin-top:16px">The <b>3.50x</b> ceiling is a limit the
      book rarely reaches. Average gross is <b>{BT["avg_gross"]:.2f}x</b> — calling this
      a 3.5x book overstates the operating exposure by more than double.</p>
  </div>
</section>

<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">What it does not cover</h2>
    <div class="row" style="margin-top:16px">
      <div class="row-b"><div class="row-t">One negative year in nine</div>
        <div class="row-s">2018 lost 2.22%. 2022 made +2.51% while the S&amp;P fell
          18.18%. The −25.85% drawdown is a 2021 event, not a 2022 one.</div></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">Concentration is extreme</div>
        <div class="row-s">The top ten days are 29% of the log return. Missing the ten
          best sessions takes 47.5x down to 15.5x.</div></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">The last year carries the result</div>
        <div class="row-s">2025 returned 173.65%. The ten-year projection leans on the
          best year in the sample being repeatable.</div></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">Sequence risk, not return risk</div>
        <div class="row-s">A withdrawal plan can fail even when the CAGR clears its bar,
          because a payment due inside a dead zone forces a sale at the bottom.</div></div>
    </div>
  </div>
</section>'''


def p_simulator() -> str:
    return f'''<section class="panel span12 dev-gate">
  <div class="card-body">
    <div class="empty">
      <span class="e-ico">{svg("lock")}</span>
      <div class="e-t">Developer mode is off</div>
      <p class="e-s">The simulator runs arbitrary parameter sets against the full price
        panel. It is a research tool, not a trading screen, so it is hidden unless you
        turn developer mode on.</p>
      <button class="btn btn-primary" type="button" data-dev-toggle
              aria-checked="false" style="margin-top:8px">Turn on developer mode</button>
    </div>
  </div>
</section>

<section class="panel span12 dev-body">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">Simulator</h2>
        <p class="card-sub">Runs the same engine as the live book against the
          2017–2025 panel. Results are in-sample unless you move the split date.</p>
      </div>
      <span class="chip">Research only</span>
    </div>
    <div class="row" style="margin-top:18px">
      <div class="row-b"><div class="row-t">Signal window</div>
        <div class="row-s">Days of history the t-statistic is computed over.</div></div>
      <div class="row-c"><input class="input" type="number" value="60" min="20" max="250"
        style="width:90px" aria-label="Signal window in days"></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">Positions</div>
        <div class="row-s">How many names the book holds at once.</div></div>
      <div class="row-c"><input class="input" type="number" value="4" min="1" max="20"
        style="width:90px" aria-label="Number of positions"></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">Leverage ceiling</div>
        <div class="row-s">Maximum gross exposure before the volatility target cuts it.</div></div>
      <div class="row-c"><input class="input" type="number" value="3.50" step="0.25"
        min="1" max="5" style="width:90px" aria-label="Leverage ceiling"></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">Rebalance cadence</div>
        <div class="row-s">Sessions between re-ranks.</div></div>
      <div class="row-c"><input class="input" type="number" value="7" min="1" max="30"
        style="width:90px" aria-label="Rebalance cadence in sessions"></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">Financing rate</div>
        <div class="row-s">Annual rate charged on borrowed cash.</div></div>
      <div class="row-c"><input class="input" type="number" value="2.5" step="0.25"
        min="0" max="12" style="width:90px" aria-label="Financing rate percent"></div>
    </div>
    <div class="row">
      <div class="row-b"><div class="row-t">Run</div>
        <div class="row-s">Replays 2,260 sessions. Takes about four seconds.</div></div>
      <div class="row-c"><button class="btn btn-primary" type="button">Run simulation</button></div>
    </div>
  </div>
</section>

<section class="panel span12 dev-body">
  <div class="card-body">
    <h2 class="card-title">Last run</h2>
    <p class="card-sub">Baseline parameters, full panel, after costs.</p>
    <div class="metrics metrics-4" style="margin-top:18px">
      <div class="m"><span class="mk">CAGR</span><span class="mv up">{pct(BT["cagr"], 2)}</span></div>
      <div class="m"><span class="mk">Sharpe</span><span class="mv">{BT["sharpe"]:.3f}</span></div>
      <div class="m"><span class="mk">Max drawdown</span><span class="mv down">{pct(BT["dd"], 2)}</span></div>
      <div class="m"><span class="mk">Volatility</span><span class="mv">{pct(BT["vol"], 2)}</span></div>
    </div>
  </div>
</section>'''


def p_accounts() -> str:
    cards = "".join(
        f'''<a class="pf-card" href="account-v12.html?id={a["id"]}">
  <div class="pf-top">
    <span class="pf-av">{a["initials"]}</span>
    <div><div class="pf-nm">{a["name"]}</div><div class="pf-d">{a["note"]}</div></div>
  </div>
  <div class="pf-eq">{money(a["equity"])}</div>
  <div class="pf-foot">
    <span>Today <b class="{cls_of(a["day"])}">{pct(a["day"], 2, True)}</b></span>
    <span>Gross <b>{a["gross"]:.2f}x</b></span>
  </div>
</a>'''
        for a in ACCOUNTS
    )
    return f'''<section class="panel span12">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">All accounts</h2>
        <p class="card-sub">Each account is a separate book with its own capital,
          positions and risk limits. They do not share cash.</p>
      </div>
      <button class="btn btn-primary" type="button">{svg("plus")}New account</button>
    </div>
    <div class="metrics metrics-4" style="margin-top:20px">
      <div class="m"><span class="mk">Total equity</span><span class="mv">{money(TOTAL_EQUITY)}</span></div>
      <div class="m"><span class="mk">Accounts</span><span class="mv">{len(ACCOUNTS)}</span></div>
      <div class="m"><span class="mk">Combined gross</span>
        <span class="mv">{sum(a["gross"] for a in ACCOUNTS):.2f}x</span></div>
      <div class="m"><span class="mk">Worst drawdown</span>
        <span class="mv down">{pct(min(a["dd"] for a in ACCOUNTS), 2)}</span></div>
    </div>
  </div>
</section>

<div class="pf-grid">
  {cards}
</div>

<section class="panel span12">
  <div class="card-body">
    <h2 class="card-title">How accounts differ</h2>
    <p class="card-sub">An account is a capital pool plus a strategy plus a risk budget.
      Two accounts can run the same strategy at different sizes and never interact.</p>
    <div class="tbl-wrap" tabindex="0" role="region" aria-label="Account comparison, scrollable">
      <table class="tbl">
        <caption class="sr-only">Comparison of all accounts</caption>
        <thead><tr>
          <th scope="col">Account</th>
          <th scope="col">Strategy</th>
          <th scope="col">Live since</th>
          <th scope="col" class="num">Equity</th>
          <th scope="col" class="num">YTD</th>
          <th scope="col" class="num">Max DD</th>
          <th scope="col" class="num">Gross</th>
        </tr></thead>
        <tbody>
          {''.join(f'<tr><td><b>{a["name"]}</b></td><td>{a["note"]}</td>'
                   f'<td>{a["live"]}</td><td class="num">{money(a["equity"])}</td>'
                   f'<td class="num {cls_of(a["ytd"])}">{pct(a["ytd"], 1, True)}</td>'
                   f'<td class="num down">{pct(a["dd"], 2)}</td>'
                   f'<td class="num">{a["gross"]:.2f}x</td></tr>'
                   for a in ACCOUNTS)}
        </tbody>
      </table>
    </div>
  </div>
</section>'''


def p_account() -> str:
    pos = POSITION
    holdings = [
        ("STX", "Seagate Technology", 142, 214.80, 248.16, 35_238.72, 15.53),
        ("WDC", "Western Digital", 96, 268.40, 291.05, 27_940.80, 8.44),
        ("GE", "GE Aerospace", 118, 214.10, 226.80, 26_762.40, 5.93),
        ("APH", "Amphenol", 74, 341.20, 352.60, 26_092.40, 3.34),
    ]
    rows = "".join(
        f'''<tr>
  <td><div class="tk-cell"><span class="av">{t[:2]}</span>
    <span class="tk-d"><b>{t}</b><span>{n}</span></span></div></td>
  <td class="num">{sh}</td>
  <td class="num">{money(cost)}</td>
  <td class="num">{money(last)}</td>
  <td class="num">{money(val)}</td>
  <td class="num {'up' if p > 0 else 'down'}">{pct(p, 2, True)}</td>
</tr>'''
        for t, n, sh, cost, last, val, p in holdings
    )
    return f'''<section class="panel span12">
  <div class="card-body">
    <div class="card-head">
      <div>
        <h2 class="card-title">Momentum</h2>
        <p class="card-sub">Cross-sectional momentum · live since {LIVE["since"]} ·
          separate capital pool</p>
      </div>
      <div style="display:flex;gap:8px">
        <button class="btn btn-ghost" type="button">{svg("refresh")}Rebalance now</button>
        <button class="btn btn-danger" type="button" data-halt-open>{svg("halt")}Halt</button>
      </div>
    </div>
    <div class="metrics metrics-4" style="margin-top:20px">
      <div class="m"><span class="mk">Equity</span><span class="mv">{money(LIVE["equity"])}</span></div>
      <div class="m"><span class="mk">Today</span>
        <span class="mv up">{pct(LIVE["day_pct"], 2, True)}</span></div>
      <div class="m"><span class="mk">Max drawdown</span>
        <span class="mv down">{pct(LIVE["dd"], 2)}</span></div>
      <div class="m"><span class="mk">Gross exposure</span>
        <span class="mv">{LIVE["gross"]:.2f}x</span></div>
    </div>
  </div>
</section>

<section class="panel span8">
  <div class="card-body">
    <h2 class="card-title">Holdings</h2>
    <p class="card-sub">Four positions, equal weight at the last rebalance. Weights drift
      with price between rebalances.</p>
    <div class="tbl-wrap" tabindex="0" role="region" aria-label="Holdings, scrollable">
      <table class="tbl">
        <caption class="sr-only">Current holdings in the Momentum account</caption>
        <thead><tr>
          <th scope="col">Symbol</th>
          <th scope="col" class="num">Shares</th>
          <th scope="col" class="num">Cost</th>
          <th scope="col" class="num">Last</th>
          <th scope="col" class="num">Value</th>
          <th scope="col" class="num">P&amp;L</th>
        </tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  </div>
</section>

<section class="panel span4">
  <div class="card-body">
    <h2 class="card-title">Risk</h2>
    <div class="metrics metrics-2" style="margin-top:16px">
      <div class="m"><span class="mk">Gross</span><span class="mv">{LIVE["gross"]:.2f}x</span></div>
      <div class="m"><span class="mk">Peak gross</span><span class="mv">{LIVE["peak_gross"]:.2f}x</span></div>
      <div class="m"><span class="mk">Cash</span>
        <span class="mv down">{money(LIVE["cash"], 0)}</span></div>
      <div class="m"><span class="mk">Rebalances</span><span class="mv">{LIVE["rebalances"]}</span></div>
      <div class="m"><span class="mk">Realised vol</span>
        <span class="mv">{REGIME["realised_vol"]:.1f}%</span></div>
      <div class="m"><span class="mk">Target vol</span>
        <span class="mv">{REGIME["target_vol"]:.2f}</span></div>
    </div>
    <p class="card-sub" style="margin-top:16px">Cash is negative because the book is
      levered. Financing is charged on that balance at <b>2.5%</b> a year.</p>
  </div>
</section>

<section class="panel span12">
  <div class="card-body">
    <h2 class="card-title">Activity</h2>
    <div class="act" style="margin-top:14px">
      {''.join(f'<div class="act-row"><span class="ad {a["kind"]}"></span>'
               f'<div class="ab"><div class="at">{a["title"]}</div>'
               f'<div class="am">{a["meta"]}</div></div></div>' for a in ACTIVITY)}
    </div>
  </div>
</section>'''


def p_settings() -> str:
    def row(t, s, ctrl):
        return f'''<div class="row">
  <div class="row-b"><div class="row-t">{t}</div><div class="row-s">{s}</div></div>
  <div class="row-c">{ctrl}</div>
</div>'''

    def sw(label, on=False):
        return (f'<button class="switch" type="button" data-switch="{label}" '
                f'aria-checked="{"true" if on else "false"}" '
                f'aria-label="{label}"></button>')

    def sel(opts, cur):
        o = "".join(f'<option{" selected" if v == cur else ""}>{v}</option>' for v in opts)
        return f'<select class="select" aria-label="Choose a value">{o}</select>'

    return f'''<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">Trading</h2>
    <p class="card-sub">What the autotrader is allowed to do. Changes take effect at the
      next cycle.</p>
    <div style="margin-top:18px">
      {row("Autotrader", "Runs a cycle every three seconds while the market is open.",
           sw("Autotrader", True))}
      {row("Paper trading", "Orders are simulated. No broker connection is used and no "
           "real money moves.", sw("Paper trading", True))}
      {row("Rebalance cadence", "Sessions between re-ranks. Seven is the tested value; "
           "ten and fourteen both score worse.", sel(["5", "7", "10", "14"], "7"))}
      {row("Positions", "Names held at once. Four is the tested value.", sel(["2", "3", "4", "6", "8"], "4"))}
      {row("Leverage ceiling", "Maximum gross exposure before the volatility target "
           "cuts it.", sel(["2.00x", "2.50x", "3.00x", "3.50x", "4.00x"], "3.50x"))}
    </div>
  </div>
</section>

<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">Risk</h2>
    <p class="card-sub">The limits that stop a bad day from becoming a bad year.</p>
    <div style="margin-top:18px">
      {row("Volatility target", "Gross exposure is scaled to land near this level.",
           sel(["0.75", "0.99", "1.25"], "0.99"))}
      {row("Regime filter", "Eleven moving-average windows vote. A majority risk-off "
           "vote cuts gross exposure.", sw("Regime filter", True))}
      {row("Per-name caps", "No single holding may exceed its cap.", sw("Per-name caps", True))}
      {row("Daily loss limit", "Halt for the session if the book loses more than this.",
           sel(["2%", "3%", "5%", "Off"], "5%"))}
      {row("Max drawdown halt", "Flatten everything if the book falls this far from its "
           "peak.", sel(["15%", "20%", "25%", "Off"], "25%"))}
    </div>
  </div>
</section>

<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">Costs</h2>
    <p class="card-sub">Every result on this site is quoted after these. They are the
      difference between the backtest and the ladder.</p>
    <div style="margin-top:18px">
      {row("Financing rate", "Charged on borrowed cash. Fed funds plus 1.5% is the "
           "realistic figure; 2.5% is the tested one.", sel(["2.50%", "3.00%", "3.50%", "4.00%"], "2.50%"))}
      {row("Half-spread", "Paid on every fill. Measured at 3.47 basis points weighted "
           "across the book.", sel(["2.00 bp", "3.47 bp", "5.00 bp"], "3.47 bp"))}
      {row("Slippage model", "How the fill price is derived from the next bar.",
           sel(["Next open", "Next VWAP", "Next close"], "Next open"))}
    </div>
  </div>
</section>

<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">Session</h2>
    <p class="card-sub">How long you stay signed in, and what the interface does.</p>
    <div style="margin-top:18px">
      {row("Sign out after", "Idle timeout. Never means the session lasts until you "
           "sign out by hand.", sel(["15 minutes", "1 hour", "8 hours", "Never"], "Never"))}
      {row("Theme", "Dark or light. Follows your last choice on this device.",
           sel(["Dark", "Light"], "Dark"))}
      {row("Developer mode", "Shows the simulator and raw engine output.",
           sw("Developer mode"))}
      {row("Reduced motion", "Follows your operating system setting automatically.",
           '<span class="chip">System</span>')}
    </div>
  </div>
</section>

<section class="panel span12">
  <div class="card-body">
    <h2 class="card-title">Danger zone</h2>
    <p class="card-sub">These stop trading. They do not close positions unless stated.</p>
    <div style="margin-top:18px">
      {row("Halt all trading", "Flattens every position in every account at the next "
           "open and stops the autotrader.",
           '<button class="btn btn-danger" type="button" data-halt-open>Halt trading</button>')}
      {row("Reset to defaults", "Restores every setting on this page to the tested "
           "baseline. Does not touch positions.",
           '<button class="btn btn-ghost" type="button">Reset</button>')}
    </div>
  </div>
</section>'''


# ============================================================================
# states — standalone, own markup, same tokens
# ============================================================================

def p_states() -> str:
    def block(title, sub, inner):
        return f'''<section class="panel span6">
  <div class="card-body">
    <h2 class="card-title">{title}</h2>
    <p class="card-sub">{sub}</p>
    <div style="margin-top:16px">{inner}</div>
  </div>
</section>'''

    empty = f'''<div class="empty">
  <span class="e-ico">{svg("empty")}</span>
  <div class="e-t">No positions</div>
  <p class="e-s">The book is flat. This happens between a halt and the next rebalance,
    or when the regime vote is fully risk-off.</p>
</div>'''

    err = f'''<div class="empty">
  <span class="e-ico" style="color:var(--neg)">{svg("alert")}</span>
  <div class="e-t">Price feed unavailable</div>
  <p class="e-s">The last successful update was 14 minutes ago. Rankings are frozen at
    that timestamp and no orders will be placed until the feed recovers.</p>
  <button class="btn btn-ghost" type="button" style="margin-top:8px">{svg("refresh")}Retry</button>
</div>'''

    loading = '''<div class="empty">
  <span class="e-ico"><span style="width:18px;height:18px;border-radius:50%;
    border:2px solid var(--line-2);border-top-color:var(--t1);
    animation:spin 700ms linear infinite;display:block"></span></span>
  <div class="e-t">Loading positions</div>
  <p class="e-s">Fetching the current book from the broker.</p>
</div>
<style>@keyframes spin{to{transform:rotate(360deg)}}</style>'''

    denied = f'''<div class="empty">
  <span class="e-ico">{svg("lock")}</span>
  <div class="e-t">Developer mode required</div>
  <p class="e-s">This screen exposes raw engine output. Turn on developer mode in
    Settings to see it.</p>
</div>'''

    return f'''<section class="panel span12">
  <div class="card-body">
    <h2 class="card-title">States</h2>
    <p class="card-sub">Every screen has four states. They are shown here together so
      they can be reviewed in one pass, in both themes.</p>
  </div>
</section>

{block("Empty", "Nothing to show, and a reason why.", empty)}
{block("Error", "Something failed, what it was, and what happens next.", err)}
{block("Loading", "Work in progress, with the thing being fetched named.", loading)}
{block("Gated", "A screen you cannot see yet, and how to unlock it.", denied)}

<section class="panel span12">
  <div class="card-body">
    <h2 class="card-title">Badges and status</h2>
    <p class="card-sub">Colour is never the only signal — every badge carries a word.</p>
    <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:16px">
      {badge("Healthy", "pos")}{badge("Degraded", "warn")}{badge("Halted", "neg")}
      {badge("Idle")}{badge("Risk-on", "pos")}{badge("Risk-off", "neg")}
      <span class="status"><span class="sd"></span>Autotrader running</span>
      <span class="status warn"><span class="sd"></span>Feed delayed</span>
      <span class="status off"><span class="sd"></span>Market closed</span>
    </div>
  </div>
</section>'''


# ============================================================================
# registry
# ============================================================================

PAGES = [
    ("desk-v12.html", "Desk", "desk", p_desk,
     '<button class="scope" type="button"><span class="sd"></span>Momentum</button>',
     '<button class="btn btn-ghost" type="button">Refresh</button>'),
    ("signals-v12.html", "Signals", "signals", p_signals, "", ""),
    ("universe-v12.html", "Universe", "universe", p_universe, "", ""),
    ("how-v12.html", "How it works", "how", p_how, "", ""),
    ("simulator-v12.html", "Simulator", "sim", p_simulator, "", ""),
    ("accounts-v12.html", "All accounts", "", p_accounts, "", ""),
    ("account-v12.html", "Momentum", "", p_account, "", ""),
    ("settings-v12.html", "Settings", "settings", p_settings, "", ""),
    ("states-v12.html", "States", "", p_states, "", ""),
]


def build() -> dict[str, str]:
    out = {}
    for slug, title, active, fn, scope, actions in PAGES:
        out[slug] = page(slug, title, active, fn(), scope, actions)
    return out


def main() -> int:
    check = "--check" in sys.argv
    pages = build()
    bad = 0
    for slug, html in pages.items():
        path = HERE / slug
        if check:
            old = path.read_text(encoding="utf-8") if path.exists() else ""
            if old != html:
                print(f"STALE  {slug}")
                bad += 1
            else:
                print(f"ok     {slug}")
        else:
            path.write_text(html, encoding="utf-8")
            print(f"wrote  {slug}  {len(html):,} B")
    if check and bad:
        print(f"\n{bad} page(s) stale — run `py _build.py`")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
