"""Build the v12 page set.

One shell, eight pages. The rail, topbar and statusbar are emitted from a single
function so they cannot drift between pages — which is exactly the failure mode
the production app has (14 pages, 7 destinations, five re-implemented blocks).

    py _build.py            write every page
    py _build.py desk       write one page

Output is plain standalone HTML that links v12.css + v12.js. No inline <style>.
"""
import random
import sys
from pathlib import Path

OUT = Path(__file__).parent

# ---------------------------------------------------------------- icons
# 24x24, stroke-only, 1.8 weight — matches .ico svg in v12.css
I = {
    "desk": '<rect x="3" y="3" width="7.5" height="7.5" rx="2"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="2"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="2"/><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="2"/>',
    "accounts": '<rect x="2.5" y="5.5" width="19" height="13" rx="3"/><path d="M2.5 10h19"/><path d="M6.5 14.5h3.5"/>',
    "how": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.3a2.6 2.6 0 1 1 3.6 2.4c-.8.35-1.1.95-1.1 1.7v.3"/><circle cx="12" cy="17.2" r=".95" fill="currentColor" stroke="none"/>',
    "check": '<path d="m4.5 12.5 5 5L19.5 6.5"/>',
    "dev": '<path d="m8 8-4 4 4 4"/><path d="m16 8 4 4-4 4"/>',
    "signals": '<path d="M3 15l5-5 4 4 9-9"/><path d="M16 5h5v5"/>',
    "universe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a15 15 0 0 1 0 18a15 15 0 0 1 0-18Z"/>',
    "regime": '<path d="M3 18a9 9 0 1 1 18 0"/><path d="m12 14 4.5-4.5"/><circle cx="12" cy="14" r="1.6"/>',
    "simulator": '<path d="M4 19V9"/><path d="M9 19V5"/><path d="M14 19v-6"/><path d="M19 19V8"/><path d="M2 19h20"/>',
    "settings": '<circle cx="12" cy="12" r="3.2"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09A1.7 1.7 0 0 0 8.9 19.4a1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.6 8.9a1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34H9a1.7 1.7 0 0 0 1-1.55V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V9a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.51 1Z"/>',
    "out": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
    "sun": '<circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.2M12 19.3v2.2M4.2 4.2l1.6 1.6M18.2 18.2l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.2 19.8l1.6-1.6M18.2 5.8l1.6-1.6"/>',
    "moon": '<path d="M20.5 14.3A8.5 8.5 0 0 1 9.7 3.5a8.5 8.5 0 1 0 10.8 10.8Z"/>',
    "sync": '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
    "run": '<path d="m5 3 14 9-14 9V3Z"/>',
    "halt": '<rect x="6" y="6" width="12" height="12" rx="2.5"/>',
    "chev": '<path d="m6 9 6 6 6-6"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "up": '<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>',
    "down": '<path d="M12 5v14"/><path d="m19 12-7 7-7-7"/>',
    "inbox": '<path d="M3 12h5l2 3h4l2-3h5"/><path d="M5.5 5h13l2.5 7v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-5Z"/>',
    "bell": '<path d="M18 8.5a6 6 0 1 0-12 0c0 5.5-2 6.5-2 6.5h16s-2-1-2-6.5"/><path d="M10.2 19.5a2 2 0 0 0 3.6 0"/>',
    "lock": '<rect x="4.5" y="10.5" width="15" height="10" rx="2.5"/><path d="M8 10.5v-3a4 4 0 0 1 8 0v3"/>',
    "display": '<circle cx="12" cy="12" r="3"/><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z"/>',
}

NAV = [
    ("desk", "Overview", "desk-v12.html", False),
    ("signals", "Signals", "signals-v12.html", False),
    ("universe", "Universe", "universe-v12.html", False),
    ("how", "How it works", "how-v12.html", False),
    ("simulator", "Simulator", "simulator-v12.html", True),
]

# An account is a whole separate book, not a page inside one. The rail foot owns
# the switcher; the topbar no longer carries a second copy of it.
ACCOUNTS = [
    ("C", "Core", "V10.1 · Calm", "$104,382", "account-v12.html"),
    ("M", "Momentum", "V8 · 4 names", "$61,205", "account-v12.html"),
    ("H", "Hedge", "V10.1 · Risk off", "$48,900", "account-v12.html"),
]


def svg(name, size=20, cls=""):
    c = f' class="{cls}"' if cls else ""
    return (f'<svg{c} aria-hidden="true" focusable="false" width="{size}" height="{size}" '
            f'viewBox="0 0 24 24">{I[name]}</svg>')


# ---------------------------------------------------------------- shell parts
def rail(active, current="Core"):
    sub = next((s for _, n, s, _, _ in ACCOUNTS if n == current), "")
    items = []
    for key, label, href, dev in NAV:
        on = " on" if key == active else ""
        cur = ' aria-current="page"' if key == active else ""
        devattr = " data-dev-only" if dev else ""
        tag = ' <em class="dev-tag">dev</em>' if dev else ""
        items.append(
            f'      <a class="nav-item{on}" href="{href}" aria-label="{label}"{cur}{devattr}>\n'
            f'        <span class="ico">{svg(key)}</span>\n'
            f'        <span class="txt">{label}{tag}</span>\n'
            f'      </a>')
    set_on = " on" if active == "settings" else ""
    return f'''<aside class="rail">
  <div class="rail-inner">
    <div class="logo-row">
      <div class="logo" aria-hidden="true">I</div>
      <span class="wordmark">Instrument</span>
    </div>

    <nav class="nav" aria-label="Primary">
{chr(10).join(items)}
    </nav>

    <div class="rail-foot">
      <button class="nav-item acct" id="acct" type="button"
              aria-haspopup="menu" aria-expanded="false" aria-controls="acct-pop"
              aria-label="Account menu, current: {current}">
        <span class="ico acct-av">{current[0]}</span>
        <span class="txt acct-txt"><b>{current}</b><small>{sub}</small></span>
        <svg class="acct-cv" aria-hidden="true" focusable="false" viewBox="0 0 24 24">{I["chev"]}</svg>
      </button>
    </div>
  </div>
</aside>

<div class="acct-pop" id="acct-pop" role="menu" aria-labelledby="acct" hidden>
  <div class="acct-pop-head">
    <span class="pf-av">{current[0]}</span>
    <div>
      <div class="acct-n">{current}</div>
      <div class="acct-s">{sub}</div>
    </div>
  </div>
  <div class="acct-pop-sep"></div>
  <button class="acct-mi" id="acct-switch" type="button" role="menuitem">
    {svg("accounts", 15)} Switch account
  </button>
  <a class="acct-mi" href="settings-v12.html" role="menuitem">
    {svg("settings", 15)} Settings
  </a>
  <div class="acct-pop-sep"></div>
  <a class="acct-mi danger" href="#" role="menuitem">
    {svg("out", 15)} Log out
  </a>
</div>'''


def acct_modal(current="Core"):
    rows = []
    for av, name, sub, val, href in ACCOUNTS:
        on = " on" if name == current else ""
        cur = ' aria-current="true"' if name == current else ""
        ck = svg("check", 14) if name == current else ""
        rows.append(
            f'      <a class="acct-row{on}" href="{href}"{cur}>\n'
            f'        <span class="pf-av">{av}</span>\n'
            f'        <span class="acct-main"><span class="acct-n">{name}</span>'
            f'<span class="acct-s">{sub}</span></span>\n'
            f'        <span class="acct-v">{val}</span>\n'
            f'        <span class="acct-ck">{ck}</span>\n'
            f'      </a>')
    return f'''<div class="modal" id="acct-modal" role="dialog" aria-modal="true" aria-labelledby="acct-t" hidden>
  <div class="sheet">
    <h2 id="acct-t">Accounts</h2>
    <p class="m-sub">Each account is a separate book — its own capital, its own strategy,
      its own orders. Switching changes what every page shows.</p>
    <div class="acct-list">
{chr(10).join(rows)}
    </div>
    <div class="m-foot">
      <a class="btn btn-ghost" href="accounts-v12.html">Manage accounts</a>
      <button class="btn btn-primary">{svg("plus", 13)} New account</button>
    </div>
  </div>
</div>'''


def topbar(title, chip, actions="", clock=True):
    ck = '''    <div class="clock">
      <span class="dot"></span>
      <span>Open <b>11:47 ET</b></span>
      <span class="sep"></span>
      <span class="muted">Decision <b>16:00 ET</b> · 4h 13m</span>
    </div>

''' if clock else ""
    return f'''  <header class="topbar">
    <div class="brand">
      <h1>{title}</h1>
      <span class="chip">{chip}</span>
    </div>
    <div class="spacer"></div>

{ck}    <div class="status"><span class="pulse"></span>Model running</div>

    <button class="btn btn-ghost theme-btn" id="theme" type="button" aria-label="Switch to light mode">
      <svg class="i-sun" aria-hidden="true" focusable="false" width="13" height="13" viewBox="0 0 24 24">{I["sun"]}</svg>
      <svg class="i-moon" aria-hidden="true" focusable="false" width="13" height="13" viewBox="0 0 24 24" style="display:none">{I["moon"]}</svg>
      <span class="theme-lbl">Light</span>
    </button>
{actions}    <button class="btn btn-danger" id="halt" type="button">
      {svg("halt", 13)}
      Halt
    </button>
  </header>'''


def statusbar(left, right):
    return f'''  <footer class="statusbar">
    <div class="sb">
      <div>{left}</div>
      <div>{right}</div>
    </div>
  </footer>'''


HALT_MODAL = '''<div class="modal" id="halt-modal" role="dialog" aria-modal="true" aria-labelledby="halt-t" hidden>
  <div class="sheet">
    <h2 id="halt-t">Halt all trading?</h2>
    <p class="m-sub">Every account stops evaluating at the close. Open positions are
      left untouched — nothing is sold. You can resume from Settings.</p>
    <div class="m-foot">
      <button class="btn btn-ghost" data-close>Cancel</button>
      <button class="btn btn-danger">Halt 3 accounts</button>
    </div>
  </div>
</div>'''

