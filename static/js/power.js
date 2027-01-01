/* Boat dashboard app - js/power.js: Power page: house battery, projection, solar ranges, start batteries.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Power page: conditions-card style house battery, projection, solar ranges, start batteries ---------- */
  var PWR = null, SOLAR_RANGE = 'today';
  function loadPower() {
    fetch('/api/power', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { PWR = j; if (DATA) render(DATA); }).catch(function () {});
  }
  // Boat time zone through Intl: right in EDT after March, not a fixed -5 h.
  var ET_TZ = 'America/Nassau', ET_FMT = null, ET_OFFC = {};
  function etOffset(ts) {
    if (!ET_OFFC) ET_OFFC = {};  // applyNight runs before this var is initialised  // seconds to add to UTC to get boat wall-clock time at ts
    var k = Math.floor(ts / 900);
    if (ET_OFFC[k] !== undefined) return ET_OFFC[k];
    var o = -5 * 3600;
    try {
      if (!ET_FMT) ET_FMT = new Intl.DateTimeFormat('en-US', { timeZone: ET_TZ, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' });
      var p = {}, t = k * 900;
      ET_FMT.formatToParts(new Date(t * 1000)).forEach(function (x) { p[x.type] = x.value; });
      o = Math.round((Date.UTC(+p.year, +p.month - 1, +p.day, (+p.hour) % 24, +p.minute, +p.second) / 1000 - t) / 60) * 60;
    } catch (e) {}
    return (ET_OFFC[k] = o);
  }
  var ET_OFF = etOffset(Date.now() / 1000);  // current offset (legacy name); the helpers below use etOffset(ts)
  function etDate(ts) { return new Date((ts + etOffset(ts)) * 1000); }
  function etHM(ts) { var d = etDate(ts), h = d.getUTCHours(), m = d.getUTCMinutes(); return (h % 12 || 12) + ':' + (m < 10 ? '0' : '') + m + ' ' + (h < 12 ? 'AM' : 'PM'); }
  function etDay(ts) { var d = etDate(ts); return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getUTCDay()]; }
  function etMidnight(ts) { var w = Math.floor((ts + etOffset(ts)) / 86400) * 86400; return w - etOffset(w - etOffset(ts)); }
  function ah(v) { return num(v) ? Math.round(v) + ' Ah' : '--'; }

  // tap Day or Night for details; keep the open panel across auto-refresh redraws.
  var DN_OPEN = null;
  var DN_INFO_OPEN = null;  // method explanations live behind the detail view's circled-i button
  var DN_VOLTS = 13.1;  // fixed conversion voltage; solar history itself integrates measured battery voltage
  function dnTile(key, label, value, hours, windowText) {
    var open = DN_OPEN === key;
    return '<button type="button" class="dncol dntoggle' + (open ? ' open' : '') + '" data-dntile="' + key + '" aria-expanded="' + (open ? 'true' : 'false') + '"' +
      (open ? ' aria-controls="dndetail"' : '') + '><span class="dnh">' + label + '</span>' +
      '<span class="dnbig">' + dnAmp(value, hours) + dnAh(value) + '</span>' +
      '<span class="dnfoot"><span class="note">' + windowText + '</span><span class="dnchev" aria-hidden="true">' + (open ? '&#9652;' : '&#9662;') + '</span></span></button>';
  }
  function dnDetails(dn, key) {
    var dy = dn.day || {}, nt = dn.night || {}, isDay = key === 'day';
    var x = isDay ? dy : nt, hours = isDay ? 15 : 9;
    var dc = num(dy.cons_ah) ? dy.cons_ah : dy.net_ah;
    var nc = num(nt.cons_ah) ? nt.cons_ah : nt.ah;
    var c = isDay ? dc : nc;
    function ok(v) { return num(v) && isFinite(v); }
    function energy(v) { return ok(v) ? (v * DN_VOLTS / 1000).toFixed(2) : '--'; }
    function pair(v) { return ok(v) ? energy(v) + ' kWh (' + ah(v) + ')' : '--'; }
    function range(lo, hi) {
      return ok(lo) && ok(hi) ? '<span class="dnnw">' + Math.round(lo) + '–' + Math.round(hi) + ' Ah</span> <span class="dnnw">(' + energy(lo) + '–' + energy(hi) + ' kWh)</span>' : '--';
    }
    function date(v, add) {
      if (!v) return '--';
      var a = String(v).slice(0, 10).split('-');
      if (a.length !== 3) return esc(v);
      var d = new Date(Date.UTC(+a[0], +a[1] - 1, +a[2] + (add || 0)));
      return ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][d.getUTCMonth()] + ' ' + d.getUTCDate();
    }
    function row(label, value, extra) {
      return '<div class="dndrow"><div class="dndlabel">' + label + '</div><div class="dndvalue">' + value + '</div>' +
        (extra ? '<div class="dndextra">' + extra + '</div>' : '') + '</div>';
    }
    var dates = (isDay ? dy.days : nt.nights) || [];
    var n = num(x.n) ? x.n : dates.length;
    var h = '<div class="dndetail" id="dndetail" role="region" aria-label="' + (isDay ? 'Day' : 'Night') + ' consumption details">' +
      '<div class="dndtitle"><span>' + (isDay ? 'Day details · 7 AM – 10 PM (15 h)' : 'Night details · 10 PM – 7 AM (9 h)') + '</span>' +
      '<button type="button" class="infobtn dndinfobtn" data-dninfo="' + key + '" aria-label="About ' + (isDay ? 'day' : 'night') + ' consumption details" aria-expanded="' + (DN_INFO_OPEN === key ? 'true' : 'false') + '" aria-controls="dndinfo">i</button></div><!--dninfo-->';
    var info = '';
    h += row('Total consumption', '<strong>' + energy(c) + ' kWh</strong>' + (ok(c) ? ' (' + ah(c) + ')' : ''),
      ok(c) ? 'Average ' + Math.round(c * DN_VOLTS / hours) + ' W / ' + (c / hours).toFixed(1) + ' A' : '');
    if (isDay) {
      h += row('Solar offset', pair(dy.solar_ah));
      h += row(ok(dy.net_ah) && dy.net_ah < 0 ? 'Net battery change' : 'Net battery drain', pair(dy.net_ah),
        'Range (lowest to highest): ' + range(dy.lo, dy.hi));
      info += row('Sample basis', 'Median of ' + n + (n === 1 ? ' completed day' : ' completed days'),
        (dates.length ? 'Included: ' + dates.map(function (v) { return '<span class="dnnw">' + date(v) + '</span>'; }).join(', ') + '<br>' : '') +
        'Last 16 days. Excludes days with AC charging or a watermaker run between 7 AM and 10 PM, incomplete days, and days with no recorded load or over 1.5 times the median load.');
      info += '<div class="dndnote">Net drain is house-load meter Ah minus solar Ah, calculated for each day before taking the median. Total consumption, solar and net drain are separate medians, so they may not add up exactly.</div>';
    } else {
      h += row('Range (lowest to highest)', range(nt.lo, nt.hi));
      var lastDate = dates.length ? dates[dates.length - 1] : null;
      var ln = nt.last_night;
      h += row('Last quiet night' + (lastDate ? ' · ' + date(lastDate) + ' – ' + date(lastDate, 1) : ''),
        ok(nt.last_night_ah) ? ah(nt.last_night_ah) + ' (' + energy(nt.last_night_ah) + ' kWh, ' +
          (ln && ok(ln[0]) && ok(ln[1]) ? Math.round(ln[0]) + '% → ' + Math.round(ln[1]) + '% SOC' : 'SOC unavailable') + ')' : '--');
      info += row('Sample basis', 'Median of ' + n + (n === 1 ? ' quiet night' : ' quiet nights'),
        (dates.length ? 'Nights starting ' + date(dates[0]) + ' – ' + date(dates[dates.length - 1]) + '<br>' : '') +
        'Last 16 days. Excludes incomplete nights and nights with 5 minutes or more of AC charging or engine alternator charging.');
    }
    if (ok(dc) && ok(nc)) {
      h += '<div class="dndtotal">24 h total: ~' + ((dc + nc) * DN_VOLTS / 1000).toFixed(1) + ' kWh consumed' +
        (ok(dy.solar_ah) ? ' (~' + ((dc + nc - dy.solar_ah) * DN_VOLTS / 1000).toFixed(1) + ' kWh net after solar)' : '') + '</div>';
    }
    info += '<div class="dndnote">Estimated energy and power use a fixed 13.1 V (kWh = Ah × 13.1 ÷ 1,000).</div>';
    info += '<div class="dndnote">The per-load breakdown values are estimates.</div>';
    h = h.replace('<!--dninfo-->', '<div class="dndinfo" id="dndinfo"' + (DN_INFO_OPEN === key ? '' : ' hidden') + '>' + info + '</div>');
    h += pwrBdHtml(key);
    h += '</div>';
    return h;
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('button[data-dntile]') : null;
    if (!b) return;
    e.preventDefault();
    var k = b.getAttribute('data-dntile');
    DN_OPEN = DN_OPEN === k ? null : k;
    DN_INFO_OPEN = null;
    if (DN_OPEN) pwrBdLoad(false);
    if (typeof window.__boatRedraw === 'function') window.__boatRedraw();
    var nb = document.querySelector('button[data-dntile="' + k + '"]');
    if (nb && nb.focus) { try { nb.focus({ preventScroll: true }); } catch (x) { nb.focus(); } }
  });

  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('button[data-dninfo]') : null;
    if (!b) return;
    e.preventDefault();
    e.stopPropagation();
    var k = b.getAttribute('data-dninfo');
    DN_INFO_OPEN = DN_INFO_OPEN === k ? null : k;
    var panel = document.getElementById('dndinfo');
    if (panel) panel.hidden = DN_INFO_OPEN !== k;
    b.setAttribute('aria-expanded', DN_INFO_OPEN === k ? 'true' : 'false');
  });

  /* Per-load breakdown for the open Day/Night detail. Fetched only when a tile is opened. */
  var PWR_BD = null, PWR_BD_BUSY = false, PWR_BD_ERR = '', PWR_BD_AT = 0;
  var PWR_BD_COLORS = {
    fridge: '#5aa7c4', main_freezer: '#1b4a62', chest_freezer: '#2d8a5e', starlink: '#2a7a8a',
    watermaker: '#b5532f', induction: '#c4a05a', oven: '#c47a3a', water_heater: '#8a5a3a', everything_else: '#9aa3a8'
  };
  var PWR_BD_NIGHT = {
    fridge: '#d9825a', main_freezer: '#e9a08c', chest_freezer: '#c46a4a', starlink: '#d9705a',
    watermaker: '#ff6a4d', induction: '#c98a5a', oven: '#e0a070', water_heater: '#b5624a', everything_else: '#a86a5a'
  };
  function pwrBdLoad(force) {
    if (PWR_BD_BUSY) return;
    if (!force && PWR_BD && Date.now() - PWR_BD_AT < 60000) return;
    PWR_BD_BUSY = true; PWR_BD_ERR = '';
    fetch('/api/power/breakdown', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) {
        if (j && j.loading && !(j.day && j.day.slices)) {
          PWR_BD_ERR = '';
          if (DN_OPEN) setTimeout(function () { pwrBdLoad(true); }, 1000);
          return;
        }
        PWR_BD = j; PWR_BD_AT = Date.now(); PWR_BD_ERR = (j && j.ok === false) ? 'Breakdown unavailable' : '';
      })
      .catch(function () {
        if (PWR_BD && PWR_BD.day) return;
        PWR_BD_ERR = 'Breakdown unavailable';
      })
      .then(function () {
        PWR_BD_BUSY = false;
        if (DN_OPEN && typeof window.__boatRedraw === 'function') window.__boatRedraw();
      });
  }
  function pwrBdColor(key) {
    var night = document.documentElement.classList.contains('night');
    return (night ? PWR_BD_NIGHT : PWR_BD_COLORS)[key] || (night ? '#a86a5a' : '#9aa3a8');
  }
  function pwrBdDonut(part) {
    var slices = (part && part.slices) || [];
    var total = num(part && part.total_ah) ? Number(part.total_ah) : 0;
    var cx = 92, cy = 92, r = 78, ir = 48;
    var sum = slices.reduce(function (t, s) { return t + Math.max(0, Number(s.ah) || 0); }, 0) || 1;
    var a0 = -Math.PI / 2, paths = '';
    slices.forEach(function (s) {
      var frac = Math.max(0, Number(s.ah) || 0) / sum;
      if (frac <= 0) return;
      var a1 = a0 + frac * Math.PI * 2;
      var large = frac > 0.5 ? 1 : 0;
      var x0 = cx + r * Math.cos(a0), y0 = cy + r * Math.sin(a0);
      var x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
      var ix0 = cx + ir * Math.cos(a0), iy0 = cy + ir * Math.sin(a0);
      var ix1 = cx + ir * Math.cos(a1), iy1 = cy + ir * Math.sin(a1);
      if (frac > 0.999) {
        paths += '<circle cx="' + cx + '" cy="' + cy + '" r="' + ((r + ir) / 2) + '" fill="none" stroke="' + pwrBdColor(s.key) + '" stroke-width="' + (r - ir) + '"/>';
      } else {
        paths += '<path d="M' + x0.toFixed(2) + ' ' + y0.toFixed(2) + ' A' + r + ' ' + r + ' 0 ' + large + ' 1 ' + x1.toFixed(2) + ' ' + y1.toFixed(2) +
          ' L' + ix1.toFixed(2) + ' ' + iy1.toFixed(2) + ' A' + ir + ' ' + ir + ' 0 ' + large + ' 0 ' + ix0.toFixed(2) + ' ' + iy0.toFixed(2) + ' Z" fill="' + pwrBdColor(s.key) + '"/>';
      }
      a0 = a1;
    });
    var mid = total ? Math.round(total) : '--';
    return '<svg class="pwrbddnut" viewBox="0 0 184 184" role="img" aria-label="Consumption breakdown, ' + mid + ' amp hours">' +
      paths + '<text x="92" y="88" text-anchor="middle" class="pwrbdmid">' + mid + '</text>' +
      '<text x="92" y="108" text-anchor="middle" class="pwrbdmidu">Ah</text></svg>';
  }
  function pwrBdHtml(key) {
    if (!PWR_BD && !PWR_BD_ERR) return '<div class="pwrbd"><div class="dndnote">Loading load breakdown…</div></div>';
    if (PWR_BD_ERR && !PWR_BD) return '<div class="pwrbd"><div class="dndnote">' + esc(PWR_BD_ERR) + '</div></div>';
    var part = PWR_BD[key] || {};
    var slices = part.slices || [];
    var h = '<div class="pwrbd">';
    h += '<div class="pwrbdperiod">' + esc(PWR_BD.period_label || 'Since the last generator charge') + '</div>';
    h += '<div class="pwrbdwin">' + (key === 'day' ? 'Day' : 'Night') + ' · ' + esc(part.window || '') + '</div>';
    h += '<div class="pwrbdrow"><div class="pwrbddnutwrap">' + pwrBdDonut(part) + '</div><div class="pwrbdlist">';
    slices.forEach(function (s) {
      h += '<div class="pwrbditem"><span class="pwrbdsw" style="background:' + pwrBdColor(s.key) + '"></span>' +
        '<span class="pwrbdname">' + esc(s.name) + '</span>' +
        '<span class="pwrbdah">' + (num(s.ah) ? Math.round(s.ah) + ' Ah' : '0 Ah') + '</span>' +
        '<span class="pwrbdpct">' + (num(s.pct) ? s.pct : 0) + '%</span></div>';
    });
    h += '<div class="pwrbditem pwrbdtot"><span class="pwrbdsw"></span><span class="pwrbdname">Total measured</span>' +
      '<span class="pwrbdah">' + (num(part.total_ah) ? Math.round(part.total_ah) + ' Ah' : '--') + '</span><span class="pwrbdpct">100%</span></div>';
    h += '</div></div>';
    if (PWR_BD.water_heater) {
      var wh = PWR_BD.water_heater;
      h += '<div class="pwrbdwh">Water heater on the last generator run: ' + esc(wh.start_et || '') +
        (wh.end_et ? ' – ' + esc(wh.end_et) : '') +
        (num(wh.minutes) ? ', ' + Math.round(wh.minutes) + ' min' : '') +
        (num(wh.kwh) ? ', ' + Number(wh.kwh).toFixed(2) + ' kWh' : '') + '.</div>';
    }
    if (PWR_BD.notes && PWR_BD.notes.length) h += '<div class="dndnote">' + PWR_BD.notes.map(esc).join(' ') + '</div>';
    h += '</div>';
    return h;
  }

  // battery chart history toggle, "Last 4 Days" (the chart as before) or "Last 30 Days".
  // The 30-day history is fetched lazily from /api/power/soc30 only while that view is selected.
  var BATT_HIST_VIEW = 'span', BATT_H30 = null, BATT_H30_AT = 0, BATT_H30_BUSY = false, BATT_H30_TIMER = null, BATT_H30_ERR = false;
  function battHistToggle() {
    var opts = [['span', 'Last 4 Days'], ['d30', 'Last 30 Days']];
    return '<div class="seg batthistseg" role="group" aria-label="Battery history span">' + opts.map(function (o) {
      var sel = BATT_HIST_VIEW === o[0];
      return '<button type="button" data-batthist="' + o[0] + '"' + (sel ? ' class="sel" aria-pressed="true"' : ' aria-pressed="false"') + '>' + o[1] + '</button>';
    }).join('') + '</div>';
  }
  function battHistLoad30(force) {
    if (BATT_H30_BUSY) return;
    if (!force && BATT_H30 && Date.now() - BATT_H30_AT < 300000) return;
    BATT_H30_BUSY = true;
    fetch('/api/power/soc30', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) {
        BATT_H30_BUSY = false;
        if (j && j.points) { BATT_H30 = j; BATT_H30_AT = Date.now(); BATT_H30_ERR = false; }
        else if (j && j.loading) {
          if (BATT_H30_TIMER) clearTimeout(BATT_H30_TIMER);
          BATT_H30_TIMER = setTimeout(function () { BATT_H30_TIMER = null; if (BATT_HIST_VIEW === 'd30') battHistLoad30(true); }, 3000);
          return;
        } else { BATT_H30_ERR = !BATT_H30; }
        if (BATT_HIST_VIEW === 'd30' && DATA && typeof window.__boatRedraw === 'function') window.__boatRedraw();
      }).catch(function () {
        BATT_H30_BUSY = false;
        if (!BATT_H30) BATT_H30_ERR = true;
        if (BATT_H30_TIMER) clearTimeout(BATT_H30_TIMER);
        BATT_H30_TIMER = setTimeout(function () { BATT_H30_TIMER = null; if (BATT_HIST_VIEW === 'd30') battHistLoad30(true); }, 15000);
        if (BATT_HIST_VIEW === 'd30' && DATA && typeof window.__boatRedraw === 'function') window.__boatRedraw();
      });
  }
  function battHistMD(ts) {
    var d = etDate(ts);
    return ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getUTCMonth()] + ' ' + d.getUTCDate();
  }
  function battHist30Chart(S) {
    var W = 340, H = 150, L = 26, R = 330, T = 14, B = 134;
    var s1 = S.end, s0 = S.start;
    function X(t) { return L + (R - L) * (t - s0) / (s1 - s0); }
    function Y(v) { return B - (B - T) * Math.max(0, Math.min(100, v)) / 100; }
    var out = '<svg class="pwchart batthist30" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Battery charge over the past 30 days">';
    [25, 50, 75, 100].forEach(function (g) {
      out += '<line x1="' + L + '" x2="' + R + '" y1="' + Y(g) + '" y2="' + Y(g) + '" stroke="var(--cc-grid)"/>';
      out += '<text x="' + (L - 4) + '" y="' + (Y(g) + 3) + '" text-anchor="end" class="cct ccax">' + g + '%</text>';
    });
    // sparse dated labels every 7 days, counting back from today's midnight
    var today0 = etMidnight(s1);
    for (var k = 0; k < 6; k++) {
      var t = today0 - 7 * k * 86400;
      t = etMidnight(t + 3600);  // land on local midnight across any offset change
      if (t < s0 + 6 * 3600 || t > s1 - 6 * 3600) continue;
      out += '<line x1="' + X(t).toFixed(1) + '" x2="' + X(t).toFixed(1) + '" y1="' + T + '" y2="' + B + '" stroke="var(--cc-spine)" stroke-dasharray="2 3"/>';
      out += '<text x="' + X(t).toFixed(1) + '" y="' + (B + 11) + '" text-anchor="middle" class="cct ccax">' + battHistMD(t + 12 * 3600) + '</text>';
    }
    // split into segments at gaps (null entries) so missing data stays a gap
    var segs = [], cur = [];
    (S.points || []).forEach(function (p) {
      if (!p) { if (cur.length) segs.push(cur); cur = []; return; }
      if (p[0] >= s0 - 60) cur.push(p);
    });
    if (cur.length) segs.push(cur);
    segs.forEach(function (sg) {
      if (sg.length === 1) { out += '<circle cx="' + X(sg[0][0]).toFixed(1) + '" cy="' + Y(sg[0][1]).toFixed(1) + '" r="1.6" fill="var(--cc-navy)"/>'; return; }
      var line = sg.map(function (p) { return X(p[0]).toFixed(1) + ',' + Y(p[1]).toFixed(1); }).join(' ');
      out += '<polyline points="' + line + '" fill="none" stroke="var(--cc-navy)" stroke-width="1.3" stroke-linejoin="round"/>';
    });
    var all = [];
    segs.forEach(function (sg) { all = all.concat(sg); });
    if (all.length) {
      var hi = S.max || all[0], lo = S.min || all[0];
      var hx = X(hi[0]), hy = Y(hi[1]);
      out += '<circle cx="' + hx.toFixed(1) + '" cy="' + hy.toFixed(1) + '" r="3" fill="var(--card-solid)" stroke="var(--cc-navy)" stroke-width="1"/>';
      // keep the peak label clear of the marker and of the left edge of the plot
      var htx = hx + 6, hty = hy < T + 10 ? hy + 13 : hy + 1, hanchor = 'start';
      if (hx > R - 30) { htx = hx - 6; hanchor = 'end'; }
      if (hi[1] < 99.5) out += '<text x="' + htx.toFixed(1) + '" y="' + hty.toFixed(1) + '" text-anchor="' + hanchor + '" class="cct ccb" fill="var(--cc-navy)">' + Math.round(hi[1]) + '%</text>';  // a 100% peak sits on the top gridline, where a label would collide
      var lx = X(lo[0]), ly = Y(lo[1]);
      out += '<circle cx="' + lx.toFixed(1) + '" cy="' + ly.toFixed(1) + '" r="2.8" fill="var(--cc-navy)"/>';
      out += '<text x="' + Math.min(Math.max(lx, L + 10), R - 10).toFixed(1) + '" y="' + Math.min(ly + 12, B - 1).toFixed(1) + '" text-anchor="middle" class="cct ccb" fill="var(--cc-navy)">' + Math.round(lo[1]) + '%</text>';
      var lp = all[all.length - 1];
      out += '<circle cx="' + X(lp[0]).toFixed(1) + '" cy="' + Y(lp[1]).toFixed(1) + '" r="3.6" fill="var(--cc-navy)"/>';
    }
    out += '</svg>';
    if (S.first && S.first - s0 > 86400) out += '<div class="note pwfoot">Recorded history starts ' + esc(battHistMD(S.first)) + '.</div>';
    return out;
  }
  function battHist30Body() {
    if (BATT_H30) return battHist30Chart(BATT_H30);
    return '<div class="note" style="padding:14px 0">' + (BATT_H30_ERR ? 'Battery history unavailable, retrying…' : 'Loading 30-day battery history…') + '</div>';
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('button[data-batthist]') : null;
    if (!b) return;
    var v = b.getAttribute('data-batthist');
    if (v !== 'span' && v !== 'd30') return;
    BATT_HIST_VIEW = v;
    if (v === 'd30') battHistLoad30(false);
    if (typeof window.__boatRedraw === 'function') window.__boatRedraw();
    var nb = document.querySelector('button[data-batthist="' + v + '"]');
    if (nb && nb.focus) { try { nb.focus({ preventScroll: true }); } catch (x) { nb.focus(); } }
  });

  function powerHouseCard(d) {
    var soc = d.soc || {}, a = d.current || {}, v = d.voltage || {};
    var st = a.state ? a.state.charAt(0).toUpperCase() + a.state.slice(1) : '';
    var P = PWR, pr = P && P.projection, dn = P && P.day_night;
    // SOC/current tiles, control band and the tan next-charge note moved to powerTop(); voltage and status text dropped from the top.
    var body = '';
    if (BATT_HIST_VIEW === 'd30') { battHistLoad30(false); body += battHist30Body(); }
    else if (P) body += socProjChart(P); else body += '<div class="note" style="padding:14px 0">Loading battery history…</div>';
    // Day and Night tiles moved directly below the chart.
    if (dn) {
      var dy = dn.day || {}, nt = dn.night || {};
      body += '<div class="dncols">' +
        dnTile('day', 'Average day consumption', num(dy.cons_ah) ? dy.cons_ah : dy.net_ah, 15, '7 AM to 10 PM') +  // fixed 7 AM-10 PM window
        dnTile('night', 'Average night consumption', num(nt.cons_ah) ? nt.cons_ah : nt.ah, 9, '10 PM to 7 AM') +
        '</div>' + (DN_OPEN ? dnDetails(dn, DN_OPEN) : '');
    }
    body += asof([['Charge', soc], ['Current', a], ['Voltage', v]]);
    var html = card('Power · Battery', I.battery, body, null, 'pwcard pwhouse');
    return html.replace('<h2>Power · Battery</h2>', '<h2>Power · Battery</h2>' + battHistToggle());
  }

  function socProjChart(P) {
    var W = 340, H = 150, L = 26, R = 330, T = 14, B = 134, SB = 134;  // solar strip removed, narrower axis
    var s0 = P.chart_start, pr = P.projection || {};
    // projection runs to 7 AM tomorrow, like the boat report
    // dashed line = forecast-based hourly projection (soc_charge_plan), same as the charge estimate
    var pe = pr.proj_end_et || pr.next_et;
    var s1 = pe ? Math.max(P.chart_end, Math.round(Date.parse(pe) / 1000)) : P.chart_end;
    s1 += 3600;
    s0 = Math.max(s0, s1 - 96 * 3600);  // 4-day window
    function X(t) { return L + (R - L) * (t - s0) / (s1 - s0); }
    function Y(v) { return B - (B - T) * v / 100; }
    var out = '<svg class="pwchart" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Battery charge over 4 days with projection to 7 AM tomorrow">';
    (P.night_spans || []).forEach(function (sp) {
      var a = Math.max(sp[0], s0), b = Math.min(sp[1], s1);
      if (b > a) out += '<rect x="' + X(a).toFixed(1) + '" y="' + T + '" width="' + (X(b) - X(a)).toFixed(1) + '" height="' + (SB - T) + '" fill="var(--cc-nightband)"/>';
    });
    [50, 75, 100].forEach(function (g) {
      out += '<line x1="' + L + '" x2="' + R + '" y1="' + Y(g) + '" y2="' + Y(g) + '" stroke="var(--cc-grid)"/>';
      out += '<text x="' + (L - 4) + '" y="' + (Y(g) + 3) + '" text-anchor="end" class="cct ccax">' + g + '%</text>';
    });
    out += '<line x1="' + L + '" x2="' + R + '" y1="' + Y(25) + '" y2="' + Y(25) + '" stroke="var(--cc-grid)"/>';
    out += '<text x="' + (L - 4) + '" y="' + (Y(25) + 3) + '" text-anchor="end" class="cct ccax">25%</text>';
    // day boundaries
    for (var t = etMidnight(s0) + 86400; t < s1; t += 86400) {
      out += '<line x1="' + X(t).toFixed(1) + '" x2="' + X(t).toFixed(1) + '" y1="' + T + '" y2="' + SB + '" stroke="var(--cc-spine)" stroke-dasharray="2 3"/>';
    }
    for (var dm = etMidnight(s0), guard = 0; dm < s1 && guard < 12; guard++) {
      var dnxt = etMidnight(dm + 36 * 3600), da = Math.max(dm, s0), db = Math.min(dnxt, s1);
      var dl = etDay(dm + 12 * 3600) + ' ' + etDate(dm + 12 * 3600).getUTCDate();
      var part = db < dnxt - 60, need = dl.length * 4.3 + 4;  /* partial last day (to 7 AM): allow a slightly narrower slot */
      if (X(db) - X(da) >= (part ? need * 0.75 : need)) out += '<text x="' + (part ? Math.min((X(da) + X(db)) / 2, R - dl.length * 2.2) : (X(da) + X(db)) / 2).toFixed(1) + '" y="' + (SB + 11) + '" text-anchor="middle" class="cct ccax">' + dl + '</text>';
      dm = dnxt;
    }
    var ser = (P.soc_series || []).filter(function (p) { return p[0] >= s0; });
    if (ser.length > 1) {
      var line = ser.map(function (p) { return X(p[0]).toFixed(1) + ',' + Y(p[1]).toFixed(1); }).join(' ');
      out += '<polygon points="' + X(ser[0][0]).toFixed(1) + ',' + B + ' ' + line + ' ' + X(ser[ser.length - 1][0]).toFixed(1) + ',' + B + '" fill="var(--cc-navy)" opacity=".12"/>';
      out += '<polyline points="' + line + '" fill="none" stroke="var(--cc-navy)" stroke-width="1.3" stroke-linejoin="round"/>';
      var hi = ser[0], lo = ser[0];
      ser.forEach(function (p) { if (p[1] > hi[1]) hi = p; if (p[1] < lo[1]) lo = p; });
      out += '<circle cx="' + X(hi[0]).toFixed(1) + '" cy="' + Y(hi[1]).toFixed(1) + '" r="3.6" fill="var(--card-solid)" stroke="var(--cc-navy)" stroke-width="1"/>';
      out += '<text x="' + (X(hi[0]) + 6).toFixed(1) + '" y="' + (Y(hi[1]) + 1).toFixed(1) + '" class="cct ccb" fill="var(--cc-navy)">' + Math.round(hi[1]) + '%</text>';
      out += '<circle cx="' + X(lo[0]).toFixed(1) + '" cy="' + Y(lo[1]).toFixed(1) + '" r="3.2" fill="var(--cc-navy)"/>';
      out += '<text x="' + X(lo[0]).toFixed(1) + '" y="' + (Y(lo[1]) + 13).toFixed(1) + '" text-anchor="middle" class="cct ccb" fill="var(--cc-navy)">' + Math.round(lo[1]) + '%</text>';
      var last = ser[ser.length - 1];
      out += '<circle cx="' + X(last[0]).toFixed(1) + '" cy="' + Y(last[1]).toFixed(1) + '" r="4.2" fill="var(--cc-navy)"/>';
    }
    if (pr.points && pr.points.length >= 2 && num(pr.projected_soc)) {
      var pp = pr.points, p1 = pp[pp.length - 1];
      var yv = Math.max(p1[1], 0);
      var dl = pp.map(function (q) { return X(q[0]).toFixed(1) + ',' + Y(Math.max(q[1], 0)).toFixed(1); }).join(' ');
      out += '<polyline points="' + dl + '" fill="none" stroke="var(--cc-navy)" stroke-width="1" stroke-dasharray="5 3" stroke-linejoin="round"/>';
      out += '<circle cx="' + X(p1[0]).toFixed(1) + '" cy="' + Y(yv).toFixed(1) + '" r="3.6" fill="var(--card-solid)" stroke="var(--cc-navy)" stroke-width="1"/>';
      var lx = Math.min(X(p1[0]), R - 9);
      out += '<text x="' + lx.toFixed(1) + '" y="' + (Y(yv) - 7).toFixed(1) + '" text-anchor="middle" class="cct ccb" fill="var(--cc-navy)">' + Math.round(p1[1]) + '%</text>';
      if (pr.projected_to === '7am') out += '<text x="' + lx.toFixed(1) + '" y="' + (B - 3) + '" text-anchor="middle" class="cct ccax">7 AM</text>';
    }
    // solar strip under the battery chart removed (the Solar card stays).
    out += '</svg>';
    return out;
  }

  function solarRangeCard(d) {
    var s = d.solar || {};
    var seg = '<div class="seg solseg" role="group" aria-label="Solar range">' + [['today', 'Today'], ['yesterday', 'Yesterday'], ['3days', 'Last 3 Days'], ['week', 'Last 7 Days'], ['month', 'Last 30 Days']].map(function (o) {
      return '<button type="button" data-solar="' + o[0] + '"' + (SOLAR_RANGE === o[0] ? ' class="sel" aria-pressed="true"' : ' aria-pressed="false"') + '>' + o[1] + '</button>';
    }).join('') + '</div>';
    var body = '<div class="pwtop"><div class="solnow"><div class="pwbig pwsolar">' + (num(s.value) ? Math.round(s.value) : '--') + '<span class="u"> W</span></div>' + (PWR && num(PWR.panel_voltage) ? '<div class="note solpv">Panel ' + Number(PWR.panel_voltage).toFixed(1) + ' V</div>' : '') + '</div><div class="soltot" id="soltot">' + solarPeakTop(PWR && PWR.solar && PWR.solar[SOLAR_RANGE]) + '</div></div>' + seg;
    var S = PWR && PWR.solar;
    if (!S) body += '<div class="note" style="padding:14px 0">Loading solar history…</div>';
    else body += solarChart(S[SOLAR_RANGE], SOLAR_RANGE, S);
    body += asof([['Solar', s]]);
    return card('Solar', I.sun, body, null, 'pwcard pwsolarcard');
  }
  // true peak (max of the 5-min solar A x battery V points) for the selected range, beside its kWh total.
  function solarPeakTop(R) {
    if (!R) return '';
    // Dec 20, 2026: a partly covered range (e.g. Last 30 days, log starts Nov 19) still shows its logged total, as the footer does.
    var kwh = num(R.total_kwh) && (R.covered !== false || R.total_kwh > 0) ? R.total_kwh.toFixed(2) + ' kWh' : '-- kWh';
    return '<div class="solpk">Peak ' + (num(R.peak_w) ? Math.round(R.peak_w) + ' W' : '--') + '</div><div class="note">' + esc(kwh) + ' · ' + esc(R.label || '') + '</div>';
  }
  /* kWh total line for Today, Yesterday and Last 3 days, from the same range data as the chart. Week and Month: none. */
  function solarTotalLine(R, key) {
    if (key !== 'today' && key !== 'yesterday' && key !== '3days') return '';
    if (!num(R.total_kwh) || R.covered === false) return '<div class="sparkcap solkwh"><span>' + esc(R.label) + '</span><span>-- kWh</span></div>';
    var txt;
    if (key === 'today') txt = 'Today so far: ' + R.total_kwh.toFixed(2) + ' kWh';
    else if (key === 'yesterday') txt = 'Yesterday: ' + R.total_kwh.toFixed(2) + ' kWh';
    else {
      txt = 'Last 3 days: ' + R.total_kwh.toFixed(2) + ' kWh';
      var per = {}, step = R.bucket_min / 60, ok = true;
      (R.bars || []).forEach(function (b) {
        var k = etDay(b[0]) + ' ' + etDate(b[0]).getUTCDate();
        if (b[1] === null) { ok = false; return; }
        per[k] = (per[k] || 0) + b[1] * step / 1000;
      });
      var ks = Object.keys(per);
      if (ok && ks.length === 3) txt += ' (' + ks.map(function (k) { return k + ' ' + per[k].toFixed(2); }).join(' · ') + ')';
    }
    return '<div class="sparkcap solkwh"><span>' + esc(txt) + '</span></div>';
  }
  function sunriseTs(dayTs, rise) {  // sunrise (or sunset if rise === false) for the boat-local day containing dayTs, seconds
    var d = etDate(etMidnight(dayTs) + 12 * 3600), y = d.getUTCFullYear(), m = d.getUTCMonth();
    var n = Math.round((Date.UTC(y, m, d.getUTCDate()) - Date.UTC(y, 0, 1)) / 86400000) + 1;
    var g = 2 * Math.PI / 365 * (n - 1), rad = Math.PI / 180;
    var eq = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g) - 0.040849 * Math.cos(2 * g) - 0.014615 * Math.sin(2 * g));
    var decl = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g) + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
    var lat = window.BOAT_CONFIG.BOAT_DEFAULT_LAT * rad, lon = window.BOAT_CONFIG.BOAT_DEFAULT_LON;
    var c = Math.cos(90.833 * rad) / (Math.cos(lat) * Math.cos(decl)) - Math.tan(lat) * Math.tan(decl);
    if (c < -1 || c > 1) return null;
    var ha = Math.acos(c) / rad;
    var minutes = 720 - 4 * (lon + (rise === false ? -ha : ha)) - eq;
    return Math.round(Date.UTC(y, m, d.getUTCDate()) / 1000 + minutes * 60);
  }
  function sunsetTs(dayTs) { return sunriseTs(dayTs, false); }
  var NIGHT_FACTOR = 0.2;  // night hours drawn at 0.2x the width of daylight hours
  function solarAxis(a, b, daylightOnly) {
    var cuts = [a], d = etMidnight(a) - 86400;
    for (var k = 0; k < 40 && d < b + 86400; k++, d += 86400) {
      [sunriseTs(d + 12 * 3600), sunsetTs(d + 12 * 3600)].forEach(function (t) { if (t !== null && t > a && t < b) cuts.push(t); });
    }
    cuts.push(b); cuts.sort(function (x, y) { return x - y; });
    var segs = [], total = 0;
    for (var i = 1; i < cuts.length; i++) {
      var x0 = cuts[i - 1], x1 = cuts[i]; if (x1 - x0 < 1) continue;
      var mid = (x0 + x1) / 2, sr = sunriseTs(mid), ss = sunsetTs(mid);
      var night = !(sr !== null && ss !== null && mid >= sr && mid < ss);
      if (night && daylightOnly) { segs.push({ a: x0, b: x1, night: true, w: 0, u: total }); continue; }
      var w = (x1 - x0) * (night ? NIGHT_FACTOR : 1);
      segs.push({ a: x0, b: x1, night: night, w: w, u: total }); total += w;
    }
    function U(t) {
      t = Math.max(a, Math.min(b, t));
      for (var j = 0; j < segs.length; j++) {
        var g = segs[j];
        if (t <= g.b || j === segs.length - 1) {
          if (g.w === 0) return g.u;
          return g.u + (Math.max(g.a, Math.min(g.b, t)) - g.a) * (g.night ? NIGHT_FACTOR : 1);
        }
      }
      return total;
    }
    return { segs: segs, total: total || 1, U: U };
  }
  // solar x-axis labels at 7.5 px; drop any label that would collide (estimated width), keeping the end labels.
  function solLabel(x, y, anchor, text, bold) {
    var w = String(text).length * 4.1 + 4, l = anchor === 'start' ? x : anchor === 'end' ? x - w : x - w / 2;
    return { l: l, r: l + w, html: '<text x="' + Number(x).toFixed(1) + '" y="' + y + '" text-anchor="' + anchor + '" class="cct solax' + (bold ? ' ccb' : '') + '">' + text + '</text>' };
  }
  function solPlace(first, mids, last) {
    var kept = first ? [first] : [], out = '';
    mids.forEach(function (m) {
      var ok = kept.every(function (k) { return m.l >= k.r + 2 || m.r <= k.l - 2; }) && (!last || m.r + 2 <= last.l || m.l >= last.r + 2);
      if (ok) kept.push(m);
    });
    return kept.map(function (k) { return k.html; }).join('') + (last ? last.html : '');
  }
  function solDayLab(dd) {  // "Sun 1" from a daily entry {date:'YYYY-MM-DD', label}
    var p = String(dd.date || '').split('-');
    if (p.length !== 3) return dd.label;
    return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][new Date(Date.UTC(+p[0], +p[1] - 1, +p[2])).getUTCDay()] + ' ' + (+p[2]);
  }
  // daily production labels, small gold text above each day's curve, as in the boat report.
  function solKwhLab(x, y, text, L0, R0) {
    var w = text.length * 3.9;
    if (x - w / 2 < L0) x = L0 + w / 2;
    if (x + w / 2 > R0) x = R0 - w / 2;
    return '<text x="' + x.toFixed(1) + '" y="' + Math.max(8, y).toFixed(1) + '" text-anchor="middle" class="cct solkwhlab" stroke="var(--card-solid)" stroke-width="2.5" paint-order="stroke" stroke-linejoin="round">' + text + '</text>';
  }
  function solarChart(R, key, S) {
    if (!R) return '';
    var W = 340, H = 150, L = 36, Rr = 332, T = 16, B = 124;
    var daily = key === 'week' || key === 'month';
    var out = '<svg class="pwchart" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Solar production, ' + esc(R.label) + '">';
    var note = '';
    if (!daily) {
      var s0 = R.start, s1 = R.end, step = R.bucket_min * 60;
      // axis starts at sunrise of the first day (end unchanged). Yesterday and Last 3 days show daylight only;
      // Today keeps nights, compressed to 0.2x and lightly shaded.
      var srT = sunriseTs(s0); if (srT !== null && srT > s0 && srT < s1 - 3600) s0 = srT;
      var daylightOnly = key === 'yesterday' || key === '3days';
      if (daylightOnly) { var ssE = sunsetTs(s1 - 12 * 3600); if (ssE !== null && ssE < s1 && ssE > s0) s1 = ssE; }
      var AX = solarAxis(s0, s1, daylightOnly);
      function X(t) { return L + (Rr - L) * AX.U(t) / AX.total; }
      var mx = 600;
      R.bars.forEach(function (b) { if (b[1] > mx) mx = b[1]; });
      mx = Math.ceil(mx / 100) * 100;
      function Y(w) { return B - (B - T) * w / mx; }
      AX.segs.forEach(function (g) {
        if (!g.night) return;
        if (g.w > 0) out += '<rect class="solnight" x="' + X(g.a).toFixed(1) + '" y="' + T + '" width="' + (X(g.b) - X(g.a)).toFixed(1) + '" height="' + (B - T) + '" fill="var(--cc-nightband)"/>';
        else if (g.a > s0) out += '<line class="soldiv" x1="' + X(g.a).toFixed(1) + '" x2="' + X(g.a).toFixed(1) + '" y1="' + T + '" y2="' + (B + 4) + '" stroke="var(--cc-spine)" stroke-width="1" stroke-dasharray="2 3"/>';
      });
      [0, mx / 2, mx].forEach(function (g) {
        out += '<line x1="' + L + '" x2="' + Rr + '" y1="' + Y(g) + '" y2="' + Y(g) + '" stroke="var(--cc-grid)"/>';
        out += '<text x="' + (L - 4) + '" y="' + (Y(g) + 3) + '" text-anchor="end" class="cct solax">' + Math.round(g) + (g === mx ? ' W' : '') + '</text>';
      });
      var inDay = function (t) { var sr = sunriseTs(t), ss = sunsetTs(t); return sr !== null && ss !== null && t >= sr && t < ss; };
      if (R.bars.length > 1) {
        var Xc = function (t) { return X(Math.max(s0, Math.min(s1, t))); };
        var runs = [], cur = [];
        R.bars.forEach(function (b) {
          var tc = b[0] + step / 2;
          if (daylightOnly && !inDay(tc)) { if (cur.length) runs.push(cur); cur = []; return; }
          cur.push(Xc(tc).toFixed(1) + ',' + Y(b[1]).toFixed(1));
        });
        if (cur.length) runs.push(cur);
        runs.forEach(function (rn) {
          if (rn.length < 2) return;
          out += '<polygon points="' + rn[0].split(',')[0] + ',' + B + ' ' + rn.join(' ') + ' ' + rn[rn.length - 1].split(',')[0] + ',' + B + '" fill="var(--cc-gold)" opacity=".38"/>';
          out += '<polyline points="' + rn.join(' ') + '" fill="none" stroke="var(--cc-gold)" stroke-width="1.1" stroke-linejoin="round"/>';
        });
      }
      if (key === '3days') {
        var l3 = [];
        AX.segs.forEach(function (g) {
          if (g.night) return;
          l3.push(solLabel((X(g.a) + X(g.b)) / 2, B + 13, 'middle', etDay(g.a + 60) + ' ' + etDate(g.a + 60).getUTCDate()));
        });
        out += solPlace(l3[0], l3.slice(1), null);
      } else if (daylightOnly) {
        var tkd = 3 * 3600;
        var m4 = [];
        for (var t4 = etMidnight(s0) + tkd; t4 < s1 - 1800; t4 += tkd) {
          if (t4 <= s0 + 1800 || !inDay(t4)) continue;
          m4.push(solLabel(X(t4), B + 13, 'middle', etHM(t4).replace(':00', '')));
        }
        out += solPlace(solLabel(L, B + 13, 'start', esc(etHM(s0))), m4, solLabel(Rr, B + 13, 'end', esc(etHM(s1))));
      } else {
        var tk = 6 * 3600;
        var m2 = [];
        for (var t2 = etMidnight(s0) + tk; t2 < s1 - 1800; t2 += tk) {
          if (t2 <= s0 + 1800) continue;
          m2.push(solLabel(X(t2), B + 13, 'middle', etHM(t2).replace(':00', '')));
        }
        out += solPlace(solLabel(L, B + 13, 'start', s0 > R.start ? esc(etHM(s0)) : '12 AM'), m2, solLabel(Rr, B + 13, 'end', key === 'today' ? 'Now' : '12 AM'));
      }
      var dgrp = [], dg = null;
      R.bars.forEach(function (b) {
        var tc = b[0] + step / 2;
        if (daylightOnly && !inDay(tc)) return;
        var dk = etMidnight(b[0]);
        if (!dg || dg.k !== dk) { dg = { k: dk, kwh: 0, pk: null, ok: true, n: 0 }; dgrp.push(dg); }
        if (b[1] === null) { dg.ok = false; return; }
        dg.n++; dg.kwh += b[1] * step / 3600 / 1000;
        if (!dg.pk || b[1] > dg.pk[1]) dg.pk = b;
      });
      if (key === 'today' && dgrp.length === 1 && num(R.total_kwh) && R.covered !== false) dgrp[0].kwh = R.total_kwh;
      dgrp.forEach(function (g) {
        if (!g.ok || !g.pk || !g.n) return;
        var px = Xc(g.pk[0] + step / 2), py = Y(g.pk[1]);
        out += solKwhLab(px, py - 5, g.kwh.toFixed(1) + ' kWh', L, Rr);
      });
      note = (key === '3days' ? 'Average watts per hour' : 'Average watts per 15 min') + ', ' + R.label.toLowerCase() + '.' +
        (num(R.total_kwh) && R.covered !== false ? '' : ' Total ' + R.total_kwh.toFixed(2) + ' kWh.');
    } else {
      var days = R.days, n = days.length;
      var bw = (Rr - L) / n;
      var mx2 = 1;
      days.forEach(function (dd) { if (dd.kwh > mx2) mx2 = dd.kwh; });
      mx2 = Math.ceil(mx2 * 2) / 2;
      function Y2(k) { return B - (B - T) * k / mx2; }
      [0, mx2 / 2, mx2].forEach(function (g) {
        out += '<line x1="' + L + '" x2="' + Rr + '" y1="' + Y2(g) + '" y2="' + Y2(g) + '" stroke="var(--cc-grid)"/>';
        out += '<text x="' + (L - 4) + '" y="' + (Y2(g) + 3) + '" text-anchor="end" class="cct solax">' + g.toFixed(1) + (g === mx2 ? ' kWh' : '') + '</text>';
      });
      var pts = [], wkLabs = [];
      days.forEach(function (dd, i) {
        var cx = L + bw * (i + 0.5);
        out += '<rect class="soldaybar" data-i="' + i + '" x="' + (cx - bw * 0.32).toFixed(1) + '" y="' + Y2(dd.kwh).toFixed(1) + '" width="' + (bw * 0.64).toFixed(1) + '" height="' + (B - Y2(dd.kwh)).toFixed(1) + '" fill="var(--cc-gold)" opacity="' + (dd.partial ? '.35' : '.6') + '" pointer-events="none"/>';
        pts.push(cx.toFixed(1) + ',' + Y2(dd.kwh).toFixed(1));
        if (key === 'month') {
          // Every tick names its month, so a range crossing into a new month stays clear.
          if (i === 0 || i === 7 || i === 14 || i === 21 || i === n - 1) {
            var ml = solFullDate(dd.date).replace(/^\S+ /, '');
            var mh = (ml.length * 4.6 + 4) / 2;
            var mx = Math.max(L + mh, Math.min(cx, Rr - mh));
            var mlab = solLabel(mx, B + 13, 'middle', esc(ml));
            mlab.l = mx - mh; mlab.r = mx + mh;
            wkLabs.push(mlab);
          }
        } else if (key === 'week' || i % 5 === 0 || i === n - 1) wkLabs.push(solLabel(cx, B + 13, 'middle', esc(dd.label)));
        if (key === 'week') out += solKwhLab(cx, Y2(dd.kwh) - 11, dd.kwh.toFixed(1) + ' kWh', L, Rr);
        if (key === 'month' && bw >= 22 && dd.covered !== false && num(dd.kwh)) out += solKwhLab(cx, Y2(dd.kwh) - 3, dd.kwh.toFixed(1), L, Rr);
      });
      out += solPlace(wkLabs[0], wkLabs.slice(1, -1), wkLabs.length > 1 ? wkLabs[wkLabs.length - 1] : null);
      out += '<polyline points="' + pts.join(' ') + '" fill="none" stroke="var(--cc-gold)" stroke-width="1.1" stroke-linejoin="round" pointer-events="none"/>';
      // Dec 20, 2026: full-height touch targets, one per day, so short or empty bars are easy to tap.
      days.forEach(function (dd, i) {
        out += '<rect class="soldayhit" data-solday="' + i + '" data-solkey="' + key + '" x="' + (L + bw * i).toFixed(1) + '" y="' + (T - 6) + '" width="' + bw.toFixed(1) + '" height="' + (B - T + 20) + '" fill="transparent" style="cursor:pointer"/>';
      });
      note = 'Solar energy per day, kWh, ' + R.label.toLowerCase() + '. Total ' + R.total_kwh.toFixed(1) + ' kWh.';
    }
    out += '</svg>';
    if (!R.covered) note += ' This range is not fully covered by the boat log' + (S.log_from ? ' (log starts ' + esc(S.log_from) + ')' : '') + '.';
    if (daily) out = '<div class="solchartwrap" data-solkey="' + key + '"><div class="soltip soltiphint">Tap a bar for that day&#39;s details</div>' + out + '</div>';
    var warnNote = !R.covered ? '<div class="note pwfoot">This range is not fully covered by the boat log' + (S.log_from ? ' (log starts ' + esc(S.log_from) + ')' : '') + '.</div>' : '';
    return out + warnNote + solarTotalLine(R, key);
  }
  /* Dec 20, 2026: tap / click / hover a Last 7 Days or Last 30 Days solar bar to see that day's details. */
  var SOL_SEL = null;  // {key, date, pinned}
  function solFullDate(ds) {
    var p = String(ds || '').split('-');
    if (p.length !== 3) return String(ds || '');
    var dt = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));
    return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][dt.getUTCDay()] + ' ' + ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+p[1] - 1] + ' ' + (+p[2]);
  }
  function solTipHtml(dd) {
    var h = '<div class="soltipd">' + esc(solFullDate(dd.date)) + '</div>';
    if (dd.covered === false) return h + '<div class="soltipn">No log data</div>';
    h += '<div class="soltipv">' + (num(dd.kwh) ? dd.kwh.toFixed(2) + ' kWh' : '-- kWh') + (num(dd.ah) ? ' · ' + Math.round(dd.ah) + ' Ah' : '') + '</div>';
    if (num(dd.peak_w)) h += '<div class="soltipp">Peak ' + Math.round(dd.peak_w) + ' W' + (num(dd.peak_t) ? ' at ' + etHM(dd.peak_t) : '') + '</div>';
    return h;
  }
  var SVGNS = 'http://www.w3.org/2000/svg';
  function solApplySel() {
    Array.prototype.forEach.call(document.querySelectorAll('.solchartwrap'), function (w) {
      var key = w.dataset.solkey, tip = w.querySelector('.soltip'), svg = w.querySelector('svg');
      var R = PWR && PWR.solar && PWR.solar[key];
      var idx = -1;
      if (SOL_SEL && SOL_SEL.key === key && R && R.days) R.days.forEach(function (dd, i) { if (dd.date === SOL_SEL.date) idx = i; });
      var band = svg && svg.querySelector('.soldaysel');
      Array.prototype.forEach.call(w.querySelectorAll('.soldaybar'), function (b) {
        if (!b.dataset.op) b.dataset.op = b.getAttribute('opacity');
        var sel = +b.dataset.i === idx;
        b.classList.toggle('sel', sel);
        if (sel) { b.setAttribute('opacity', '1'); b.setAttribute('stroke', 'var(--ink)'); b.setAttribute('stroke-width', '1'); }
        else { b.removeAttribute('stroke'); b.removeAttribute('stroke-width'); if (b.dataset.op) b.setAttribute('opacity', b.dataset.op); }
      });
      if (idx < 0 || !svg || !tip) { if (tip) { tip.innerHTML = 'Tap a bar for that day&#39;s details'; tip.classList.add('soltiphint'); } if (band) band.parentNode.removeChild(band); return; }
      tip.classList.remove('soltiphint');
      var hit = w.querySelector('.soldayhit[data-solday="' + idx + '"]');
      if (!hit) return;
      if (!band) {
        band = document.createElementNS(SVGNS, 'rect');
        band.setAttribute('class', 'soldaysel'); band.setAttribute('y', '16'); band.setAttribute('height', '108');
        band.setAttribute('fill', 'var(--cc-gold)'); band.setAttribute('opacity', '.16'); band.setAttribute('pointer-events', 'none');
        svg.insertBefore(band, svg.firstChild);
      }
      band.setAttribute('x', hit.getAttribute('x')); band.setAttribute('width', hit.getAttribute('width'));
      tip.innerHTML = solTipHtml(R.days[idx]);
      tip.hidden = false;
    });
  }
  function solHitFrom(e) { return e.target && e.target.closest ? e.target.closest('.soldayhit') : null; }
  function solSelDay(hit) {
    var R = PWR && PWR.solar && PWR.solar[hit.dataset.solkey];
    return R && R.days ? R.days[+hit.dataset.solday] : null;
  }
  document.addEventListener('click', function (e) {
    var hit = solHitFrom(e);
    if (hit) {
      var dd = solSelDay(hit); if (!dd) return;
      if (SOL_SEL && SOL_SEL.pinned && SOL_SEL.key === hit.dataset.solkey && SOL_SEL.date === dd.date) SOL_SEL = null;
      else SOL_SEL = { key: hit.dataset.solkey, date: dd.date, pinned: true };
      solApplySel();
      return;
    }
    if (e.target.closest && e.target.closest('button[data-solar]')) return;
    if (SOL_SEL) { SOL_SEL = null; solApplySel(); }
  });
  document.addEventListener('pointermove', function (e) {
    if (e.pointerType && e.pointerType !== 'mouse') return;
    if (SOL_SEL && SOL_SEL.pinned) return;
    var hit = solHitFrom(e);
    if (hit) {
      var dd = solSelDay(hit); if (!dd) return;
      if (!SOL_SEL || SOL_SEL.key !== hit.dataset.solkey || SOL_SEL.date !== dd.date) { SOL_SEL = { key: hit.dataset.solkey, date: dd.date, pinned: false }; solApplySel(); }
    } else if (SOL_SEL && !SOL_SEL.pinned && !(e.target.closest && e.target.closest('.solchartwrap'))) { SOL_SEL = null; solApplySel(); }
  });
  window.addEventListener('resize', function () { if (SOL_SEL) solApplySel(); });

  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('button[data-solar]') : null;
    if (!b) return;
    SOLAR_RANGE = b.dataset.solar;
    SOL_SEL = null;
    if (DATA) render(DATA);
  });

  // Start battery charge: no measured SOC exists (Smart Battery Sense is voltage only), so estimate from
  // resting voltage on the standard 12 V lead-acid/AGM open-circuit curve. Above 13.0 V a charger is holding
  // the battery up, so show "Charging" instead of a %.
  // above 13.0 V, "Charging" only while the charger is actually on; otherwise "Resting, surface charge".
  function orionIsOn() {
    var o = PCTL && PCTL.orion;
    if (o && o.mode === 1) return true;
    if (o && o.mode === 4) return false;
    var m = PWR && PWR.orion && PWR.orion.mode;
    if (m === 'on' || m === 1) return true;
    if (m === 'off' || m === 4) return false;
    return null;
  }
  function startSoc(v, which, d) {
    if (!num(v)) return '--';
    var resting = false;
    if (v > 13.0) {
      var on;
      if (which === 'generator') on = !!((d || {}).generator && d.generator.value === 'Yes');
      else { on = orionIsOn(); if (on === null) on = true; }
      if (on) return '<span class="sbchg">Charging</span>';
      resting = true;  // not being charged: fall through to the table (clamps to 100% at 12.80 V or more) plus the resting line
    }
    // 12 V AGM rest-voltage table. 0-90% steps: Lifeline AGM Technical Manual (6-0101F) 'SOC (%) vs. OCV';
    // 100% at 12.80 V: East Penn (Deka) AGM 'State of Charge vs. Open Circuit Voltage' (8A/8G manual; the generator battery is an East Penn 8A24M).
    var pts = [[11.58, 0], [11.70, 10], [11.82, 20], [11.90, 25], [11.94, 30], [12.06, 40], [12.18, 50], [12.30, 60], [12.42, 70], [12.48, 75], [12.54, 80], [12.66, 90], [12.80, 100]], pct = null;
    if (v <= pts[0][0]) pct = 0;
    else if (v >= pts[pts.length - 1][0]) pct = 100;
    else for (var i = 1; i < pts.length; i++) {
      if (v <= pts[i][0]) { var a = pts[i - 1], b = pts[i]; pct = a[1] + (b[1] - a[1]) * (v - a[0]) / (b[0] - a[0]); break; }
    }
    return Math.round(pct) + '%<span class="sbest"> est.</span>' + (resting ? '<span class="sbrest">Resting, surface charge</span>' : '');
  }
  function startBattCard(d) {
    var sb = (PWR && PWR.start_batteries) || {}, orr = PWR && PWR.orion;
    var cols = [['port', 'Port'], ['stbd', 'Starboard'], ['generator', 'Generator']].map(function (k) {
      var o = sb[k[0]] || {};
      return '<div class="sbrow"><span class="lab">' + k[1] + '</span><span class="val sm">' + V(o.v, 2, 'V') + '</span><span class="sbsoc">' + startSoc(o.v, k[0], d) + '</span></div>';
    }).join('');
    var om = orr && orr.mode ? orr.mode : null;
    var body = '<div class="sbrows"><div class="sbrow sbhead"><span class="lab">Battery</span><span class="lab">Voltage</span><span class="lab" style="text-align:right">Charge</span></div>' + cols + '</div>';  // Orion status now in its own card under Inverter and chargers
      // Orion On/Off placeholder removed here; it now lives only in the Inverter and generator card.
    return card('Start batteries', I.battery, body);
  }
//# sourceURL=/js/power.js
