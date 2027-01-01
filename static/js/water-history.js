/* Boat dashboard app - js/water-history.js: Watermaker run history.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Watermaker run History tab (read only, /api/wm/history) ---------- */
  var WMH = null, WMH_OPEN = {}, WMH_RETRY = null;
  function loadWmHistory() {
    if (WMH_RETRY) { clearTimeout(WMH_RETRY); WMH_RETRY = null; }
    fetch('/api/wm/history', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { WMH = j; renderHistory(); })
      .catch(function () {
        if (!WMH || !WMH.runs || !WMH.runs.length) {
          WMH = { runs: [], available: false, error: true };
          renderHistory();
        }
        WMH_RETRY = setTimeout(loadWmHistory, 5000);
      });
  }
  function hDur(m) {
    if (!num(m)) return '--';
    var h = Math.floor(m / 60), mm = Math.round(m % 60);
    return (h ? h + 'h ' : '') + mm + 'm';
  }
  function hDate(s) { var m = /^(\w{3}) (\w{3}) (\d+)/.exec(s || ''); return m ? m[1] + ' ' + m[2] + ' ' + m[3] : (s || '--'); }
  function hClock(s) { var m = /(\d+:\d+ [AP]M)/.exec(s || ''); return m ? m[1] : ''; }
  function renderHistory() {
    var el = $('wmhistbox'); if (!el) return;
    el.innerHTML = wmHistoryHtml();
  }
  function wmHistoryHtml() {
    if (!WMH) return card('Watermaker runs', I.drop, '<div class="note" style="padding:14px 0">Loading run history…</div>');
    if (WMH.error) return card('Watermaker runs', I.drop, '<div class="note" style="padding:14px 0">Could not load run history — retrying…</div>');
    var runs = WMH.runs || [];
    if (!runs.length) return card('Watermaker runs', I.drop, '<div class="note">No completed runs recorded.</div>');
    var h = '<div class="card wmhist"><div class="ch"><span class="ic">' + I.drop + '</span><h2>Watermaker runs</h2></div>' +
      '<div class="runhint">Tap a run for details</div><div class="wmh head"><span>Date</span><span>Made</span><span>Avg</span><span>Duration</span><span>Avg PPM</span><span></span></div>';
    runs.forEach(function (r, i) {
      var open = !!WMH_OPEN[i];
      h += '<button type="button" class="wmh row" data-wmh="' + i + '" aria-expanded="' + open + '">' +
        '<span class="d">' + esc(hDate(r.start_et)) + '<small>' + esc(hClock(r.start_et)) + '</small></span>' +
        '<span>' + (num(r.spectra_gal) ? Math.round(r.spectra_gal) + ' gal' : '--') + '</span>' +
        '<span>' + (num(r.spectra_gph) ? r.spectra_gph.toFixed(1) + ' gph' : '--') + '</span>' +
        '<span>' + hDur(r.minutes) + '</span>' +
        '<span>' + (num(r.ppm_avg) ? Math.round(r.ppm_avg) + ' ppm' : (num(r.ppm_end) ? Math.round(r.ppm_end) + ' ppm' : '--')) + '</span><span class="chev" aria-hidden="true">›</span></button>';
      h += '<div class="wmhstop">' + esc(r.stop_reason || '') + '</div>';
      if (open) {
        h += '<div class="wmhdet"><div class="kv"><span class="k">Start</span><span class="v">' + esc(r.start_et || '--') + '</span></div>' +
          '<div class="kv"><span class="k">Stop</span><span class="v">' + esc(r.end_et || '--') + '</span></div>' +
          (r.details || []).filter(function (x) { return !/^(Start|Stop|Stopped|Boost|Boost pressure|State)$/.test(x[0]); }).map(function (x) {
            // Filter line hidden when there is no reading; if only one end is missing, show the one value.
            if (x[0] === 'Filter') {
              var fv = String(x[1] || '').split(/\s+to\s+/).filter(function (v) { return v && !/^n\/?a/i.test(v.trim()); });
              if (!fv.length) return '';
              return '<div class="kv"><span class="k">Filter</span><span class="v">' + esc(fv.join(' to ')) + '</span></div>';
            }
            return '<div class="kv"><span class="k">' + esc(x[0]) + '</span><span class="v">' + esc(x[1]) + '</span></div>';
          }).join('') + '</div>';
      }
    });
    return h + '</div>';
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('button[data-wmh]') : null;
    if (!b) return;
    var i = b.dataset.wmh; WMH_OPEN[i] = !WMH_OPEN[i]; renderHistory();
  });
//# sourceURL=/js/water-history.js