COMMON_JS = '''<script src="v12.js?v=18"></script>
<script>
/* modals — confirm, never one click */
(() => {
  const wire = (id, opener) => {
    const m = document.getElementById(id);
    const o = document.getElementById(opener);
    if (!m || !o) return;
    const open = () => {
      m.hidden = false;
      (m.querySelector('[data-close]') || m.querySelector('a,button')).focus();
    };
    const shut = () => { m.hidden = true; o.focus(); };
    o.addEventListener('click', open);
    m.addEventListener('click', e => { if (e.target === m || e.target.closest('[data-close]')) shut(); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && !m.hidden) shut(); });
  };
  wire('halt-modal', 'halt');
})();

/* account menu — one button in the rail foot, three destinations.
   The rail is forced open while the menu is up so the popover stays anchored. */
(() => {
  const btn = document.getElementById('acct');
  const pop = document.getElementById('acct-pop');
  const rail = document.querySelector('.rail');
  if (!btn || !pop || !rail) return;
  const shut = () => {
    pop.hidden = true;
    rail.classList.remove('open');
    btn.setAttribute('aria-expanded', 'false');
  };
  btn.addEventListener('click', e => {
    e.stopPropagation();
    const open = pop.hidden;
    pop.hidden = !open;
    rail.classList.toggle('open', open);
    btn.setAttribute('aria-expanded', String(open));
    if (open) pop.querySelector('.acct-mi').focus();
  });
  document.addEventListener('click', e => {
    if (!pop.hidden && !pop.contains(e.target) && !btn.contains(e.target)) shut();
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !pop.hidden) shut(); });

  /* Switch account hands off to the existing account modal */
  const sw = document.getElementById('acct-switch');
  const modal = document.getElementById('acct-modal');
  if (sw && modal) sw.addEventListener('click', () => {
    shut();
    modal.hidden = false;
    (modal.querySelector('[data-close]') || modal.querySelector('a,button')).focus();
  });
})();
</script>'''


def page(name, title, active, body, script="", current="Core", chip="Paper · v10.1",
         actions="", sb_left="", sb_right="", clock=True, overlay="", main_attrs=""):
    return f'''<!DOCTYPE html>
<html lang="en" data-dev="on">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Instrument — {title}</title>
<link rel="stylesheet" href="v12.css?v=18">
</head>
<body>

{rail(active, current)}

<div class="shell">

{topbar(title, chip, actions, clock)}

  <main class="grid"{main_attrs}>
{body}
  </main>
{overlay}

{statusbar(sb_left, sb_right)}
</div>

{HALT_MODAL}

{acct_modal(current)}

{COMMON_JS}
{script}</body>
</html>
'''


# ---------------------------------------------------------------- helpers
def spark(seed, n=26, w=200, h=38):
    """Deterministic upward-drifting walk, as an SVG path."""
    rnd = random.Random(seed)
    v, pts = 0.0, []
    for _ in range(n):
        v += rnd.uniform(-1, 1) + 0.16
        pts.append(v)
    lo, hi = min(pts), max(pts)
    rng = (hi - lo) or 1.0
    return " ".join(
        f"{'M' if i == 0 else 'L'}{i / (n - 1) * w:.1f} {h - 2 - (p - lo) / rng * (h - 4):.1f}"
        for i, p in enumerate(pts))


def issuer(tk):
    return f'<span class="issuer">{tk[:2]}</span>'


def tk_cell(tk, desc):
    return (f'<div class="tk-cell">{issuer(tk)}'
            f'<div><div class="tk-n">{tk}</div><div class="tk-d">{desc}</div></div></div>')


# ---------------------------------------------------------------- pages
def desk_body():
    return '''    <!-- ===== KPI cards =====
         One card per figure. Every number here is the account's own record, not
         the backtest — the backtest lives on the account page, labelled as such. -->
    <section class="panel kpi span3">
      <div class="kpi-top"><span class="kpi-ico">''' + svg("signals", 14) + '''</span><span class="kpi-k">Annualised</span></div>
      <div class="kpi-v"><span class="kpi-n">74.95<small>%</small></span></div>
    </section>

    <section class="panel kpi span3">
      <div class="kpi-top"><span class="kpi-ico">''' + svg("down", 14) + '''</span><span class="kpi-k">Max drawdown</span></div>
      <div class="kpi-v"><span class="kpi-n neg">−1.80<small>%</small></span></div>
    </section>

    <section class="panel kpi span3">
      <div class="kpi-top"><span class="kpi-ico">''' + svg("simulator", 14) + '''</span><span class="kpi-k">Gross exposure</span></div>
      <div class="kpi-v"><span class="kpi-n">1.00<small>×</small></span></div>
    </section>

    <section class="panel kpi span3">
      <div class="kpi-top"><span class="kpi-ico">''' + svg("inbox", 14) + '''</span><span class="kpi-k">Open orders</span></div>
      <div class="kpi-v"><span class="kpi-n">2</span></div>
    </section>

    <!-- ===== hero ===== -->
    <section class="panel hero deep span8">
      <div class="hero-top">
        <div>
          <div class="lbl">Equity · Core</div>
          <div class="eq-num">$104,382.19</div>
          <div class="eq-row">
            <span class="delta up">
              <svg aria-hidden="true" focusable="false" viewBox="0 0 24 24"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg>
              +6.40%
            </span>
            <span class="eq-meta"><b>+$6,289.54</b> since 13 Nov · <b>+$1,542.26</b> today</span>
          </div>
        </div>
        <div class="seg" role="tablist" aria-label="Chart range">
          <button role="tab" aria-selected="false">1M</button>
          <button role="tab" aria-selected="false">3M</button>
          <button role="tab" aria-selected="false">6M</button>
          <button role="tab" aria-selected="false">1Y</button>
          <button role="tab" aria-selected="true" class="on">All</button>
        </div>
      </div>

      <div class="chart" id="chart">
        <svg id="svg" aria-label="Equity, last 28 sessions" role="img"></svg>
        <div class="tip" id="tip"><span class="t"></span><b></b></div>
      </div>
    </section>

    <!-- ===== position ===== -->
    <section class="panel pos span4">
      <div class="pos-head">
        <div class="lbl">Position</div>
        <span class="chip">1 of 1</span>
      </div>

      <div class="pos-id">
        <div class="issuer">TQ</div>
        <div>
          <div class="tk">TQQQ</div>
          <div class="tk-sub">3× daily reset · ProShares</div>
        </div>
      </div>

      <div class="pos-val">$104,382.19</div>
      <div class="pos-pnl">+$2,110.40 <span class="pct">+2.06%</span></div>

      <div class="kv">
        <div><div class="k">Shares</div><div class="v">1,842</div></div>
        <div><div class="k">Last</div><div class="v">$56.68</div></div>
      </div>

      <div class="weight">
        <svg class="ring" viewBox="0 0 34 34" aria-hidden="true">
          <circle class="trk" cx="17" cy="17" r="14"/>
          <circle class="val" cx="17" cy="17" r="14" stroke-dasharray="87.96 87.96"/>
        </svg>
        <div class="txt"><b>100.0%</b>of account equity · 1.00× gross</div>
      </div>

      <button class="sell">Sell TQQQ</button>
    </section>

    <!-- ===== regime ===== -->
    <section class="panel regime deep span7">
      <div class="rg-head">
        <div class="lbl">Regime</div>
        <span class="chip">5 states · evaluated at the close</span>
      </div>

      <div class="rg-now">
        <span class="name">Calm</span>
        <span class="age"><b>3 sessions</b> · since 9 Dec</span>
      </div>

      <div class="machine">
        <button class="node"><span class="pip"><i></i></span><span class="nm">Risk off</span><span class="tk2">BIL</span></button>
        <button class="node"><span class="pip"><i></i></span><span class="nm">Dip</span><span class="tk2">QLD</span></button>
        <button class="node on"><span class="pip"><i></i></span><span class="nm">Calm</span><span class="tk2">TQQQ</span></button>
        <button class="node"><span class="pip"><i></i></span><span class="nm">Elevated</span><span class="tk2">QLD</span></button>
        <button class="node"><span class="pip"><i></i></span><span class="nm">Choppy</span><span class="tk2">QQQ</span></button>
      </div>

      <div class="gauge">
        <div class="gauge-head">
          <div class="now">0.184<small>vol</small></div>
          <div class="lim">step to Elevated at <b>0.20</b> · panic at <b>0.60</b></div>
        </div>

        <div class="gtrack">
          <div class="gmark" style="left:30.7%">0.184</div>
          <div class="z z1"></div><div class="z z2"></div><div class="z z3"></div>
          <div class="gtick" style="left:33.333%"><span>0.20</span></div>
          <div class="gtick" style="left:53.333%"><span>0.32</span></div>
          <div class="gtick" style="left:100%"><span>0.60</span></div>
        </div>

        <div class="trig">
          <div><div class="k">QQQ vs 200-day</div><div class="v up">+4.20%</div></div>
          <div><div class="k">Closes below 200-day</div><div class="v">0 of 5</div></div>
          <div><div class="k">Panic vol trigger</div><div class="v">0.60 vol</div></div>
          <div><div class="k">Re-entry buffer</div><div class="v">1.25%</div></div>
        </div>
      </div>
    </section>

    <!-- ===== activity ===== -->
    <section class="panel act span5">
      <div class="rg-head">
        <div class="lbl">Activity</div>
        <span class="chip">5 events · since 13 Nov</span>
      </div>

      <ul class="feed">
        <li class="fr hot"><span class="d">9 Dec</span><span class="e">Entered Calm</span><span class="v">1,842 TQQQ</span></li>
        <li class="fr"><span class="d">8 Dec</span><span class="e">Vol fell below the 0.20 step</span><span class="v">0.191 vol</span></li>
        <li class="fr"><span class="d">4 Dec</span><span class="e">Held Choppy</span><span class="v">3 of 5 closes</span></li>
        <li class="fr"><span class="d">28 Nov</span><span class="e">Exited Elevated</span><span class="v">1,204 QLD</span></li>
        <li class="fr"><span class="d">13 Nov</span><span class="e">Paper window opened</span><span class="v">$200,000.00</span></li>
      </ul>

      <div class="next-up">
        <span class="lbl">Next</span>
        <span class="nx">Evaluation at the close</span>
        <span class="nv">16:05 ET</span>
      </div>
    </section>

    <!-- ===== open orders ===== -->
    <section class="panel span12">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">Open orders</div>
            <div class="card-sub">Queued for the next open · 09:30 ET</div>
          </div>
          <a class="btn btn-ghost btn-sm" href="account-v12.html">All orders</a>
        </div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr>
              <th>Symbol</th><th>Side</th><th class="num">Qty</th>
              <th class="num">Limit</th><th class="num">Est. value</th><th>Status</th>
              <th class="act-col">Action</th>
            </tr></thead>
            <tbody>
              <tr>
                <td>''' + tk_cell("TQQQ", "3× QQQ · ProShares") + '''</td>
                <td><span class="badge badge-pos badge-dot">Buy</span></td>
                <td class="num">412</td>
                <td class="num">$56.68</td>
                <td class="num strong">$23,352.16</td>
                <td><span class="badge">Queued</span></td>
                <td class="act-col"><button class="btn btn-ghost btn-sm">Cancel</button></td>
              </tr>
              <tr>
                <td>''' + tk_cell("QLD", "2× QQQ · ProShares") + '''</td>
                <td><span class="badge badge-neg badge-dot">Sell</span></td>
                <td class="num">180</td>
                <td class="num">$104.20</td>
                <td class="num strong">$18,756.00</td>
                <td><span class="badge">Queued</span></td>
                <td class="act-col"><button class="btn btn-ghost btn-sm">Cancel</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
'''


