/* ============================================================================
   Instrument v12 — shared behaviour
   Loaded by every page. Three things only:
     1. theme switch  (?theme= override, localStorage, redraw hook)
     2. EquityChart   — the SVG equity/sparkline renderer
     3. small helpers — money/percent formatting, portfolio switcher
   No framework, no build step. Everything degrades to a static page.
   ========================================================================== */

/* ---------- 0. reading prefs, server-side ----------------------------------
   localStorage is the instant store; /ui/prefs/ is the session copy the server
   renders into <html data-theme/data-eli5>, so a cold load on a new device
   paints the right theme instead of the default.  Fire-and-forget: a failed
   POST must never block the switch. */
window.__savePref = function (key, value) {
  var meta = document.querySelector('meta[name="prefs-url"]');
  var csrf = document.querySelector('meta[name="csrf-token"]');
  if (!meta || !csrf || !window.fetch) return;
  var body = {};
  body[key] = value;
  try {
    fetch(meta.content, {
      method: 'POST',
      credentials: 'same-origin',
      /* keepalive: a revert fired from the Cancel/close link must still land
         after the browser starts navigating away. */
      keepalive: true,
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrf.content,
        'X-Requested-With': 'XMLHttpRequest'
      },
      body: JSON.stringify(body)
    }).catch(function () {});
  } catch (e) {}
};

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
  if (saved !== 'light' && saved !== 'dark') {
    /* No local choice yet: trust the session copy the server rendered into
       <html data-theme>.  Defaulting to 'dark' here would overwrite it and
       undo the whole point of persisting the pref server-side. */
    saved = root.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
  }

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

  /* Only a user action writes the session copy — the initial apply() above
     must not POST on every page load. */
  function save(t) {
    if (window.__savePref) window.__savePref('theme', t);
  }

  if (btn) {
    btn.addEventListener('click', function () {
      var next = root.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      apply(next);
      save(next);
    });
  }
  window.__setTheme = function (t) { apply(t); save(t); };
})();

/* ---------- 1b. developer tools --------------------------------------------
   Developer mode is a master switch; each tool has its own toggle, and the
   effective state is "master on AND the tool's own switch on".  Turning the
   master off therefore never loses the per-tool choice.

   localStorage mirrors the session prefs: instrument-dev for the master,
   instrument-dev-tools (JSON) for the tools, and instrument-eli5 for the ELI5
   tool — its own key, kept because the first-paint script and older sessions
   already read it. */
