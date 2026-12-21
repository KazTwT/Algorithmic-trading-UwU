/* ============================================================================
   Instrument v12 — shared behaviour
   Loaded by every page. Three things only:
     1. theme switch  (?theme= override, localStorage, redraw hook)
     2. EquityChart   — the SVG equity/sparkline renderer
     3. small helpers — money/percent formatting, portfolio switcher
   No framework, no build step. Everything degrades to a static page.
   ========================================================================== */

/* ---------- 1. theme switch ------------------------------------------------
   Demo placement is the topbar; production moves it to Settings. A ?theme=
   override must not write back — the demo embeds both themes as iframes on one
   origin and they would clobber each other's stored choice. */
(function () {
  var root = document.documentElement;
  var btn = document.getElementById('theme');
  var saved = null;
  try { saved = localStorage.getItem('instrument-theme'); } catch (e) {}
  var q = new URLSearchParams(location.search).get('theme');
  var forced = (q === 'light' || q === 'dark');
  if (forced) saved = q;
  if (saved !== 'light' && saved !== 'dark') saved = 'dark';

  function apply(t, persist) {
    var light = t === 'light';
    root.setAttribute('data-theme', t);
    if (btn) {
      var lbl = btn.querySelector('.theme-lbl');
      var sun = btn.querySelector('.i-sun');
      var moon = btn.querySelector('.i-moon');
      if (lbl) lbl.textContent = light ? 'Dark' : 'Light';
      if (sun) sun.style.display = light ? 'none' : '';
      if (moon) moon.style.display = light ? '' : 'none';
      btn.setAttribute('aria-label', light ? 'Switch to dark mode' : 'Switch to light mode');
    }
    if (persist !== false) { try { localStorage.setItem('instrument-theme', t); } catch (e) {} }
    if (window.__redrawChart) window.__redrawChart();
  }

  apply(saved, !forced);

  if (btn) {
    btn.addEventListener('click', function () {
      apply(root.getAttribute('data-theme') === 'light' ? 'dark' : 'light');
    });
  }
  window.__setTheme = apply;
})();

/* ---------- 1b. developer tools --------------------------------------------
   The Simulator is a dev tool, so it is opt-in. The markup ships with
   data-dev="on" (the showcase default); a stored "off" hides every
   [data-dev-only] node via CSS. The Settings switch writes the same key. */
(function () {
  var root = document.documentElement;
  var off = false;
  try { off = localStorage.getItem('instrument-dev') === '0'; } catch (e) {}
  if (off) root.setAttribute('data-dev', 'off');
})();

/* ---------- 1c. explain like I'm 5 -----------------------------------------
   A reading preference, not a trading one. Both copies ship in the DOM and the
   root attribute picks one, so there is no re-render and no flash of the wrong
   text. The Settings switch writes the same key through __setEli5. */
(function () {
  var root = document.documentElement;
  var on = false;
  try { on = localStorage.getItem('instrument-eli5') === '1'; } catch (e) {}
  if (on) root.setAttribute('data-eli5', 'on');
  window.__setEli5 = function (next) {
    if (next) root.setAttribute('data-eli5', 'on');
    else root.removeAttribute('data-eli5');
    try { localStorage.setItem('instrument-eli5', next ? '1' : '0'); } catch (e) {}
  };
})();

/* ---------- 2. EquityChart -------------------------------------------------
   Draws in real pixels and redraws on resize, so the line never blurs.
   opts = {chart, svg, tip, values:[Number], base:Number, dates:[Date],
           pad:{t,r,b,l}, money:Boolean, ticks:Number}
   Returns {draw, redraw}. */