def desk_script():
    return '''<script>
/* ---------- data ---------- */
const SEQ = [0.42,0.52,-0.6,0.62,0.73,-1.2,0.83,0.93,1.04,-0.9,1.14,1.25,0.31,-1.8,0.52,0.62,-0.4,0.73,0.83,-1.1,0.93,0.42,-0.2,-0.7,0.52,0.62,-0.5,0.73];
const BASE = 200000.00;

const DATES = (() => {
  const out = [], d = new Date(Date.UTC(2026,11,11));
  while (out.length < 28) {
    const w = d.getUTCDay();
    if (w !== 0 && w !== 6) out.unshift(new Date(d));
    d.setUTCDate(d.getUTCDate() - 1);
  }
  return out;
})();

const EQ = [BASE];
SEQ.forEach(s => EQ.push(EQ[EQ.length-1] * (1 + s/100)));

const ec = EquityChart({
  chart: document.getElementById('chart'),
  svg:   document.getElementById('svg'),
  tip:   document.getElementById('tip'),
  values: EQ, base: BASE, dates: DATES,
});
window.__redrawChart = ec.redraw;
</script>
'''


def p_desk():
    return page("desk", "Overview", "desk", desk_body(), desk_script(),
                sb_left='Last sync <b>14:32 ET</b><span class="mid"> · <b>1</b> position · gross <b>1.00×</b> · <span class="dot"></span>paper · v10.1</span>',
                sb_right='Next evaluation <b>16:05 ET</b>')


def p_accounts():
    cards = []
    data = [
        ("C", "Core", "V10.1 · Calm", "$104,382.19", "+6.40%", "+$6,289.54", "1 position", "1.00× gross", 11, True),
        ("M", "Momentum", "V8 · 4 names", "$61,204.88", "+2.11%", "+$1,264.02", "4 positions", "1.42× gross", 22, False),
        ("H", "Hedge", "V10.1 · Risk off", "$48,900.02", "−0.42%", "−$206.11", "0 positions", "0.00× gross", 33, False),
    ]
    for av, name, kind, eq, pct, abs_, pos, gross, seed, on in data:
        up = not pct.startswith("−")
        cards.append(f'''      <section class="panel pf-card{' on' if on else ''} span4">
        <div class="pf-top">
          <span class="pf-av">{av}</span>
          <div>
            <div class="pf-name">{name}</div>
            <div class="pf-kind">{kind}</div>
          </div>
          <div class="spacer"></div>
          <span class="badge {'badge-pos badge-dot' if up else ''}">{'Running' if up else 'Cash'}</span>
        </div>

        <div class="pf-eq">{eq}</div>
        <div class="pf-d {'up' if up else 'down'}">{pct} <span class="pct">{abs_} since 13 Nov</span></div>

        <svg class="spark{' neg' if not up else ''}" viewBox="0 0 200 38" preserveAspectRatio="none" aria-hidden="true">
          <path d="{spark(seed)}"/>
        </svg>

        <div class="pf-foot">
          <span>{pos}</span><span>·</span><span>{gross}</span>
          <span class="spacer"></span>
          <a class="btn btn-ghost btn-sm" href="account-v12.html">Open</a>
        </div>
      </section>''')

    body = f'''    <section class="panel span12">
      <div class="card-body">
        <div class="toolbar">
          <div class="search">
            {svg("search", 14)}
            <input class="input" type="search" placeholder="Search accounts" aria-label="Search accounts">
          </div>
          <div class="seg" role="group" aria-label="Filter by state">
            <button class="on">All 3</button><button>Running 2</button><button>Cash 1</button>
          </div>
          <div class="spacer"></div>
          <button class="btn btn-primary">{svg("plus", 13)} New account</button>
        </div>
        <p class="card-sub">Each account is a separate book — its own capital, its own
          strategy, its own regime state and its own orders. They never share positions.</p>
      </div>
    </section>

{chr(10).join(cards)}

    <section class="panel span12">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">Run history</div>
            <div class="card-sub">Every evaluation, newest first</div>
          </div>
          <span class="chip">last 24h</span>
        </div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr>
              <th>Account</th><th>Started</th><th class="num">Duration</th>
              <th>Outcome</th><th class="num">Orders</th><th>Status</th>
            </tr></thead>
            <tbody>
              <tr><td class="strong">Core</td><td>14:32:04</td><td class="num">1.8s</td>
                <td>Held Calm</td><td class="num">0</td><td><span class="badge badge-pos badge-dot">Ok</span></td></tr>
              <tr><td class="strong">Momentum</td><td>14:32:06</td><td class="num">4.2s</td>
                <td>Rebalanced 4 names</td><td class="num">8</td><td><span class="badge badge-pos badge-dot">Ok</span></td></tr>
              <tr><td class="strong">Hedge</td><td>14:32:11</td><td class="num">0.9s</td>
                <td>Held Risk off</td><td class="num">0</td><td><span class="badge badge-pos badge-dot">Ok</span></td></tr>
              <tr><td class="strong">Core</td><td>09:30:02</td><td class="num">2.1s</td>
                <td>Filled 2 orders</td><td class="num">2</td><td><span class="badge badge-pos badge-dot">Ok</span></td></tr>
              <tr><td class="strong">Momentum</td><td>09:30:05</td><td class="num">3.7s</td>
                <td>Filled 8 orders</td><td class="num">8</td><td><span class="badge badge-warn badge-dot">Slippage</span></td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
'''
    return page("accounts", "Accounts", "accounts", body,
                sb_left='<b>3</b> accounts · <b>5</b> positions · gross <b>1.48×</b> · <span class="dot"></span>paper · v10.1',
                sb_right='Last run <b>14:32 ET</b>')