(function () {
  var root = document.documentElement;
  var tools = {};
  try {
    tools = JSON.parse(localStorage.getItem('instrument-dev-tools') || '{}') || {};
  } catch (e) { tools = {}; }
  try {
    var ev = localStorage.getItem('instrument-eli5');
    if (ev === '1') tools.eli5 = true;
    else if (ev === '0') tools.eli5 = false;
  } catch (e) {}
  var stored = null;
  try { stored = localStorage.getItem('instrument-dev'); } catch (e) {}
  if (stored === '0') root.setAttribute('data-dev', 'off');
  else if (stored === '1') root.setAttribute('data-dev', 'on');

  function paint() {
    var on = [];
    Object.keys(tools).forEach(function (k) { if (tools[k]) on.push(k); });
    root.setAttribute('data-dev-tools', on.join(' '));
    if (tools.eli5) root.setAttribute('data-eli5', 'on');
    else root.removeAttribute('data-eli5');
  }
  paint();

  window.__setDev = function (next) {
    root.setAttribute('data-dev', next ? 'on' : 'off');
    try { localStorage.setItem('instrument-dev', next ? '1' : '0'); } catch (e) {}
    if (window.__savePref) window.__savePref('dev', !!next);
  };
  window.__setDevTool = function (key, next) {
    tools[key] = !!next;
    paint();
    try { localStorage.setItem('instrument-dev-tools', JSON.stringify(tools)); } catch (e) {}
    if (key === 'eli5') {
      try { localStorage.setItem('instrument-eli5', next ? '1' : '0'); } catch (e) {}
    }
    if (window.__savePref) {
      var body = {};
      body[key] = !!next;
      window.__savePref('dev_tools', body);
    }
  };
  /* ELI5 is a developer tool now; the name stays because the Settings revert
     and the older switch markup call it directly. */
  window.__setEli5 = function (next) { window.__setDevTool('eli5', next); };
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
  if (!chart || !svg || !EQ || !EQ.length) return { draw: function () {}, redraw: function () {}, setData: function () {} };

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
      if (!dt) return;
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

  /* Swap the series in place (the range tabs on the desk hero use this) and
     redraw.  The resize observer and the mousemove handler read EQ/DATES from
     this closure, so they follow the new data without being re-bound. */
  function setData(values, dates, base) {
    if (!values || values.length < 2) return;
    EQ = values;
    DATES = dates || [];
    if (base != null && isFinite(base)) BASE = base;
    draw();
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

  return { draw: draw, redraw: draw, setData: setData };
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

/* ---------- 4. page behaviour ----------------------------------------------
   Every handler below is opt-in via a data- attribute, so a page that ships none
   of them costs nothing. Nothing here runs on load except the chart init. */
(function () {
  var meta = document.querySelector('meta[name="csrf-token"]');
  var CSRF = meta ? meta.content : '';

  /* A POST that reloads the page cannot also print its own message, so the
     message rides across the reload in sessionStorage and the next page load
     drops it into the [data-flash] line. */
  function flash(msg) {
    if (!msg) return;
    try { sessionStorage.setItem('ui-flash', msg); } catch (e) {}
  }
  (function () {
    var el = document.querySelector('[data-flash]');
    if (!el) return;
    var msg = null;
    try {
      msg = sessionStorage.getItem('ui-flash');
      sessionStorage.removeItem('ui-flash');
    } catch (e) {}
    if (msg) { el.hidden = false; el.textContent = msg; }
  })();

  /* one POST helper — JSON in, JSON out, throws on success:false */
  function post(url, body, asJson) {
    var headers = { 'X-CSRFToken': CSRF, 'X-Requested-With': 'XMLHttpRequest' };
    var opts = { method: 'POST', headers: headers, credentials: 'same-origin' };
    if (asJson) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body || {});
    } else {
      headers['Content-Type'] = 'application/x-www-form-urlencoded';
      opts.body = body || '';
    }
    return fetch(url, opts).then(function (res) {
      return res.text().then(function (txt) {
        var data = null;
        try { data = JSON.parse(txt); } catch (e) {}
        if (!res.ok || (data && data.success === false)) {
          throw new Error((data && (data.error || data.message)) || 'HTTP ' + res.status);
        }
        return data;
      });
    });
  }

  /* data-dates carries YYYY-MM-DD, but a full ISO timestamp (the account
     detail chart used to send one) must not get a second T00:00:00Z glued on
     — that produced Invalid Date and a single "Invalid Date" x-label. */
  function parseDate(s) {
    var d = new Date(s.indexOf('T') === -1 ? s + 'T00:00:00Z' : s);
    return isNaN(d.getTime()) ? null : d;
  }

  /* ---- 4a. equity chart ------------------------------------------------- */
  Array.prototype.forEach.call(document.querySelectorAll('[data-chart]'), function (el) {
    var raw = (el.getAttribute('data-values') || '').split(',');
    var vals = [];
    raw.forEach(function (s) { var n = parseFloat(s); if (isFinite(n)) vals.push(n); });
    if (vals.length < 2) return;
    var dates = (el.getAttribute('data-dates') || '').split(',').map(function (s) {
      return s ? parseDate(s) : null;
    });
    var base = parseFloat(el.getAttribute('data-base'));
    var svg = el.querySelector('svg');
    var chart = window.EquityChart({
      chart: el,
      svg: svg,
      tip: el.querySelector('.tip'),
      values: vals,
      dates: dates,
      base: isFinite(base) ? base : null
    });
    window.__redrawChart = chart.redraw;

    /* Range tabs (1M/3M/6M/1Y/All) sit in the same panel as the chart and
       slice the series by date — the same behaviour as the desk hero.  A
       range wider than the data shows everything; a range narrower than two
       points keeps the last two so the line still has something to draw. */
    var panel = el.closest('.panel') || document;
    var tabs = Array.prototype.slice.call(panel.querySelectorAll('.seg [data-range]'));
    if (!tabs.length) return;
    var DAYS = { '1M': 30, '3M': 91, '6M': 182, '1Y': 365 };
    var slice = function (range) {
      var days = DAYS[range];
      var last = dates[dates.length - 1];
      if (!days || !last) return { values: vals, dates: dates };
      var cutoff = last.getTime() - days * 86400000;
      var i = 0;
      while (i < dates.length && dates[i] && dates[i].getTime() < cutoff) i++;
      if (dates.length - i < 2) i = Math.max(0, dates.length - 2);
      return { values: vals.slice(i), dates: dates.slice(i) };
    };
    tabs.forEach(function (btn) {
      btn.addEventListener('click', function () {
        tabs.forEach(function (b) {
          var on = b === btn;
          b.classList.toggle('on', on);
          b.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        var s = slice(btn.getAttribute('data-range'));
        chart.setData(s.values, s.dates);
        if (svg) svg.setAttribute('aria-label',
          'Equity, ' + btn.textContent.trim() + ', ' + s.values.length + ' sessions');
      });
    });
  });

  /* ---- 4b. tabs --------------------------------------------------------- */
  (function () {
    var tabs = Array.prototype.slice.call(document.querySelectorAll('[data-tab]'));
    if (!tabs.length) return;
    function select(btn) {
      var name = btn.getAttribute('data-tab');
      tabs.forEach(function (b) {
        var on = b === btn;
        b.classList.toggle('on', on);
        b.setAttribute('aria-selected', on ? 'true' : 'false');
        b.setAttribute('tabindex', on ? '0' : '-1');
      });
      Array.prototype.forEach.call(document.querySelectorAll('.tabpanel'), function (p) {
        p.classList.toggle('on', p.id === 'tab-' + name);
      });
      /* keep the deep link in step so a refresh reopens the same tab */
      if (window.history && window.history.replaceState && window.URL) {
        var url = new window.URL(window.location.href);
        url.searchParams.set('tab', name);
        window.history.replaceState(null, '', url.pathname + url.search + url.hash);
      }
    }
    tabs.forEach(function (btn, i) {
      btn.addEventListener('click', function () { select(btn); });
      /* WAI-ARIA tabs: arrows move between tabs, Home/End jump to the ends */
      btn.addEventListener('keydown', function (e) {
        var next = null;
        if (e.key === 'ArrowRight') next = tabs[(i + 1) % tabs.length];
        else if (e.key === 'ArrowLeft') next = tabs[(i - 1 + tabs.length) % tabs.length];
        else if (e.key === 'Home') next = tabs[0];
        else if (e.key === 'End') next = tabs[tabs.length - 1];
        if (!next) return;
        e.preventDefault();
        next.focus();
        select(next);
      });
    });
  })();

  /* ---- 4c. table filter + search ---------------------------------------- */
  (function () {
    var groups = document.querySelectorAll('[data-filter-group]');
    if (!groups.length) return;
    var cards = Array.prototype.slice.call(document.querySelectorAll('[data-card]'));
    if (!cards.length) return;
    var tbody = cards[0].parentNode;
    var thead = tbody.parentNode.querySelector('thead');
    var cols = thead ? thead.querySelectorAll('th').length : 1;
    var state = 'all', term = '', noMatch = null;

    function apply() {
      var shown = 0;
      cards.forEach(function (card) {
        var okState = state === 'all' || card.getAttribute('data-state') === state;
        var okTerm = !term || (card.getAttribute('data-name') || '').indexOf(term) !== -1;
        var show = okState && okTerm;
        card.hidden = !show;
        if (show) shown++;
      });
      if (!shown && !noMatch) {
        noMatch = document.createElement('tr');
        var td = document.createElement('td');
        td.colSpan = cols;
        td.className = 'tbl-empty';
        td.setAttribute('role', 'status');
        td.textContent = 'No rows match that filter.';
        noMatch.appendChild(td);
        tbody.appendChild(noMatch);
      } else if (shown && noMatch) {
        noMatch.remove();
        noMatch = null;
      }
    }

    Array.prototype.forEach.call(groups, function (group) {
      var name = group.getAttribute('data-filter-group');
      Array.prototype.forEach.call(group.querySelectorAll('[data-filter-value]'), function (b) {
        b.addEventListener('click', function () {
          state = b.getAttribute('data-filter-value');
          Array.prototype.forEach.call(group.querySelectorAll('[data-filter-value]'), function (o) {
            o.classList.toggle('on', o === b);
          });
          apply();
        });
      });
      var input = document.querySelector('[data-filter="' + name + '"]');
      if (input) {
        input.addEventListener('input', function () {
          term = input.value.trim().toLowerCase();
          apply();
        });
      }
    });
  })();

  /* ---- 4d. POST buttons -------------------------------------------------
     A slow endpoint (price refresh, momentum recalc, a strategy cycle) can sit
     on the network for a minute.  After 6s the label says what is still
     happening (data-slow), and after 3 minutes the button gives up with a
     message instead of spinning forever. */
  var SLOW_AFTER = 6000;
  var GIVE_UP_AFTER = 180000;

  function slowLabel(el, msg) {
    return setTimeout(function () { el.textContent = msg || 'Still working…'; }, SLOW_AFTER);
  }

  function postWithProgress(btn, url, body) {
    var label = btn.innerHTML;
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    btn.textContent = 'Working…';
    var slow = slowLabel(btn, btn.getAttribute('data-slow'));
    return new Promise(function (resolve, reject) {
      var settled = false;
      var giveUp = setTimeout(function () {
        if (settled) return;
        settled = true;
        reject(new Error('No response after 3 minutes — the server may still be working. Reload the page to check.'));
      }, GIVE_UP_AFTER);
      post(url, body).then(function (data) {
        if (settled) return;
        settled = true;
        clearTimeout(slow); clearTimeout(giveUp);
        resolve(data);
      }, function (err) {
        if (settled) return;
        settled = true;
        clearTimeout(slow); clearTimeout(giveUp);
        reject(err);
      });
    }).catch(function (err) {
      btn.disabled = false;
      btn.removeAttribute('aria-busy');
      btn.innerHTML = label;
      throw err;
    });
  }

  Array.prototype.forEach.call(document.querySelectorAll('[data-post]'), function (btn) {
    btn.addEventListener('click', function () {
      var ask = btn.getAttribute('data-confirm');
      if (ask && !window.confirm(ask)) return;
      postWithProgress(btn, btn.getAttribute('data-post'), btn.getAttribute('data-post-body') || '')
        .then(function (data) {
          flash(data && data.message);
          location.reload();
        }).catch(function (err) {
          window.alert(err.message);
        });
    });
  });

  /* ---- 4d-bis. plain POST forms that need a confirm --------------------- */
  Array.prototype.forEach.call(document.querySelectorAll('form[data-confirm]'), function (form) {
    form.addEventListener('submit', function (e) {
      if (!window.confirm(form.getAttribute('data-confirm'))) e.preventDefault();
    });
  });

  /* ---- 4d-ter. POST forms that answer JSON ------------------------------ */
  Array.prototype.forEach.call(document.querySelectorAll('form[data-post-form]'), function (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var btn = form.querySelector('button[type="submit"]');
      var label = btn ? btn.innerHTML : '';
      var status = form.querySelector('[data-post-status]');
      if (btn) { btn.disabled = true; btn.textContent = 'Working…'; }
      var slow = btn ? slowLabel(btn, btn.getAttribute('data-slow')) : null;
      if (status) { status.hidden = true; status.textContent = ''; }
      var body = new URLSearchParams();
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name || el.disabled) return;
        body.append(el.name, el.value);
      });
      post(form.action, body.toString()).then(function (data) {
        if (slow) clearTimeout(slow);
        flash(data && data.message);
        location.reload();
      }).catch(function (err) {
        if (slow) clearTimeout(slow);
        if (btn) { btn.disabled = false; btn.innerHTML = label; }
        if (status) { status.hidden = false; status.textContent = err.message; }
        else window.alert(err.message);
      });
    });
  });

  /* ---- 4d-quater. universe: discover momentum leaders ------------------- */
  (function () {
    var btn = document.querySelector('[data-discover]');
    if (!btn) return;
    var panel = document.getElementById('discover-panel');
    var rows = document.getElementById('discover-rows');
    var status = document.getElementById('discover-status');
    var addBtn = document.getElementById('discover-add');
    var closeBtn = document.querySelector('[data-close-discover]');
    var addForm = document.querySelector('form[data-post-form]');
    var tracked = {};
    try {
      var node = document.getElementById('tracked-tickers');
      if (node) JSON.parse(node.textContent || '[]').forEach(function (t) { tracked[t] = true; });
    } catch (e) {}
    var leaders = [];

    function say(msg) {
      if (!status) return;
      status.hidden = !msg;
      status.textContent = msg || '';
    }

    function cell(text, cls) {
      var td = document.createElement('td');
      if (cls) td.className = cls;
      td.textContent = text;
      return td;
    }

    function render() {
      rows.innerHTML = '';
      if (!leaders.length) {
        var tr = document.createElement('tr');
        var td = document.createElement('td');
        td.colSpan = 5;
        td.className = 'tbl-empty';
        td.textContent = 'No momentum leaders came back.';
        tr.appendChild(td);
        rows.appendChild(tr);
        return;
      }
      leaders.forEach(function (it) {
        var tr = document.createElement('tr');
        var td0 = document.createElement('td');
        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.value = it.ticker;
        cb.setAttribute('aria-label', 'Select ' + it.ticker);
        if (tracked[it.ticker]) {
          cb.disabled = true;
          cb.title = 'Already tracked';
        } else {
          cb.checked = true;
        }
        td0.appendChild(cb);
        tr.appendChild(td0);
        tr.appendChild(cell(it.ticker, 'strong'));
        var ret = Number(it.return_12_1m);
        tr.appendChild(cell((ret > 0 ? '+' : '') + ret.toFixed(2) + '%',
                           'num ' + (ret >= 0 ? 'up' : 'down')));
        tr.appendChild(cell('$' + Number(it.price_1m).toFixed(2), 'num'));
        tr.appendChild(cell(Number(it.volume).toLocaleString('en-US'), 'num'));
        rows.appendChild(tr);
      });
    }

    btn.addEventListener('click', function () {
      var label = btn.innerHTML;
      btn.disabled = true;
      btn.textContent = 'Scanning…';
      say('Scanning the market — two grouped-daily calls.');
      fetch(btn.getAttribute('data-discover') + '?limit=25', {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin'
      }).then(function (res) {
        return res.json().then(function (data) {
          if (!res.ok || !data || data.success === false) {
            throw new Error((data && (data.error || data.message)) || 'HTTP ' + res.status);
          }
          return data;
        });
      }).then(function (data) {
        leaders = data.top_gainers || [];
        render();
        if (panel) panel.hidden = false;
        say(leaders.length + ' leader' + (leaders.length === 1 ? '' : 's') +
            ' found. Nothing is added until you press Add selected.');
        if (panel && panel.scrollIntoView) panel.scrollIntoView({ block: 'nearest' });
      }).catch(function (err) {
        say(err.message);
      }).then(function () {
        btn.disabled = false;
        btn.innerHTML = label;
      });
    });

    if (closeBtn) {
      closeBtn.addEventListener('click', function () {
        if (panel) panel.hidden = true;
        say('');
      });
    }

    if (addBtn) {
      addBtn.addEventListener('click', function () {
        var picked = Array.prototype.slice.call(
          rows.querySelectorAll('input[type="checkbox"]:checked')
        ).map(function (cb) { return cb.value; });
        if (!picked.length) { say('Pick at least one ticker first.'); return; }
        if (!addForm) { say('No add endpoint on this page.'); return; }
        var label = addBtn.textContent;
        addBtn.disabled = true;
        addBtn.textContent = 'Adding…';
        say('Adding ' + picked.length + ' ticker' + (picked.length === 1 ? '' : 's') + '…');
        var body = new URLSearchParams();
        body.append('tickers', picked.join(','));
        post(addForm.action, body.toString()).then(function (data) {
          flash(data && data.message);
          location.reload();
        }).catch(function (err) {
          addBtn.disabled = false;
          addBtn.textContent = label;
          say(err.message);
        });
      });
    }
  })();

  /* ---- 4e. switches ----------------------------------------------------- */
  Array.prototype.forEach.call(document.querySelectorAll('[data-switch]'), function (btn) {
    /* The two reading-preference switches are rendered from the session copy
       (pref_eli5 / pref_dev), but the root attribute — which the first-paint
       script sets from localStorage — is what actually applies.  A device
       whose localStorage says "on" while the session says off showed the
       switch off with the feature on, so the switch follows the root. */
    var prefName = btn.getAttribute('data-switch');
    var fieldName = btn.getAttribute('data-field');
    if (prefName === 'eli5') {
      btn.setAttribute('aria-checked',
        document.documentElement.getAttribute('data-eli5') === 'on' ? 'true' : 'false');
    } else if (prefName === 'developer_mode') {
      btn.setAttribute('aria-checked',
        document.documentElement.getAttribute('data-dev') !== 'off' ? 'true' : 'false');
    } else if (prefName.indexOf('dev_tool:') === 0) {
      /* per-tool developer switch: the root list is what actually applies */
      var onTools = (document.documentElement.getAttribute('data-dev-tools') || '').split(/\s+/);
      btn.setAttribute('aria-checked',
        onTools.indexOf(prefName.slice('dev_tool:'.length)) !== -1 ? 'true' : 'false');
    }
    /* Keep the form field that Save changes posts in step with the applied
       state shown by the switch. */
    if (fieldName) {
      var initialHidden = document.querySelector('input[type="hidden"][name="' + fieldName + '"]');
      if (initialHidden) {
        initialHidden.value = btn.getAttribute('aria-checked') === 'true' ? 'on' : '';
      }
    }
    if (prefName === 'developer_mode') {
      /* The tool rows are part of the form; revealing them is a draft-only
         disclosure and does not apply developer mode before Save. */
      var devList = document.querySelector('[data-dev-tools-list]');
      if (devList) {
        devList.setAttribute('data-dev-draft',
          btn.getAttribute('aria-checked') === 'true' ? 'on' : 'off');
      }
    }
    btn.addEventListener('click', function () {
      var on = btn.getAttribute('aria-checked') !== 'true';
      btn.setAttribute('aria-checked', on ? 'true' : 'false');
      var name = btn.getAttribute('data-field') || btn.getAttribute('data-switch');
      var hidden = document.querySelector('input[type="hidden"][name="' + name + '"]');
      if (hidden) hidden.value = on ? 'on' : '';
      if (prefName === 'developer_mode') {
        var list = document.querySelector('[data-dev-tools-list]');
        if (list) list.setAttribute('data-dev-draft', on ? 'on' : 'off');
      }
      /* Every switch in Settings is Save-gated: flipping it only edits the
         form.  Nothing changes on the server until Save changes succeeds. */
    });
  });

  /* ---- 4f. settings: section nav, search, theme ------------------------- */
  (function () {
    var secs = document.querySelectorAll('[data-sec]');
    if (!secs.length) return;
    var active = 'sec-trading';
    var navs = document.querySelectorAll('[data-go]');

    var body = document.querySelector('.ovl-body');

    function show(id) {
      active = id;
      Array.prototype.forEach.call(secs, function (s) {
        s.classList.toggle('on', s.id === id);
        s.hidden = false;
      });
      Array.prototype.forEach.call(navs, function (n) {
        var on = n.getAttribute('data-go') === id;
        n.classList.toggle('on', on);
        if (on) {
          n.setAttribute('aria-current', 'true');
          /* the mobile nav is a horizontal strip — keep the active tab visible */
          if (n.scrollIntoView) n.scrollIntoView({block: 'nearest', inline: 'center'});
        } else {
          n.removeAttribute('aria-current');
        }
      });
      if (body) body.scrollTop = 0;
    }

    Array.prototype.forEach.call(navs, function (a) {
      a.addEventListener('click', function (e) {
        e.preventDefault();
        /* A search leaves every non-matching row hidden, so jumping to a
           section while the box still holds a term showed it blank.  Clear
           the search first, then show the section. */
        if (q && q.value) {
          q.value = '';
          q.dispatchEvent(new Event('input'));
        }
        show(a.getAttribute('data-go'));
      });
    });

    var q = document.getElementById('set-q');
    var empty = document.getElementById('set-empty');
    if (q) {
      q.addEventListener('input', function () {
        var term = q.value.trim().toLowerCase();
        var any = false;
        Array.prototype.forEach.call(secs, function (sec) {
          var hits = 0;
          Array.prototype.forEach.call(sec.querySelectorAll('.row'), function (row) {
            var match = !term || row.textContent.toLowerCase().indexOf(term) !== -1;
            row.hidden = !match;
            if (match) hits++;
          });
          /* the effective-limits summary is not a .row but is searchable too */
          var extra = sec.querySelector('.eff-limits');
          if (extra) {
            var em = !term || extra.textContent.toLowerCase().indexOf(term) !== -1;
            extra.hidden = !em;
            if (em) hits++;
          }
          if (term) {
            sec.classList.add('on');
            sec.hidden = hits === 0;
          } else {
            sec.hidden = false;
            sec.classList.toggle('on', sec.id === active);
          }
          if (hits) any = true;
        });
        if (empty) empty.classList.toggle('on', !!term && !any);
      });
    }

    var sel = document.getElementById('set-theme');
    if (sel) {
      /* Reflect what is applied; changing it only edits the form until Save. */
      sel.value = document.documentElement.getAttribute('data-theme') || 'dark';
    }
  })();

  /* ---- 4g. settings save ------------------------------------------------ */
  (function () {
    var form = document.querySelector('[data-save-settings]');
    if (!form) return;
    var saved = document.getElementById('set-saved');
    var submit = document.querySelector('button[form="' + form.id + '"]');

    /* Every field that changes what the engine does.  A save that touches one
       of these asks first and lists exactly what will change — the same gate
       the desk's Halt / Liquidate buttons have. */
    var TRADING_FIELDS = {
      strategy: 'Strategy',
      v9_enabled: 'V9 paper candidate',
      v9_portfolio_id: 'V9 paper book',
      auto_trading_enabled: 'Auto-trading',
      execution_interval_minutes: 'Evaluation interval',
      rapid_fire_enabled: 'Rapid fire',
      rapid_fire_interval_seconds: 'Rapid fire interval',
      stop_loss_pct: 'Stop loss',
      profit_target_pct: 'Profit target',
      trailing_stop_pct: 'Trailing stop',
      max_capital_per_stock: 'Max capital per stock',
      max_position_pct_portfolio: 'Max position weight',
      max_portfolio_margin_ratio: 'Max margin ratio',
      circuit_breaker_drawdown_pct: 'Circuit breaker drawdown',
      kill_switch_active: 'Kill switch',
      execution_mode: 'Execution mode',
      market_hours_only: 'Market hours only',
      auto_unpend_signals: 'Auto-unpend signals',
      low_bandwidth_mode: 'Low bandwidth mode',
      auto_kill_switch_on_anomaly: 'Auto kill switch on anomaly',
      max_signals: 'Max signals per cycle',
      short_selling_enabled: 'Short selling',
      max_short_exposure_pct: 'Max short exposure'
    };
    var BOOL_FIELDS = {
      v9_enabled: 1,
      auto_trading_enabled: 1, rapid_fire_enabled: 1, kill_switch_active: 1,
      market_hours_only: 1, auto_unpend_signals: 1, low_bandwidth_mode: 1,
      auto_kill_switch_on_anomaly: 1, short_selling_enabled: 1
    };
    var NOTES = {
      auto_trading_enabled: function (on) {
        return on ? 'the engine will place orders on its own schedule'
                  : 'the engine stops placing orders on its own';
      },
      execution_mode: function (v) {
        return v === 'broker' ? 'orders go to the connected broker account'
                              : 'orders fill against the local ledger';
      },
      kill_switch_active: function (on) {
        return on ? 'blocks every new order immediately'
                  : 'new orders are allowed again';
      }
    };

    function snapshot() {
      var out = {};
      Array.prototype.forEach.call(form.elements, function (el) {
        /* The live-confirm phrase is a one-shot gate, not a setting: typing it
           alone must not mark the form dirty or get posted with a plain save. */
        if (!el.name || el.name === 'live_confirm_phrase') return;
        out[el.name] = el.type === 'checkbox' ? (el.checked ? 'on' : '') : el.value;
      });
      return out;
    }
    var initial = snapshot();

    /* E13: Paper -> Broker needs the typed phrase.  The row only appears while
       the select is on broker and the stored mode is paper, so the operator
       sees the gate before posting; the server refuses the switch anyway. */
    var liveRow = form.querySelector('[data-live-confirm]');
    var modeSel = form.querySelector('select[name="execution_mode"]');
    var livePhrase = liveRow ? liveRow.querySelector('input[name="live_confirm_phrase"]') : null;
    var wasBroker = liveRow ? liveRow.getAttribute('data-was-broker') === '1' : false;
    function syncLiveConfirm() {
      if (!liveRow || !modeSel) return;
      var show = modeSel.value === 'broker' && !wasBroker;
      liveRow.hidden = !show;
      if (livePhrase) livePhrase.disabled = !show;
    }
    if (modeSel) modeSel.addEventListener('change', syncLiveConfirm);
    syncLiveConfirm();

    /* Reading preferences are saved by the same POST as the trading fields.
       Mirror the saved values into localStorage once the server accepts them,
       so the first-paint script paints the saved theme/dev state on the next
       page without a second /ui/prefs/ request. */
    function applySavedPrefs() {
      var root = document.documentElement;
      var themeSel = form.querySelector('select[name="ui_pref_theme"]');
      if (themeSel) {
        var theme = themeSel.value === 'light' ? 'light' : 'dark';
        try { localStorage.setItem('instrument-theme', theme); } catch (e) {}
        root.setAttribute('data-theme', theme);
      }
      var devField = form.querySelector('input[name="ui_pref_dev"]');
      if (devField) {
        var devOn = devField.value === 'on';
        try { localStorage.setItem('instrument-dev', devOn ? '1' : '0'); } catch (e) {}
        root.setAttribute('data-dev', devOn ? 'on' : 'off');
      }
      var tools = {};
      var haveTools = false;
      Array.prototype.forEach.call(
        form.querySelectorAll('input[name^="ui_pref_tool_"]'),
        function (el) {
          haveTools = true;
          tools[el.name.slice('ui_pref_tool_'.length)] = el.value === 'on';
        }
      );
      if (haveTools) {
        try { localStorage.setItem('instrument-dev-tools', JSON.stringify(tools)); } catch (e) {}
        if ('eli5' in tools) {
          try { localStorage.setItem('instrument-eli5', tools.eli5 ? '1' : '0'); } catch (e) {}
        }
        var onTools = Object.keys(tools).filter(function (key) { return tools[key]; });
        root.setAttribute('data-dev-tools', onTools.join(' '));
        if (tools.eli5) root.setAttribute('data-eli5', 'on');
        else root.removeAttribute('data-eli5');
      }
      if (window.__redrawChart) window.__redrawChart();
    }

    function tradingChanges() {
      var now = snapshot(), lines = [];
      Object.keys(TRADING_FIELDS).forEach(function (name) {
        if (!(name in now)) return;
        var before = initial[name] || '', after = now[name] || '';
        if (before === after) return;
        var line = TRADING_FIELDS[name] + ': ';
        if (BOOL_FIELDS[name]) {
          line += (before ? 'on' : 'off') + ' → ' + (after ? 'on' : 'off');
        } else {
          line += (before || '—') + ' → ' + (after || '—');
        }
        if (NOTES[name]) line += ' — ' + NOTES[name](after);
        lines.push(line);
      });
      return lines;
    }

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!form.checkValidity()) {
        var invalids = Array.prototype.slice.call(form.querySelectorAll(':invalid'));
        var visibleInvalid = null;
        for (var i = 0; i < invalids.length; i++) {
          if (invalids[i].offsetParent !== null) { visibleInvalid = invalids[i]; break; }
        }
        if (visibleInvalid) {
          var section = visibleInvalid.closest('[data-settings-section], details, .settings-section, .card');
          if (section) {
            if (section.tagName === 'DETAILS') section.open = true;
            section.classList.remove('collapsed', 'hidden');
          }
          form.reportValidity();
          return;
        }
        // Only hidden invalid fields remain (e.g. stale hidden numeric/email inputs).
        // Don't block save; the server validates/coerces values anyway.
        console.warn('Settings save: ignoring hidden invalid fields:', invalids.map(function (el) { return el.name || el.id; }));
      }
      if (liveRow && modeSel && modeSel.value === 'broker' && !wasBroker) {
        var typed = ((livePhrase && livePhrase.value) || '').trim();
        if (typed !== liveRow.getAttribute('data-phrase')) {
          window.alert('Type "' + liveRow.getAttribute('data-phrase') +
                       '" to switch from Paper to Broker.');
          if (livePhrase) livePhrase.focus();
          return;
        }
      }
      var changes = tradingChanges();
      if (changes.length && !window.confirm(
        'Save these trading changes?\n\n• ' + changes.join('\n• ') +
        '\n\nThey apply to the next cycle.'
      )) return;
      var main = new URLSearchParams();
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name || el.disabled) return;
        if (el.type === 'checkbox' && !el.checked) return;
        main.append(el.name, el.value);
      });

      var label = submit ? submit.innerHTML : '';
      saving = true;
      if (submit) { submit.disabled = true; submit.textContent = 'Saving…'; }

      /* One request for the whole form.  Rapid fire used to be a second POST
         after this one, so a failure between the two left half the settings
         applied. */
      post(form.action, main.toString())
        .then(function () {
          applySavedPrefs();
          leaving = true;
          if (saved) saved.innerHTML = 'Saved <b>just now</b> · applies to the next cycle';
          /* Close Settings and go back to the page it was opened from.  The
             server validated the return target; a direct visit falls back to
             the desk. */
          setTimeout(function () {
            var back = form.getAttribute('data-return');
            if (back) location.href = back;
            else location.reload();
          }, 700);
        })
        .catch(function (err) {
          saving = false;
          lastDirty = null;
          if (submit) { submit.disabled = false; submit.innerHTML = label; }
          window.alert('Could not save: ' + err.message);
          syncDirty();
        });
    });

    /* ---- dirty state ---------------------------------------------------
       Settings is a modal: the X, Cancel and the browser Back button all
       leave the page, and every one of them used to drop the edits without a
       word.  Compare the form against the values the page loaded with,
       disable Save while nothing changed, and make leaving ask first.
       Reading preferences are part of this diff too: nothing in Settings
       applies or persists until Save changes succeeds. */
    var leaving = false;
    var saving = false;
    var lastDirty = null;
    var savedHtml = saved ? saved.innerHTML : '';

    function isDirty() {
      var now = snapshot();
      return Object.keys(initial).some(function (name) {
        return (initial[name] || '') !== (now[name] || '');
      });
    }

    function syncDirty() {
      if (leaving || saving) return;
      var dirty = isDirty();
      if (dirty === lastDirty) return;
      lastDirty = dirty;
      if (submit) submit.disabled = !dirty;
      if (saved) {
        saved.innerHTML = dirty
          ? 'Unsaved changes · <b>Save changes</b> to apply'
          : savedHtml;
        saved.classList.toggle('dirty', dirty);
      }
    }

    function confirmLeave() {
      if (leaving || !isDirty()) return true;
      return window.confirm(
        'Discard unsaved changes?\n\nYour edits to Settings have not been saved.'
      );
    }

    form.addEventListener('input', syncDirty);
    form.addEventListener('change', syncDirty);
    form.addEventListener('click', function (e) {
      if (e.target && e.target.closest && e.target.closest('[data-switch]')) syncDirty();
    });

    Array.prototype.forEach.call(
      document.querySelectorAll('[data-cancel-settings]'),
      function (el) {
        el.addEventListener('click', function (e) {
          if (!confirmLeave()) { e.preventDefault(); return; }
        });
      }
    );

    /* Browser Back and tab close ask the same question in the browser's own
       dialog.  Skipped once the save has gone through, so the reload after a
       successful save is not blocked. */
    window.addEventListener('beforeunload', function (e) {
      if (leaving || !isDirty()) return;
      e.preventDefault();
      e.returnValue = '';
    });

    syncDirty();
  })();

  /* ---- 4g2. fields the current mode ignores ----------------------------- */
  /* Max short exposure only means something when short selling is on.  The
     server renders it disabled; this keeps that in step while the form is
     edited, so a field that just became live is submittable and one that went
     dead is not posted (the save view keeps the stored value for absent
     fields). */
  (function () {
    var form = document.querySelector('[data-save-settings]');
    if (!form) return;
    var shortBtn = form.querySelector('[data-switch="short_selling_enabled"]');
    var v9Btn = form.querySelector('[data-switch="v9_enabled"]');

    function sync() {
      var on = {
        short: !shortBtn || shortBtn.getAttribute('aria-checked') === 'true',
        v9: !v9Btn || v9Btn.getAttribute('aria-checked') === 'true'
      };
      Array.prototype.forEach.call(form.querySelectorAll('[data-dep]'), function (row) {
        var live = on[row.getAttribute('data-dep')] !== false;
        row.classList.toggle('is-off', !live);
        Array.prototype.forEach.call(row.querySelectorAll('input,select'), function (el) {
          el.disabled = !live;
        });
      });
    }

    form.addEventListener('change', sync);
    form.addEventListener('click', function (e) {
      if (e.target && e.target.closest && e.target.closest('[data-switch]')) sync();
    });
    sync();
  })();

  /* ---- 4h. simulator ---------------------------------------------------- */
  (function () {
    var form = document.querySelector('[data-simulate]');
    if (!form) return;
    var status = document.getElementById('sim-status');
    var empty = document.getElementById('sim-empty');
    var box = document.getElementById('sim-result');
    var sub = document.getElementById('sim-sub');
    var chip = document.getElementById('sim-chip');
    var submit = form.querySelector('button[type="submit"]');
    var strategy = document.getElementById('sim-strategy');
    var dateInput = form.querySelector('input[name="start_date"]');
    var note = document.getElementById('sim-note');
    var scenarioBox = document.getElementById('sim-scenarios');
    var scenarioButtons = form.querySelectorAll('[data-scenario]');
    var chart = null;
    var emptyText = empty && empty.querySelector('p')
      ? empty.querySelector('p').textContent : '';

    /* V8 replays the research panel or the stored price panel, so the
       endpoint, the date bounds and the note all follow the picker. */
    function applyStrategy() {
      if (!strategy) return;
      var opt = strategy.options[strategy.selectedIndex];
      if (!opt) return;
      var action = opt.getAttribute('data-action');
      if (action) form.action = action;
      var lo = opt.getAttribute('data-min');
      var hi = opt.getAttribute('data-max');
      if (dateInput) {
        if (lo) dateInput.min = lo;
        if (hi) dateInput.max = hi;
        if (lo && dateInput.value && dateInput.value < lo) dateInput.value = lo;
        if (hi && dateInput.value && dateInput.value > hi) dateInput.value = hi;
      }
      var text = opt.getAttribute('data-note');
      if (note && text) note.textContent = text;
      /* the scenarios are windows on the published V8 curve only */
      if (scenarioBox) scenarioBox.hidden = strategy.value !== 'v8';
    }
    if (strategy) {
      strategy.addEventListener('change', applyStrategy);
      applyStrategy();
    }

    /* A failed run must not leave the previous run's numbers on screen: the
       error text sits next to a result that no longer matches the form. */
    function clearResult(message) {
      if (box) box.hidden = true;
      if (empty) {
        empty.hidden = false;
        var p = empty.querySelector('p');
        if (p) p.textContent = message || emptyText;
      }
      if (sub) sub.textContent = 'Run a window to see its metrics';
      if (chip) chip.textContent = '\u2014';
    }

    function money(v) { return window.fmtMoney(v, 0); }
    function pct(v) { return window.fmtPct(v, 2); }
    function set(id, text) { var el = document.getElementById(id); if (el) el.textContent = text; }

    function render(r) {
      var isV8 = r.strategy === 'v8';
      var isV9 = r.strategy === 'v9';
      var isBook = isV8 || isV9;
      var info = r.info || {};
      set('r-equity', money(r.final_equity));
      set('r-return', pct(r.total_return_pct) + ' · ' + money(r.total_return_usd));
      /* a stored run keeps no Sharpe/Sortino, so print a dash instead of 0.00 */
      set('r-cagr', r.cagr_pct == null ? '—' : pct(r.cagr_pct));
      set('r-alpha', 'alpha ' + pct(r.alpha_pct) + ' vs SPY');
      set('r-sharpe', r.sharpe == null ? '—' : Number(r.sharpe).toFixed(2));
      set('r-sortino', isBook
        ? ('vol ' + (r.vol_pct == null ? '—' : Number(r.vol_pct).toFixed(2) + '%'))
        : ('sortino ' + (r.sortino_ratio == null ? '—' : Number(r.sortino_ratio).toFixed(2))));
      set('r-dd', r.max_drawdown_pct == null ? '—' : pct(-Math.abs(r.max_drawdown_pct)));
      set('r-winrate', isBook
        ? ('avg gross ' + Number(info.avg_gross || 0).toFixed(2) + 'x' +
           (isV9 ? ' · mult ' + Number(info.avg_multiplier || 1).toFixed(2) : ''))
        : ('win rate ' + Number(r.win_rate_pct).toFixed(1) + '%'));
      if (sub) {
        sub.textContent = (r.name ? r.name + ' · ' : '') +
          r.duration_days + ' sessions · ' + r.end_date;
      }
      if (chip) {
        chip.textContent = isBook
          ? r.total_trades + ' rebalance' + (r.total_trades === 1 ? '' : 's')
          : r.total_trades + ' trade' + (r.total_trades === 1 ? '' : 's');
      }

      var headV8 = document.getElementById('r-head-v8');
      if (headV8) headV8.hidden = !isBook;

      var rows = document.getElementById('r-trades');
      if (rows) {
        rows.innerHTML = '';
        if (isBook) {
          (r.trade_log || []).slice(0, 80).forEach(function (t) {
            var tr = document.createElement('tr');
            var cells = [
              t.date, t.ticker,
              Number(t.weight_pct).toFixed(1) + '%',
              t.price == null ? '—' : Number(t.price).toFixed(2),
              Number(t.gross_pct).toFixed(0) + '%'
            ];
            cells.forEach(function (v, i) {
              var td = document.createElement('td');
              td.textContent = v == null ? '' : v;
              if (i >= 2) td.className = 'num';
              tr.appendChild(td);
            });
            rows.appendChild(tr);
          });
          if (!rows.children.length) {
            var tr8 = document.createElement('tr');
            var td8 = document.createElement('td');
            td8.colSpan = 5;
            td8.className = 'tbl-empty';
            td8.textContent = 'No rebalances in this window.';
            tr8.appendChild(td8);
            rows.appendChild(tr8);
          }
        } else {
          (r.trade_log || []).slice(0, 60).forEach(function (t) {
            var tr = document.createElement('tr');
            var cells = [
              t.exit_date, t.ticker, t.shares,
              Number(t.buy_price).toFixed(2), Number(t.sell_price).toFixed(2),
              money(t.pnl), pct(t.pnl_pct), t.reason
            ];
            cells.forEach(function (v, i) {
              var td = document.createElement('td');
              td.textContent = v == null ? '' : v;
              if (i >= 2 && i <= 6) td.className = 'num';
              if (i === 5) td.className = 'num ' + (t.pnl >= 0 ? 'up' : 'down');
              tr.appendChild(td);
            });
            rows.appendChild(tr);
          });
          if (!rows.children.length) {
            var tr = document.createElement('tr');
            var td = document.createElement('td');
            td.colSpan = 8;
            td.className = 'tbl-empty';
            td.textContent = 'No closed trades in this window.';
            tr.appendChild(td);
            rows.appendChild(tr);
          }
        }
      }

      var curve = r.equity_curve || [];
      var host = document.getElementById('sim-chart');
      if (host && curve.length > 1) {
        host.hidden = false;
        var vals = curve.map(function (p) { return Number(p.equity); });
        var dates = curve.map(function (p) { return parseDate(String(p.date)); });
        var base = Number(r.initial_capital);
        /* one chart per host: a second EquityChart() call would stack another
           mousemove handler and ResizeObserver on the same element */
        if (chart) {
          chart.setData(vals, dates, base);
        } else {
          chart = window.EquityChart({
            chart: host,
            svg: host.querySelector('svg'),
            tip: host.querySelector('.tip'),
            values: vals,
            dates: dates,
            base: base
          });
          /* the theme switch redraws through this hook — without it the sim
             chart keeps the old theme's --pos fill */
          window.__redrawChart = chart.redraw;
        }
        var simSvg = host.querySelector('svg');
        if (simSvg) simSvg.setAttribute('aria-label',
          'Simulated equity, ' + r.duration_days + ' sessions, final ' + money(r.final_equity));
      } else if (host) {
        /* a one-point window has no curve to draw — hide the box instead of
           leaving the previous run's line under the new numbers */
        host.hidden = true;
        var staleSvg = host.querySelector('svg');
        if (staleSvg) staleSvg.innerHTML = '';
      }

      if (empty) {
        empty.hidden = true;
        var p = empty.querySelector('p');
        if (p) p.textContent = emptyText;
      }
      if (box) box.hidden = false;
    }

    /* one post/render path for the form and the scenario chips; resolves to
       true when the run rendered so a caller can add its own follow-up text */
    function run(payload, pendingText) {
      var label = submit ? submit.innerHTML : '';
      if (submit) { submit.disabled = true; submit.textContent = 'Running…'; }
      Array.prototype.forEach.call(scenarioButtons, function (b) { b.disabled = true; });
      if (status) { status.hidden = false; status.textContent = pendingText || 'Replaying stored bars…'; }

      return post(form.action, payload, true).then(function (data) {
        if (status) status.hidden = true;
        render(data.result);
        return true;
      }).catch(function (err) {
        if (status) { status.hidden = false; status.textContent = err.message; }
        clearResult('The last run failed \u2014 no result to show.');
        return false;
      }).then(function (ok) {
        if (submit) { submit.disabled = false; submit.innerHTML = label; }
        Array.prototype.forEach.call(scenarioButtons, function (b) { b.disabled = false; });
        return ok;
      });
    }

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      run({
        strategy: strategy ? strategy.value : 'v8',
        start_date: form.start_date.value,
        duration_days: form.duration_days.value,
        initial_capital: form.initial_capital.value
      });
    });

    /* a scenario chip fills the form with its window and runs the published
       slice: the server owns the dates, the chip only shows them */
    Array.prototype.forEach.call(scenarioButtons, function (btn) {
      btn.addEventListener('click', function () {
        var start = btn.getAttribute('data-start');
        var days = btn.getAttribute('data-days');
        var look = btn.getAttribute('data-look');
        if (dateInput && start) dateInput.value = start;
        if (form.duration_days && days) form.duration_days.value = days;
        run({
          strategy: 'v8',
          scenario: btn.getAttribute('data-scenario'),
          initial_capital: form.initial_capital.value
        }, 'Replaying the published curve…').then(function (ok) {
          if (ok && status && look) {
            status.hidden = false;
            status.textContent = look;
          }
        });
      });
    });

    /* random start date — the server owns the warmup rule, so ask it rather
       than rolling a date here that has no SMA200 behind it */
    var rand = form.querySelector('[data-random-date]');
    if (rand) {
      rand.addEventListener('click', function () {
        var label = rand.innerHTML;
        rand.disabled = true;
        fetch(rand.getAttribute('data-random-date') + '?duration=' +
              encodeURIComponent(form.duration_days.value || '60') +
              '&strategy=' + encodeURIComponent(strategy ? strategy.value : 'v8'), {
          headers: { 'X-Requested-With': 'XMLHttpRequest' },
          credentials: 'same-origin'
        }).then(function (res) {
          return res.json().then(function (data) {
            if (!res.ok || !data || data.success === false) {
              throw new Error((data && (data.error || data.message)) || 'HTTP ' + res.status);
            }
            return data;
          });
        }).then(function (data) {
          form.start_date.value = data.random_date;
          if (status) {
            status.hidden = false;
            status.textContent = 'Start date set to ' + data.random_date + '.';
          }
        }).catch(function (err) {
          if (status) { status.hidden = false; status.textContent = err.message; }
        }).then(function () {
          rand.disabled = false;
          rand.innerHTML = label;
        });
      });
    }

    /* reopen a stored run in the result panel */
    Array.prototype.forEach.call(document.querySelectorAll('[data-open-run]'), function (b) {
      b.addEventListener('click', function () {
        var label = b.textContent;
        b.disabled = true;
        b.textContent = 'Loading…';
        fetch(b.getAttribute('data-open-run'), {
          headers: { 'X-Requested-With': 'XMLHttpRequest' },
          credentials: 'same-origin'
        }).then(function (res) {
          return res.json().then(function (data) {
            if (!res.ok || !data || data.success === false) {
              throw new Error((data && (data.error || data.message)) || 'HTTP ' + res.status);
            }
            return data;
          });
        }).then(function (data) {
          render(data.result);
          if (box && box.scrollIntoView) box.scrollIntoView({ block: 'nearest' });
        }).catch(function (err) {
          if (status) { status.hidden = false; status.textContent = err.message; }
        }).then(function () {
          b.disabled = false;
          b.textContent = label;
        });
      });
    });
  })();
})();

