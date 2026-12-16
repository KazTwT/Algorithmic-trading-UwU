/* ============================================================================
   Instrument v12 — behaviour. No framework, no build step.

   Every interactive thing here is a real control: buttons are <button>, tabs
   are role=tab with aria-controls and roving tabindex, the chart is focusable
   and arrow-key navigable, and the halt dialog traps focus and inerts the page.
   ============================================================================ */
(function () {
  'use strict';

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  /* ---------- live region ---------- */
  var live = null;
  function announce(msg) {
    if (!live) {
      live = document.createElement('div');
      live.className = 'sr-only';
      live.setAttribute('role', 'status');
      live.setAttribute('aria-live', 'polite');
      document.body.appendChild(live);
    }
    live.textContent = '';
    setTimeout(function () { live.textContent = msg; }, 40);
  }

  /* ---------- theme ---------- */
  var THEME_KEY = 'instrument-theme';
  function applyTheme(t, persist) {
    document.documentElement.setAttribute('data-theme', t);
    if (persist !== false) {
      try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
    }
    $$('[data-theme-toggle]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(t === 'light'));
      b.setAttribute('aria-label', t === 'light' ? 'Switch to dark theme' : 'Switch to light theme');
    });
    document.dispatchEvent(new CustomEvent('themechange', { detail: { theme: t } }));
  }
  function initTheme() {
    /* ?theme= wins for one load and is NOT persisted, so a screenshot run that
       asks for light cannot turn the next page's dark shot light. */
    var q = new URLSearchParams(location.search).get('theme');
    var fromUrl = q === 'light' || q === 'dark';
    var t = fromUrl ? q : (document.documentElement.getAttribute('data-theme') || 'dark');
    applyTheme(t, !fromUrl);
    $$('[data-theme-toggle]').forEach(function (b) {
      b.addEventListener('click', function () {
        var next = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
        applyTheme(next);
        announce(next === 'light' ? 'Light theme on' : 'Dark theme on');
      });
    });
  }

  /* ---------- dev mode ---------- */
  var DEV_KEY = 'instrument-dev-mode';
  function devOn() {
    var q = new URLSearchParams(location.search).get('dev');
    if (q === '1') return true;
    if (q === '0') return false;
    try { return localStorage.getItem(DEV_KEY) === '1'; } catch (e) { return false; }
  }
  function initDev() {
    var on = devOn();
    document.body.classList.toggle('dev-mode-enabled', on);
    $$('[data-dev-toggle]').forEach(function (b) {
      b.setAttribute('aria-checked', String(on));
      b.addEventListener('click', function () {
        var next = !document.body.classList.contains('dev-mode-enabled');
        document.body.classList.toggle('dev-mode-enabled', next);
        try { localStorage.setItem(DEV_KEY, next ? '1' : '0'); } catch (e) {}
        $$('[data-dev-toggle]').forEach(function (x) { x.setAttribute('aria-checked', String(next)); });
        announce(next ? 'Developer mode on. Simulator is now visible.' : 'Developer mode off.');
      });
    });
  }

  /* ---------- equity chart ---------- */
  function EquityChart(el) {
    var pts = [];
    try { pts = JSON.parse(el.getAttribute('data-points') || '[]'); } catch (e) {}
    var dates = [];
    try { dates = JSON.parse(el.getAttribute('data-dates') || '[]'); } catch (e) {}
    if (pts.length < 2) return;

    var NS = 'http://www.w3.org/2000/svg';
    var W = 0, H = 0, PADL = 46, PADR = 8, PADT = 10, PADB = 22;
    var min = Math.min.apply(null, pts), max = Math.max.apply(null, pts);
    var span = max - min || 1;
    min -= span * 0.08; max += span * 0.08; span = max - min;

    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'chart');
    svg.setAttribute('role', 'img');
    svg.setAttribute('tabindex', '0');
    svg.setAttribute('aria-label',
      'Equity curve, ' + pts.length + ' points, from ' + (dates[0] || '') +
      ' to ' + (dates[dates.length - 1] || '') +
      '. Use left and right arrow keys to read values.');

    var gGrid = document.createElementNS(NS, 'g');
    var gLine = document.createElementNS(NS, 'path');
    var gArea = document.createElementNS(NS, 'path');
    var gCross = document.createElementNS(NS, 'line');
    var gKnob = document.createElementNS(NS, 'circle');
    var gY = document.createElementNS(NS, 'g');
    var gX = document.createElementNS(NS, 'g');
    gLine.setAttribute('class', 'line');
    gArea.setAttribute('class', 'area');
    gCross.setAttribute('class', 'cross');
    gKnob.setAttribute('class', 'knob');
    gKnob.setAttribute('r', '4.5');
    gCross.setAttribute('y1', PADT);
    gCross.setAttribute('y2', H - PADB);

    svg.appendChild(gGrid); svg.appendChild(gArea); svg.appendChild(gLine);
    svg.appendChild(gCross); svg.appendChild(gKnob);
    svg.appendChild(gY); svg.appendChild(gX);

    var tip = document.createElement('div');
    tip.className = 'tip';
    tip.setAttribute('aria-hidden', 'true');

    var wrap = document.createElement('div');
    wrap.style.position = 'relative';
    el.parentNode.insertBefore(wrap, el);
    wrap.appendChild(svg);
    wrap.appendChild(tip);
    if (el.parentNode) el.parentNode.removeChild(el);

    var gradId = 'eqg-' + Math.random().toString(36).slice(2, 8);
    var defs = document.createElementNS(NS, 'defs');
    var grad = document.createElementNS(NS, 'linearGradient');
    grad.setAttribute('id', gradId);
    grad.setAttribute('x1', '0'); grad.setAttribute('y1', '0');
    grad.setAttribute('x2', '0'); grad.setAttribute('y2', '1');
    var s1 = document.createElementNS(NS, 'stop');
    var s2 = document.createElementNS(NS, 'stop');
    s1.setAttribute('offset', '0%');
    s2.setAttribute('offset', '100%');
    grad.appendChild(s1); grad.appendChild(s2);
    defs.appendChild(grad);
    svg.insertBefore(defs, svg.firstChild);

    function xAt(i) { return PADL + (i / (pts.length - 1)) * (W - PADL - PADR); }
    function yAt(v) { return PADT + (1 - (v - min) / span) * (H - PADT - PADB); }

    function money(v) {
      if (v >= 1e6) return '$' + (v / 1e6).toFixed(2) + 'M';
      if (v >= 1e3) return '$' + Math.round(v / 1e3) + 'k';
      return '$' + Math.round(v);
    }

    function draw() {
      var r = svg.getBoundingClientRect();
      W = Math.max(240, Math.round(r.width));
      H = Math.max(120, Math.round(r.height));
      svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
      svg.setAttribute('preserveAspectRatio', 'none');

      var light = document.documentElement.getAttribute('data-theme') === 'light';
      s1.setAttribute('stop-color', light ? '#0B7A4B' : '#2FD98A');
      s1.setAttribute('stop-opacity', light ? '.10' : '.22');
      s2.setAttribute('stop-color', light ? '#0B7A4B' : '#2FD98A');
      s2.setAttribute('stop-opacity', '0');

      /* gridlines + y labels */
      while (gGrid.firstChild) gGrid.removeChild(gGrid.firstChild);
      while (gY.firstChild) gY.removeChild(gY.firstChild);
      for (var k = 0; k <= 3; k++) {
        var v = min + (span * k) / 3;
        var y = yAt(v);
        var ln = document.createElementNS(NS, 'line');
        ln.setAttribute('x1', PADL); ln.setAttribute('x2', W - PADR);
        ln.setAttribute('y1', y); ln.setAttribute('y2', y);
        ln.setAttribute('class', 'grid-l');
        gGrid.appendChild(ln);
        var tx = document.createElementNS(NS, 'text');
        tx.setAttribute('x', PADL - 8); tx.setAttribute('y', y + 4);
        tx.setAttribute('text-anchor', 'end');
        tx.setAttribute('class', 'ylab');
        tx.textContent = money(v);
        gY.appendChild(tx);
      }

      /* x labels — first, middle, last */
      while (gX.firstChild) gX.removeChild(gX.firstChild);
      [0, Math.floor((pts.length - 1) / 2), pts.length - 1].forEach(function (i, n) {
        var tx = document.createElementNS(NS, 'text');
        tx.setAttribute('x', xAt(i));
        tx.setAttribute('y', H - 5);
        tx.setAttribute('text-anchor', n === 0 ? 'start' : n === 2 ? 'end' : 'middle');
        tx.setAttribute('class', 'xlab');
        tx.textContent = dates[i] || '';
        gX.appendChild(tx);
      });

      /* line + area */
      var d = '';
      for (var i = 0; i < pts.length; i++) {
        d += (i ? 'L' : 'M') + xAt(i).toFixed(1) + ' ' + yAt(pts[i]).toFixed(1);
      }
      gLine.setAttribute('d', d);
      gArea.setAttribute('d', d + 'L' + xAt(pts.length - 1).toFixed(1) + ' ' + (H - PADB) +
        'L' + xAt(0).toFixed(1) + ' ' + (H - PADB) + 'Z');
      gArea.setAttribute('fill', 'url(#' + gradId + ')');
      gArea.setAttribute('stroke', 'none');

      gCross.setAttribute('y2', H - PADB);
      if (idx >= 0) moveTo(idx, false);
    }

    var idx = -1;
    function moveTo(i, showTip) {
      i = Math.max(0, Math.min(pts.length - 1, i));
      idx = i;
      var x = xAt(i), y = yAt(pts[i]);
      gCross.setAttribute('x1', x); gCross.setAttribute('x2', x);
      gKnob.setAttribute('cx', x); gKnob.setAttribute('cy', y);
      svg.classList.add('hovering');
      tip.classList.add('on');
      tip.innerHTML = '<span class="t">' + (dates[i] || '') + '</span><b>' +
        '$' + Math.round(pts[i]).toLocaleString('en-US') + '</b>';
      var tw = tip.offsetWidth || 90;
      var left = Math.max(tw / 2 + 2, Math.min(W - tw / 2 - 2, x));
      tip.style.left = left + 'px';
      tip.style.top = (y - 10) + 'px';
      if (showTip !== false) {
        announce((dates[i] || '') + ': $' + Math.round(pts[i]).toLocaleString('en-US'));
      }
    }
    function clear() {
      idx = -1;
      svg.classList.remove('hovering');
      tip.classList.remove('on');
    }

    svg.addEventListener('pointermove', function (e) {
      var r = svg.getBoundingClientRect();
      var rel = (e.clientX - r.left) / r.width * W;
      var i = Math.round((rel - PADL) / (W - PADL - PADR) * (pts.length - 1));
      moveTo(i, false);
    });
    svg.addEventListener('pointerleave', clear);
    svg.addEventListener('focus', function () { moveTo(idx < 0 ? pts.length - 1 : idx, false); });
    svg.addEventListener('blur', clear);
    svg.addEventListener('keydown', function (e) {
      var step = e.shiftKey ? 5 : 1;
      if (e.key === 'ArrowRight') { moveTo(idx + step); e.preventDefault(); }
      else if (e.key === 'ArrowLeft') { moveTo(idx - step); e.preventDefault(); }
      else if (e.key === 'Home') { moveTo(0); e.preventDefault(); }
      else if (e.key === 'End') { moveTo(pts.length - 1); e.preventDefault(); }
      else if (e.key === 'Escape') { clear(); svg.blur(); }
    });

    var ro = null;
    if (window.ResizeObserver) {
      ro = new ResizeObserver(function () { draw(); });
      ro.observe(svg);
    } else {
      window.addEventListener('resize', draw);
    }
    document.addEventListener('themechange', draw);
    draw();
  }

  /* ---------- tabs ---------- */
  function initTabs() {
    $$('[data-tabs]').forEach(function (group) {
      var tabs = $$('[data-tab]', group);
      if (!tabs.length) return;
      var list = tabs[0].parentNode;
      list.setAttribute('role', 'tablist');

      function select(tab, focus) {
        tabs.forEach(function (t) {
          var on = t === tab;
          t.setAttribute('aria-selected', String(on));
          t.setAttribute('tabindex', on ? '0' : '-1');
          t.classList.toggle('on', on);
          var pane = document.getElementById(t.getAttribute('aria-controls'));
          if (pane) pane.hidden = !on;
        });
        if (focus) tab.focus();
      }

      tabs.forEach(function (t, i) {
        t.setAttribute('role', 'tab');
        t.setAttribute('aria-selected', String(t.classList.contains('on')));
        t.setAttribute('tabindex', t.classList.contains('on') ? '0' : '-1');
        var pane = document.getElementById(t.getAttribute('aria-controls'));
        if (pane) {
          pane.setAttribute('role', 'tabpanel');
          pane.setAttribute('tabindex', '0');
          pane.hidden = !t.classList.contains('on');
        }
        t.addEventListener('click', function () { select(t, false); });
        t.addEventListener('keydown', function (e) {
          var n = null;
          if (e.key === 'ArrowRight') n = (i + 1) % tabs.length;
          else if (e.key === 'ArrowLeft') n = (i - 1 + tabs.length) % tabs.length;
          else if (e.key === 'Home') n = 0;
          else if (e.key === 'End') n = tabs.length - 1;
          if (n !== null) { e.preventDefault(); select(tabs[n], true); }
        });
      });
    });
  }

  /* ---------- exclusion reason tooltips ---------- */
  function initWhy() {
    var tip = document.createElement('div');
    tip.className = 'why-tip';
    tip.setAttribute('role', 'tooltip');
    tip.id = 'why-tip';
    document.body.appendChild(tip);
    var owner = null;

    function show(el) {
      owner = el;
      tip.innerHTML = '<b>Excluded</b>' + (el.getAttribute('data-why') || '');
      tip.classList.add('on');
      el.setAttribute('aria-describedby', 'why-tip');
      var r = el.getBoundingClientRect();
      var tw = tip.offsetWidth, th = tip.offsetHeight;
      var left = Math.min(window.innerWidth - tw - 10, Math.max(10, r.left + r.width / 2 - tw / 2));
      var top = r.top - th - 8;
      if (top < 10) top = r.bottom + 8;
      tip.style.left = left + 'px';
      tip.style.top = top + 'px';
    }
    function hide() {
      if (owner) owner.removeAttribute('aria-describedby');
      owner = null;
      tip.classList.remove('on');
    }

    $$('[data-why]').forEach(function (el) {
      el.addEventListener('mouseenter', function () { show(el); });
      el.addEventListener('mouseleave', hide);
      el.addEventListener('focus', function () { show(el); });
      el.addEventListener('blur', hide);
      el.addEventListener('click', function (e) {
        e.preventDefault();
        if (owner === el) hide(); else show(el);
      });
      el.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') { hide(); el.blur(); }
      });
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') hide(); });
    window.addEventListener('scroll', hide, true);
  }

  /* ---------- details menus ---------- */
  function initMenus() {
    var all = $$('details[data-menu]');
    all.forEach(function (d) {
      d.addEventListener('toggle', function () {
        if (!d.open) return;
        all.forEach(function (o) { if (o !== d) o.open = false; });
      });
    });
    document.addEventListener('click', function (e) {
      all.forEach(function (d) {
        if (d.open && !d.contains(e.target)) d.open = false;
      });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      all.forEach(function (d) {
        if (d.open) {
          d.open = false;
          var s = d.querySelector('summary');
          if (s) s.focus();
        }
      });
    });
  }

  /* ---------- switches ---------- */
  function initSwitches() {
    $$('[data-switch]').forEach(function (b) {
      b.setAttribute('role', 'switch');
      if (!b.hasAttribute('aria-checked')) b.setAttribute('aria-checked', 'false');
      b.setAttribute('tabindex', '0');
      function flip() {
        var next = b.getAttribute('aria-checked') !== 'true';
        b.setAttribute('aria-checked', String(next));
        var label = b.getAttribute('data-switch') || 'Setting';
        announce(label + (next ? ' on' : ' off'));
      }
      b.addEventListener('click', flip);
      b.addEventListener('keydown', function (e) {
        if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); flip(); }
      });
    });
  }

  /* ---------- halt dialog ---------- */
  function initHalt() {
    var modal = $('#halt-modal');
    if (!modal) return;
    var sheet = $('.sheet', modal);
    var shell = $('.shell');
    var opener = null;

    function open() {
      opener = document.activeElement;
      modal.classList.add('on');
      modal.setAttribute('aria-hidden', 'false');
      if (shell) shell.setAttribute('inert', '');
      var first = $('[data-halt-cancel]', modal);
      if (first) first.focus();
      announce('Halt confirmation dialog opened.');
    }
    function close() {
      modal.classList.remove('on');
      modal.setAttribute('aria-hidden', 'true');
      if (shell) shell.removeAttribute('inert');
      if (opener && opener.focus) opener.focus();
      announce('Halt cancelled. Trading continues.');
    }

    $$('[data-halt-open]').forEach(function (b) { b.addEventListener('click', open); });
    $$('[data-halt-cancel]', modal).forEach(function (b) { b.addEventListener('click', close); });
    var confirm = $('[data-halt-confirm]', modal);
    if (confirm) {
      confirm.addEventListener('click', function () {
        close();
        announce('Halt requested. All positions will be flattened at the next open.');
      });
    }
    modal.addEventListener('click', function (e) { if (e.target === modal) close(); });

    modal.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); return; }
      if (e.key !== 'Tab') return;
      var f = $$('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])', modal)
        .filter(function (x) { return !x.disabled && x.offsetParent !== null; });
      if (!f.length) return;
      var first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
  }

  /* ---------- table filter ---------- */
  function initFilters() {
    $$('[data-filter]').forEach(function (input) {
      var target = document.getElementById(input.getAttribute('data-filter'));
      if (!target) return;
      var rows = $$('tbody tr', target);
      var count = document.getElementById(input.getAttribute('data-filter-count'));
      input.addEventListener('input', function () {
        var q = input.value.trim().toLowerCase();
        var shown = 0;
        rows.forEach(function (r) {
          var hit = !q || r.textContent.toLowerCase().indexOf(q) !== -1;
          r.hidden = !hit;
          if (hit) shown++;
        });
        if (count) count.textContent = shown + ' of ' + rows.length;
        announce(shown + ' of ' + rows.length + ' rows shown.');
      });
    });

    $$('[data-seg]').forEach(function (group) {
      var btns = $$('button', group);
      btns.forEach(function (b) {
        b.setAttribute('aria-pressed', String(b.classList.contains('on')));
        b.addEventListener('click', function () {
          btns.forEach(function (o) {
            var on = o === b;
            o.classList.toggle('on', on);
            o.setAttribute('aria-pressed', String(on));
          });
          var msg = b.getAttribute('data-seg-msg');
          if (msg) announce(msg);
        });
      });
    });
  }

  /* ---------- boot ---------- */
  function boot() {
    initTheme();
    initDev();
    initTabs();
    initWhy();
    initMenus();
    initSwitches();
    initHalt();
    initFilters();
    $$('.chart[data-points]').forEach(EquityChart);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