def p_account():
    holdings = [
        ("TQQQ", "3× QQQ · ProShares", "Calm", "1,842", "$56.68", "$104,382.19", "100.0%", "+$2,110.40", "+2.06%"),
    ]
    rows = "".join(f'''              <tr>
                <td>{tk_cell(t, d)}</td>
                <td><span class="badge">{s}</span></td>
                <td class="num">{q}</td>
                <td class="num">{px}</td>
                <td class="num strong">{val}</td>
                <td class="num">{w}</td>
                <td class="num up">{pnl}</td>
                <td class="num up">{pct}</td>
                <td><div class="row-act"><button class="btn btn-ghost btn-sm">Sell</button></div></td>
              </tr>''' for t, d, s, q, px, val, w, pnl, pct in holdings)

    body = f'''    <section class="panel span12">
      <div class="card-body">
        <div class="card-head">
          <div style="display:flex;align-items:center;gap:14px">
            <span class="pf-av pf-av-lg">C</span>
            <div>
              <div class="card-title" style="font-size:var(--fs-20);letter-spacing:-.03em">Core</div>
              <div class="card-sub">V10.1 leveraged rotation · paper · opened 13 Nov 2026</div>
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <button class="btn btn-ghost">{svg("sync", 13)} Sync</button>
            <button class="btn btn-ghost">{svg("run", 13)} Run cycle</button>
            <button class="btn btn-danger">Liquidate all</button>
          </div>
        </div>

        <div class="metrics metrics-4" style="margin-top:18px">
          <div class="m"><span class="mk">Equity</span><span class="mv">$104,382.19</span></div>
          <div class="m"><span class="mk">Day P&amp;L</span><span class="mv up">+$1,204.55</span></div>
          <div class="m"><span class="mk">Gross exposure</span><span class="mv">1.00×</span></div>
          <div class="m"><span class="mk">Regime</span><span class="mv">Calm · 3 sessions</span></div>
        </div>
      </div>
    </section>

    <section class="panel span8">
      <div class="card-body">
        <div class="tabs" role="tablist" aria-label="Account sections">
          <button class="tab on" role="tab" aria-selected="true" data-tab="holdings">Holdings</button>
          <button class="tab" role="tab" aria-selected="false" data-tab="orders">Orders</button>
          <button class="tab" role="tab" aria-selected="false" data-tab="trades">Trades</button>
          <button class="tab" role="tab" aria-selected="false" data-tab="risk">Risk</button>
          <button class="tab" role="tab" aria-selected="false" data-tab="config">Config</button>
        </div>

        <div class="tabpanel" id="tab-holdings" style="margin-top:16px">
          <div class="tbl-wrap">
            <table class="tbl">
              <thead><tr>
                <th>Symbol</th><th>Sleeve</th><th class="num">Shares</th><th class="num">Last</th>
                <th class="num">Value</th><th class="num">Weight</th><th class="num">P&amp;L</th>
                <th class="num">%</th><th></th>
              </tr></thead>
              <tbody>
{rows}
              </tbody>
            </table>
          </div>
        </div>

        <div class="tabpanel" id="tab-orders" style="margin-top:16px" hidden>
          <div class="tbl-wrap">
            <table class="tbl">
              <thead><tr>
                <th>Symbol</th><th>Side</th><th class="num">Qty</th><th class="num">Limit</th>
                <th class="num">Est. value</th><th>Placed</th><th>Status</th><th></th>
              </tr></thead>
              <tbody>
                <tr>
                  <td>{tk_cell("TQQQ", "3× QQQ · ProShares")}</td>
                  <td><span class="badge badge-pos badge-dot">Buy</span></td>
                  <td class="num">412</td><td class="num">$56.68</td>
                  <td class="num strong">$23,352.16</td><td>14:32</td>
                  <td><span class="badge">Queued</span></td>
                  <td><div class="row-act"><button class="btn btn-ghost btn-sm">Cancel</button></div></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="tabpanel" id="tab-trades" style="margin-top:16px" hidden>
          <div class="tbl-wrap">
            <table class="tbl">
              <thead><tr>
                <th>Filled</th><th>Symbol</th><th>Side</th><th class="num">Qty</th>
                <th class="num">Price</th><th class="num">Value</th><th class="num">Slippage</th>
              </tr></thead>
              <tbody>
                <tr><td>9 Dec 09:30</td><td class="strong">TQQQ</td>
                  <td><span class="badge badge-pos badge-dot">Buy</span></td>
                  <td class="num">1,842</td><td class="num">$55.53</td>
                  <td class="num strong">$102,271.79</td><td class="num">+1.2 bp</td></tr>
                <tr><td>28 Nov 09:30</td><td class="strong">QLD</td>
                  <td><span class="badge badge-neg badge-dot">Sell</span></td>
                  <td class="num">1,204</td><td class="num">$104.02</td>
                  <td class="num strong">$125,240.08</td><td class="num">−0.8 bp</td></tr>
                <tr><td>13 Nov 09:30</td><td class="strong">BIL</td>
                  <td><span class="badge badge-neg badge-dot">Sell</span></td>
                  <td class="num">1,072</td><td class="num">$91.50</td>
                  <td class="num strong">$98,088.00</td><td class="num">+0.4 bp</td></tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="tabpanel" id="tab-risk" style="margin-top:16px" hidden>
          <div class="metrics">
            <div class="m"><span class="mk">Realised 20-day vol</span><span class="mv">0.184</span></div>
            <div class="m"><span class="mk">Vol target</span><span class="mv">0.99</span></div>
            <div class="m"><span class="mk">Gross exposure ceiling</span><span class="mv">3.50×</span></div>
            <div class="m"><span class="mk">Current gross</span><span class="mv">1.00×</span></div>
            <div class="m"><span class="mk">Max drawdown (backtest)</span><span class="mv down">−25.85%</span></div>
            <div class="m"><span class="mk">Financing rate</span><span class="mv">2.50%</span></div>
            <div class="m"><span class="mk">Cash</span><span class="mv">$0.00</span></div>
          </div>
        </div>

        <div class="tabpanel" id="tab-config" style="margin-top:16px" hidden>
          <div class="metrics">
            <div class="m"><span class="mk">Strategy</span><span class="mv">V10.1 leveraged rotation</span></div>
            <div class="m"><span class="mk">Universe</span><span class="mv">QQQ · QLD · TQQQ · BIL</span></div>
            <div class="m"><span class="mk">Regime windows</span><span class="mv">11-window vote</span></div>
            <div class="m"><span class="mk">Evaluation</span><span class="mv">16:05 ET, weekdays</span></div>
            <div class="m"><span class="mk">Execution</span><span class="mv">Next open, limit</span></div>
            <div class="m"><span class="mk">Starting capital</span><span class="mv">$98,092.65</span></div>
          </div>
        </div>
      </div>
    </section>

    <section class="panel span4">
      <div class="card-body">
        <div class="card-title">Health</div>
        <div class="card-sub">Live state of this instance</div>
        <div class="metrics" style="margin-top:14px">
          <div class="m"><span class="mk">Equity</span><span class="mv">$104,382.19</span></div>
          <div class="m"><span class="mk">Cash</span><span class="mv">$0.00</span></div>
          <div class="m"><span class="mk">Buying power</span><span class="mv">$365,337.67</span></div>
          <div class="m"><span class="mk">Gross exposure</span><span class="mv">1.00×</span></div>
          <div class="m"><span class="mk">Realised vol</span><span class="mv">0.184</span></div>
          <div class="m"><span class="mk">Regime</span><span class="mv">Calm</span></div>
          <div class="m"><span class="mk">Next evaluation</span><span class="mv">16:05 ET</span></div>
        </div>

        <div class="lbl" style="margin-top:20px">Exposure against the ceiling</div>
        <div class="bar" style="margin-top:8px">
          <i class="b-pos" style="width:28.6%"></i><i class="b-mute" style="width:71.4%"></i>
        </div>
        <p class="card-sub" style="margin-top:8px">1.00× of a 3.50× ceiling — the regime
          vote and the vol target are both holding it down.</p>
      </div>
    </section>
'''
    script = '''<script>
/* tabs — roving selection, panels toggled by hidden */
(() => {
  const tabs = [...document.querySelectorAll('.tab')];
  const show = id => {
    tabs.forEach(t => {
      const on = t.dataset.tab === id;
      t.classList.toggle('on', on);
      t.setAttribute('aria-selected', String(on));
      document.getElementById('tab-' + t.dataset.tab).hidden = !on;
    });
  };
  tabs.forEach(t => t.addEventListener('click', () => show(t.dataset.tab)));
})();
</script>
'''
    return page("account", "Core", "accounts", body, script,
                chip="V10.1 · paper",
                sb_left='Account <b>Core</b> · <b>1</b> position · gross <b>1.00×</b> · <span class="dot"></span>paper · v10.1',
                sb_right='Last run <b>14:32 ET</b>')


def p_signals():
    rows = [
        (1, "TQQQ", "3× QQQ · ProShares", "Nasdaq", "2.84", "+18.42%", "0.184", True),
        (2, "QLD", "2× QQQ · ProShares", "Nasdaq", "2.61", "+12.08%", "0.171", True),
        (3, "SPXL", "3× S&P 500 · Direxion", "Broad", "2.19", "+9.74%", "0.163", True),
        (4, "TECL", "3× tech · Direxion", "Sector", "1.88", "+11.30%", "0.241", True),
        (5, "SOXL", "3× semis · Direxion", "Sector", "1.42", "+14.66%", "0.312", False),
        (6, "UPRO", "3× S&P 500 · ProShares", "Broad", "1.31", "+8.02%", "0.158", False),
        (7, "TNA", "3× small cap · Direxion", "Small", "0.94", "+4.11%", "0.226", False),
        (8, "FAS", "3× financials · Direxion", "Sector", "0.71", "+2.88%", "0.274", False),
        (9, "ERY", "−3× energy · Direxion", "Inverse", "−0.42", "−6.20%", "0.298", False),
        (10, "TMF", "3× 20y treasury · Direxion", "Rates", "−0.88", "−3.44%", "0.142", False),
    ]
    trs = "".join(f'''              <tr>
                <td class="num" style="text-align:left;color:var(--t3)">{r}</td>
                <td>{tk_cell(t, d)}</td>
                <td><span class="badge">{s}</span></td>
                <td class="num {'strong' if sel else ''}">{sc}</td>
                <td class="num {'up' if not ret.startswith('−') else 'down'}">{ret}</td>
                <td class="num">{vol}</td>
                <td>{'<span class="badge badge-pos badge-dot">Selected</span>' if sel else '<span class="badge">—</span>'}</td>
              </tr>''' for r, t, d, s, sc, ret, vol, sel in rows)

    body = f'''    <section class="panel span8">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">Today's ranking</div>
            <div class="card-sub">60-day t-stat · evaluated 11 Dec 2026, 16:05 ET</div>
          </div>
          <span class="chip">TOP_N = 4</span>
        </div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr>
              <th>#</th><th>Symbol</th><th>Sleeve</th><th class="num">t-stat</th>
              <th class="num">60d return</th><th class="num">Vol</th><th>Cut</th>
            </tr></thead>
            <tbody>
{trs}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="panel span4">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">Target book</div>
            <div class="card-sub">What the next open will buy</div>
          </div>
        </div>
        <div class="metrics" style="margin-top:14px">
          <div class="m"><span class="mk">TQQQ</span><span class="mv">25.0%</span></div>
          <div class="m"><span class="mk">QLD</span><span class="mv">25.0%</span></div>
          <div class="m"><span class="mk">SPXL</span><span class="mv">25.0%</span></div>
          <div class="m"><span class="mk">TECL</span><span class="mv">25.0%</span></div>
          <div class="m"><span class="mk">Cash</span><span class="mv">0.0%</span></div>
        </div>
        <div class="bar" style="margin-top:16px">
          <i class="b-pos" style="width:25%"></i><i class="b-pos" style="width:25%"></i>
          <i class="b-pos" style="width:25%"></i><i class="b-pos" style="width:25%"></i>
        </div>
        <p class="card-sub" style="margin-top:14px">Equal weight across the four highest
          t-stats. The regime vote scales gross exposure on top of this — currently
          <b>1.48×</b> against a 3.50× ceiling.</p>
      </div>
    </section>

    <section class="panel span12">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">Signal history</div>
            <div class="card-sub">Last 8 evaluations · did the picks beat the book?</div>
          </div>
          <span class="chip">hit rate 62.5%</span>
        </div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr>
              <th>Date</th><th>Picks</th><th class="num">Avg t-stat</th>
              <th class="num">Next-day</th><th class="num">Book</th><th>Result</th>
            </tr></thead>
            <tbody>
              <tr><td>11 Dec</td><td class="strong">TQQQ · QLD · SPXL · TECL</td><td class="num">2.38</td>
                <td class="num up">+1.42%</td><td class="num">+0.88%</td><td><span class="badge badge-pos badge-dot">Beat</span></td></tr>
              <tr><td>10 Dec</td><td class="strong">TQQQ · QLD · SPXL · TECL</td><td class="num">2.31</td>
                <td class="num up">+0.74%</td><td class="num">+0.31%</td><td><span class="badge badge-pos badge-dot">Beat</span></td></tr>
              <tr><td>9 Dec</td><td class="strong">TQQQ · QLD · SPXL · SOXL</td><td class="num">2.44</td>
                <td class="num down">−0.62%</td><td class="num">−0.41%</td><td><span class="badge badge-neg badge-dot">Miss</span></td></tr>
              <tr><td>8 Dec</td><td class="strong">TQQQ · QLD · TECL · SOXL</td><td class="num">2.51</td>
                <td class="num up">+2.08%</td><td class="num">+1.12%</td><td><span class="badge badge-pos badge-dot">Beat</span></td></tr>
              <tr><td>5 Dec</td><td class="strong">TQQQ · QLD · TECL · SOXL</td><td class="num">2.29</td>
                <td class="num up">+0.44%</td><td class="num">+0.19%</td><td><span class="badge badge-pos badge-dot">Beat</span></td></tr>
              <tr><td>4 Dec</td><td class="strong">QLD · SPXL · TECL · SOXL</td><td class="num">2.02</td>
                <td class="num down">−1.14%</td><td class="num">−0.72%</td><td><span class="badge badge-neg badge-dot">Miss</span></td></tr>
              <tr><td>3 Dec</td><td class="strong">QLD · SPXL · TECL · SOXL</td><td class="num">1.96</td>
                <td class="num up">+0.91%</td><td class="num">+0.55%</td><td><span class="badge badge-pos badge-dot">Beat</span></td></tr>
              <tr><td>2 Dec</td><td class="strong">QLD · SPXL · TECL · UPRO</td><td class="num">1.84</td>
                <td class="num up">+1.33%</td><td class="num">+0.79%</td><td><span class="badge badge-pos badge-dot">Beat</span></td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
'''
    return page("signals", "Signals", "signals", body,
                chip="60-day t-stat · 4 names",
                sb_left='Ranking <b>10</b> ETFs · <b>4</b> selected · evaluated <b>11 Dec 16:05 ET</b>',
                sb_right='Next evaluation <b>16:05 ET</b>')