/* ---------- 8. topbar market clock -----------------------------------------
   The server renders the session state once. A page left open across 09:30 or
   16:00 ET would keep showing it, so tick the ET wall clock and the countdown
   locally and re-ask /ui/clock/ whenever the session boundary is crossed (or
   the tab wakes up). Holidays and 13:00 early closes stay the server's call:
   the client only decides *when* to ask, never what the answer is. */
(function () {
  var box = document.querySelector('[data-clock]');
  if (!box) return;
  var url = box.getAttribute('data-clock-url');
  var stateEl = box.querySelector('[data-clock-state]');
  var timeEl = box.querySelector('[data-clock-time]');
  var cdEl = box.querySelector('[data-clock-countdown]');
  var nextLabelEl = box.querySelector('[data-clock-next-label]');
  var nextEl = box.querySelector('[data-clock-next]');
  var dot = box.querySelector('.dot');
  var state = box.getAttribute('data-clock-session') || '';
  var openMinute = parseInt(box.getAttribute('data-open-minute'), 10) || 570;
  var closeMinute = parseInt(box.getAttribute('data-close-minute'), 10) || 960;

  var fmt = null;
  try {
    fmt = new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/New_York',
      hour: '2-digit', minute: '2-digit', hour12: false, weekday: 'short'
    });
  } catch (e) { fmt = null; }
  /* No Intl timezone data: leave the server snapshot alone rather than show
     the browser's local clock labelled ET. */
  if (!fmt || !fmt.formatToParts) return;

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function etNow() {
    var parts = fmt.formatToParts(new Date());
    var out = {};
    for (var i = 0; i < parts.length; i++) out[parts[i].type] = parts[i].value;
    var h = parseInt(out.hour, 10) % 24;
    var m = parseInt(out.minute, 10);
    return {
      minute: h * 60 + m,
      weekday: out.weekday !== 'Sat' && out.weekday !== 'Sun',
      text: pad(h) + ':' + pad(m)
    };
  }

  /* What the wall clock alone implies. Holidays are the server's call, so a
     mismatch only triggers a refresh — it never rewrites the state itself. */
  function localState(t) {
    if (!t.weekday) return 'Closed';
    if (t.minute < openMinute) return 'Pre-market';
    if (t.minute < closeMinute) return 'Open';
    return 'After hours';
  }

  function countdownText(t) {
    var left;
    if (state === 'Open') left = closeMinute - t.minute;
    else if (state === 'Pre-market') left = openMinute - t.minute;
    else return '';
    if (left <= 0) return '';
    return ' \u00b7 ' + Math.floor(left / 60) + 'h ' + pad(left % 60) + 'm';
  }

  function paint(t) {
    if (timeEl) timeEl.textContent = t.text + ' ET';
    if (cdEl) cdEl.textContent = countdownText(t);
  }

  function apply(data) {
    if (!data || !data.state) return;
    state = data.state;
    box.setAttribute('data-clock-session', state);
    if (typeof data.close_minute === 'number') closeMinute = data.close_minute;
    if (stateEl) stateEl.textContent = state;
    if (nextLabelEl && data.next_label) nextLabelEl.textContent = data.next_label;
    if (nextEl && data.next_time) nextEl.textContent = data.next_time + ' ET';
    if (dot) dot.classList.toggle('off', !data.is_open);
  }

  function refresh() {
    if (!url || !window.fetch) return;
    fetch(url, {
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
      credentials: 'same-origin'
    }).then(function (res) {
      return res.ok ? res.json() : null;
    }).then(function (data) {
      if (!data) return;
      apply(data);
      paint(etNow());
    }).catch(function () {});
  }

  var last = localState(etNow());
  setInterval(function () {
    var t = etNow();
    paint(t);
    var now = localState(t);
    if (now !== last) { last = now; refresh(); }
  }, 15000);

  document.addEventListener('visibilitychange', function () {
    if (document.hidden) return;
    last = localState(etNow());
    refresh();
  });
})();