window.EquityChart = function (opts) {
  var chart = opts.chart, svg = opts.svg, tip = opts.tip;
  var EQ = opts.values, BASE = opts.base, DATES = opts.dates || [];
  var PAD = opts.pad || { t: 14, r: 70, b: 26, l: 0 };
  var MONEY = opts.money !== false;
  var NTICK = opts.ticks || 4;
  var NS = 'http://www.w3.org/2000/svg';
  if (!chart || !svg || !EQ || !EQ.length) return { draw: function () {}, redraw: function () {} };

  /* round tick values so the axis reads $97,500 not $96,961 */
  function niceTicks(lo, hi, n) {
    var raw = (hi - lo) / n;
    if (!isFinite(raw) || raw <= 0) return [lo];
    var mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var norm = raw / mag;
    var step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10) * mag;
    var out = [];
    for (var v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
    return out;
  }

  function fmt(v) {
    return MONEY
      ? '$' + Math.round(v).toLocaleString('en-US')
      : v.toFixed(2) + '%';
  }

  function draw() {
    var w = chart.clientWidth, h = chart.clientHeight;
    if (!w || !h) return;
    svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    svg.innerHTML = '';

    var iw = w - PAD.l - PAD.r;
    var ih = h - PAD.t - PAD.b;

    var lo = Math.min.apply(null, EQ), hi = Math.max.apply(null, EQ);
    var pad = (hi - lo) * 0.18 || 1;
    var y0 = lo - pad, y1 = hi + pad;

    var X = function (i) { return PAD.l + (i / (EQ.length - 1)) * iw; };
    var Y = function (v) { return PAD.t + ih - ((v - y0) / (y1 - y0)) * ih; };

    function el(n, a) {
      var e = document.createElementNS(NS, n);
      for (var k in a) e.setAttribute(k, a[k]);
      return e;
    }

    /* horizontal guides + right-hand value labels, right-aligned inside the pad */
    niceTicks(y0, y1, NTICK).forEach(function (v) {
      var y = Y(v);
      svg.appendChild(el('line', { x1: PAD.l, y1: y, x2: PAD.l + iw, y2: y, class: 'grid-l' }));
      var t = el('text', { x: w - 10, y: y + 4, class: 'ylab', 'text-anchor': 'end' });
      t.textContent = fmt(v);
      svg.appendChild(t);
    });

    /* baseline = starting equity */
    if (BASE != null) {
      var yb = Y(BASE);
      svg.appendChild(el('line', { x1: PAD.l, y1: yb, x2: PAD.l + iw, y2: yb, class: 'base' }));
    }

    /* area fill — read --pos from the chart itself, not the root: the hero is an
       .ink island and resolves --pos to the bright value even in light mode */
    var pts = EQ.map(function (v, i) { return X(i).toFixed(1) + ',' + Y(v).toFixed(1); });
    var grad = el('linearGradient', { id: 'g', x1: 0, y1: 0, x2: 0, y2: 1 });
    var pos = getComputedStyle(chart).getPropertyValue('--pos').trim() || '#2FD98A';
    /* the light hero draws a white line on the dark frame — a .22 fill reads as
       a grey wedge there, so it gets a lighter wash */
    var fill = document.documentElement.getAttribute('data-theme') === 'light' ? 0.10 : 0.22;
    grad.appendChild(el('stop', { offset: 0, 'stop-color': pos, 'stop-opacity': fill }));
    grad.appendChild(el('stop', { offset: 1, 'stop-color': pos, 'stop-opacity': 0 }));
    var defs = el('defs', {});
    defs.appendChild(grad);
    svg.appendChild(defs);

    svg.appendChild(el('path', {
      d: 'M' + pts.join(' L') + ' L' + X(EQ.length - 1) + ',' + (PAD.t + ih) + ' L' + PAD.l + ',' + (PAD.t + ih) + ' Z',
      fill: 'url(#g)', stroke: 'none'
    }));
    svg.appendChild(el('path', { d: 'M' + pts.join(' L'), class: 'line' }));

    /* month labels */
    var seen = {};
    DATES.forEach(function (dt, i) {
      var m = dt.toLocaleString('en-US', { month: 'short', timeZone: 'UTC' });
      if (seen[m]) return;
      seen[m] = 1;
      var x = X(i);
      var t = el('text', { x: Math.min(x + 6, PAD.l + iw - 20), y: h - 8, class: 'xlab' });
      t.textContent = m;
      svg.appendChild(t);
    });

    /* crosshair + knob */
    var cross = el('line', { class: 'cross', y1: PAD.t, y2: PAD.t + ih, x1: 0, x2: 0 });
    var knob = el('circle', { class: 'knob', r: 4.5, cx: 0, cy: 0 });
    svg.appendChild(cross);
    svg.appendChild(knob);

    chart._X = X; chart._Y = Y; chart._cross = cross; chart._knob = knob;
    chart._iw = iw; chart._w = w;
  }

  draw();
  new ResizeObserver(draw).observe(chart);

  if (tip) {
    chart.addEventListener('mousemove', function (e) {
      var r = chart.getBoundingClientRect();
      var px = Math.max(0, Math.min(1, (e.clientX - r.left - PAD.l) / chart._iw));
      var i = Math.round(px * (EQ.length - 1));
      var x = chart._X(i), y = chart._Y(EQ[i]);
      chart._cross.setAttribute('x1', x); chart._cross.setAttribute('x2', x);
      chart._knob.setAttribute('cx', x); chart._knob.setAttribute('cy', y);
      var d = DATES[i];
      if (d) tip.querySelector('.t').textContent =
        d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
      tip.querySelector('b').textContent = MONEY
        ? '$' + EQ[i].toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
        : EQ[i].toFixed(2) + '%';
      /* the tip is centred on the crosshair (translateX(-50%)), so clamp its
         centre to half its own width — the hero is overflow:hidden and an
         unclamped left = x clips the tip at both edges.  Measure after the
         text is set: the width changes with the value. */
      var half = (tip.offsetWidth || 98) / 2;
      var cw = chart.clientWidth || chart._w;
      tip.style.left = Math.max(half, Math.min(cw - half, x)) + 'px';
      chart.classList.add('hovering');
    });
    chart.addEventListener('mouseleave', function () { chart.classList.remove('hovering'); });
  }

  return { draw: draw, redraw: draw };
};

/* ---------- 3. helpers ---------------------------------------------------- */
window.fmtMoney = function (v, dp) {
  dp = dp == null ? 2 : dp;
  return '$' + Number(v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp });
};
window.fmtPct = function (v, dp) {
  dp = dp == null ? 2 : dp;
  return (v > 0 ? '+' : '') + Number(v).toFixed(dp) + '%';
};

/* portfolio switcher — a <details> menu, so it works with zero JS.
   This only closes it on outside click / Escape. */
(function () {
  document.querySelectorAll('[data-menu]').forEach(function (d) {
    document.addEventListener('click', function (e) {
      if (d.open && !d.contains(e.target)) d.open = false;
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && d.open) { d.open = false; d.querySelector('summary').focus(); }
    });
  });
})();