def p_universe():
    rows = [
        ("TQQQ", "ProShares UltraPro QQQ", "Nasdaq", "$56.68", "0.184", "$412M", "1.1 bp", True, ""),
        ("QLD", "ProShares Ultra QQQ", "Nasdaq", "$104.20", "0.171", "$268M", "0.9 bp", True, ""),
        ("SPXL", "Direxion Daily S&P 500 Bull 3×", "Broad", "$182.44", "0.163", "$341M", "1.4 bp", True, ""),
        ("TECL", "Direxion Daily Technology Bull 3×", "Sector", "$96.11", "0.241", "$188M", "2.2 bp", True, ""),
        ("SOXL", "Direxion Daily Semis Bull 3×", "Sector", "$38.72", "0.312", "$524M", "1.8 bp", True, ""),
        ("UPRO", "ProShares UltraPro S&P 500", "Broad", "$88.15", "0.158", "$396M", "1.0 bp", True, ""),
        ("TNA", "Direxion Daily Small Cap Bull 3×", "Small", "$42.09", "0.226", "$121M", "3.1 bp", True, ""),
        ("FAS", "Direxion Daily Financial Bull 3×", "Sector", "$131.60", "0.274", "$74M", "4.2 bp", True, ""),
        ("ERY", "Direxion Daily Energy Bear 2×", "Inverse", "$18.44", "0.298", "$52M", "5.8 bp", True, ""),
        ("TMF", "Direxion Daily 20y Treasury Bull 3×", "Rates", "$61.02", "0.142", "$289M", "1.6 bp", True, ""),
        ("BIL", "SPDR 1-3 Month T-Bill", "Cash", "$91.50", "0.004", "$1.2B", "0.2 bp", True, ""),
        ("UVXY", "ProShares Ultra VIX Short-Term", "Vol", "$14.88", "0.912", "$88M", "9.4 bp", False,
         "Half-spread 9.4 bp — the limit is 10 bp, so it passes. It fails on 60-day vol "
         "0.912: a 3× book sized to a 0.99 target would hold almost nothing, and the "
         "daily reset decays it. Excluded by the volatility rule."),
    ]

    def status(ok, why):
        if ok:
            return '<span class="badge badge-pos badge-dot">Eligible</span>'
        return (f'<span class="why" tabindex="0" data-tip="{why}">'
                '<span class="badge badge-neg badge-dot">Excluded</span></span>')

    trs = "".join(f'''              <tr>
                <td>{tk_cell(t, d)}</td>
                <td><span class="badge">{s}</span></td>
                <td class="num">{px}</td>
                <td class="num">{vol}</td>
                <td class="num">{adv}</td>
                <td class="num">{sp}</td>
                <td>{status(ok, why)}</td>
              </tr>''' for t, d, s, px, vol, adv, sp, ok, why in rows)

    body = f'''    <section class="panel span12">
      <div class="card-body">
        <div class="toolbar">
          <div class="search">
            {svg("search", 14)}
            <input class="input" type="search" placeholder="Search symbols" aria-label="Search symbols">
          </div>
          <div class="seg" role="group" aria-label="Filter by sleeve">
            <button class="on">All 12</button><button>Nasdaq</button><button>Broad</button>
            <button>Sector</button><button>Other</button>
          </div>
          <div class="spacer"></div>
          <span class="chip">11 eligible · 1 excluded</span>
        </div>
        <p class="card-sub" style="margin-bottom:12px">Hover or focus an excluded
          symbol to see which rule it failed.</p>
        <div class="tbl-wrap">
          <table class="tbl">
            <thead><tr>
              <th>Symbol</th><th>Sleeve</th><th class="num">Last</th><th class="num">60d vol</th>
              <th class="num">ADV</th><th class="num">Spread</th><th>Status</th>
            </tr></thead>
            <tbody>
{trs}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="panel span4">
      <div class="card-body fill">
        <div class="card-title">By sleeve</div>
        <div class="card-sub">12 symbols across 8 sleeves</div>
        <div class="metrics" style="margin-top:12px">
          <div class="m"><span class="mk">Nasdaq</span><span class="mv">2</span></div>
          <div class="m"><span class="mk">Broad</span><span class="mv">2</span></div>
          <div class="m"><span class="mk">Sector</span><span class="mv">3</span></div>
          <div class="m"><span class="mk">Small</span><span class="mv">1</span></div>
          <div class="m"><span class="mk">Inverse</span><span class="mv">1</span></div>
          <div class="m"><span class="mk">Rates</span><span class="mv">1</span></div>
          <div class="m"><span class="mk">Cash</span><span class="mv">1</span></div>
          <div class="m"><span class="mk">Vol</span><span class="mv">1</span></div>
        </div>
        <p class="card-sub card-foot">The sleeve is a label, not a choice — the model
          ranks symbols inside the eligible set and never picks a sleeve.</p>
      </div>
    </section>

    <section class="panel span8">
      <div class="card-body fill">
        <div class="card-title">Eligibility rules</div>
        <div class="card-sub">Checked before ranking, never after</div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr><th>Rule</th><th class="num">Threshold</th><th>Why it exists</th></tr></thead>
            <tbody>
              <tr><td class="strong">Average daily volume</td><td class="num">$25M</td>
                <td>Below this the book cannot leave a position without moving the price.</td></tr>
              <tr><td class="strong">Half-spread</td><td class="num">8 bp</td>
                <td>The largest single cost at retail size — 1.60%/yr at $100k.</td></tr>
              <tr><td class="strong">History</td><td class="num">252 sessions</td>
                <td>A 60-day t-stat needs a year of bars behind it to mean anything.</td></tr>
              <tr><td class="strong">Tradable sleeve</td><td class="num">8 sleeves</td>
                <td>Leveraged equity, rates and cash only — no single stocks.</td></tr>
              <tr><td class="strong">Excluded this run</td><td class="num down">UVXY · 9.4 bp</td>
                <td>Over the 8 bp half-spread line. The only symbol that fails.</td></tr>
            </tbody>
          </table>
        </div>
        <p class="card-sub card-foot">A symbol that fails any rule never reaches the
          t-stat sort, so it cannot be picked by accident.</p>
      </div>
    </section>
'''
    return page("universe", "Universe", "universe", body,
                chip="12 ETFs · 4 sleeves",
                sb_left='Universe <b>12</b> symbols · <b>11</b> eligible · rules checked <b>14:32 ET</b>',
                sb_right='Next evaluation <b>16:05 ET</b>')