/* ---------- 9. live updates -------------------------------------------------
   The page is rendered once.  Fills, open orders, pending signals, the activity
   feed and the topbar status pill would otherwise stay frozen until a manual
   reload, so poll /ui/live/ and raise a non-intrusive toast when the snapshot's
   fingerprint moves.  Nothing reloads itself: a half-typed form or an open
   modal must survive, so the toast offers a Reload button and the operator
   decides.  The poll pauses while the tab is hidden and gives up after two
   failed requests, leaving the page on manual refresh with a visible notice. */
(function () {
  var box = document.querySelector('[data-live-url]');
  if (!box || !window.fetch) return;
  var url = box.getAttribute('data-live-url');
  var interval = parseInt(box.getAttribute('data-live-interval'), 10) || 30000;
  var msgEl = box.querySelector('[data-live-msg]');
  var reloadBtn = box.querySelector('[data-live-reload]');
  var dismissBtn = box.querySelector('[data-live-dismiss]');
  var statusEl = document.querySelector('.topbar .status');
  var timer = null;
  var failures = 0;
  var paused = false;
  var seen = null;   /* fingerprint of the last snapshot we accepted */
  var snap = null;   /* that snapshot, for the diff wording */

  function show(text, tone) {
    if (!msgEl) return;
    msgEl.textContent = text;
    box.setAttribute('data-live-tone', tone || 'new');
    box.hidden = false;
  }

  function hide() { box.hidden = true; }

  function describe(prev, next) {
    if (next.last_fill && (!prev.last_fill || prev.last_fill.id !== next.last_fill.id)) {
      return 'New fill \u00b7 ' + next.last_fill.text;
    }
    if (next.activity && (!prev.activity || prev.activity.id !== next.activity.id)) {
      return 'New activity \u00b7 ' + next.activity.event;
    }
    if (prev.open_orders !== next.open_orders) {
      return 'Open orders ' + prev.open_orders + ' \u2192 ' + next.open_orders;
    }
    if (prev.pending_signals !== next.pending_signals) {
      return 'Pending signals ' + next.pending_signals;
    }
    return 'New trading activity';
  }

  function applyStatus(status) {
    if (!statusEl || !status || !status.label) return;
    statusEl.className = 'status status-' + (status.tone || 'ok');
    var label = statusEl.querySelector('[data-status-label]');
    if (label) label.textContent = status.label;
  }

  function start() {
    if (timer) return;
    timer = setInterval(poll, interval);
  }

  function stop(text) {
    paused = true;
    if (timer) { clearInterval(timer); timer = null; }
    if (text) show(text, 'paused');
  }

  function poll() {
    if (document.hidden) return;
    fetch(url, {
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
      credentials: 'same-origin'
    }).then(function (res) {
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return res.json();
    }).then(function (data) {
      if (!data || !data.fingerprint) throw new Error('bad payload');
      failures = 0;
      if (paused) { paused = false; hide(); start(); }
      applyStatus(data.status);
      if (seen === null) { seen = data.fingerprint; snap = data; return; }
      if (data.fingerprint === seen) return;
      show(describe(snap || data, data), 'new');
      seen = data.fingerprint;
      snap = data;
    }).catch(function () {
      failures += 1;
      if (failures >= 2) stop('Live updates paused \u2014 reload to refresh');
    });
  }

  if (reloadBtn) reloadBtn.addEventListener('click', function () { location.reload(); });
  if (dismissBtn) dismissBtn.addEventListener('click', hide);

  /* A hidden tab costs nothing: the interval keeps ticking but poll() returns
     before it touches the network.  Coming back asks once, immediately. */
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) return;
    poll();
  });

  poll();
  start();
})();
