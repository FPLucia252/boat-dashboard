/* Boat dashboard app - js/chart-tweaks.js: Barometer trend window button + chart end/marker dot sizing. Split from static/index.html (Dec 22, 2026). */
/* Barometer trend window button: cycles 3 h -> 24 h -> 48 h; the 3 h comment stays visible. */
(function () {
  function tileOf(btn) { return btn.closest ? btn.closest('.cctile') : null; }
  function paint(tile, win, b) {
    if (!tile) return;
    var btn = tile.querySelector('.bwbtn'); if (btn) btn.textContent = win + ' h';
    var old = tile.querySelector('.bwextra'); if (old) old.parentNode.removeChild(old);
    var row = tile.querySelector('.cctbig.bwval'); if (!row) return;
    var tr = row.querySelector('.bwtrend');
    if (!tr) { tr = document.createElement('span'); tr.className = 'ccttrend bwtrend'; row.appendChild(tr); }
    if (!tr.hasAttribute('data-bw3')) { tr.setAttribute('data-bw3', tr.textContent); tr.setAttribute('data-bw3c', tr.style.color || ''); }
    if (win === 3) { tr.textContent = tr.getAttribute('data-bw3') || ''; tr.style.color = tr.getAttribute('data-bw3c') || ''; tr.style.display = tr.textContent ? '' : 'none'; return; }
    var w = b && b.windows ? b.windows[String(win)] : null;
    if (w && w.covered && w.trend) {
      var c = (w.change_inhg === null || w.change_inhg === undefined || isNaN(Number(w.change_inhg))) ? null : Number(w.change_inhg);
      tr.style.color = c === null || w.trend === 'steady' ? '#5a6570' : (c > 0 ? 'var(--cc-sail)' : 'var(--cc-rust)');
      tr.style.display = '';
      tr.textContent = w.trend + (c !== null ? ' (' + (c > 0 ? '+' : '\u2212') + Math.abs(c).toFixed(2) + ' inHg in ' + win + ' h)' : '');
    } else if (!b) {
      tr.style.color = '#5a6570'; tr.textContent = win + ' h trend: loading';
    } else {
      tr.style.color = '#5a6570'; tr.textContent = win + ' h trend: history does not reach back that far';
    }
  }
  document.addEventListener('click', function (ev) {
    var t = ev.target;
    var btn = t && t.closest ? t.closest('.bwbtn') : null;
    if (!btn) return;
    ev.preventDefault(); ev.stopPropagation();
    var cur = window.__bwWin || 3;
    var win = cur === 3 ? 24 : (cur === 24 ? 48 : 3);
    window.__bwWin = win;
    var tile = tileOf(btn);
    if (typeof window.__boatRedraw === 'function') { window.__boatRedraw(); tile = tileOf(document.querySelector('.bwbtn')) || tile; }
    if (win === 3) { paint(tile, 3, null); return; }
    var emb = null;
    try { emb = JSON.parse(btn.getAttribute('data-bww') || 'null'); } catch (e) { emb = null; }
    if (emb && emb[String(win)]) { paint(tile, win, { windows: emb }); return; }
    paint(tile, win, null);
    fetch('/api/data', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (j) {
      if ((window.__bwWin || 3) !== win) return;
      var b = ((j && j.data) || {}).baro || {};
      paint(document.querySelector('.bwbtn') ? tileOf(document.querySelector('.bwbtn')) : tile, win, b);
    }).catch(function () {});
  }, true);
})();

  /* chart end/marker dots about 7 px on screen (circle radius scales with the viewBox otherwise). */
  (function () {
    var SEL = 'svg.ccwind circle:not(.wxdot), svg.ccenv circle, svg.tide circle, svg.pwchart circle';
    var busy = false;
    function fix() {
      busy = true;
      try {
        document.querySelectorAll(SEL).forEach(function (c) {
          if (c.closest('.leaflet-container')) return;
          var m = c.getScreenCTM(); if (!m) return;
          var sc = Math.sqrt(Math.abs(m.a * m.d - m.b * m.c)); if (!sc) return;
          var want = (3.5 / sc).toFixed(2);
          if (c.getAttribute('r') !== want) c.setAttribute('r', want);
        });
        document.querySelectorAll('svg.wchart circle.wxdot').forEach(function (c) {
          var m2 = c.getScreenCTM(); if (!m2) return;
          var sc2 = Math.sqrt(Math.abs(m2.a * m2.d - m2.b * m2.c)); if (!sc2) return;
          var want2 = (2.6 / sc2).toFixed(2);
          if (c.getAttribute('r') !== want2) c.setAttribute('r', want2);
        });
      } finally { setTimeout(function () { busy = false; }, 0); }
    }
    var t = null;
    function later() { if (busy) return; clearTimeout(t); t = setTimeout(fix, 60); }
    new MutationObserver(later).observe(document.body, { childList: true, subtree: true });
    window.addEventListener('resize', later);
    window.addEventListener('hashchange', later);
    later();
  })();