def regime_panels():
    """The state machine, the gauge and the vote.

    Regime does not deserve its own destination — it is one mechanism inside the
    book, so it lives on the Desk (current state) and here (how it decides).

    The vote used to be an 11-row table in a span5 card beside a span7 machine
    card, which left ~170px of void under the shorter one. It is now a chip strip
    inside the machine card: same evidence, a fifth of the height, and no pair of
    unequal cards to balance. The Vol column went with it — it only repeated the
    state's own vol, so it carried no independent information.
    """
    votes = [
        ("20-day", "Calm", True), ("30-day", "Calm", True), ("50-day", "Calm", True),
        ("65-day", "Calm", True), ("80-day", "Choppy", False), ("100-day", "Calm", True),
        ("120-day", "Calm", True), ("150-day", "Elevated", False), ("180-day", "Calm", True),
        ("200-day", "Calm", True), ("250-day", "Calm", True),
    ]
    vchips = "".join(f'''          <div class="vote{' diff' if not a else ''}">
            <span class="vw">{w}</span><span class="vs">{s}</span>
          </div>''' for w, s, a in votes)

    body = f'''    <section class="panel regime span12">
      <div class="rg-head">
        <div class="lbl">Current state</div>
        <span class="chip">11-window vote · 9 of 11 agree</span>
      </div>

      <div class="rg-now">
        <span class="name">Calm</span>
        <span class="age"><b>3 sessions</b> · since 9 Dec</span>
      </div>

      <div class="machine">
        <button class="node"><span class="pip"><i></i></span><span class="nm">Risk off</span><span class="tk2">BIL</span></button>
        <button class="node"><span class="pip"><i></i></span><span class="nm">Dip</span><span class="tk2">QLD</span></button>
        <button class="node on"><span class="pip"><i></i></span><span class="nm">Calm</span><span class="tk2">TQQQ</span></button>
        <button class="node"><span class="pip"><i></i></span><span class="nm">Elevated</span><span class="tk2">QLD</span></button>
        <button class="node"><span class="pip"><i></i></span><span class="nm">Choppy</span><span class="tk2">QQQ</span></button>
      </div>

      <div class="gauge">
        <div class="gauge-head">
          <div class="now">0.184<small>vol</small></div>
          <div class="lim">step to Elevated at <b>0.20</b> · panic at <b>0.60</b></div>
        </div>

        <div class="gtrack">
          <div class="gmark" style="left:30.7%">0.184</div>
          <div class="z z1"></div><div class="z z2"></div><div class="z z3"></div>
          <div class="gtick" style="left:33.333%"><span>0.20</span></div>
          <div class="gtick" style="left:53.333%"><span>0.32</span></div>
          <div class="gtick" style="left:100%"><span>0.60</span></div>
        </div>

        <p class="gnote">
          Realised 20-day vol is <b>0.184</b> — <b>0.016 under</b> the 0.20 step to Elevated.
          Crossing 0.20 moves the model to QLD at the next open, halving QQQ exposure.
        </p>

        <div class="trig">
          <div><div class="k">QQQ vs 200-day</div><div class="v up">+4.20%</div></div>
          <div><div class="k">Closes below 200-day</div><div class="v">0 of 5</div></div>
          <div><div class="k">Panic vol trigger</div><div class="v">0.60 vol</div></div>
          <div><div class="k">Re-entry buffer</div><div class="v">1.25%</div></div>
        </div>
      </div>

      <div class="votes">
{vchips}
      </div>
    </section>

    <section class="panel span12">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">Transition log</div>
            <div class="card-sub">Every state change since the paper window opened</div>
          </div>
          <span class="chip">5 transitions</span>
        </div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr>
              <th>Date</th><th>From</th><th>To</th><th class="num">Vol</th>
              <th class="num">Held</th><th>Trigger</th>
            </tr></thead>
            <tbody>
              <tr><td>9 Dec</td><td>Choppy</td><td class="strong">Calm</td><td class="num">0.191</td>
                <td class="num">3 sessions</td><td>Vol fell below the 0.20 step</td></tr>
              <tr><td>4 Dec</td><td>Elevated</td><td class="strong">Choppy</td><td class="num">0.238</td>
                <td class="num">5 sessions</td><td>Vote flipped 6–5</td></tr>
              <tr><td>28 Nov</td><td>Calm</td><td class="strong">Elevated</td><td class="num">0.204</td>
                <td class="num">6 sessions</td><td>Vol crossed 0.20</td></tr>
              <tr><td>19 Nov</td><td>Dip</td><td class="strong">Calm</td><td class="num">0.176</td>
                <td class="num">9 sessions</td><td>Reclaimed the 200-day by 1.4%</td></tr>
              <tr><td>13 Nov</td><td>—</td><td class="strong">Dip</td><td class="num">0.221</td>
                <td class="num">6 sessions</td><td>Paper window opened below the 200-day</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
'''
    return body


def p_how():
    """The explainer.

    The four steps used to be a prose list with a live-value chip on each row,
    sitting under a metrics card that repeated the same four values. They are now
    a left-to-right pipeline with the prose underneath, so the mechanism is
    visible before it is read, and the duplication is gone.

    Every explanation ships twice — technical and plain — and the Display setting
    picks one. The numbers are identical in both; only the wording changes.
    """
    steps = [
        ("1", "Decide", "Is the market calm, choppy or falling?", "Calm",
         "Eleven moving averages — 20 to 250 sessions long — each vote up or down. "
         "The majority wins, so no single window can flip the book. Right now "
         "<b>9 of 11</b> say <b>Calm</b>.",
         "Eleven different ways of measuring the market each give an answer, and "
         "whichever answer comes up most wins. Right now <b>9 of 11</b> say "
         "<b>Calm</b>."),
        ("2", "Size", "How much to hold.", "1.48×",
         "Realised 20-day volatility sets the size against a <b>0.99</b> target, "
         "capped at <b>3.50×</b>. Vol is <b>0.184</b> today, so the book runs at "
         "<b>1.48×</b> — a bit under half the ceiling.",
         "It decides how much to buy. When the market is jumpy it buys less, so a "
         "bad day costs less. Today it holds <b>1.48×</b> what it owns."),
        ("3", "Order", "What to buy or sell.", "TQQQ",
         "The state picks the instrument: Calm holds <b>TQQQ</b>, Elevated and Dip "
         "hold <b>QLD</b>, Choppy holds <b>QQQ</b>, Risk off holds <b>BIL</b>. "
         "Today that is <b>1,842 TQQQ</b>.",
         "It picks what to buy. Calm means the 3× Nasdaq fund, a rough market means "
         "the 1× one, a falling market means cash. Today it holds <b>1,842 TQQQ</b>."),
        ("4", "Fill", "When it actually happens.", "16:05 ET",
         "The decision is made at <b>16:05 ET</b> on the close and filled at the next "
         "open with limit orders. Nothing trades intraday, so the model never reacts "
         "to noise.",
         "It buys after the market closes, at the next morning's price. It never "
         "trades during the day, so it cannot panic."),
    ]
    flow = "".join(f'''          <div class="flow-s">
            <span class="flow-n">{n}</span>
            <div class="flow-t">{t}</div>
            <div class="flow-q">{q}</div>
            <span class="flow-v">{v}</span>
          </div>''' for n, t, q, v, _tech, _simp in steps)

    notes = "".join(f'''          <div>
            <div class="lbl">{n} \u00b7 {t}</div>
            <p><span class="e5-tech">{tech}</span><span class="e5-simp">{simp}</span></p>
          </div>''' for n, t, _q, _v, tech, simp in steps)

    ladder = [
        ("A", "Backtest", "53.77%", "1.486", "−25.83%", "The 9-year replay, no frictions"),
        ("B", "Realistic · $100k–1M", "49.92%", "1.408", "−25.86%", "Financing and spread at retail size"),
        ("C", "Realistic · $10M", "45.33%", "1.312", "−26.03%", "Same book, institutional spread"),
        ("D", "Stressed · $25–50M", "34.82%", "1.081", "−29.12%", "Capacity starts to bite"),
    ]
    lrows = "".join(f'''              <tr>
                <td class="strong">{k}</td><td>{nm}</td>
                <td class="num strong">{c}</td><td class="num">{sh}</td>
                <td class="num down">{dd}</td><td>{note}</td>
              </tr>''' for k, nm, c, sh, dd, note in ladder)

    lede_tech = ("Core is holding <b>1,842 TQQQ</b> — about <b>48.7%</b> of its equity. "
                 "The model reads the market as <b>Calm</b> and is running at <b>1.48×</b> "
                 "gross. It will look again at <b>16:05 ET</b> and fill anything it "
                 "decides at the next open.")
    lede_simp = ("Core owns <b>1,842 shares of TQQQ</b>, about <b>48.7%</b> of its money. "
                 "It thinks the market is <b>calm</b>, so it borrows a little to hold "
                 "more. It checks again at <b>16:05 ET</b> and buys the next morning if "
                 "it changes its mind.")

    body = f'''    <section class="panel span12">
      <div class="card-body">
        <div class="card-title">The loop, once a day</div>
        <p class="lede"><span class="e5-tech">{lede_tech}</span><span class="e5-simp">{lede_simp}</span></p>
        <div class="flow">
{flow}
        </div>
        <div class="flow-notes">
{notes}
        </div>
      </div>
    </section>

{regime_panels()}
    <section class="panel span12">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">What it costs, honestly</div>
            <div class="card-sub">The same book at four friction levels — the headline is row A</div>
          </div>
          <span class="chip">9 years · 2,260 sessions</span>
        </div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr>
              <th></th><th>Scenario</th><th class="num">CAGR</th><th class="num">Sharpe</th>
              <th class="num">Max DD</th><th>What changes</th>
            </tr></thead>
            <tbody>
{lrows}
            </tbody>
          </table>
        </div>
        <p class="card-sub" style="margin-top:14px">Financing is the biggest single
          assumption. A flat 2.5% is generous; charging fed funds + 1.5% costs
          <b>2.03pp</b> of CAGR on its own. Spread costs <b>1.60%/yr</b> at $100k and
          <b>13.97%/yr</b> at $100M, which is why capacity — not return — is the real
          limit. Comfortable to about <b>$10M</b>, strained at <b>$25–50M</b>.</p>
      </div>
    </section>
'''
    return page("how", "How it works", "how", body,
                chip="V10.1 · the mechanism",
                sb_left='State <b>Calm</b> · vol <b>0.184</b> · gross <b>1.48×</b> · vote <b>9 of 11</b>',
                sb_right='Next evaluation <b>16:05 ET</b>')


