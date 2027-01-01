/* Boat dashboard app - js/refrigeration.js: Refrigeration tab: condition-based refrigeration, health check, tiles and charts.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Condition-based refrigeration (the owner approved, Dec 21, 2026 4:21 AM ET) ----------
     Trend data for the Refrigeration health card from /api/refrig-trend (the Outside/Inside strip was removed Dec 21,
     8:22 AM ET at the owner's request; ambChart is kept unused). Display only. */
  var FRT = null, FRT_T = 0;
  function loadTrend(force) {
    if (!force && FRT && Date.now() - FRT_T < 600000) return;
    fetch('/api/refrig-trend', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { FRT = j; FRT_T = Date.now(); if (currentPage() === 'fridge') scheduleRender(); }).catch(function () {});
  }
  /* "Expected 43% at 79°F": two no-wrap pieces so narrow phone tiles break between them, never inside or past the tile. */
  function frExpLine(o) {
    if (o && (o.off || o.status === 'Off')) return 'Off (defrost)';
    if (!o || o.building || !num(o.expected_pct)) return esc((o && o.line2) || '');
    return '<span class="frnw"><span class="frexfull">Expected</span><span class="frexshort">Exp</span> ' + Math.round(o.expected_pct) + '%</span>';
  }
  function lastVal(s) { if (!s) return null; for (var i = s.length - 1; i >= 0; i--) if (s[i] && s[i][1] !== null && s[i][1] !== undefined) return s[i][1]; return null; }
  /* Ambient strip: Outside and Inside on one scale, same plot geometry (320 x pad 4, 34 px axis) as fridgeChart so the time axes line up. */
  function ambChart(sp, outsideNow) {
    var ins = sp.inside_f || [], out = sp.outside_f || [];
    var n = Math.max(ins.length, out.length);
    if (n < 2) return '<div class="note">No ambient data</div>';
    var vals = [];
    ins.concat(out).forEach(function (p) { if (p && p[1] !== null && p[1] !== undefined) vals.push(p[1]); });
    if (vals.length < 2) return '<div class="note">No ambient data</div>';
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
    if (mx - mn < 2) { var c = (mx + mn) / 2; mn = c - 1; mx = c + 1; }
    var W = 320, Hh = 64, pad = 4;
    function line(s, cls) {
      var segs = [], cur = [];
      s.forEach(function (p, i) {
        if (!p || p[1] === null || p[1] === undefined) { if (cur.length) segs.push(cur); cur = []; return; }
        cur.push((pad + (W - 2 * pad) * i / (n - 1)).toFixed(1) + ',' + (Hh - pad - (Hh - 2 * pad) * (p[1] - mn) / (mx - mn)).toFixed(1));
      });
      if (cur.length) segs.push(cur);
      return segs.filter(function (g) { return g.length > 1; }).map(function (g) { return '<polyline class="' + cls + '" fill="none" points="' + g.join(' ') + '" vector-effect="non-scaling-stroke"/>'; }).join('');
    }
    var grid = [0.25, 0.5, 0.75].map(function (g) { var y = pad + (Hh - 2 * pad) * g; return '<line x1="0" x2="' + W + '" y1="' + y + '" y2="' + y + '" stroke="var(--stroke)" stroke-width="1" vector-effect="non-scaling-stroke"/>'; }).join('');
    var svg = '<svg class="spark frambsvg" viewBox="0 0 ' + W + ' ' + Hh + '" preserveAspectRatio="none">' + grid + line(out, 'frl-out') + line(ins, 'frl-in') + '</svg>';
    var ticks = [0.25, 0.5, 0.75].map(function (g) { var gg = (pad + (Hh - 2 * pad) * g) / Hh; return '<span style="top:' + (gg * 100).toFixed(1) + '%">' + (mn + (mx - mn) * (1 - (gg * Hh - pad) / (Hh - 2 * pad))).toFixed(0) + '°</span>'; });
    var t0 = Date.parse(sp.start_utc) / 1000, t1 = Date.parse(sp.end_utc) / 1000;
    var axf = (t1 - t0) > 26 * 3600 ? function (t) { return etDay(t) + ' ' + etDate(t).getUTCDate() + ' ' + etHM(t); } : etHM;
    var ax = '<div class="sparkcap frax"><span>' + axf(t0) + '</span><span>' + axf(t0 + (t1 - t0) / 2) + '</span><span>' + axf(t1) + '</span></div>';
    var on = num(outsideNow) ? outsideNow : lastVal(out), inn = lastVal(ins);
    var leg = '<div class="framblg"><span class="lo"><i></i>Outside <b>' + (num(on) ? Number(on).toFixed(1) + '°F' : '--') + '</b></span><span class="li"><i></i>Inside <b>' + (num(inn) ? Number(inn).toFixed(1) + '°F' : '--') + '</b></span></div>';
    return leg + '<div class="frchart framb"><div class="fry">' + ticks.join('') + '</div><div class="frplot"><div class="frsv">' + svg + '</div>' + ax + '</div></div>';
  }
  /* One daily mini chart for the trend card. series: [{key, cls, dash}], markers drawn as thin vertical lines. */
  /* ---------- Refrigeration health (the owner chose Option 1 "Health Check", Dec 21, 2026) ----------
     One calm list of all three units from /api/refrig-trend (state/refrig_trend.json, refrig_trend.py): status badge,
     one plain-English reason, days since defrost and a 14-day duty-vs-expected sparkline. Tap a unit to expand its
     Daily duty vs expected line chart (14 d / 30 d) and secondary diagnostics. Display only. */
  var FRH_OPEN = {};
  var FRH_DAYS = (function () { try { return Number(localStorage.getItem('boat-frhealth-days')) === 30 ? 30 : 14; } catch (e) { return 14; } })();
  document.addEventListener('click', function (e) {
    var t = e.target && e.target.closest ? e.target : null;
    if (!t) return;
    var db = t.closest('.frhdays button');
    if (db) { e.preventDefault(); e.stopPropagation(); FRH_DAYS = Number(db.dataset.hdays) === 30 ? 30 : 14; try { localStorage.setItem('boat-frhealth-days', String(FRH_DAYS)); } catch (x) {} if (DATA) render(DATA); return; }
    var rb = t.closest('button.frhrow');
    if (rb && rb.dataset.hunit) { FRH_OPEN[rb.dataset.hunit] = !FRH_OPEN[rb.dataset.hunit]; if (DATA) render(DATA); }
  });
  function frhPct(v) { return (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(Math.round(v)) + '%'; }
  /* 14-day sparkline: daily duty vs expected (% over / under), dotted line at expected (0). */
  function frhSpark(rows, warn) {
    var W = 110, H = 28, pad = 3, n = rows.length;
    var pts = rows.map(function (r, i) { return { i: i, v: num(r.duty_drift_pct) ? Number(r.duty_drift_pct) : null, part: r.partial }; });
    var vals = pts.filter(function (p) { return p.v !== null; }).map(function (p) { return p.v; });
    if (vals.length < 2 || n < 2) return '<span class="frhnone">—</span>';
    var m = Math.max(15, Math.max.apply(null, vals.map(Math.abs)));
    function X(i) { return pad + (W - 2 * pad) * i / (n - 1); }
    function Y(v) { return H / 2 - (H / 2 - pad) * Math.max(-1, Math.min(1, v / m)); }
    var segs = [], cur = [];
    pts.forEach(function (p) { if (p.v === null) { if (cur.length) segs.push(cur); cur = []; return; } cur.push(X(p.i).toFixed(1) + ',' + Y(p.v).toFixed(1)); });
    if (cur.length) segs.push(cur);
    var last = null; for (var i = pts.length - 1; i >= 0; i--) if (pts[i].v !== null) { last = pts[i]; break; }
    var s = '<svg class="frhsp' + (warn ? ' warn' : '') + '" viewBox="0 0 ' + W + ' ' + H + '" aria-hidden="true">' +
      '<line class="frhexp" x1="0" x2="' + W + '" y1="' + (H / 2) + '" y2="' + (H / 2) + '"/>';
    segs.forEach(function (g) { if (g.length > 1) s += '<polyline class="frhln" fill="none" points="' + g.join(' ') + '"/>'; else s += '<circle class="frhdot" r="1.4" cx="' + g[0].split(',')[0] + '" cy="' + g[0].split(',')[1] + '"/>'; });
    if (last) s += '<circle class="frhdot' + (last.part ? ' part' : '') + '" r="2.3" cx="' + X(last.i).toFixed(1) + '" cy="' + Y(last.v).toFixed(1) + '"/>';
    return s + '</svg>';
  }
  /* Daily duty vs expected (the owner, Dec 21, 2026: line chart instead of bars): thin solid line = actual daily duty %,
     thin dashed line = expected duty %, soft shaded band = expected ±10% (normal). Day dots: teal/accent normal,
     amber elevated (> +10%), red high (>= +30%), hollow = today so far. Actual duty is plotted even on days with no expected value. */
  function frhEffort(U, days) {
    var rows = (U.rows || []).slice(-days), n = rows.length;
    function act(r) { return num(r.clean_duty_pct) ? Number(r.clean_duty_pct) : (num(r.duty_pct) ? Number(r.duty_pct) : null); }
    function exp(r) { return num(r.expected_pct) ? Number(r.expected_pct) : null; }
    var anyAct = rows.some(function (r) { return act(r) !== null; });
    if (!n || !anyAct) return '<div class="note frhnodata">No daily duty data yet' + (U.setting && U.setting.label ? ' at ' + esc(U.setting.label) : '') + '.</div>';
    var hasExp = rows.some(function (r) { return exp(r) !== null; });
    var vals = [];
    rows.forEach(function (r) { var a = act(r), e = exp(r); if (a !== null) vals.push(a); if (e !== null) { vals.push(e * 0.9, e * 1.1); } });
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    var y0 = Math.max(0, Math.floor((lo - 3) / 10) * 10), y1 = Math.min(100, Math.ceil((hi + 3) / 10) * 10);
    if (y1 - y0 < 20) { y1 = Math.min(100, y0 + 20); y0 = Math.max(0, y1 - 20); }
    var tstep = (y1 - y0) > 60 ? 20 : 10;
    var W = 300, H = 140, padT = 8, padB = 8;
    function Y(v) { return padT + (H - padT - padB) * (y1 - Math.max(y0, Math.min(y1, v))) / (y1 - y0); }
    function Xc(i) { return W * (i + 0.5) / n; }
    var NS = ' vector-effect="non-scaling-stroke"';
    // soft ±10% band around the expected curve (split where expected is missing)
    var band = '', upper = [], lower = [];
    function flushBand() {
      if (upper.length > 1) band += '<polygon class="frhlband" points="' + upper.concat(lower.slice().reverse()).join(' ') + '"/>';
      else if (upper.length === 1) { var p = upper[0].split(','), q = lower[0].split(','), hw = W / n * 0.35;
        band += '<polygon class="frhlband" points="' + (Number(p[0]) - hw).toFixed(1) + ',' + p[1] + ' ' + (Number(p[0]) + hw).toFixed(1) + ',' + p[1] + ' ' + (Number(q[0]) + hw).toFixed(1) + ',' + q[1] + ' ' + (Number(q[0]) - hw).toFixed(1) + ',' + q[1] + '"/>'; }
      upper = []; lower = [];
    }
    rows.forEach(function (r, i) {
      var e = exp(r);
      if (e === null) { flushBand(); return; }
      upper.push(Xc(i).toFixed(1) + ',' + Y(e * 1.1).toFixed(1));
      lower.push(Xc(i).toFixed(1) + ',' + Y(e * 0.9).toFixed(1));
    });
    flushBand();
    var s = '<svg class="frhefs frhls" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" aria-hidden="true">' + band;
    for (var t = y0; t <= y1 + 0.01; t += tstep) s += '<line class="frhlgrid" x1="0" x2="' + W + '" y1="' + Y(t).toFixed(1) + '" y2="' + Y(t).toFixed(1) + '"' + NS + '/>';
    // event markers: vertical dashed lines, with small labels in the strip above
    var d0 = Date.parse(rows[0].date + 'T00:00:00-05:00'), mks = [];
    (U.markers || []).forEach(function (m) {
      if (m.kind !== 'defrost' && m.kind !== 'setting') return;
      var x = (Date.parse(m.t_utc) - d0) / 86400000;   // day boundaries at integer x
      if (x < 0 || x > n) return;
      var px = (W * x / n);
      s += '<line class="frhmk ' + m.kind + '" x1="' + px.toFixed(1) + '" x2="' + px.toFixed(1) + '" y1="0" y2="' + H + '"' + NS + '><title>' + esc(m.kind === 'defrost' ? 'Defrost ' + m.et : m.label + ' ' + m.et) + '</title></line>';
      mks.push({ x: px / W * 100, kind: m.kind, label: m.kind === 'defrost' ? 'Defrost' : (m.label || 'Setting') });
    });
    // expected dashed line and actual solid line (broken at missing days)
    function segs(get, cls) {
      var out = '', cur = [], lastI = -9;
      rows.forEach(function (r, i) {
        var v = get(r);
        if (v === null) return;
        if (cur.length && i !== lastI + 1) { out += draw(cur); cur = []; }
        cur.push(Xc(i).toFixed(1) + ',' + Y(v).toFixed(1)); lastI = i;
      });
      return out + draw(cur);
    }
    function draw(c) { if (c.length > 1) return '<polyline class="' + draw.cls + '" fill="none" points="' + c.join(' ') + '"' + NS + '/>'; return ''; }
    draw.cls = 'frhlexp'; s += segs(exp, 'frhlexp');
    draw.cls = 'frhlact'; s += segs(act, 'frhlact');
    s += '</svg>';
    // day dots as HTML so they stay round circles
    var dots = '';
    rows.forEach(function (r, i) {
      var a = act(r); if (a === null) return;
      var e = exp(r), drift = (e !== null && e > 0) ? (a / e - 1) * 100 : null;
      var cls = drift === null ? 'in' : drift >= 30 ? 'vhi' : drift > 10 ? 'hi' : 'in';
      var tip = r.label + ': duty ' + Math.round(a) + '%' + (e !== null ? ' vs expected ' + Math.round(e) + '% (' + frhPct(drift) + ')' : ' · expected not available') + (r.partial ? ', today so far' : '');
      dots += '<i class="frhldot ' + cls + (r.partial ? ' part' : '') + '" style="left:' + (Xc(i) / W * 100).toFixed(2) + '%;top:' + (Y(a) / H * 100).toFixed(2) + '%" title="' + esc(tip) + '"></i>';
    });
    // marker labels: defrosts first, then setting changes that do not collide; merge duplicates at the same spot
    var labels = '', placed = [];
    mks.sort(function (a, b) { return (a.kind === 'defrost' ? 0 : 1) - (b.kind === 'defrost' ? 0 : 1) || a.x - b.x; });
    mks.forEach(function (m) {
      var w = m.label.length * 1.55 + 2;   // approx label width in % of plot
      var L = Math.max(0, Math.min(100 - w, m.x - w / 2));
      if (placed.some(function (p) { return Math.abs(p.x - m.x) < 1.2 || !(L + w < p.L - 1 || L > p.L + p.w + 1); })) return;
      placed.push({ x: m.x, L: L, w: w });
      labels += '<span class="frhlmkl ' + m.kind + '" style="left:' + (L + w / 2).toFixed(2) + '%">' + esc(m.label) + '</span>';
    });
    var ticks = '';
    for (var tk = y1; tk >= y0 - 0.01; tk -= tstep) ticks += '<span style="top:' + (Y(tk) / H * 100).toFixed(1) + '%">' + tk + '%</span>';
    var step = n > 20 ? 7 : 3, labs = [];
    for (var i = n - 1; i >= 0; i -= step) labs.unshift('<span style="left:' + (Xc(i) / W * 100).toFixed(2) + '%">' + esc(rows[i].label) + '</span>');
    return '<div class="frhef"><div class="frhy frhly">' + ticks + '</div><div class="frhplot">' +
      '<div class="frhlmkls">' + labels + '</div><div class="frhlwrap">' + s + dots + '</div><div class="frhax">' + labs.join('') + '</div></div></div>' +
      '<div class="frhkey"><span><i class="ln act"></i>Actual duty %</span>' + (hasExp ? '<span><i class="ln exp"></i>Expected</span><span><i class="bd"></i>Normal ±10%</span>' : '<span>Expected still learning' + (U.setting && U.setting.label ? ' at ' + esc(U.setting.label) : '') + '</span>') +
      '<span><i class="dt hi"></i>Elevated</span><span><i class="dt vhi"></i>High</span><span><i class="dt part"></i>Today so far</span>' +
      '<span><i class="mk defrost"></i>defrost</span><span><i class="mk setting"></i>setting change</span></div>';
  }
  function frhDetail(U, H) {
    var D = (H && H.detail) || {}, kv = [];
    function f1(v) { return Number(v).toFixed(1); }
    if (num(D.box_f)) kv.push(['Box temp vs expected', f1(D.box_f) + '°F' + (num(D.box_expected_f) ? ' vs ' + f1(D.box_expected_f) + '°F expected' : ' · expected still learning')]);
    if (num(D.on_min_3d)) kv.push(['Median on-cycle', f1(D.on_min_3d) + ' min (3 days)' + (num(D.on_min_base) ? ' · ' + f1(D.on_min_base) + ' min at baseline' : '')]);
    if (num(D.cool_f_per_min_3d)) kv.push(['Cooling rate', Number(D.cool_f_per_min_3d).toFixed(3) + '°F/min' + (num(D.cool_f_per_min_base) ? ' · ' + Number(D.cool_f_per_min_base).toFixed(3) + ' at baseline' : '')]);
    var st = U.baseline_state;
    var base = st === 'building' ? 'Building at ' + ((U.setting && U.setting.label) || 'this setting') + ': ' + (U.clean_hours || 0) + ' of ' + (U.min_hours || 18) + ' clean hours'
      : (U.clean_hours || 0) + ' clean hours' + (U.baseline_from_et ? ' from ' + frhWhen(U.baseline_from_et) : '') + (st === 'provisional' ? ' (provisional, ' + (U.min_hours || 18) + ' needed)' : '');
    kv.push(['Baseline', base]);
    return '<div class="frhkv">' + kv.map(function (x) { return '<div><span>' + esc(x[0]) + '</span><b>' + esc(x[1]) + '</b></div>'; }).join('') + '</div>';
  }
  function frhWhen(et) {   // "2026-12-20 21:00" (ET) -> "Dec 20, 9 PM"
    var m = /^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)/.exec(et || ''); if (!m) return et || '';
    var mo = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][Number(m[2]) - 1], h = Number(m[4]);
    return mo + ' ' + Number(m[3]) + ', ' + ((h % 12) || 12) + (m[5] !== '00' ? ':' + m[5] : '') + ' ' + (h < 12 ? 'AM' : 'PM');
  }
  function frHealthCard(live) {
    var title = 'Refrigeration health · last 14 days';
    if (!FRT) { loadTrend(false); return card(title, I.hist, '<div class="note" style="padding:10px 0">Loading…</div>', null, 'frgraph frhealth'); }
    if (!FRT.available || !FRT.units) return card(title, I.hist, '<div class="note" style="padding:10px 0">' + esc(FRT.reason || 'Health check unavailable') + '</div>', null, 'frgraph frhealth');
    var out = '';
    [['fridge', 'Fridge'], ['freezer', 'Freezer'], ['chest', 'Chest freezer']].forEach(function (x) {
      var u = x[0], U = FRT.units[u] || {}, H = U.health || {}, L = live[u] || {};
      var badge = H.badge || '', lv = H.level || 'neutral';
      if (H.state === 'ready' && L.status) { badge = L.status; lv = L.level || lv; }   // same status as the unit tile right now
      var uOff = H.state === 'off' || !!U.off || (u === 'fridge' && !!L.off);
      if (uOff) { badge = 'Off'; lv = 'slate'; }   // fridge recorded Off (defrost): neutral, never a fault badge
      var open = !!FRH_OPEN[u], warn = lv === 'amber' || lv === 'red' || badge === 'Trending up';
      out += '<button type="button" class="frhrow" data-hunit="' + u + '" aria-expanded="' + open + '">' +
        '<span class="frhname">' + x[1] + '</span>' +
        '<span class="frhbadge">' + (badge ? '<span class="frtpill ' + esc(lv) + '">' + esc(badge) + '</span>' : '') + '</span>' +
        '<span class="frhwhy">' + esc(uOff && !(H.reason || '').match(/off/i) ? 'Fridge switched off (recorded setting Off)' : (H.reason || '')) + '</span>' +
        '<span class="frhsince">' + esc(H.since || 'No defrost recorded') + '</span>' +
        '<span class="frhspk">' + frhSpark((U.rows || []).slice(-14), warn) + '</span>' +
        '<span class="chev" aria-hidden="true">›</span></button>';
      if (open) {
        out += '<div class="frhdet"><div class="frhdh"><span class="frhdt">Daily duty vs expected</span>' +
          '<div class="seg frhdays" role="group" aria-label="Window">' + [14, 30].map(function (dd) { return '<button type="button" data-hdays="' + dd + '" class="' + (dd === FRH_DAYS ? 'sel' : '') + '">' + dd + 'd</button>'; }).join('') + '</div></div>' +
          frhEffort(U, FRH_DAYS) + frhDetail(U, H) + '</div>';
      }
    });
    return card(title, I.hist, '<div class="frhlist">' + out + '</div><div class="frhfoot"><span>Sparkline = daily duty vs expected (dotted = expected)</span><span class="runhint">Tap a unit for details</span></div>', null, 'frgraph frhealth');
  }
  function pageFridge(d, j) {
    var sp = j.sparklines || {};
    var frH = FR_HOURS, frPending = false;
    if (frH !== 24) {
      if (FR_SPAN[frH]) sp = FR_SPAN[frH];
      else { frPending = true; if (FR_SPAN_OK !== false) loadFrSpan(frH, false); if (FR_SPAN_OK === false) { frH = 24; frPending = false; } }
    }
    var frWin = frSpanTitle(frH);
    var fr = d.fridge || {}, fz = d.freezer || {}, ch = d.chest || {};
    function unitTile(title, o, icon, extra, series) {
      return '<div class="card frunit frcompact"><div class="frname">' + esc(title) + '</div>' +
        '<div class="frbody"><div class="val frtemp">' + V(o.value, 1, '°F') + '</div>' + (extra || '') + '</div>' + asof([[title, o]]) + '</div>';   // Low/High moved off the tiles onto the charts
    }
    // Low / High over the chart window (last 24 h) on each device tile.
    function fridgeLoHi(series) {
      var vals = (series || []).map(function (p) { return p[1]; }).filter(function (v) { return v !== null && v !== undefined; });
      if (!vals.length) return '<div class="frlohi">Low -- · High --</div>';
      return '<div class="frlohi"><span>Low <b>' + Math.min.apply(null, vals).toFixed(1) + '°</b></span><span>High <b>' + Math.max.apply(null, vals).toFixed(1) + '°</b></span></div>';
    }
    // Compact E2 duty: status pill (E2 colors), minutes per hour and usual, from the same fridge_duty data. No compressor on/off state is logged.
    // Duty cycle % vs the usual at the same recorded thermostat setting (the owner approved go-live, Dec 16, 2026 4:01 AM ET).
    // Status: Normal, Above usual (duty 15%+ over usual), Check for frost (runs 30%+ over the clean baseline, fridge not colder). From /api/fridge-badge.
    var duty = '';
    // Dec 25, 2026: show the most current duty cycle (short recent window + live state), not the 24 h average.
    var frCur = DUTY && num(DUTY.current_duty_pct) ? DUTY : null;
    if (DUTY && DUTY.available && (frCur || num(DUTY.duty_pct))) {
      var lv = DUTY.level === 'amber' ? ' amber' : DUTY.level === 'neutral' ? ' neutral' : DUTY.level === 'slate' ? ' slate' : '';
      duty = '<div class="frdutyc' + lv + '">' +
        '<div class="frdm"><span class="frdl"><span class="frdlfull">Duty cycle</span><span class="frdlshort">Duty</span></span> <b>' + Math.round(frCur ? frCur.current_duty_pct : DUTY.duty_pct) + '%</b></div>' +
        '<div class="frdu' + (DUTY.building || DUTY.off ? ' bld' : '') + '">' + frExpLine(DUTY) + '</div>' +
        (DUTY.status ? '<div class="frds">' + esc(DUTY.status) + '</div>' : '') + '</div>';
    } else if (DUTY && !DUTY.available) {
      duty = '<div class="frdutyc"><div class="frdu">Duty cycle unavailable</div></div>';
    }
    // Dec 25, 2026: while the fridge is jumpered (C and T), the "C and T Jumpered" tile is the only info in the Fridge card body.
    duty = (typeof frIsJumpered === 'function' && frIsJumpered()) ? frThermoBlock() : frThermoBlock() + duty;
    // Freezer (Isotherm CR90F) and chest freezer (BougeRV) duty cycle, last 24 h, and usual over the 7 days before, from /api/freezer-duty.
    // Separated from the house current by step size.
    // Status: same duty-vs-usual rule as the fridge badge: "Above usual" when duty is 15%+ over usual, else "Normal".
    // No frost check (no recorded setting and the fridge frost logic does not apply); no status when there is no usual yet.
    function fzDutyBlock(u) {
      if (!FDUTY) return '';
      var uCur = u && num(u.current_duty_pct) ? u : null;
      if (!FDUTY.available || !u || !u.available || !(uCur || num(u.duty_pct))) return '<div class="frdutyc"><div class="frdu">Duty cycle unavailable</div></div>';
      // Dec 21, 2026: status comes from the backend (multi-day, condition-adjusted: Normal / Trending up / Check for frost; none while building)
      var st = u.status || '', lv = u.level === 'amber' ? ' amber' : u.level === 'neutral' ? ' neutral' : u.level === 'red' ? ' red' : '';
      if (!('status' in u) && num(u.usual_pct) && u.usual_pct > 0) {
        if (u.duty_pct >= 1.15 * u.usual_pct) { st = 'Above usual'; lv = ' neutral'; } else st = 'Normal';
      }
      return '<div class="frdutyc' + lv + '">' + '<div class="frdm"><span class="frdl"><span class="frdlfull">Duty cycle</span><span class="frdlshort">Duty</span></span> <b>' + Math.round(uCur ? uCur.current_duty_pct : u.duty_pct) + '%</b></div>' +
        (u.line2 ? '<div class="frdu' + (u.building ? ' bld' : '') + '">' + frExpLine(u) + '</div>' : '') +
        (st ? '<div class="frds">' + esc(st) + '</div>' : '') + '</div>';
    }
    // three compact tiles in one row on top, the three graphs stacked full width below.
    var frSel = '<div class="seg frspansel" role="group" aria-label="Chart time scale">' + FR_SPANS.filter(function (x) { return x[0] === 24 || FR_SPAN_OK !== false; }).map(function (x) {
        return '<button type="button" data-hours="' + x[0] + '" class="' + (x[0] === FR_HOURS ? 'sel' : '') + '">' + x[1] + '</button>'; }).join('') + '</div>';
    if (frPending) return frSel + '<div class="note" style="padding:14px 0">Loading ' + esc(frSpanTitle(FR_HOURS)) + '…</div>';
    return frSel + '<div class="frrow">' + unitTile('Fridge', fr, I.fridge, duty, sp.fridge_f) + unitTile('Freezer', fz, I.snow, fzKnobBlock() + fzDutyBlock(FDUTY && FDUTY.freezer), sp.freezer_f) +
      unitTile('Chest Freezer', ch, I.snow, fzDutyBlock(FDUTY && FDUTY.chest), sp.chest_f) + '</div>' +
      card('Fridge, ' + frWin, I.fridge, expNote('fridge') + fridgeChart(sp.fridge_f, sp, 'Fridge', sp.fridge_expected_f), null, 'frgraph') +
      card('Freezer, ' + frWin, I.snow, expNote('freezer') + fridgeChart(sp.freezer_f, sp, 'Freezer', sp.freezer_expected_f), null, 'frgraph') +
      card('Chest freezer, ' + frWin, I.snow, fridgeChart(sp.chest_f, sp, 'Chest freezer'), null, 'frgraph');
      // Refrigeration health card removed Dec 30, 2026 at the owner's request (confusing); revisit after the compressor modules are installed.
    function fnumv(o) { return o && num(o.value) ? Number(o.value) : null; }
    function expNote(k) { return ''; }
  }
  /* Engine hours/RPM/coolant for the Engines tab: static/engine-hours.json, written every 60 s by boat-dashboard-engine-hours.timer. */
  var ENG_H = {"generated_utc":"2026-12-16T00:01:48Z","port":{"rpm":null,"coolant_f":null,"hours":2941.4,"hours_src":"last_run","last_run_label":"Nov 29","last_run_end_utc":"2026-11-29T15:32:33Z"},"stbd":{"rpm":null,"coolant_f":null,"hours":2932.7,"hours_src":"last_run","last_run_label":"Nov 29","last_run_end_utc":"2026-11-29T15:32:33Z"},"running":false,"status_updated_utc":"2026-12-16T00:01:09Z","oil":{"interval_h":250.0,"port":{"last_change_h":null},"stbd":{"last_change_h":null}}};  // snapshot at deploy; refreshed from /static/engine-hours.json when that file is served
  function loadEngHours() {
    fetch('/static/engine-hours.json', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { ENG_H = j; if (DATA) { var ep = document.getElementById('enginesp'); if (ep) ep.innerHTML = pageEngines(DATA.data || {}); } }).catch(function () {});
  }
//# sourceURL=/js/refrigeration.js
