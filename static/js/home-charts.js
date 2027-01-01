/* Boat dashboard app - js/home-charts.js: Home / anchor: wind history, Garmin TWD strip, 24 h mini traces, tide.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- wind history (anchor home) ---------- */
  var WIND = null;
  var WIND_RANGES = [2, 4, 8, 12, 24];
  var WIND_BUCKET = { 2: 5, 4: 5, 8: 10, 12: 10, 24: 20 };
  var WIND_KEY = 'boat-wind-hours';
  function windRange() {
    var q = parseInt(new URLSearchParams(location.search).get('wind'), 10);
    if (WIND_RANGES.indexOf(q) >= 0) return q;
    try { var v = parseInt(localStorage.getItem(WIND_KEY), 10); if (WIND_RANGES.indexOf(v) >= 0) return v; } catch (e) {}
    return 4;
  }
  function circMean(xs) {
    var s = 0, c = 0, n = 0;
    xs.forEach(function (x) { if (num(x)) { s += Math.sin(x * Math.PI / 180); c += Math.cos(x * Math.PI / 180); n++; } });
    if (!n) return null;
    return (Math.atan2(s, c) * 180 / Math.PI + 360) % 360;
  }
  var CP = 'N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW'.split(' ');
  function cpt(d) { return num(d) ? CP[Math.round(((d % 360) + 360) % 360 / 22.5) % 16] : ''; }
  function etLabel(ms, withMin) {
    var s = new Date(ms).toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: withMin ? '2-digit' : undefined, hour12: true });
    return s.replace(':00 ', ' ').replace(' AM', 'a').replace(' PM', 'p');
  }
  /* group the 5-min server buckets into buckets of bucketMin, covering the last hours */
  function windBuckets(hours) {
    if (!WIND || !WIND.avg_kn) return null;
    var bm = WIND_BUCKET[hours], per = bm / 5;
    var endMs = WIND.t0 * 1000 + WIND.n * 300000;
    var count = Math.round(hours * 60 / bm);
    var last = WIND.n - 1;
    /* end index exclusive: include the latest bucket */
    var out = [];
    for (var k = count - 1; k >= 0; k--) {
      var hi = last - k * per, lo = hi - per + 1;
      var av = [], gs = [], dr = [];
      for (var i = Math.max(0, lo); i <= hi; i++) {
        if (i < 0) continue;
        if (num(WIND.avg_kn[i])) av.push(WIND.avg_kn[i]);
        if (num(WIND.gust_kn[i])) gs.push(WIND.gust_kn[i]);
        if (num(WIND.dir_deg[i])) dr.push(WIND.dir_deg[i]);
      }
      var tEnd = endMs - k * bm * 60000;
      out.push({ t0: tEnd - bm * 60000, t1: tEnd,
        avg: av.length ? av.reduce(function (a, b) { return a + b; }, 0) / av.length : null,
        gust: gs.length ? Math.max.apply(null, gs) : null,
        dir: circMean(dr), dirs: dr });
    }
    return { buckets: out, bm: bm, start: endMs - hours * 3600000, end: endMs };
  }
  function bandColor(v) {
    if (v < 10) return 'var(--wb1)';
    if (v < 15) return 'var(--wb2)';
    if (v < 20) return 'var(--wb3)';
    if (v < 25) return 'var(--wb4)';
    return 'var(--wb5)';
  }
  var WP = { W: 350, L: 30, R: 8 };
  function xScale(W) {
    var plotW = WP.W - WP.L - WP.R;
    return function (frac) { return WP.L + plotW * frac; };
  }
  function timeAxis(g, yBase, hours) {
    var X = xScale();
    var ticks = hours <= 2 ? 4 : (hours <= 4 ? 4 : (hours <= 8 ? 4 : (hours <= 12 ? 4 : 4)));
    var s = '';
    for (var i = 0; i <= ticks; i++) {
      var frac = i / ticks;
      var t = g.start + (g.end - g.start) * frac;
      var x = X(frac);
      var anchor = i === 0 ? 'start' : (i === ticks ? 'end' : 'middle');
      s += '<text x="' + x.toFixed(1) + '" y="' + (yBase + 15) + '" text-anchor="' + anchor + '" font-size="10.5" fill="var(--muted)">' + etLabel(t, hours <= 4) + '</text>';
    }
    s += '<text x="' + X(1).toFixed(1) + '" y="' + (yBase + 27) + '" text-anchor="end" font-size="9.5" fill="var(--faint)">ET</text>';
    return s;
  }
  function speedChart(g) {
    var bs = g.buckets, n = bs.length;
    var H = 176, top = 8, bot = 146;
    var ymax = 10;
    bs.forEach(function (b) { if (num(b.gust)) ymax = Math.max(ymax, b.gust); if (num(b.avg)) ymax = Math.max(ymax, b.avg); });
    ymax = Math.ceil((ymax + 1) / 5) * 5;
    var Y = function (v) { return bot - (bot - top) * v / ymax; };
    var X = xScale();
    var s = '<svg class="wchart" viewBox="0 0 ' + WP.W + ' ' + H + '" role="img" aria-label="True wind speed bars">';
    var step = ymax > 30 ? 10 : 5;
    for (var v = 0; v <= ymax; v += step) {
      var y = Y(v);
      s += '<line x1="' + WP.L + '" y1="' + y.toFixed(1) + '" x2="' + (WP.W - WP.R) + '" y2="' + y.toFixed(1) + '" stroke="var(--stroke)" stroke-width="1"/>';
      s += '<text x="' + (WP.L - 5) + '" y="' + (y + 3.5).toFixed(1) + '" text-anchor="end" font-size="10.5" fill="var(--muted)">' + v + '</text>';
    }
    s += '<text x="9" y="' + ((top + bot) / 2).toFixed(1) + '" text-anchor="middle" font-size="10" fill="var(--muted)" transform="rotate(-90 9 ' + ((top + bot) / 2).toFixed(1) + ')">kn</text>';
    var slot = (WP.W - WP.L - WP.R) / n;
    var bw = Math.max(1.5, slot * 0.72);
    bs.forEach(function (b, i) {
      var cx = WP.L + slot * (i + 0.5);
      if (num(b.avg)) {
        var y = Y(b.avg);
        s += '<rect x="' + (cx - bw / 2).toFixed(2) + '" y="' + y.toFixed(2) + '" width="' + bw.toFixed(2) + '" height="' + Math.max(0, bot - y).toFixed(2) + '" rx="' + Math.min(1.5, bw / 3).toFixed(2) + '" fill="' + bandColor(b.avg) + '"/>';
      }
      if (num(b.gust)) {
        var yg = Y(b.gust);
        var hw = Math.max(bw, Math.min(slot * 0.95, bw + 1.2)) / 2;
        s += '<line x1="' + (cx - hw).toFixed(2) + '" y1="' + yg.toFixed(2) + '" x2="' + (cx + hw).toFixed(2) + '" y2="' + yg.toFixed(2) + '" stroke="var(--ink)" stroke-width="' + (n > 60 ? 1 : 1.4) + '" stroke-linecap="round" opacity=".8"/>';
      }
    });
    s += '<line x1="' + WP.L + '" y1="' + bot + '" x2="' + (WP.W - WP.R) + '" y2="' + bot + '" stroke="var(--faint)" stroke-width="1"/>';
    s += timeAxis(g, bot, g.hours);
    return s + '</svg>';
  }
  /* Garmin MFD TWS style: 1-minute trace, average line, centre marker, corner labels */
  function niceCeil(v) {
    var steps = [1, 2, 5, 10];
    for (var k = 0; k < 6; k++) {
      for (var i = 0; i < steps.length; i++) {
        var st = steps[i] * Math.pow(10, k);
        if (st >= 1 && Math.ceil(v / st) * st >= v && st <= Math.max(5, v)) return Math.ceil(v / st) * st;
      }
    }
    return Math.ceil(v);
  }
  /* smooth the Home wind Speed and Direction lines with a centered rolling average.
     Window is scaled to the range (about 6% of it, 7 samples at 2 h) so it looks similar at 2/4/8/12/24 h;
     gaps split the data into runs and each run is smoothed on its own; edges use the samples available. */
  function windSmoothWin(hours) { var w = Math.round(hours * 3.5); if (w % 2 === 0) w += 1; return Math.max(5, w); }
  function rollMean(vals, win) {
    var h = Math.floor(win / 2);
    return vals.map(function (_, i) {
      var a = Math.max(0, i - h), b = Math.min(vals.length - 1, i + h), sum = 0;
      for (var k = a; k <= b; k++) sum += vals[k];
      return sum / (b - a + 1);
    });
  }
  function rollCirc(vals, win) {
    var h = Math.floor(win / 2);
    return vals.map(function (_, i) {
      var a = Math.max(0, i - h), b = Math.min(vals.length - 1, i + h), sx = 0, sy = 0;
      for (var k = a; k <= b; k++) { sx += Math.cos(vals[k] * Math.PI / 180); sy += Math.sin(vals[k] * Math.PI / 180); }
      return (Math.atan2(sy, sx) * 180 / Math.PI + 360) % 360;
    });
  }
  function extremeMark(x, y, label, above, L, R, top, bot, color) {
    var ly = above ? y - 6 : y + 12;
    if (ly < top + 8) ly = y + 12;
    if (ly > bot - 1) ly = y - 6;
    var anchor = 'middle', lx = x;
    if (x < L + 14) { anchor = 'start'; lx = x + 2; }
    if (x > R - 14) { anchor = 'end'; lx = x - 2; }
    return '<circle class="wxdot" cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="2.5" fill="var(--card-solid)" stroke="' + color + '" stroke-width="1.5"/>' +
      '<text class="wxlbl" x="' + lx.toFixed(1) + '" y="' + ly.toFixed(1) + '" text-anchor="' + anchor + '" font-size="9.5" font-weight="700" fill="' + color + '" stroke="var(--card-solid)" stroke-width="2.5" paint-order="stroke" stroke-linejoin="round">' + label + '</text>';
  }
  function garminSpeedChart(g, currentKn) {
    /* styled exactly like the conditions card WIND SPEED tile (conditions_card.py):
       navy line lw 3.0 round caps, navy fill alpha .12 to 0, gold gust band alpha .35 between average and gust,
       filled end dot, light horizontal gridlines #e4dfd6 lw 1.0 with muted knots labels every 10 kn from 0,
       no spines, no plot background, title in the card label style. Night palette via the --cc-* variables. */
    var hours = g.hours;
    var m = (WIND && WIND.m1_kn) || [];
    var startMs = WIND.t0 * 1000;
    var H = 190, top = 30, bot = 156;
    var L = 30, R = WP.W - WP.R;
    var pts = [];
    for (var j = 0; j < m.length; j++) {
      var t = startMs + j * 60000 + 30000;
      if (t < g.start || t > g.end) continue;
      pts.push({ t: t, v: m[j] });
    }
    /* gust per 5-min bucket, placed at the bucket midpoint */
    var gp = [], gsrc = (WIND && WIND.gust_kn) || [];
    for (var q = 0; q < gsrc.length; q++) {
      var tg = WIND.t0 * 1000 + q * 300000 + 150000;
      if (tg < g.start || tg > g.end) continue;
      gp.push({ t: tg, v: num(gsrc[q]) ? Number(gsrc[q]) : null });
    }
    var vals = pts.map(function (p) { return p.v; }).filter(num);
    var gvals = gp.map(function (p) { return p.v; }).filter(num);
    var vmax = Math.max(vals.length ? Math.max.apply(null, vals) : 0, gvals.length ? Math.max.apply(null, gvals) : 0, 10);
    var step = vmax * 1.12 <= 60 ? 10 : 20;
    var ymax = Math.max(step, Math.ceil(vmax * 1.12 / step) * step);
    var Y = function (v) { return bot - (bot - top) * v / ymax; };
    var X = function (t) { return L + (R - L) * (t - g.start) / (g.end - g.start); };
    var s = '<svg class="wchart gtrace stdtrace ccwind" viewBox="0 20 ' + WP.W + ' ' + (H - 20) + '" role="img" aria-label="Speed, last ' + hours + ' hours">';
    /* knots scale: gridlines and labels every 10 kn (20 above 60) from 0 */
    for (var kv = 0; kv <= ymax + 1e-9; kv += step) {
      var yk = Y(kv);
      s += '<line x1="' + L + '" y1="' + yk.toFixed(1) + '" x2="' + R + '" y2="' + yk.toFixed(1) + '" stroke="var(--cc-grid)" stroke-width="1"/>';
      s += '<text x="' + (L - 4) + '" y="' + (yk + 3.5).toFixed(1) + '" text-anchor="end" font-size="10.5" fill="var(--cc-muted)">' + kv + '</text>';
    }
    /* segments broken at gaps over 3 min */
    var segs = [], cur = [], prevT = null;
    pts.forEach(function (p) {
      if (!num(p.v)) { if (cur.length) segs.push(cur); cur = []; prevT = null; return; }
      if (prevT !== null && p.t - prevT > 3 * 60000 + 1) { if (cur.length) segs.push(cur); cur = []; }
      cur.push(p);
      prevT = p.t;
    });
    if (cur.length) segs.push(cur);
    /* gold gust band between the average trace and the gust (gust held across each 5-min bucket) */
    function gustAt(t) {
      var best = null;
      for (var z = 0; z < gp.length; z++) { if (gp[z].t - 150000 <= t && t < gp[z].t + 150000) { best = gp[z].v; break; } }
      return best;
    }
    segs.forEach(function (sg) {
      if (sg.length < 2) return;
      var up = [], dn = [];
      sg.forEach(function (p) { var gv = gustAt(p.t); up.push(X(p.t).toFixed(1) + ',' + Y(Math.max(p.v, gv === null ? p.v : gv)).toFixed(1)); dn.unshift(X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1)); });
      s += '<polygon points="' + up.concat(dn).join(' ') + '" fill="var(--cc-gold)" fill-opacity="0.35" stroke="none"/>';
    });
    /* navy fill under the average to 0 */
    segs.forEach(function (sg) {
      if (sg.length < 2) return;
      var line = sg.map(function (p) { return X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1); }).join(' L');
      s += '<path d="M' + X(sg[0].t).toFixed(1) + ',' + Y(0).toFixed(1) + ' L' + line + ' L' + X(sg[sg.length - 1].t).toFixed(1) + ',' + Y(0).toFixed(1) + ' Z" fill="var(--cc-navy)" fill-opacity="0.12" stroke="none"/>';
    });
    /* draw the smoothed line; the gust band and fill above stay on the raw readings. */
    var swin = windSmoothWin(hours);
    var smSegs = segs.map(function (sg) { var sm = rollMean(sg.map(function (p) { return p.v; }), swin); return sg.map(function (p, i) { return { t: p.t, v: sm[i] }; }); });
    smSegs.forEach(function (sg) {
      if (sg.length === 1) { s += '<circle cx="' + X(sg[0].t).toFixed(1) + '" cy="' + Y(sg[0].v).toFixed(1) + '" r="1.5" fill="var(--cc-navy)"/>'; return; }
      s += '<polyline points="' + sg.map(function (p) { return X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1); }).join(' ') + '" fill="none" stroke="var(--cc-navy)" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>';
    });
    var lastSeg = smSegs.length ? smSegs[smSegs.length - 1] : null;
    if (lastSeg && lastSeg.length) { var lp = lastSeg[lastSeg.length - 1]; s += '<circle cx="' + X(lp.t).toFixed(1) + '" cy="' + Y(lp.v).toFixed(1) + '" r="5" fill="var(--cc-navy)"/>'; }
    /* raw highest and lowest readings in the range, marked so smoothing does not hide them */
    var rawPts = [];
    segs.forEach(function (sg) { sg.forEach(function (p) { rawPts.push(p); }); });
    if (rawPts.length) {
      var pMax = rawPts[0], pMin = rawPts[0];
      rawPts.forEach(function (p) { if (p.v > pMax.v) pMax = p; if (p.v < pMin.v) pMin = p; });
      /* marker sits on the smoothed line at the raw extreme's time; the label keeps the raw value. */
      var smAt = function (t) { var v = null; smSegs.forEach(function (sg) { sg.forEach(function (p) { if (p.t === t) v = p.v; }); }); return v === null ? null : v; };
      var yMax = smAt(pMax.t), yMin = smAt(pMin.t);
      s += extremeMark(X(pMax.t), Y(yMax === null ? pMax.v : yMax), Number(pMax.v).toFixed(1), true, L, R, top, bot, 'var(--cc-navy)');
      if (pMin !== pMax) s += extremeMark(X(pMin.t), Y(yMin === null ? pMin.v : yMin), Number(pMin.v).toFixed(1), false, L, R, top, bot, 'var(--cc-navy)');
    }
    /* time labels: hours back, app style */
    s += '<text x="' + L + '" y="' + (bot + 17) + '" font-size="11" fill="var(--cc-muted)">' + hours + ' h ago</text>';
    s += '<text x="' + ((L + R) / 2).toFixed(1) + '" y="' + (bot + 17) + '" text-anchor="middle" font-size="11" fill="var(--cc-muted)">' + (hours / 2) + ' h ago</text>';
    s += '<text x="' + R + '" y="' + (bot + 17) + '" text-anchor="end" font-size="11" fill="var(--cc-muted)">now</text>';
    s += '<text x="' + L + '" y="' + (H - 4) + '" font-size="10.5" fill="var(--cc-muted)">Gold band = gusts above the average</text>';
    return s + '</svg>';
  }
  function dirChart(g) {
    var bs = g.buckets, n = bs.length;
    var H = 150, top = 8, bot = 120;
    var mean = circMean(bs.map(function (b) { return b.dir; }));
    var pts = bs.map(function (b) {
      if (!num(b.dir) || mean === null) return null;
      return mean + (((b.dir - mean + 540) % 360) - 180);
    });
    var vals = pts.filter(function (v) { return v !== null; });
    var s = '<svg class="wchart" viewBox="0 0 ' + WP.W + ' ' + H + '" role="img" aria-label="True wind direction over time">';
    var X = xScale();
    if (!vals.length) {
      s += '<text x="' + (WP.W / 2) + '" y="60" text-anchor="middle" font-size="12" fill="var(--muted)">No direction data</text>';
      return s + timeAxis(g, bot, g.hours) + '</svg>';
    }
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    var mid = (lo + hi) / 2;
    var span = Math.max(hi - lo, 40) * 1.25;
    lo = mid - span / 2; hi = mid + span / 2;
    /* make sure at least one cardinal gridline is inside, expanding if needed */
    /* bracket the data with the cardinal gridlines below and above it, so N/E/S/W lines frame the plot */
    var below = Math.floor((Math.min.apply(null, vals) - 0.01) / 90) * 90;
    var above = Math.ceil((Math.max.apply(null, vals) + 0.01) / 90) * 90;
    lo = Math.min(lo, below - 6);
    hi = Math.max(hi, above + 6);
    var Y = function (v) { return bot - (bot - top) * (v - lo) / (hi - lo); };
    var names = { 0: 'N', 90: 'E', 180: 'S', 270: 'W' };
    for (var c = Math.ceil(lo / 90) * 90; c <= hi; c += 90) {
      var y = Y(c);
      var nm = names[((c % 360) + 360) % 360];
      s += '<line x1="' + WP.L + '" y1="' + y.toFixed(1) + '" x2="' + (WP.W - WP.R) + '" y2="' + y.toFixed(1) + '" stroke="var(--faint)" stroke-width="1" stroke-dasharray="3 3" opacity=".8"/>';
      s += '<text x="' + (WP.L - 4) + '" y="' + (y + 3.5).toFixed(1) + '" text-anchor="end" font-size="10.5" font-weight="700" fill="var(--muted)">' + nm + '</text>';
      s += '<text x="' + (WP.W - WP.R) + '" y="' + (y - 3).toFixed(1) + '" text-anchor="end" font-size="9" fill="var(--faint)">' + (((c % 360) + 360) % 360) + '°</text>';
    }
    /* 45-degree minor lines if spacing allows */
    if ((hi - lo) < 200) {
      for (var c2 = Math.ceil(lo / 45) * 45; c2 <= hi; c2 += 45) {
        if (c2 % 90 === 0) continue;
        var y2 = Y(c2);
        s += '<line x1="' + WP.L + '" y1="' + y2.toFixed(1) + '" x2="' + (WP.W - WP.R) + '" y2="' + y2.toFixed(1) + '" stroke="var(--stroke)" stroke-width="1"/>';
        s += '<text x="' + (WP.L - 4) + '" y="' + (y2 + 3.5).toFixed(1) + '" text-anchor="end" font-size="9.5" fill="var(--faint)">' + (((c2 % 360) + 360) % 360) + '°</text>';
      }
    }
    var slot = (WP.W - WP.L - WP.R) / n;
    var segs = [], cur = [];
    pts.forEach(function (v, i) {
      if (v === null) { if (cur.length) segs.push(cur); cur = []; return; }
      cur.push([WP.L + slot * (i + 0.5), Y(v)]);
    });
    if (cur.length) segs.push(cur);
    segs.forEach(function (sg) {
      if (sg.length > 1) s += '<polyline points="' + sg.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ') + '" fill="none" stroke="var(--sky)" stroke-width="1.6" stroke-linejoin="round" opacity=".85"/>';
    });
    var rr = n > 60 ? 1.7 : (n > 30 ? 2.2 : 2.8);
    pts.forEach(function (v, i) {
      if (v === null) return;
      s += '<circle cx="' + (WP.L + slot * (i + 0.5)).toFixed(1) + '" cy="' + Y(v).toFixed(1) + '" r="' + rr + '" fill="var(--sky)"/>';
    });
    s += timeAxis(g, bot, g.hours);
    return s + '</svg>';
  }
  function dirSummary(g, hours) {
    var bs = g.buckets.filter(function (b) { return num(b.dir); });
    if (bs.length < 4) return '';
    var k = Math.max(2, Math.round(g.buckets.length * 0.15));
    var withDir = g.buckets;
    var head = [], tail = [];
    for (var i = 0; i < withDir.length && head.length < k; i++) if (num(withDir[i].dir)) head.push(withDir[i].dir);
    for (var j = withDir.length - 1; j >= 0 && tail.length < k; j--) if (num(withDir[j].dir)) tail.push(withDir[j].dir);
    var a = circMean(head), b = circMean(tail);
    if (a === null || b === null) return '';
    var d = ((b - a + 540) % 360) - 180;
    var span = 'in the last ' + hours + ' h';
    var from = cpt(a), to = cpt(b);
    if (Math.abs(d) < 5) return 'Steady ' + span + ' (' + from + ', about ' + Math.round(b) + '° T)';
    var verb = d > 0 ? 'Veered' : 'Backed';
    var pts = from === to ? Math.round(a) + '° to ' + Math.round(b) + '° T' : from + ' to ' + to;
    return verb + ' ' + Math.round(Math.abs(d)) + '° ' + span + ' (' + pts + ')';
  }
  /* ===== Wind card, Option 3 "Tempest WeatherFlow Clean Instrument Cards" =====
     Three raised icon KPI tiles, pill range selector, inset speed+gust panel and inset direction panel with a compact compass.
     Chart geometry is 1 SVG unit = 1 CSS px (viewBox width set from the measured card width), so axis text never stretches. */
  var W3_LASTW = 0;
  function w3Width() {
    var el = document.querySelector('#home .windhero');
    var w = el ? el.clientWidth : 0;
    if (w > 40) { W3_LASTW = w; return w - 32; }
    if (W3_LASTW > 40) return W3_LASTW - 32;
    var vw = window.innerWidth || 390;
    return Math.max(240, Math.min(vw, 760) - 52);
  }
  function w3Icon(name, size) {
    var p = {
      wind: '<path d="M3 8h10a2.5 2.5 0 1 0-2.5-2.5"/><path d="M3 12h15a2.5 2.5 0 1 1-2.5 2.5"/><path d="M3 16h7a2 2 0 1 1-2 2"/>',
      gust: '<path d="M3 9h9a2.5 2.5 0 1 0-2.5-2.5"/><path d="M3 13h12"/><path d="M17.5 10.5 21 13l-3.5 2.5"/><path d="M3 17h6a2 2 0 1 1-2 2"/>',
      compass: '<path d="M12 21V4"/><path d="m6 10 6-6 6 6"/>'
    };
    return '<svg class="w3ic" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + p[name] + '</svg>';
  }
  function beaufort(kn) {
    if (!num(kn)) return '';
    var v = Number(kn);
    if (v < 1) return 'Calm';
    if (v < 4) return 'Light air';
    if (v < 7) return 'Light breeze';
    if (v < 11) return 'Gentle breeze';
    if (v < 17) return 'Moderate breeze';
    if (v < 22) return 'Fresh breeze';
    if (v < 28) return 'Strong breeze';
    if (v < 34) return 'Near gale';
    if (v < 41) return 'Gale';
    if (v < 48) return 'Strong gale';
    if (v < 56) return 'Storm';
    if (v < 64) return 'Violent storm';
    return 'Hurricane force';
  }
  function w3Band(v) {
    if (v < 10) return 'var(--wb1)';
    if (v < 15) return 'var(--wb2)';
    if (v < 20) return 'var(--wb3)';
    if (v < 25) return 'var(--wb4)';
    return 'var(--wb5)';
  }
  function w3Polar(cx, cy, r, deg) {
    var a = (deg - 90) * Math.PI / 180;
    return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
  }
  function w3Mark(x, y, label, above, L, R, top, bot, color) {
    var ly = above ? y - 6 : y + 13;
    if (ly < top + 9) ly = y + 13;
    if (ly > bot - 2) ly = y - 6;
    var anchor = 'middle', lx = x;
    if (x < L + 14) { anchor = 'start'; lx = x + 2; }
    if (x > R - 14) { anchor = 'end'; lx = x - 2; }
    return '<circle class="wxdot" cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="2.5" fill="var(--card-solid)" stroke="' + color + '" stroke-width="1.4"/>' +
      '<text class="wxlbl" x="' + lx.toFixed(1) + '" y="' + ly.toFixed(1) + '" text-anchor="' + anchor + '" font-size="12.5" font-weight="700" fill="' + color + '" stroke="var(--cc-bg)" stroke-width="3" paint-order="stroke" stroke-linejoin="round">' + label + '</text>';
  }
  function w3TimeAxis(g, W, y, L, R) {
    return '<text x="' + L + '" y="' + y + '" font-size="12.5" fill="var(--cc-muted)">' + g.hours + ' h ago</text>' +
      '<text x="' + ((L + R) / 2).toFixed(1) + '" y="' + y + '" text-anchor="middle" font-size="12.5" fill="var(--cc-muted)">' + (g.hours / 2) + ' h ago</text>' +
      '<text x="' + R + '" y="' + y + '" text-anchor="end" font-size="12.5" fill="var(--cc-muted)">now</text>';
  }
  /* Speed + gust chart: same data rules as garminSpeedChart (1-min true wind, smoothed line, gold gust band, raw high/low callouts). */
  function w3SpeedChart(g, W) {
    var hours = g.hours;
    var m = (WIND && WIND.m1_kn) || [];
    var startMs = WIND.t0 * 1000;
    var H = W >= 560 ? 190 : 150, top = 16, bot = H - 24;
    var L = 30, R = W - 6;
    var pts = [];
    for (var j = 0; j < m.length; j++) {
      var t = startMs + j * 60000 + 30000;
      if (t < g.start || t > g.end) continue;
      pts.push({ t: t, v: num(m[j]) ? Number(m[j]) : null });
    }
    var gp = [], gsrc = (WIND && WIND.gust_kn) || [];
    for (var q = 0; q < gsrc.length; q++) {
      var tg = WIND.t0 * 1000 + q * 300000 + 150000;
      if (tg < g.start || tg > g.end) continue;
      gp.push({ t: tg, v: num(gsrc[q]) ? Number(gsrc[q]) : null });
    }
    var vals = pts.map(function (p) { return p.v; }).filter(num);
    var gvals = gp.map(function (p) { return p.v; }).filter(num);
    var s = '<svg class="wchart w3c" viewBox="0 0 ' + W + ' ' + H + '" width="' + W + '" height="' + H + '" role="img" aria-label="Speed and gusts, last ' + hours + ' hours">';
    if (!vals.length) return s + '<text x="' + (W / 2) + '" y="' + (H / 2) + '" text-anchor="middle" font-size="11" fill="var(--cc-muted)">No speed data</text></svg>';
    var vmax = Math.max(Math.max.apply(null, vals), gvals.length ? Math.max.apply(null, gvals) : 0, 10);
    var step = vmax * 1.12 <= 60 ? 10 : 20;
    var ymax = Math.max(step, Math.ceil(vmax * 1.12 / step) * step);
    var Y = function (v) { return bot - (bot - top) * v / ymax; };
    var X = function (t) { return L + (R - L) * (t - g.start) / (g.end - g.start); };
    for (var kv = 0; kv <= ymax + 1e-9; kv += step) {
      var yk = Y(kv);
      s += '<line x1="' + L + '" y1="' + yk.toFixed(1) + '" x2="' + R + '" y2="' + yk.toFixed(1) + '" stroke="var(--cc-grid)" stroke-width="1" vector-effect="non-scaling-stroke"/>';
      s += '<text x="' + (L - 6) + '" y="' + (yk + 4.5).toFixed(1) + '" text-anchor="end" font-size="12.5" fill="var(--cc-muted)">' + kv + '</text>';
    }
    var segs = [], cur = [], prevT = null;
    pts.forEach(function (p) {
      if (p.v === null) { if (cur.length) segs.push(cur); cur = []; prevT = null; return; }
      if (prevT !== null && p.t - prevT > 3 * 60000 + 1) { if (cur.length) segs.push(cur); cur = []; }
      cur.push(p);
      prevT = p.t;
    });
    if (cur.length) segs.push(cur);
    function gustAt(t) {
      for (var z = 0; z < gp.length; z++) { if (gp[z].t - 150000 <= t && t < gp[z].t + 150000) return gp[z].v; }
      return null;
    }
    segs.forEach(function (sg) {
      if (sg.length < 2) return;
      var up = [], dn = [];
      sg.forEach(function (p) { var gv = gustAt(p.t); up.push(X(p.t).toFixed(1) + ',' + Y(Math.max(p.v, gv === null ? p.v : gv)).toFixed(1)); dn.unshift(X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1)); });
      s += '<polygon points="' + up.concat(dn).join(' ') + '" fill="var(--cc-gold)" fill-opacity="0.32" stroke="none"/>';
    });
    segs.forEach(function (sg) {
      if (sg.length < 2) return;
      var line = sg.map(function (p) { return X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1); }).join(' L');
      s += '<path d="M' + X(sg[0].t).toFixed(1) + ',' + Y(0).toFixed(1) + ' L' + line + ' L' + X(sg[sg.length - 1].t).toFixed(1) + ',' + Y(0).toFixed(1) + ' Z" fill="var(--cc-navy)" fill-opacity="0.07" stroke="none"/>';
    });
    var swin = windSmoothWin(hours);
    var smSegs = segs.map(function (sg) { var sm = rollMean(sg.map(function (p) { return p.v; }), swin); return sg.map(function (p, i) { return { t: p.t, v: sm[i] }; }); });
    smSegs.forEach(function (sg) {
      if (sg.length === 1) { s += '<circle cx="' + X(sg[0].t).toFixed(1) + '" cy="' + Y(sg[0].v).toFixed(1) + '" r="1.5" fill="var(--cc-navy)"/>'; return; }
      s += '<polyline class="w3ln" points="' + sg.map(function (p) { return X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1); }).join(' ') + '" fill="none" stroke="var(--cc-navy)" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>';
    });
    var lastSeg = smSegs.length ? smSegs[smSegs.length - 1] : null;
    if (lastSeg && lastSeg.length) { var lp = lastSeg[lastSeg.length - 1]; s += '<circle cx="' + X(lp.t).toFixed(1) + '" cy="' + Y(lp.v).toFixed(1) + '" r="3" fill="var(--cc-navy)" stroke="var(--cc-bg)" stroke-width="1.2"/>'; }
    var rawPts = [];
    segs.forEach(function (sg) { sg.forEach(function (p) { rawPts.push(p); }); });
    if (rawPts.length) {
      var pMax = rawPts[0], pMin = rawPts[0];
      rawPts.forEach(function (p) { if (p.v > pMax.v) pMax = p; if (p.v < pMin.v) pMin = p; });
      var smAt = function (t) { var v = null; smSegs.forEach(function (sg) { sg.forEach(function (p) { if (p.t === t) v = p.v; }); }); return v === null ? null : v; };
      var yMax = smAt(pMax.t), yMin = smAt(pMin.t);
      s += w3Mark(X(pMax.t), Y(yMax === null ? pMax.v : yMax), Number(pMax.v).toFixed(1), true, L, R, top, bot, 'var(--cc-navy)');
      if (pMin !== pMax) s += w3Mark(X(pMin.t), Y(yMin === null ? pMin.v : yMin), Number(pMin.v).toFixed(1), false, L, R, top, bot, 'var(--cc-navy)');
    }
    s += w3TimeAxis(g, W, H - 6, L, R);
    return s + '</svg>';
  }
  /* Direction data for the window: raw 1-min directions, unwrapped, plus the smoothed line (same rules as twdStrip). */
  function w3DirData(g) {
    var startMs = WIND.t0 * 1000;
    var src = WIND.d1_deg, step = 60000;
    if (!src) { src = WIND.dir_deg || []; step = 300000; }
    var pts = [];
    for (var j = 0; j < src.length; j++) {
      var t = startMs + j * step + step / 2;
      if (t < g.start || t > g.end) continue;
      pts.push({ t: t, v: num(src[j]) ? Number(src[j]) : null });
    }
    var dirs = pts.filter(function (p) { return p.v !== null; }).map(function (p) { return p.v; });
    if (!dirs.length) return null;
    var mean = circMean(dirs);
    var prevU = null;
    var un = pts.map(function (p) {
      if (p.v === null) { prevU = null; return { t: p.t, v: null }; }
      var v;
      if (prevU === null) { v = mean + (((p.v - mean + 540) % 360) - 180); prevU = v; return { t: p.t, v: v }; }
      var dd = ((p.v - (((prevU % 360) + 360) % 360) + 540) % 360) - 180;
      v = prevU + dd; prevU = v;
      return { t: p.t, v: v };
    });
    var dwin = windSmoothWin(g.hours);
    var runs = [], run = [], prevT0 = null;
    pts.forEach(function (p) {
      if (p.v === null) { if (run.length) runs.push(run); run = []; prevT0 = null; return; }
      if (prevT0 !== null && p.t - prevT0 > step * 3 + 1) { if (run.length) runs.push(run); run = []; }
      run.push(p); prevT0 = p.t;
    });
    if (run.length) runs.push(run);
    var sm = [];
    runs.forEach(function (rn) {
      var smv = rollCirc(rn.map(function (p) { return p.v; }), dwin);
      var prevS = null;
      rn.forEach(function (p, i) {
        var v, brk = false;
        if (prevS === null) { v = mean + (((smv[i] - mean + 540) % 360) - 180); }
        else {
          var dd = ((smv[i] - (((prevS % 360) + 360) % 360) + 540) % 360) - 180;
          v = prevS + dd; brk = Math.abs(dd) > 90;
        }
        prevS = v;
        sm.push({ t: p.t, v: v, brk: brk });
      });
      sm.push({ t: null, v: null, brk: false });
    });
    var rawU = un.filter(function (p) { return p.v !== null; });
    var dMax = rawU[0], dMin = rawU[0];
    rawU.forEach(function (p) { if (p.v > dMax.v) dMax = p; if (p.v < dMin.v) dMin = p; });
    return { pts: pts, un: un, sm: sm, step: step, rawU: rawU, dMin: dMin, dMax: dMax, uv: rawU.map(function (p) { return p.v; }) };
  }
  function w3DirChart(g, W, D) {
    var hours = g.hours;
    var H = W >= 560 ? 154 : 122, top = 14, bot = H - 24;
    var L = 36, R = W - 6;
    var s = '<svg class="wchart w3c" viewBox="0 0 ' + W + ' ' + H + '" width="' + W + '" height="' + H + '" role="img" aria-label="Direction, last ' + hours + ' hours">';
    if (!D) return s + '<text x="' + (W / 2) + '" y="' + (H / 2) + '" text-anchor="middle" font-size="11" fill="var(--cc-muted)">No direction data</text></svg>';
    var lo = Math.min.apply(null, D.uv) - 12, hi = Math.max.apply(null, D.uv) + 12;
    if (hi - lo < 100) { var mid = (hi + lo) / 2; lo = mid - 50; hi = mid + 50; }
    var Y = function (v) { return bot - (bot - top) * (v - lo) / (hi - lo); };
    var X = function (t) { return L + (R - L) * (t - g.start) / (g.end - g.start); };
    for (var tv = Math.floor(lo / 45) * 45; tv <= hi; tv += 45) {
      if (!(lo + 6 < tv && tv < hi - 6)) continue;
      var y = Y(tv), nrm = ((Math.round(tv) % 360) + 360) % 360;
      s += '<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + R + '" y2="' + y.toFixed(1) + '" stroke="var(--cc-grid)" stroke-width="1" vector-effect="non-scaling-stroke"/>';
      s += '<text x="0" y="' + (y + 4.5).toFixed(1) + '" font-size="12.5" font-weight="700" fill="var(--cc-muted)">' + CP[Math.round(nrm / 22.5) % 16] + '</text>';
    }
    var segs = [], cur = [], prevT = null;
    D.sm.forEach(function (p) {
      if (p.v === null) { if (cur.length) segs.push(cur); cur = []; prevT = null; return; }
      if (prevT !== null && p.t - prevT > D.step * 3 + 1) { if (cur.length) segs.push(cur); cur = []; }
      if (p.brk && cur.length) { segs.push(cur); cur = []; }
      cur.push(X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1));
      prevT = p.t;
    });
    if (cur.length) segs.push(cur);
    segs.forEach(function (sg) { if (sg.length > 1) s += '<polyline class="w3ln" points="' + sg.join(' ') + '" fill="none" stroke="var(--cc-teal)" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>'; });
    var deg = function (v) { return Math.round(((v % 360) + 360) % 360) + '\u00b0'; };
    var smDirAt = function (t) { var v = null; D.sm.forEach(function (p) { if (p.t === t && p.v !== null) v = p.v; }); return v; };
    var dyMax = smDirAt(D.dMax.t), dyMin = smDirAt(D.dMin.t);
    s += w3Mark(X(D.dMax.t), Y(dyMax === null ? D.dMax.v : dyMax), deg(D.dMax.v), true, L, R, top, bot, 'var(--cc-teal)');
    if (D.dMin !== D.dMax) s += w3Mark(X(D.dMin.t), Y(dyMin === null ? D.dMin.v : dyMin), deg(D.dMin.v), false, L, R, top, bot, 'var(--cc-teal)');
    s += w3TimeAxis(g, W, H - 5, L, R);
    return s + '</svg>';
  }
  /* Compact compass: live wind arrow pointing inward from where the wind comes, gold arc = window's direction range. */
  function w3Compass(dir, D, size) {
    var c = 60, s = '<svg class="w3compass" viewBox="0 0 120 120" width="' + size + '" height="' + size + '" role="img" aria-label="' + (num(dir) ? 'Wind from ' + Math.round(dir) + ' degrees true' : 'Wind direction') + '">';
    s += '<circle cx="60" cy="60" r="57" fill="var(--card-solid)" stroke="var(--cc-grid)" stroke-width="1"/>';
    for (var a = 0; a < 360; a += 15) {
      var major = a % 90 === 0, mid = a % 30 === 0;
      var p0 = w3Polar(c, c, 56, a), p1 = w3Polar(c, c, major ? 48 : mid ? 50 : 52.5, a);
      s += '<line x1="' + p0[0].toFixed(1) + '" y1="' + p0[1].toFixed(1) + '" x2="' + p1[0].toFixed(1) + '" y2="' + p1[1].toFixed(1) + '" stroke="' + (major ? 'var(--cc-ink)' : 'var(--cc-muted)') + '" stroke-opacity="' + (major ? '0.8' : '0.45') + '" stroke-width="' + (major ? 1.4 : 0.8) + '" stroke-linecap="round"/>';
    }
    if (D && D.dMin !== D.dMax) {
      var a0 = ((D.dMin.v % 360) + 360) % 360, span = D.dMax.v - D.dMin.v;
      if (span >= 359) span = 359;
      var q0 = w3Polar(c, c, 42, a0), q1 = w3Polar(c, c, 42, a0 + span);
      s += '<path d="M' + q0[0].toFixed(1) + ',' + q0[1].toFixed(1) + ' A42,42 0 ' + (span > 180 ? 1 : 0) + ' 1 ' + q1[0].toFixed(1) + ',' + q1[1].toFixed(1) + '" fill="none" stroke="var(--cc-gold)" stroke-width="5" stroke-linecap="round" opacity="0.55"/>';
    }
    [['N', 0], ['E', 90], ['S', 180], ['W', 270]].forEach(function (l) {
      if (num(dir) && Math.abs(((l[1] - dir + 540) % 360) - 180) <= 22) return;
      var q = w3Polar(c, c, 27, l[1]);
      s += '<text x="' + q[0].toFixed(1) + '" y="' + (q[1] + 3.5).toFixed(1) + '" text-anchor="middle" font-size="' + (l[0] === 'N' ? 12.5 : 11) + '" font-weight="' + (l[0] === 'N' ? 800 : 600) + '" fill="' + (l[0] === 'N' ? 'var(--cc-rust)' : 'var(--cc-muted)') + '">' + l[0] + '</text>';
    });
    if (num(dir)) {
      s += '<g transform="rotate(' + Number(dir).toFixed(1) + ' 60 60)">' +
        '<line x1="60" y1="15" x2="60" y2="48" stroke="var(--cc-teal)" stroke-width="2.25" stroke-linecap="round"/>' +
        '<path d="M60 56 L54.5 45 L65.5 45 Z" fill="var(--cc-teal)"/>' +
        '<circle cx="60" cy="15" r="3.2" fill="var(--card-solid)" stroke="var(--cc-teal)" stroke-width="1.75"/></g>';
      s += '<circle cx="60" cy="60" r="14.5" fill="var(--card-solid)" stroke="var(--cc-grid)" stroke-width="1"/>';
      s += '<text x="60" y="59.5" text-anchor="middle" font-size="12" font-weight="800" fill="var(--cc-navy)">' + Math.round(dir) + '\u00b0</text>';
      s += '<text x="60" y="70" text-anchor="middle" font-size="9" font-weight="600" fill="var(--cc-muted)">' + cpt(dir) + '</text>';
    } else {
      s += '<circle cx="60" cy="60" r="3" fill="var(--cc-muted)"/>';
    }
    return s + '</svg>';
  }
  function windHeroCard(d) {
    var w = d.wind || {};
    var hours = windRange();
    var seg = '<div class="seg w3seg" role="group" aria-label="Wind history range">' + WIND_RANGES.map(function (h) {
      return '<button type="button" data-wind="' + h + '"' + (h === hours ? ' class="sel" aria-pressed="true"' : ' aria-pressed="false"') + '>' + h + ' h</button>';
    }).join('') + '</div>';
    var spd = num(w.value) ? Number(w.value) : null, gst = num(w.gust_kn) ? Number(w.gust_kn) : null;
    var dir = num(w.dir_deg) ? Number(w.dir_deg) : null;
    var bf = beaufort(spd);
    var gustNote = (spd !== null && gst !== null) ? (gst > spd ? '+' + (gst - spd).toFixed(1) + ' kn over avg' : 'steady') : '';
    var dirName = dir !== null ? (w.dir_compass ? esc(w.dir_compass) : cpt(dir)) : '';
    var body = '<div class="w3top">' + seg + '</div>';
    body += '<div class="w3kpis">' +
      '<div class="w3kpi"><div class="w3kh"><span class="w3badge">' + w3Icon('wind', 14) + '</span><span class="w3kl">Speed</span></div>' +
        '<div class="w3krow"><div class="w3kv">' + (spd !== null ? spd.toFixed(1) : '--') + '<span class="u">kn</span></div>' +
        '<div class="w3ks">' + (bf ? '<span class="w3bf" style="background:color-mix(in srgb, ' + w3Band(spd) + ' 20%, transparent)">' + bf + '</span>' : '<span class="w3sub">10 min avg</span>') + '</div></div></div>' +
      '<div class="w3kpi"><div class="w3kh"><span class="w3badge">' + w3Icon('gust', 14) + '</span><span class="w3kl">Gust, last 10 min</span></div>' +
        '<div class="w3krow"><div class="w3kv">' + (gst !== null ? gst.toFixed(1) : '--') + '<span class="u">kn</span></div>' +
        '<div class="w3ks"><span class="w3sub">' + gustNote + '</span></div></div></div>' +
      '<div class="w3kpi"><div class="w3kh"><span class="w3badge w3badgedir">' + '<span class="w3rot"' + (dir !== null ? ' style="transform:rotate(' + dir.toFixed(0) + 'deg)"' : '') + '>' + w3Icon('compass', 14) + '</span></span><span class="w3kl">Direction</span></div>' +
        '<div class="w3krow"><div class="w3kv">' + (dir !== null ? Math.round(dir) : '--') + '<span class="u">\u00b0 T</span></div>' +
        '<div class="w3ks"><span class="w3sub">' + (dir !== null ? 'from the ' + dirName : '') + '</span></div></div></div>' +
      '</div>';
    var g = windBuckets(hours);
    if (!g) {
      body += '<div class="note" style="padding:18px 0">Loading wind history\u2026</div>';
    } else {
      g.hours = hours;
      var W = Math.round(w3Width());
      var bs = g.buckets;
      var av = bs.map(function (b) { return b.avg; }).filter(num);
      var gs = bs.map(function (b) { return b.gust; }).filter(num);
      var mean = av.length ? av.reduce(function (a, b) { return a + b; }, 0) / av.length : null;
      var mx = gs.length ? Math.max.apply(null, gs) : null;
      var sum = dirSummary(g, hours);
      var D = w3DirData(g);
      var rng = '';
      if (D) {
        var lo = Math.round(((D.dMin.v % 360) + 360) % 360), hi = Math.round(((D.dMax.v % 360) + 360) % 360);
        rng = lo + '\u00b0\u2013' + hi + '\u00b0';
      }
      var legend = '<span class="w3leg"><span><i class="w3ll"></i>Average</span><span><i class="w3lb"></i>Gust range</span></span>';
      body += '<div class="w3panel"><div class="w3ph"><span class="w3pt">Last ' + hours + ' h \u00b7 kn</span>' + legend + '</div>' + w3SpeedChart(g, W - 16) + '</div>';
      var csize = W >= 560 ? 112 : 84;
      body += '<div class="w3panel w3dirp"><div class="w3dcol"><div class="w3ph"><span class="w3pt">Direction</span>' + (rng ? '<span class="w3rng">' + rng + '</span>' : '') + '</div>' +
        w3DirChart(g, W - 16 - csize - 8, D) + '</div><div class="w3cwrap">' + w3Compass(dir, D, csize) + '</div></div>';
      body += '<div class="wstats w3foot"><span>Average, ' + hours + ' h <b>' + f(mean, 1) + ' kn</b></span><span>Max gust, ' + hours + ' h <b>' + f(mx, 1) + ' kn</b></span></div>';
      if (sum) body += '<div class="wsum w3sum">' + esc(sum) + '</div>';
    }
    body += asof([['Wind', w]]);
    return card('Wind', I.wind, body, '#/weather', 'windhero w3');
  }
  /* Re-render when the Wind card's width changes (rotation, iPad split view) so charts keep 1 unit = 1 px. */
  (function () {
    var last = 0, t = null;
    function chk() {
      var el = document.querySelector('#home .windhero');
      if (!el) return;
      var w = el.clientWidth;
      if (w > 40 && last && Math.abs(w - last) > 2 && typeof DATA !== 'undefined' && DATA) { last = w; render(DATA); return; }
      if (w > 40) last = w;
    }
    window.addEventListener('resize', function () { clearTimeout(t); t = setTimeout(chk, 150); });
    window.addEventListener('orientationchange', function () { clearTimeout(t); t = setTimeout(chk, 300); });
  })();
  function loadWind() {
    fetch('/api/wind', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { WIND = j; if (DATA) render(DATA); }).catch(function () {});
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('button[data-wind]') : null;
    if (!b) return;
    // The wind range buttons sit inside the Wind tile link to Weather: change the range, do not navigate.
    e.preventDefault(); e.stopPropagation();
    var h = parseInt(b.dataset.wind, 10);
    try { localStorage.setItem(WIND_KEY, String(h)); } catch (err) {}
    if (new URLSearchParams(location.search).get('wind')) {
      var u = new URL(location.href); u.searchParams.delete('wind'); history.replaceState(null, '', u.toString());
    }
    if (DATA) render(DATA);
  });


  /* ---------- Garmin TWD strip (vertical time, direction across) ---------- */
  function twdStrip(g, currentDir) {
    /* styled like the conditions card WIND DIRECTION tile (conditions_card.py): time along x,
       unwrapped direction on y, teal line lw 3.0 round caps, no dots, horizontal gridlines every 45 deg (#e4dfd6, lw 1.0)
       labelled with the bold compass point and the degrees true, muted; min span 100 deg padded 12; no spines or plot background. */
    var hours = g.hours;
    var startMs = WIND.t0 * 1000;
    var src = WIND.d1_deg, step = 60000;
    if (!src) { src = WIND.dir_deg || []; step = 300000; }
    var pts = [];
    for (var j = 0; j < src.length; j++) {
      var t = startMs + j * step + step / 2;
      if (t < g.start || t > g.end) continue;
      pts.push({ t: t, v: num(src[j]) ? Number(src[j]) : null });
    }
    var W = WP.W, Hh = 170, top = 28, bot = 140, L = 62, R = W - 8;
    var s = '<svg class="wchart gtrace twd stdtrace ccdir" viewBox="0 20 ' + W + ' ' + (Hh - 20) + '" role="img" aria-label="Direction, last ' + hours + ' hours">';
    var dirs = pts.filter(function (p) { return p.v !== null; }).map(function (p) { return p.v; });
    if (!dirs.length) return s + '<text x="' + (W / 2) + '" y="90" text-anchor="middle" font-size="11" fill="var(--cc-muted)">No direction data</text></svg>';
    var mean = circMean(dirs);
    /* unwrap each point against the previous one (the mean-based unwrap flipped points more than
       180 deg from the mean to the far side, drawing the vertical bars); a gap in the data restarts from the mean. */
    var prevU = null;
    var un = pts.map(function (p) {
      if (p.v === null) { prevU = null; return { t: p.t, v: null, brk: false }; }
      var v;
      if (prevU === null) { v = mean + (((p.v - mean + 540) % 360) - 180); return (prevU = v, { t: p.t, v: v, brk: false }); }
      var dd = ((p.v - (((prevU % 360) + 360) % 360) + 540) % 360) - 180;
      v = prevU + dd; prevU = v;
      return { t: p.t, v: v, brk: Math.abs(dd) > 90 };
    });
    var uv = un.filter(function (p) { return p.v !== null; }).map(function (p) { return p.v; });
    var lo = Math.min.apply(null, uv) - 12, hi = Math.max.apply(null, uv) + 12;
    if (hi - lo < 100) { var mid = (hi + lo) / 2; lo = mid - 50; hi = mid + 50; }
    var Y = function (v) { return bot - (bot - top) * (v - lo) / (hi - lo); };
    var X = function (t) { return L + (R - L) * (t - g.start) / (g.end - g.start); };
    var C16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
    for (var tv = Math.floor(lo / 45) * 45; tv <= hi; tv += 45) {
      if (!(lo + 6 < tv && tv < hi - 6)) continue;
      var y = Y(tv), nrm = ((Math.round(tv) % 360) + 360) % 360;
      s += '<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + R + '" y2="' + y.toFixed(1) + '" stroke="var(--cc-grid)" stroke-width="1"/>';
      s += '<text x="0" y="' + (y + 4).toFixed(1) + '" font-size="12" font-weight="700" fill="var(--cc-muted)">' + C16[Math.round(nrm / 22.5) % 16] + '</text>';
      s += '<text x="34" y="' + (y + 4).toFixed(1) + '" font-size="10.5" fill="var(--cc-muted)">' + nrm + '\u00b0</text>';
    }
    /* smooth with a centered circular mean on the raw directions, then unwrap the smoothed
       series with the same previous-point rule, so the 360/0 wrap still breaks the line instead of drawing bars. */
    var dwin = windSmoothWin(hours);
    var runs = [], run = [], prevT0 = null;
    pts.forEach(function (p) {
      if (p.v === null) { if (run.length) runs.push(run); run = []; prevT0 = null; return; }
      if (prevT0 !== null && p.t - prevT0 > step * 3 + 1) { if (run.length) runs.push(run); run = []; }
      run.push(p); prevT0 = p.t;
    });
    if (run.length) runs.push(run);
    var smPts = [];
    runs.forEach(function (rn) {
      var sm = rollCirc(rn.map(function (p) { return p.v; }), dwin);
      rn.forEach(function (p, i) { smPts.push({ t: p.t, v: sm[i] }); });
      smPts.push({ t: null, v: null });
    });
    var prevS = null;
    var smUn = smPts.map(function (p) {
      if (p.v === null) { prevS = null; return { t: null, v: null, brk: false }; }
      var v;
      if (prevS === null) { v = mean + (((p.v - mean + 540) % 360) - 180); return (prevS = v, { t: p.t, v: v, brk: false }); }
      var dd = ((p.v - (((prevS % 360) + 360) % 360) + 540) % 360) - 180;
      v = prevS + dd; prevS = v;
      return { t: p.t, v: v, brk: Math.abs(dd) > 90 };
    });
    var segs = [], cur = [], prevT = null;
    smUn.forEach(function (p) {
      if (p.v === null) { if (cur.length) segs.push(cur); cur = []; prevT = null; return; }
      if (prevT !== null && p.t - prevT > step * 3 + 1) { if (cur.length) segs.push(cur); cur = []; }
      if (p.brk && cur.length) { segs.push(cur); cur = []; }
      cur.push(X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1));
      prevT = p.t;
    });
    if (cur.length) segs.push(cur);
    segs.forEach(function (sg) { if (sg.length > 1) s += '<polyline points="' + sg.join(' ') + '" fill="none" stroke="var(--cc-teal)" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'; });
    /* raw lowest and highest unwrapped direction in the range */
    var rawU = un.filter(function (p) { return p.v !== null; });
    if (rawU.length) {
      var dMax = rawU[0], dMin = rawU[0];
      rawU.forEach(function (p) { if (p.v > dMax.v) dMax = p; if (p.v < dMin.v) dMin = p; });
      var deg = function (v) { return Math.round(((v % 360) + 360) % 360) + '\u00b0'; };
      /* marker sits on the smoothed line at the raw extreme's time; the label keeps the raw value. */
      var smDirAt = function (t) { var v = null; smUn.forEach(function (p) { if (p.t === t && p.v !== null) v = p.v; }); return v; };
      var dyMax = smDirAt(dMax.t), dyMin = smDirAt(dMin.t);
      s += extremeMark(X(dMax.t), Y(dyMax === null ? dMax.v : dyMax), deg(dMax.v), true, L, R, top, bot, 'var(--cc-teal)');
      if (dMin !== dMax) s += extremeMark(X(dMin.t), Y(dyMin === null ? dMin.v : dyMin), deg(dMin.v), false, L, R, top, bot, 'var(--cc-teal)');
    }
    s += '<text x="' + L + '" y="' + (bot + 17) + '" font-size="11" fill="var(--cc-muted)">' + hours + ' h ago</text>';
    s += '<text x="' + ((L + R) / 2).toFixed(1) + '" y="' + (bot + 17) + '" text-anchor="middle" font-size="11" fill="var(--cc-muted)">' + (hours / 2) + ' h ago</text>';
    s += '<text x="' + R + '" y="' + (bot + 17) + '" text-anchor="end" font-size="11" fill="var(--cc-muted)">now</text>';
    return s + '</svg>';
  }


  /* ---------- Garmin-style 24 h mini traces: barometer, air temp ---------- */
  var ENV = null;
  function loadEnv() {
    fetch('/api/env', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { ENV = j; if (DATA) render(DATA); }).catch(function () {});
  }
  function miniTrace(vals, t0, cur, unit, title, digits) {
    var W = 170, Hh = 128, top = 26, bot = 104, L = 6, R = 164;
    var s = '<svg class="wchart gtrace" viewBox="0 0 ' + W + ' ' + Hh + '" role="img" aria-label="' + esc(title) + ', last 24 hours">';
    s += '<rect x="0" y="0" width="' + W + '" height="' + Hh + '" rx="12" fill="var(--gfd-bg)"/>';
    var v = (vals || []).filter(num);
    var curTxt = num(cur) ? Number(cur).toFixed(digits) : (v.length ? Number(v[v.length - 1]).toFixed(digits) : '--');
    var mn = v.length ? Math.min.apply(null, v) : null, mx = v.length ? Math.max.apply(null, v) : null;
    s += '<text x="' + L + '" y="18" font-size="15" font-weight="750" fill="var(--gfd-label)">' + curTxt + '<tspan font-size="9" dx="1">' + unit + '</tspan></text>';
    s += '<text x="' + ((L + R) / 2) + '" y="10" text-anchor="middle" font-size="9" font-weight="700" fill="var(--gfd-avg)">' + esc(title) + '</text>';
    if (v.length) {
      s += '<text x="' + R + '" y="18" text-anchor="end" font-size="11" font-weight="700" fill="var(--gfd-label)">' + mx.toFixed(digits) + '</text>';
      s += '<text x="' + R + '" y="' + (Hh - 6) + '" text-anchor="end" font-size="11" font-weight="700" fill="var(--gfd-label)">' + mn.toFixed(digits) + '</text>';
    }
    s += '<text x="' + L + '" y="' + (Hh - 6) + '" font-size="11" font-weight="700" fill="var(--gfd-label)">24hr</text>';
    s += '<rect x="' + L + '" y="' + top + '" width="' + (R - L) + '" height="' + (bot - top) + '" fill="none" stroke="var(--gfd-grid)" stroke-width="0.8"/>';
    var xc = (L + R) / 2;
    s += '<line x1="' + xc + '" y1="' + top + '" x2="' + xc + '" y2="' + bot + '" stroke="var(--gfd-mid)" stroke-width="0.9"/>';
    s += '<text x="' + xc + '" y="' + (Hh - 6) + '" text-anchor="middle" font-size="11" font-weight="700" fill="var(--gfd-label)">12</text>';
    if (v.length > 1) {
      var pad = Math.max((mx - mn) * 0.15, digits >= 2 ? 0.02 : 0.5);
      var lo = mn - pad, hi = mx + pad;
      var n = vals.length;
      var X = function (i) { return L + (R - L) * i / (n - 1); };
      var Y = function (x) { return bot - (bot - top) * (x - lo) / (hi - lo); };
      var segs = [], c = [];
      vals.forEach(function (x, i) {
        if (!num(x)) { if (c.length) segs.push(c); c = []; return; }
        c.push(X(i).toFixed(1) + ',' + Y(x).toFixed(1));
      });
      if (c.length) segs.push(c);
      segs.forEach(function (sg) { if (sg.length > 1) s += '<polyline points="' + sg.join(' ') + '" fill="none" stroke="var(--gfd-line)" stroke-width="1.3" stroke-linejoin="round"/>'; });
    } else {
      s += '<text x="' + xc + '" y="' + ((top + bot) / 2) + '" text-anchor="middle" font-size="10" fill="var(--gfd-label)">No data</text>';
    }
    return s + '</svg>';
  }
  // Fuel gallons = live Signal K fuel % x the Signal K tank capacity (tanks.fuel.0.capacity 0.3 m3 = 79.25 gal), the owner Dec 15 9:15 PM
  var FUEL_CAP_GAL = 0.3 * 264.172052;
  function fuelGal(fu) { return (fu && num(fu.value) && !fu.stale) ? Number(fu.value) / 100 * FUEL_CAP_GAL : (fu ? fu.gallons : null); }
  function envCards(d) {
    /* Barometer and Air temperature tiles styled like the conditions card tiles (conditions_card.py).
       Data: /api/data baro, outside, outside_humidity, dew_point; /api/env 24 h baro_inhg, air_f, dew_f (same Pi logs as the card:
       ~/wx CSV pressure, ~/wx/outside CSV temp_k and rh_ratio). */
    var b = d.baro || {}, o = d.outside || {}, hu = d.outside_humidity || {}, dp = d.dew_point || {};
    var E = ENV || {};
    var step = (E.step_min || 10) * 60000, t0 = (E.t0 || 0) * 1000;
    function ccChart(kind) {
      var W = 170, Hh = 104, top = 8, bot = 90, L = 30, R = 166;
      var s = '<svg class="ccenv" viewBox="0 0 ' + W + ' ' + Hh + '" role="img" aria-label="' + (kind === 'baro' ? 'Barometer, last ' + (window.__bwWin || 3) + ' hours' : 'Outside air, last 24 hours') + '">';
      var X = function (k, n) { return L + (R - L) * k / Math.max(1, n - 1); };
      function segsOf(arr, Y) {
        var segs = [], c = [];
        (arr || []).forEach(function (v, k) { if (!num(v)) { if (c.length) segs.push(c); c = []; return; } c.push([X(k, arr.length), Y(v)]); });
        if (c.length) segs.push(c);
        return segs;
      }
      function line(segs, col) {
        segs.forEach(function (sg) { if (sg.length > 1) s += '<polyline points="' + sg.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ') + '" fill="none" stroke="' + col + '" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'; });
      }
      function area(segs, base, col, op) {
        segs.forEach(function (sg) { if (sg.length < 2) return; var l = sg.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' L');
          s += '<path d="M' + sg[0][0].toFixed(1) + ',' + base.toFixed(1) + ' L' + l + ' L' + sg[sg.length - 1][0].toFixed(1) + ',' + base.toFixed(1) + ' Z" fill="' + col + '" fill-opacity="' + op + '"/>'; });
      }
      function endDot(segs, col) { var ls = segs.length ? segs[segs.length - 1] : null; if (ls && ls.length) { var p = ls[ls.length - 1]; s += '<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="3.6" fill="' + col + '"/>'; } }
      function hgrid(ticks, Y, fmt) {
        ticks.forEach(function (t) { var y = Y(t); s += '<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + R + '" y2="' + y.toFixed(1) + '" stroke="var(--cc-grid)" stroke-width="1"/>';
          s += '<text x="' + (L - 3) + '" y="' + (y + 3).toFixed(1) + '" text-anchor="end" font-size="8.5" fill="var(--cc-muted)">' + fmt(t) + '</text>'; });
      }
      // AT-219: the barometer chart shows the window chosen with the pill (3 / 24 / 48 h).
      var bwH = kind === 'baro' ? (window.__bwWin || 3) : 24;
      var bwAll = E.baro_inhg || [];
      var bwN = Math.round(bwH * 60 / ((E.step_min || 10))) + 1;
      var bwArr = bwAll.length > bwN ? bwAll.slice(bwAll.length - bwN) : bwAll;
      if (kind === 'baro') {
        var arr = bwArr;
        if (!arr.filter(num).length) return '';
        var lo = 29.50, hi = 30.70;
        var Y = function (v) { return bot - (bot - top) * (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo); };
        hgrid([29.50, 29.80, 30.10, 30.40, 30.70], Y, function (t) { return t.toFixed(2); });
        var sg = segsOf(arr, Y);
        area(sg, Y(lo), 'var(--cc-navy)', 0.12);
        line(sg, 'var(--cc-navy)');
        endDot(sg, 'var(--cc-navy)');
      } else {
        var n24 = Math.round(24 * 60 / (E.step_min || 10)) + 1;  // AT-219: Outside air stays at 24 h even if /api/env carries 48 h
        var a = (E.air_f || []).slice(-n24), dw = (E.dew_f || []).slice(-n24);
        var av = a.filter(num), dv = dw.filter(num);
        if (!av.length) return '';
        var lo2 = (dv.length ? Math.min.apply(null, dv) : Math.min.apply(null, av)) - 1.5, hi2 = Math.max.apply(null, av) + 1.5;
        if (hi2 - lo2 < 12) { var m = (hi2 + lo2) / 2; lo2 = m - 6; hi2 = m + 6; }
        var Y2 = function (v) { return bot - (bot - top) * (v - lo2) / (hi2 - lo2); };
        var st = (hi2 - lo2) <= 35 ? 5 : 10, ticks = [];
        for (var t = Math.ceil(lo2 / st) * st; t <= hi2 + 1e-9; t += st) ticks.push(t);
        hgrid(ticks, Y2, function (t) { return Math.round(t) + '\u00b0'; });
        var sa = segsOf(a, Y2), sd = segsOf(dw, Y2);
        area(sa, bot, '#9a7a30', 0.10);
        line(sa, '#9a7a30');
        line(sd, 'var(--cc-teal)');
        endDot(sa, '#9a7a30');
        endDot(sd, 'var(--cc-teal)');
      }
      s += '<text x="' + L + '" y="' + (Hh - 3) + '" font-size="8.5" fill="var(--cc-muted)">' + (kind === 'baro' ? bwH : 24) + ' h ago</text>';
      s += '<text x="' + R + '" y="' + (Hh - 3) + '" text-anchor="end" font-size="8.5" fill="var(--cc-muted)">now</text>';
      return s + '</svg>';
    }
    var ch3 = num(b.change_3h_inhg) ? Number(b.change_3h_inhg) : null;
    var tcol = ch3 === null || !b.trend_3h || b.trend_3h === 'steady' ? '#5a6570' : (ch3 > 0 ? 'var(--cc-sail)' : 'var(--cc-rust)');
    /* small button cycles the extra trend window 3 h -> 24 h -> 48 h (Aquatech barometer guide periods).
       keep the 3 hour comment; the 24 h / 48 h trend is shown in addition, from /api/data baro.windows. */
    var bwWin = window.__bwWin || 3;
    /* show only the trend for the selected range (3 h / 24 h / 48 h), colored to match. */
    var selTxt = '', selCol = tcol;
    if (bwWin === 3) {
      if (b.trend_3h) selTxt = esc(b.trend_3h) + (ch3 !== null ? ' (' + (ch3 > 0 ? '+' : '\u2212') + Math.abs(ch3).toFixed(2) + ' inHg in 3 h)' : '');
    } else {
      var bwS = (b.windows || {})[String(bwWin)] || null;
      if (bwS && bwS.covered && bwS.trend) {
        var bwcS = (bwS.change_inhg === null || bwS.change_inhg === undefined || isNaN(Number(bwS.change_inhg))) ? null : Number(bwS.change_inhg);
        selCol = bwcS === null || bwS.trend === 'steady' ? '#5a6570' : (bwcS > 0 ? 'var(--cc-sail)' : 'var(--cc-rust)');
        selTxt = esc(bwS.trend) + (bwcS !== null ? ' (' + (bwcS > 0 ? '+' : '\u2212') + Math.abs(bwcS).toFixed(2) + ' inHg in ' + bwWin + ' h)' : '');
      } else {
        selCol = '#5a6570';
        selTxt = bwWin + ' h trend: history does not reach back that far';
      }
    }
    /* 3 h trend text sits on the value row, right of the value (left of the 3 h button above). */
    var baro = '<div class="card cctile"><div class="cctname bwhead"><span>BAROMETER</span><button type="button" class="bwbtn" aria-label="Barometer trend window ' + bwWin + ' hours. Tap to change: 3, 24 or 48 hours." data-bww="' + esc(JSON.stringify(b.windows || {})) + '">' + bwWin + ' h</button></div>' +
      '<div class="cctbig bwval"><span class="cctnum" style="color:var(--cc-navy)">' + (num(b.value) && !b.stale ? Number(b.value).toFixed(2) : '--') + '</span><span class="cctunit">inHg</span>' +
      '<span class="ccttrend bwtrend" data-bw3="' + esc(b.trend_3h ? b.trend_3h + (ch3 !== null ? ' (' + (ch3 > 0 ? '+' : '\u2212') + Math.abs(ch3).toFixed(2) + ' inHg in 3 h)' : '') : '') + '" data-bw3c="' + tcol + '" style="color:' + selCol + (selTxt ? '' : ';display:none') + '">' + selTxt + '</span>' + '</div>' +
      ccChart('baro') + asof([['Barometer', b]]) + '</div>';
    var air = '<div class="card cctile"><div class="cctname">OUTSIDE AIR</div>' +
      /* air temp, dew point and humidity as three big values in one row; dew point in the teal line colour labels the teal line. */
      '<div class="cctbig air3"><span class="airv"><span class="cctnum" style="color:#9a7a30">' + (num(o.value) && !o.stale ? Math.round(o.value) : '--') + '\u00b0</span><span class="cctunit">Outside</span></span>' +
      '<span class="airv"><span class="cctnum" style="color:var(--cc-teal)">' + (num(dp.value) ? Math.round(dp.value) : '--') + '\u00b0</span><span class="cctunit">Dew point</span></span>' +
      '<span class="airv"><span class="cctnum">' + (num(hu.value) ? Math.round(hu.value) : '--') + '<span class="airpct">%</span></span><span class="cctunit">Humidity</span></span></div>' +
      ccChart('air') + asof([['Outside air', o]]) + '</div>';
    return '<div class="ccpair">' + air + baro + '</div>';
  }


  /* ---------- tide (Example anchorage B local predictions, precomputed) ---------- */
  var TIDES = null;
  function loadTides() {
    fetch('/api/tides', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { TIDES = j; if (DATA) render(DATA); }).catch(function () {});
  }
  /* Optional local NOAA MLLW tide predictions. [utc seconds, 1 = high / 0 = low, ft MLLW]. */
  var NOAA_MLLW = [];
  function noaaMllw(e) {
    var want = e[1] === 'HW' ? 1 : 0, best = null;
    NOAA_MLLW.forEach(function (x) { if (x[1] === want && (best === null || Math.abs(x[0] - e[0]) < Math.abs(best[0] - e[0]))) best = x; });
    return best && Math.abs(best[0] - e[0]) <= 3 * 3600 ? best[2] : null;
  }
  function tideAt(ev, t) {
    for (var j = 0; j < ev.length - 1; j++) {
      if (ev[j][0] <= t && t <= ev[j + 1][0]) {
        var span = ev[j + 1][0] - ev[j][0];
        var u = span ? (t - ev[j][0]) / span : 0;
        return ev[j][2] + (ev[j + 1][2] - ev[j][2]) * (1 - Math.cos(Math.PI * u)) / 2;
      }
    }
    return null;
  }
  function etClock(sec, withDay) {
    var dt = new Date(sec * 1000);
    var s = dt.toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' });
    if (withDay) {
      var today = new Date().toLocaleDateString('en-US', { timeZone: 'America/New_York' });
      var day = dt.toLocaleDateString('en-US', { timeZone: 'America/New_York' });
      if (day !== today) s = dt.toLocaleDateString('en-US', { timeZone: 'America/New_York', weekday: 'short' }) + ' ' + s;
    }
    return s + ' ET';
  }
  function tideCard() {
    if (!TIDES) return card('Tide', I.wave, '<div class="note">Loading tide predictions…</div>', '#/weather');
    var now = Date.now() / 1000;
    if (!TIDES.available || !TIDES.events || !TIDES.events.length) {
      return card('Tide', I.wave, '<div class="note">Tide predictions are not available on the boat computer.</div>', '#/weather');
    }
    var ev = TIDES.events;
    var covEnd = TIDES.coverage_end_utc || ev[ev.length - 1][0];
    if (now > covEnd - 3600 || now < ev[0][0]) {
      return card('Tide', I.wave, '<div class="note">The saved tide predictions ' + (now < ev[0][0] ? 'do not start yet' : 'have run out') + '. They cover ' +
        esc(etClock(ev[0][0], true)) + ' to ' + esc(etClock(covEnd, true)) + '. New predictions need to be copied to the boat computer.</div>', '#/weather');
    }
    var K = num(TIDES.draft_ft) ? TIDES.draft_ft : 4.5;
    var t0 = now - 6 * 3600, t1 = now + 18 * 3600;
    if (t1 > covEnd) { t1 = covEnd; t0 = Math.max(ev[0][0], t1 - 24 * 3600); }
    var W = 350, Hh = 170, L = 30, R = 342, top = 22, bot = 134;
    var pts = [];
    for (var t = t0; t <= t1; t += 600) { var h = tideAt(ev, t); if (h !== null) pts.push([t, h - K]); }
    var fut = ev.filter(function (e) { return e[0] > now; });
    var nextHigh = fut.filter(function (e) { return e[1] === 'HW'; })[0];
    var nextLow = fut.filter(function (e) { return e[1] === 'LW'; })[0];
    var rising = fut.length ? fut[0][1] === 'HW' : null;
    var hs = pts.map(function (p) { return p[1]; });
    ev.forEach(function (e) { if (e[0] >= t0 && e[0] <= t1) hs.push(e[2] - K); });
    var lo = Math.floor(Math.min.apply(null, hs) - 0.6), hi = Math.ceil(Math.max.apply(null, hs) + 0.9);
    var X = function (t) { return L + (R - L) * (t - t0) / (t1 - t0); };
    var Y = function (v) { return bot - (bot - top) * (v - lo) / (hi - lo); };
    var s = '<svg class="wchart tide" viewBox="0 0 ' + W + ' ' + Hh + '" role="img" aria-label="Tide curve, feet under the keel">';
    for (var gy = lo; gy <= hi; gy++) {
      s += '<line x1="' + L + '" y1="' + Y(gy).toFixed(1) + '" x2="' + R + '" y2="' + Y(gy).toFixed(1) + '" stroke="var(--stroke)" stroke-width="1"/>';
      s += '<text x="' + (L - 5) + '" y="' + (Y(gy) + 3.5).toFixed(1) + '" text-anchor="end" font-size="10" fill="var(--muted)">' + gy + '</text>';
    }
    s += '<text x="9" y="' + ((top + bot) / 2) + '" text-anchor="middle" font-size="9.5" fill="var(--muted)" transform="rotate(-90 9 ' + ((top + bot) / 2) + ')">ft under keel</text>';
    /* smooth curve */
    var dpath = pts.map(function (p, i) { return (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1); }).join(' ');
    if (pts.length) {
      var area = dpath + ' L' + X(pts[pts.length - 1][0]).toFixed(1) + ' ' + bot + ' L' + X(pts[0][0]).toFixed(1) + ' ' + bot + ' Z';
      s += '<path d="' + area + '" fill="var(--sky)" opacity=".12"/>';
      s += '<path d="' + dpath + '" fill="none" stroke="var(--sky)" stroke-width="2.2" stroke-linejoin="round"/>';
    }
    /* time labels every 6 h */
    for (var tt = Math.ceil(t0 / 21600) * 21600; tt <= t1; tt += 21600) {
      var x = X(tt);
      s += '<line x1="' + x.toFixed(1) + '" y1="' + bot + '" x2="' + x.toFixed(1) + '" y2="' + (bot + 4) + '" stroke="var(--faint)"/>';
      var lab = new Date(tt * 1000).toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', hour12: true }).replace(' AM', 'a').replace(' PM', 'p');
      s += '<text x="' + x.toFixed(1) + '" y="' + (bot + 16) + '" text-anchor="middle" font-size="10.5" fill="var(--muted)">' + lab + '</text>';
    }
    s += '<text x="' + R + '" y="' + (bot + 28) + '" text-anchor="end" font-size="9.5" fill="var(--faint)">ET</text>';
    /* high/low markers in window */
    ev.forEach(function (e) {
      if (e[0] < t0 || e[0] > t1) return;
      var hw = e[1] === 'HW';
      var x = X(e[0]), y = Y(e[2] - K);
      s += '<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="3.2" fill="var(--card-solid)" stroke="var(--sky)" stroke-width="1.8"/>';
    });
    /* now marker */
    var hn = tideAt(ev, now);
    var xn = X(now);
    s += '<line x1="' + xn.toFixed(1) + '" y1="' + top + '" x2="' + xn.toFixed(1) + '" y2="' + bot + '" stroke="var(--ink)" stroke-width="1.1" stroke-dasharray="3 3" opacity=".7"/>';
    if (hn !== null) s += '<circle cx="' + xn.toFixed(1) + '" cy="' + Y(hn - K).toFixed(1) + '" r="5" fill="var(--sky)" stroke="var(--card-solid)" stroke-width="2"/>';
    s += '<text x="' + (xn + 4).toFixed(1) + '" y="' + (top - 8) + '" font-size="10.5" font-weight="700" fill="var(--ink)">now</text>';
    s += '</svg>';
    var head = '';
    if (hn !== null) {
      head = '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:10px"><div><div class="lab">Predicted now, under the keel</div><div class="val md">' + (hn - K).toFixed(1) + '<span class="u">ft</span></div></div>' +
        '<div style="text-align:right"><span class="pill ' + (rising ? 'ok' : '') + '">' + (rising === null ? '' : (rising ? '▲ Rising' : '▼ Falling')) + '</span></div></div>';
    }
    var rows = '';
    var nx = [nextHigh, nextLow].filter(Boolean).sort(function (a, b) { return a[0] - b[0]; });
    nx.forEach(function (e) {
      var mh = noaaMllw(e);
      var mtxt = mh === null ? '' : (mh < 0 ? '−' : '') + Math.abs(mh).toFixed(1) + ' ft MLLW';
      rows += '<div class="kv tidemllw"><span class="k">Next ' + (e[1] === 'HW' ? 'high' : 'low') + '</span><span class="tm">' + mtxt + '</span><span class="v">' + etClock(e[0], true) + ' · ' + (e[2] - K).toFixed(1) + ' ft under keel</span></div>';
    });
    var note = '';
    return card('Tide', I.wave, head + s + rows + note, '#/weather');
  }
//# sourceURL=/js/home-charts.js