def p_simulator():
    body = '''    <section class="panel dev-banner span12">
      <div class="card-body">
        <div class="dev-row">
          <span class="dev-ico">''' + svg("dev", 18) + '''</span>
          <div>
            <div class="card-title">Developer tool</div>
            <div class="card-sub">The Simulator replays a strategy over history. It never
              touches an account, never queues an order, and is not part of the trading
              loop. Turn it off in Settings → Developer.</div>
          </div>
          <a class="btn btn-ghost btn-sm" href="settings-v12.html">Settings</a>
        </div>
      </div>
    </section>

    <section class="panel span4">
      <div class="card-body">
        <div class="card-title">Parameters</div>
        <div class="card-sub">Changes apply to the next run only</div>

        <div style="display:flex;flex-direction:column;gap:14px;margin-top:16px">
          <div class="field">
            <label for="s-start">Start date</label>
            <input class="input" id="s-start" type="date" value="2017-01-03">
          </div>
          <div class="field">
            <label for="s-end">End date</label>
            <input class="input" id="s-end" type="date" value="2025-12-30">
          </div>
          <div class="field">
            <label for="s-lev">Leverage ceiling</label>
            <select class="select" id="s-lev">
              <option>2.50×</option><option>3.00×</option>
              <option selected>3.50×</option><option>4.00×</option>
            </select>
          </div>
          <div class="field">
            <label for="s-vol">Vol target</label>
            <input class="input" id="s-vol" type="number" step="0.01" value="0.99">
          </div>
          <div class="field">
            <label for="s-fin">Financing rate</label>
            <input class="input" id="s-fin" type="number" step="0.1" value="2.5">
            <span class="hint">Annual, on negative cash. Fed funds + 1.5% is the honest
              assumption — 2.5% flatters the result by about 2pp.</span>
          </div>
          <div class="field">
            <label for="s-cost">Round-trip cost</label>
            <input class="input" id="s-cost" type="number" step="0.1" value="3.47">
            <span class="hint">Basis points, weighted half-spread.</span>
          </div>
        </div>

        <button class="btn btn-primary" style="width:100%;margin-top:18px">
          <svg aria-hidden="true" focusable="false" width="13" height="13" viewBox="0 0 24 24"><path d="m5 3 14 9-14 9V3Z"/></svg>
          Run backtest
        </button>
      </div>
    </section>

    <section class="panel hero span8">
      <div class="hero-top">
        <div>
          <div class="lbl">Result · 2017-01-03 → 2025-12-30</div>
          <div class="eq-num">$4,741,899</div>
          <div class="eq-row">
            <span class="delta up">
              <svg aria-hidden="true" focusable="false" viewBox="0 0 24 24"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg>
              53.80% CAGR
            </span>
            <span class="eq-meta"><b>47.42×</b> from $100k · <b>1.486</b> Sharpe · <b>−25.85%</b> max DD</span>
          </div>
        </div>
        <div class="seg" role="tablist" aria-label="Chart range">
          <button role="tab" aria-selected="false">1Y</button>
          <button role="tab" aria-selected="false">3Y</button>
          <button role="tab" aria-selected="false">5Y</button>
          <button role="tab" aria-selected="true" class="on">All</button>
        </div>
      </div>

      <div class="chart" id="chart">
        <svg id="svg" aria-label="Backtest equity curve" role="img"></svg>
        <div class="tip" id="tip"><span class="t"></span><b></b></div>
      </div>
    </section>

    <section class="panel strip span12">
      <div class="stat">
        <div class="k">CAGR</div><div class="v">53.80<small>%</small></div>
        <div class="s">After costs · <b>49.90%</b> realistic</div>
      </div>
      <div class="stat">
        <div class="k">Sharpe</div><div class="v">1.486</div>
        <div class="s">Daily, annualised · <b>1.408</b> realistic</div>
      </div>
      <div class="stat">
        <div class="k">Max drawdown</div><div class="v neg">−25.85<small>%</small></div>
        <div class="s">2021 · recovered in <b>7</b> months</div>
      </div>
      <div class="stat">
        <div class="k">Avg gross</div><div class="v">1.48<small>×</small></div>
        <div class="s">Ceiling <b>3.50×</b> · peak <b>3.87×</b></div>
      </div>
      <div class="stat">
        <div class="k">Turnover</div><div class="v">0.65<small>×</small></div>
        <div class="s">Per rebalance · <b>452</b> rebalances</div>
      </div>
    </section>

    <section class="panel span12">
      <div class="card-body">
        <div class="card-head">
          <div>
            <div class="card-title">Run history</div>
            <div class="card-sub">Saved runs, newest first</div>
          </div>
          <span class="chip">4 saved</span>
        </div>
        <div class="tbl-wrap" style="margin-top:14px">
          <table class="tbl">
            <thead><tr>
              <th>Run</th><th>Parameters</th><th class="num">CAGR</th><th class="num">Sharpe</th>
              <th class="num">Max DD</th><th>Saved</th>
            </tr></thead>
            <tbody>
              <tr><td class="strong">Baseline</td><td>3.50× · 0.99 vol · 2.5% fin</td>
                <td class="num up">53.80%</td><td class="num">1.486</td>
                <td class="num down">−25.85%</td><td>11 Dec</td></tr>
              <tr><td class="strong">Realistic $100k</td><td>3.50× · 0.99 vol · 3.5% fin</td>
                <td class="num up">49.92%</td><td class="num">1.408</td>
                <td class="num down">−25.86%</td><td>11 Dec</td></tr>
              <tr><td class="strong">No caps</td><td>3.50× · uncapped</td>
                <td class="num up">62.18%</td><td class="num">1.107</td>
                <td class="num down">−59.12%</td><td>10 Dec</td></tr>
              <tr><td class="strong">SMA200 only</td><td>3.50× · single window</td>
                <td class="num up">59.58%</td><td class="num">1.496</td>
                <td class="num down">−29.12%</td><td>9 Dec</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
'''
    script = '''<script>
/* ---------- data: a 9-year compounding curve, monthly ---------- */
const N = 108, BASE = 100000, CAGR = 0.5380;
const EQ = [], DATES = [];
for (let i = 0; i <= N; i++) {
  const t = i / N;
  /* deterministic wobble so the curve has drawdowns, not a straight line */
  const wob = 1 + 0.16 * Math.sin(i * 0.62) * Math.exp(-t * 0.4) + 0.07 * Math.sin(i * 1.9);
  EQ.push(BASE * Math.pow(1 + CAGR, t * 8.97) * wob);
  DATES.push(new Date(Date.UTC(2017, 0 + i, 3)));
}

const ec = EquityChart({
  chart: document.getElementById('chart'),
  svg:   document.getElementById('svg'),
  tip:   document.getElementById('tip'),
  values: EQ, base: BASE, dates: DATES,
});
window.__redrawChart = ec.redraw;
</script>
'''
    return page("simulator", "Simulator", "simulator", body, script,
                chip="backtest · 9 years",
                sb_left='Last run <b>Baseline</b> · 2,260 sessions · <b>452</b> rebalances',
                sb_right='Completed in <b>4.2s</b>')


SET_NAV = [
    ("trading", "Trading", "signals"),
    ("risk", "Risk", "down"),
    ("orders", "Orders", "inbox"),
    ("costs", "Costs", "accounts"),
    ("data", "Data", "universe"),
    ("alerts", "Alerts", "bell"),
    ("access", "Access", "lock"),
    ("display", "Display", "display"),
    ("dev", "Developer", "dev"),
]


def p_settings():
    """Settings is an overlay over the dashboard, not a page of its own.

    The dashboard is rendered behind it and marked inert, so the sheet reads as
    a panel floating over live data rather than a separate screen. It carries its
    own section nav and a search that filters rows in place.
    """
    def row(title, sub, control):
        return f'''            <div class="row">
              <div class="row-main">
                <div class="row-t">{title}</div>
                <div class="row-s">{sub}</div>
              </div>
              {control}
            </div>'''

    def sw(on, label):
        return (f'<button class="switch" role="switch" aria-checked="{"true" if on else "false"}" '
                f'aria-label="{label}"></button>')

    def sec(sid, title, sub, rows):
        return f'''        <section class="ovl-sec{" on" if sid == SET_NAV[0][0] else ""}" id="sec-{sid}" data-sec>
          <h3>{title}</h3>
          <p class="ovl-sub">{sub}</p>
          <div class="ovl-rows">
{rows}
          </div>
        </section>'''

    nav = "\n".join(
        f'        <a class="ovl-ni{" on" if i == 0 else ""}" href="#sec-{sid}" data-go="sec-{sid}">'
        f'{svg(ico, 15)}<span>{label}</span></a>'
        for i, (sid, label, ico) in enumerate(SET_NAV))

    sections = "\n".join([
        sec("trading", "How this account trades",
            "Four things decide everything. Change one and the next evaluation uses it \u2014 nothing takes effect mid-session.",
            "\n".join([
                row("When it decides", "The model reads the closing prices at this time and queues orders for the next open. Nothing trades before then.", '<input class="input" type="time" value="16:05" aria-label="Decision time">'),
                row("How it reads the trend", "Eleven moving averages, 20 to 250 sessions long, each vote up or down. The majority wins. This is part of the strategy, not a dial.", '<span class="badge">11-window vote</span>'),
                row("How far back above the line before it buys again", "After a Risk off exit it waits for this much clearance above the 200-day. A bigger buffer means fewer whipsaws and a later re-entry.", '<input class="input" type="number" step="0.05" value="1.25" aria-label="Re-entry buffer, percent">'),
                row("What it holds in each state", "Calm holds TQQQ, Elevated and Dip hold QLD, Choppy holds QQQ, Risk off holds BIL. Fixed by the strategy.", '<span class="badge">5 states</span>'),
            ])),
        sec("risk", "Money at risk",
            "The two numbers that decide how big the book gets, and the one that stops it.",
            "\n".join([
                row("Most it can borrow", "The hard cap. 3.50\u00d7 means it may hold $3.50 of stock for every $1 of equity. Lower is safer and slower.", '<select class="select" aria-label="Leverage ceiling"><option>2.00\u00d7</option><option>3.00\u00d7</option><option selected>3.50\u00d7</option><option>4.00\u00d7</option></select>'),
                row("How jumpy it is allowed to be", "Sizing aims for this much daily swing. Higher means bigger positions and bigger drops. 0.99 is the tested value.", '<input class="input" type="number" step="0.01" value="0.99" aria-label="Volatility target">'),
                row("Stop trading at this drawdown", "Equity falling this far from its peak halts the account until you resume it. Off by default.", '<select class="select" aria-label="Drawdown stop"><option selected>Off</option><option>\u221220%</option><option>\u221230%</option></select>'),
            ])),
        sec("orders", "Orders",
            "How a decision becomes a fill.",
            "\n".join([
                row("How orders are sent", "Limit orders fill at your price or better, or not at all. Market orders always fill but can slip.", '<select class="select" aria-label="Order type"><option selected>Limit</option><option>Market</option></select>'),
                row("Worst fill it will accept", "In basis points. A fill worse than this is rejected and re-queued once.", '<input class="input" type="number" step="1" value="10" aria-label="Slippage guard, basis points">'),
                row("Try again if the broker says no", "Re-queue once before giving up and alerting you.", sw(True, "Retry on reject")),
                row("Keep working a partial fill", "Chase the remainder instead of leaving the order half done.", sw(True, "Trade partial fills")),
            ])),
        sec("costs", "What it costs",
            "Paper account \u2014 no live credentials are stored.",
            "\n".join([
                row("Broker connection", "Alpaca paper \u00b7 connected 14:32 ET", '<span class="badge badge-pos badge-dot">Connected</span>'),
                row("Account", "PA3K\u2022\u2022\u2022\u2022\u20227Q \u00b7 $214,487.09", '<button class="btn btn-ghost btn-sm">Reconnect</button>'),
                row("Interest on borrowed money", "Charged on negative cash. 2.5% is the paper assumption; real margin is usually fed funds + 1.5%, which costs about 2pp of return.", '<input class="input" type="number" step="0.1" value="2.5" aria-label="Financing rate, percent">'),
                row("What one trade costs", "Weighted half-spread in basis points, measured across the universe. 3.47bp is the average.", '<input class="input" type="number" step="0.01" value="3.47" aria-label="Round-trip cost, basis points">'),
            ])),
        sec("data", "Data",
            "Where the prices come from.",
            "\n".join([
                row("Provider", "Daily bars, split and dividend adjusted", '<span class="badge">Polygon</span>'),
                row("Last sync", "637 symbols \u00b7 0 gaps", '<span class="badge badge-pos badge-dot">14:32 ET</span>'),
                row("Pull bars before every decision", "Otherwise it trades on yesterday's close.", sw(True, "Auto-sync")),
                row("Refuse a stale bar", "Skip the session rather than trade on a bar older than one session.", sw(True, "Stale-bar guard")),
            ])),
        sec("alerts", "Alerts",
            "Sent to you, never to the broker.",
            "\n".join([
                row("The state changed", "Any move between the five states, with the trigger that caused it.", sw(True, "Regime change alerts")),
                row("Drawdown breach", "Equity falls more than 15% from its peak.", sw(True, "Drawdown breach alerts")),
                row("An order was rejected", "The broker refuses or only partly fills.", sw(True, "Order rejected alerts")),
                row("One message after the close", "A short daily summary instead of live alerts.", sw(False, "Daily summary alerts")),
            ])),
        sec("access", "Access",
            "This is a single-operator instance.",
            "\n".join([
                row("Two-factor sign-in", "Required on every sign-in", '<span class="badge badge-pos badge-dot">On</span>'),
                row("Sign out after inactivity", "Never keeps the session open until you sign out yourself.", '<select class="select" aria-label="Session timeout"><option>30 min</option><option>1 hour</option><option>4 hours</option><option>24 hours</option><option selected>Never</option></select>'),
                row("Stop everything", "The Halt button in the top bar. It stops evaluation at the close and sells nothing.", '<span class="badge">Topbar</span>'),
                row("Sign out of every device", "Revoke every active session at once.", '<button class="btn btn-danger btn-sm">Revoke</button>'),
            ])),
        sec("display", "How it reads",
            "Reading preferences. They change nothing about how the book trades.",
            row("Theme", "Dark is the default. Light is a white sheet with the same layout and the same numbers.", '<select class="select" id="set-theme" aria-label="Theme"><option value="dark" selected>Dark</option><option value="light">Light</option></select>')),
        sec("dev", "Developer",
            "Tools that are not part of the trading loop.",
            "\n".join([
                row("Show developer tools", "Adds the Simulator to the sidebar. It replays a strategy over history and never touches a real account.", '<button class="switch" id="dev-switch" role="switch" aria-checked="false" aria-label="Show developer tools"></button>'),
                row("Explain like I\u2019m 5 <span class=\"badge badge-warn\">Beta</span>", "Rewrites the explanations on How it works in plain words. Every number, threshold and setting stays exactly the same \u2014 only the wording changes. Still in early development, so some wording may change."
                    "<span class=\"e5-prev\"><span class=\"e5-tech\">Eleven moving averages each vote up or down; the majority wins.</span>"
                    "<span class=\"e5-simp\">Eleven ways of measuring the market each give an answer; the most common one wins.</span></span>", '<button class="switch" id="eli5-switch" role="switch" aria-checked="false" aria-label="Explain like I am 5"></button>'),
            ])),
    ])

    sheet = f'''<div class="ovl" role="dialog" aria-modal="true" aria-labelledby="set-t">
  <div class="ovl-sheet">
    <header class="ovl-head">
      <div class="ovl-title">
        <h2 id="set-t">Settings</h2>
        <div class="ovl-meta">Core \u00b7 V10.1 \u00b7 paper</div>
      </div>
      <div class="ovl-search">
        {svg("search", 14)}
        <input class="input" id="set-q" type="search" placeholder="Search settings" aria-label="Search settings">
      </div>
      <a class="ovl-x" href="desk-v12.html" aria-label="Close settings">
        <svg aria-hidden="true" focusable="false" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>
      </a>
    </header>

    <nav class="ovl-nav" aria-label="Settings sections">
{nav}
      <div class="ovl-nav-foot">v10.1 \u00b7 build 2026.12.11</div>
    </nav>

    <div class="ovl-body">
{sections}
      <p class="ovl-empty" id="set-empty">Nothing in settings matches that search.</p>
    </div>

    <footer class="ovl-foot">
      <span class="saved">Saved <b>14:32 ET</b> \u00b7 applies to <b>3</b> accounts</span>
      <span class="sp"></span>
      <a class="btn btn-ghost" href="desk-v12.html">Cancel</a>
      <a class="btn btn-primary" href="desk-v12.html">Save changes</a>
    </footer>
  </div>
</div>'''

    script = '''<script>
/* the sheet owns the viewport: the dashboard behind it must not scroll */
document.documentElement.setAttribute('data-ovl', 'on');

/* switches \u2014 real buttons, so Space and Enter work for free. The two that
   persist their own state are excluded: they own their click handler. */
document.querySelectorAll('.switch:not(#dev-switch):not(#eli5-switch)').forEach(s => {
  s.addEventListener('click', () => {
    s.setAttribute('aria-checked', s.getAttribute('aria-checked') === 'true' ? 'false' : 'true');
  });
});

/* developer tools \u2014 persisted, and the rail reacts immediately */
(() => {
  const dev = document.getElementById('dev-switch');
  if (!dev) return;
  const on = document.documentElement.dataset.dev === 'on';
  dev.setAttribute('aria-checked', on ? 'true' : 'false');
  dev.addEventListener('click', () => {
    const next = dev.getAttribute('aria-checked') !== 'true';
    dev.setAttribute('aria-checked', next ? 'true' : 'false');
    try { localStorage.setItem('instrument-dev', next ? '1' : '0'); } catch (e) {}
    document.documentElement.dataset.dev = next ? 'on' : 'off';
  });
})();

/* display \u2014 theme and the plain-language switch. Both go through the shared
   helpers in v12.js, so the dashboard behind the sheet changes immediately and
   the choice survives a reload. */
(() => {
  const th = document.getElementById('set-theme');
  if (th) {
    th.value = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    th.addEventListener('change', () => { if (window.__setTheme) window.__setTheme(th.value); });
  }
  const e5 = document.getElementById('eli5-switch');
  if (!e5) return;
  e5.setAttribute('aria-checked',
    document.documentElement.getAttribute('data-eli5') === 'on' ? 'true' : 'false');
  e5.addEventListener('click', () => {
    const next = e5.getAttribute('aria-checked') !== 'true';
    e5.setAttribute('aria-checked', next ? 'true' : 'false');
    if (window.__setEli5) window.__setEli5(next);
  });
})();

/* section nav + search \u2014 the nav swaps the pane, it never scrolls it. A search
   temporarily shows every section that has a hit; clearing it returns to the
   section you were on. */
(() => {
  const pane = document.querySelector('.ovl-body');
  const q = document.getElementById('set-q');
  const none = document.getElementById('set-empty');
  const links = [...document.querySelectorAll('.ovl-ni')];
  if (!pane || !links.length) return;
  const secs = links.map(a => document.getElementById(a.dataset.go)).filter(Boolean);
  let cur = links[0].dataset.go;

  const paint = () => {
    const t = q ? q.value.trim().toLowerCase() : '';
    let shown = 0;
    secs.forEach(s => {
      let n = 0;
      s.querySelectorAll('.row').forEach(r => {
        const hit = !t || r.textContent.toLowerCase().includes(t);
        r.hidden = !hit;
        if (hit) n++;
      });
      s.classList.toggle('on', t ? n > 0 : s.id === cur);
      if (n) shown++;
    });
    links.forEach(a => a.classList.toggle('on', a.dataset.go === cur));
    if (none) none.classList.toggle('on', shown === 0);
  };

  links.forEach(a => a.addEventListener('click', e => {
    e.preventDefault();
    cur = a.dataset.go;
    if (q && q.value) q.value = '';
    pane.scrollTop = 0;
    paint();
  }));

  if (q) q.addEventListener('input', paint);
  paint();
})();

/* close \u2014 Save, Cancel and the X all leave the sheet the way it arrived.
   The reverse animation runs first, then the navigation happens, so the page
   behind never flashes in mid-fade. Reduced motion skips straight through. */
(() => {
  const ovl = document.querySelector('.ovl');
  if (!ovl) return;
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  let leaving = false;
  const leave = href => {
    if (leaving) return;
    leaving = true;
    if (calm.matches) { location.href = href; return; }
    ovl.classList.add('closing');
    const sheet = ovl.querySelector('.ovl-sheet');
    let done = false;
    const go = () => { if (done) return; done = true; location.href = href; };
    if (sheet) sheet.addEventListener('animationend', go, { once: true });
    setTimeout(go, 400);   /* belt and braces if the animation never fires */
  };
  ovl.querySelectorAll('.ovl-foot a[href], .ovl-x[href]').forEach(a => {
    a.addEventListener('click', e => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
      e.preventDefault();
      leave(a.getAttribute('href'));
    });
  });
})();
</script>
'''

    return page("settings", "Settings", "settings", desk_body(), desk_script() + script,
                chip="paper \u00b7 single operator",
                sb_left='Settings saved <b>14:32 ET</b> \u00b7 <b>3</b> accounts affected',
                sb_right='v10.1 \u00b7 build 2026.12.11',
                overlay=sheet, main_attrs=' aria-hidden="true" inert')

PAGES = {
    "desk": p_desk,
    "accounts": p_accounts,
    "account": p_account,
    "signals": p_signals,
    "universe": p_universe,
    "how": p_how,
    "simulator": p_simulator,
    "settings": p_settings,
}

if __name__ == "__main__":
    want = sys.argv[1:] or list(PAGES)
    for key in want:
        html = PAGES[key]()
        path = OUT / f"{key}-v12.html"
        path.write_text(html, encoding="utf-8")
        print(f"{path.name:24} {len(html):>7,} B  {html.count(chr(10)) + 1:>4} lines")
