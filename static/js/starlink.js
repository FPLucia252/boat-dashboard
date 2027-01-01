/* Boat dashboard app - js/starlink.js: Starlink tab and Devices connected.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Starlink tab (mockup, Dec 16, 2026; the owner 3:56 AM ET "Add a starlink page and pipe in this data"). Display only.
     Data: /api/starlink from the Pi's read-only starlink-logger files (~/starlink-log). ---------- */
  var SL = null, SL_ERR = null;
  function slFetch() {
    return fetch('/api/starlink', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { SL = j; SL_ERR = null; slRender(); })
      .catch(function (e) { SL_ERR = String(e); slRender(); });
  }
  function slEt(t) {
    var d = new Date((t - 5 * 3600) * 1000), h = d.getUTCHours(), m = d.getUTCMinutes();
    return (h % 12 || 12) + ':' + (m < 10 ? '0' : '') + m + ' ' + (h < 12 ? 'AM' : 'PM');
  }
  function slDur(s) {
    s = Math.round(s); var d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    return (d ? d + ' d ' : '') + h + ' h ' + m + ' min';
  }
  function slMbps(bps) {
    if (!num(bps)) return '--';
    var v = bps / 1e6;
    return v >= 10 ? v.toFixed(0) : v.toFixed(v >= 1 ? 1 : 2);
  }
  /* small chart: values key, optional max key drawn as a faint band */
  function slChart(series, key, o) {
    o = o || {};
    var W = 320, Hh = o.h || 70, L = o.axis ? 30 : 4, R = 4, T = 6, B = 16;
    var vals = [];
    series.forEach(function (p) { if (num(p[key])) vals.push(p[key]); if (o.maxKey && num(p[o.maxKey])) vals.push(p[o.maxKey]); });
    if (vals.length < 2) return '<div class="note">No history</div>';
    var mn = o.min !== undefined ? o.min : Math.min.apply(null, vals), mx = o.max !== undefined ? o.max : Math.max.apply(null, vals);
    if (o.max === undefined) mx = mx + (mx - mn) * 0.1;
    if (o.floorSpan && mx - mn < o.floorSpan) { mn = mx - o.floorSpan; }
    if (mx - mn < 1e-9) mx = mn + 1;
    var n = series.length;
    var X = function (i) { return L + (W - L - R) * i / (n - 1); };
    var Y = function (v) { return T + (Hh - T - B) * (1 - (Math.max(mn, Math.min(mx, v)) - mn) / (mx - mn)); };
    var col = o.color || 'var(--cc-navy)';
    var s = '<svg class="slchart" viewBox="0 0 ' + W + ' ' + Hh + '" style="width:100%;height:auto;display:block">';
    [0, 0.5, 1].forEach(function (g) { var y = T + (Hh - T - B) * g; s += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y + '" y2="' + y + '" stroke="var(--cc-grid)" stroke-width="1"/>'; });
    if (o.axis) {
      s += '<text x="' + (L - 4) + '" y="' + (T + 4) + '" text-anchor="end" font-size="9" fill="var(--cc-muted)">' + (o.fmt ? o.fmt(mx) : Math.round(mx)) + '</text>';
      s += '<text x="' + (L - 4) + '" y="' + (Hh - B + 3) + '" text-anchor="end" font-size="9" fill="var(--cc-muted)">' + (o.fmt ? o.fmt(mn) : Math.round(mn)) + '</text>';
    }
    function path(k, close) {
      var segs = [], cur = [];
      series.forEach(function (p, i) { if (num(p[k])) cur.push([X(i), Y(p[k])]); else { if (cur.length) segs.push(cur); cur = []; } });
      if (cur.length) segs.push(cur);
      return segs;
    }
    if (o.maxKey) series.forEach(function (p, i) { if (!num(p[o.maxKey])) return; var x = X(i), y = Y(p[o.maxKey]); var bw = Math.max(1, (W - L - R) / n * 0.6); s += '<rect x="' + (x - bw / 2).toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + Math.max(0, Hh - B - y).toFixed(1) + '" fill="' + col + '" fill-opacity=".22"/>'; });
    path(key).forEach(function (sg) {
      if (sg.length < 2) return;
      var line = sg.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ');
      if (o.fill !== false) s += '<path d="M' + sg[0][0].toFixed(1) + ',' + (Hh - B) + ' L' + line.replace(/ /g, ' L') + ' L' + sg[sg.length - 1][0].toFixed(1) + ',' + (Hh - B) + ' Z" fill="' + col + '" fill-opacity=".12"/>';
      s += '<polyline points="' + line + '" fill="none" stroke="' + col + '" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>';
    });
    if (o.extra) s += o.extra(X, Y, W, Hh, L, R, T, B);
    var t0 = series[0].t, t1 = series[n - 1].t;
    [0, 0.25, 0.5, 0.75, 1].forEach(function (g, i) {
      var x = L + (W - L - R) * g, a = i === 0 ? 'start' : (i === 4 ? 'end' : 'middle');
      s += '<text x="' + x + '" y="' + (Hh - 3) + '" text-anchor="' + a + '" font-size="9" fill="var(--cc-muted)">' + (g === 1 ? 'now' : slEt(t0 + (t1 - t0) * g)) + '</text>';
    });
    return s + '</svg>';
  }
  function slObsMap(m) {
    if (!m) return '<div class="note">Obstruction map not logged</div>';
    var R = m.rows, C = m.cols, S = 240, cell = S / C, out = '';
    var cv = document.createElement('canvas'); cv.width = C; cv.height = R;
    // drawn as vector rects so the palette follows the theme
    var parts = [];
    for (var r = 0; r < R; r++) {
      var c = 0;
      while (c < C) {
        var v = m.snr[r * C + c];
        if (v < 0) { c++; continue; }
        var kind = v >= 0.5 ? 1 : 0, c2 = c;
        while (c2 + 1 < C && ((m.snr[r * C + c2 + 1] >= 0.5 ? 1 : 0) === kind) && m.snr[r * C + c2 + 1] >= 0) c2++;
        parts.push('<rect x="' + (c * cell).toFixed(2) + '" y="' + (r * cell).toFixed(2) + '" width="' + ((c2 - c + 1) * cell + 0.05).toFixed(2) + '" height="' + (cell + 0.05).toFixed(2) + '" fill="' + (kind ? 'var(--cc-navy)' : 'var(--cc-rust)') + '" fill-opacity="' + (kind ? '.75' : '.95') + '"/>');
        c = c2 + 1;
      }
    }
    return '<svg class="slobs" viewBox="-4 -4 ' + (S + 8) + ' ' + (S + 8) + '" style="width:100%;max-width:230px;height:auto;display:block;margin:4px auto 0">' +
      '<circle cx="' + S / 2 + '" cy="' + S / 2 + '" r="' + (S / 2 + 2) + '" fill="none" stroke="var(--cc-grid)" stroke-width="1.5"/>' + parts.join('') + '</svg>';
  }
  function slAlign(st) {
    var S = 200, cx = 100, cy = 100, R = 82;
    var az = num(st.boresight_az_deg) ? st.boresight_az_deg : 0, tilt = num(st.tilt_deg) ? st.tilt_deg : 0;
    var len = Math.min(R - 8, tilt * 9);
    var a = az * Math.PI / 180;
    var tx = cx + len * Math.sin(a), ty = cy - len * Math.cos(a);
    var s = '<svg viewBox="0 0 ' + S + ' ' + S + '" style="width:100%;max-width:210px;height:auto;display:block;margin:4px auto 0">';
    [R, R * 0.66, R * 0.33].forEach(function (rr) { s += '<circle cx="' + cx + '" cy="' + cy + '" r="' + rr + '" fill="none" stroke="var(--cc-grid)" stroke-width="1"/>'; });
    s += '<line x1="' + cx + '" x2="' + cx + '" y1="' + (cy - R) + '" y2="' + (cy + R) + '" stroke="var(--cc-grid)"/><line x1="' + (cx - R) + '" x2="' + (cx + R) + '" y1="' + cy + '" y2="' + cy + '" stroke="var(--cc-grid)"/>';
    // dish outline, rotated to the boresight azimuth
    s += '<g transform="rotate(' + az.toFixed(1) + ' ' + cx + ' ' + cy + ')"><rect x="' + (cx - 22) + '" y="' + (cy - 32) + '" width="44" height="64" rx="9" fill="var(--cc-navy)" fill-opacity=".18" stroke="var(--cc-navy)" stroke-width="2"/><line x1="' + cx + '" x2="' + cx + '" y1="' + (cy - 32) + '" y2="' + (cy - 22) + '" stroke="var(--cc-navy)" stroke-width="2"/></g>';
    s += '<line x1="' + cx + '" y1="' + cy + '" x2="' + tx.toFixed(1) + '" y2="' + ty.toFixed(1) + '" stroke="var(--cc-gold)" stroke-width="2.5" stroke-linecap="round"/>';
    s += '<circle cx="' + tx.toFixed(1) + '" cy="' + ty.toFixed(1) + '" r="4" fill="var(--cc-gold)"/>';
    s += '<circle cx="' + cx + '" cy="' + cy + '" r="2.5" fill="var(--cc-navy)"/>';
    return s + '</svg>';
  }
  /* Events timeline spans the card's full inner width and is taller. The viewBox width is the
     measured pixel width (1 unit = 1 px), so nothing is letterboxed and the tick labels keep their 9 px axis-label size. */
  var SL_EV_W = 0;
  function slEvents(evs, endT, pxW) {
    var W = Math.round(pxW || SL_EV_W || 320), Hh = 84, L = 2, R = 2, y0 = 8, y1 = 58;
    var t1 = endT, t0 = t1 - 86400;
    var s = '<svg class="sleventsvg" data-w="' + W + '" data-end="' + endT + '" viewBox="0 0 ' + W + ' ' + Hh + '" style="width:100%;height:' + Hh + 'px;display:block">';
    s += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + ((y0 + y1) / 2) + '" y2="' + ((y0 + y1) / 2) + '" stroke="var(--cc-grid)" stroke-width="1" stroke-dasharray="2 3"/>';
    evs.forEach(function (e) {
      var x = L + (W - L - R) * Math.max(0, Math.min(1, (e.t - t0) / 86400));
      var col = /^OUTAGE/.test(e.reason) ? 'var(--cc-gold)' : (e.severity === 'CAUTION' ? 'var(--cc-rust)' : 'var(--cc-teal)');
      s += '<line x1="' + x.toFixed(1) + '" x2="' + x.toFixed(1) + '" y1="' + y0 + '" y2="' + y1 + '" stroke="' + col + '" stroke-width="2.5"/>';
    });
    [0, 0.25, 0.5, 0.75, 1].forEach(function (g, i) {
      var x = L + (W - L - R) * g, a = i === 0 ? 'start' : (i === 4 ? 'end' : 'middle');
      s += '<text x="' + x + '" y="' + (Hh - 6) + '" text-anchor="' + a + '" font-size="9" fill="var(--cc-muted)">' + (g === 1 ? 'now' : slEt(t0 + 86400 * g)) + '</text>';
    });
    return s + '</svg>';
  }
  function slFitEvents() {
    var svg = document.querySelector('#starlinkp svg.sleventsvg');
    if (!svg || !svg.parentNode) return;
    var w = Math.round(svg.getBoundingClientRect().width);
    if (!w) return;  // page hidden: fitted when the Starlink tab is shown
    SL_EV_W = w;
    if (Math.abs(w - (+svg.getAttribute('data-w') || 0)) < 2) return;
    var tmp = document.createElement('div');
    tmp.innerHTML = slEvents((SL && SL.events_24h) || [], +svg.getAttribute('data-end'), w);
    if (tmp.firstChild) svg.parentNode.replaceChild(tmp.firstChild, svg);
  }
  var SL_REASON = { OUTAGE_OBSTRUCTED: 'Obstructed', OUTAGE_NO_PINGS: 'No pings', OUTAGE_NO_DOWNLINK: 'No downlink', OUTAGE_UNKNOWN: 'Unknown outage',
    OUTAGE_BOOTING: 'Booting', HIGH_DOWNLINK_PACKET_LOSS: 'High downlink packet loss', UT_ALERT_RAIN_SNR_PERSISTENTLY_LOW: 'Weather interference' };
  function slCard(title, icon, body, cls) { return card(title, icon, body, null, 'slcard ' + (cls || '')); }
  function pageStarlink() {
    if (!SL) return '<div class="card slcard"><div class="note">' + (SL_ERR ? 'Starlink data unavailable' : 'Loading Starlink data…') + '</div></div>';
    if (!SL.ok) return '<div class="card slcard"><div class="note">Starlink log unavailable</div></div>';
    var st = SL.status, ser = SL.series_24h || [];
    var stale = st.age_s > 600;
    var online = st.online && !stale;
    var stateTxt = stale ? 'No recent data' : (st.online ? 'Online' : (st.state === 'UNREACHABLE' ? 'Dish unreachable' : st.state.charAt(0) + st.state.slice(1).toLowerCase().replace(/_/g, ' ')));
    var sub = stale ? 'Last dish reading ' + esc(st.et) : (st.online ? 'Your Starlink is connected to the internet.' : (st.outage_cause ? 'Outage: ' + esc(st.outage_cause.replace(/_/g, ' ').toLowerCase()) : ''));
    var html = '<div class="card slcard slstatus"><div class="slst"><span class="sldot' + (online ? ' on' : '') + '"></span>' + esc(stateTxt) + '</div><div class="slsub">' + sub + '</div>' +
      '<div class="note slasof">Dish reading ' + esc(st.et) + '</div></div>';
    // Throughput
    /* Throughput moves up to just above the Uptime / Latency / Power / Devices row. */
    html += slTapCard('throughput', 'Throughput', I.ais, '<div class="cctbig"><span class="cctnum slbig">' + slMbps(st.down_bps) + '</span><span class="cctunit">Mbps down</span>' +
      '<span class="cctnum slbig slup">' + slMbps(st.up_bps) + '</span><span class="cctunit">Mbps up</span></div>' +
      '<div class="note">24 h avg ' + (slAvg(ser, 'down') !== null ? slMbps(slAvg(ser, 'down') * 1e6) + ' Mbps down' : '--') + '</div>');
    // Uptime + Latency
    var up = SL.uptime_24h_pct;
    /* value + one short line, whole tile opens a detail overlay with the full chart. */
    html += '<div class="slfour">' +
      slTapCard('uptime', 'Uptime · 24 h', I.hist, '<div class="cctbig"><span class="cctnum slbig">' + (num(up) ? up.toFixed(1) : '--') + '</span><span class="cctunit">%</span></div>' +
        '<div class="note">' + (num(st.uptime_s) ? 'Up ' + slDurShort(st.uptime_s) : '--') + '</div>') +
      slTapCard('latency', 'Latency', I.wave, '<div class="cctbig"><span class="cctnum slbig">' + (num(st.latency_ms) && st.latency_ms >= 0 ? Math.round(st.latency_ms) : '--') + '</span><span class="cctunit">ms</span></div>' +
        '<div class="note">24 h avg ' + (num(SL.latency_24h_avg_ms) ? Math.round(SL.latency_24h_avg_ms) + ' ms' : '--') + '</div>');
    var pw = SL.power || {}, p24 = SL.power_24h || {};
    html += slTapCard('power', 'Power', I.power, '<div class="cctbig"><span class="cctnum slbig">' + (num(pw.w) ? Math.round(pw.w) : '--') + '</span><span class="cctunit">W</span></div>' +
      '<div class="note">24 h avg ' + (num(p24.avg) ? Math.round(p24.avg) + ' W' : '--') + '</div>');
    html += slDevicesTile() + '</div>';
    // Obstructions + Alignment
    var fo = st.fraction_obstructed;
    html += '<div class="slpair">' +
      slCard('Obstructions', I.ais, '<div class="slchips" style="margin-top:0"><span class="pill ' + (st.currently_obstructed ? 'warn' : 'ok') + '">' + (st.currently_obstructed ? 'Obstructed now' : 'Not obstructed now') + '</span></div>' +
        slObsMap(SL.obsmap) +
        '<div class="kv"><span class="k">Sky obstructed</span><span class="v">' + (num(fo) ? (fo * 100).toFixed(1) + '%' : '--') + '</span></div>' +
        '<div class="kv"><span class="k">Time obstructed</span><span class="v">' + (num(st.time_obstructed) ? (st.time_obstructed * 100).toFixed(2) + '%' : '--') + '</span></div>' +
        '<div class="sllegend"><span><i style="background:var(--cc-navy)"></i>clear</span><span><i style="background:var(--cc-rust)"></i>obstructed</span></div>' +
        '', 'cctile') +
      slCard('Alignment', I.satellite, slAlign(st) +
        '<div class="kv"><span class="k">Tilt</span><span class="v">' + (num(st.tilt_deg) ? f(st.tilt_deg, 1) + '°' : '--') + '</span></div>' +
        '<div class="kv"><span class="k">Boresight elevation</span><span class="v">' + (num(st.boresight_el_deg) ? f(st.boresight_el_deg, 1) + '°' : '--') + '</span></div>' +
        '<div class="kv"><span class="k">Boresight azimuth</span><span class="v">' + (num(st.boresight_az_deg) ? f(st.boresight_az_deg, 0) + '°' : '--') + '</span></div>' +
        '', 'cctile') + '</div>';
    // Events
    var evs = SL.events_24h || [], counts = {};
    evs.forEach(function (e) { counts[e.reason] = (counts[e.reason] || 0) + 1; });
    var lastEv = evs.length ? evs[evs.length - 1] : null;
    html += '<button type="button" class="card slcard slevents sltap" data-sldet="events" aria-haspopup="dialog">' +
      '<div class="ch"><span class="ic">' + I.hist + '</span><h2>Events</h2><span class="go" aria-hidden="true">\u203a</span></div>' + slEvents(evs, new Date(st.utc).getTime() / 1000) +
      '<div class="slfoot"><span>Last 24 hours</span><span>' + evs.length + ' events</span></div>' +
      '<div class="slchips">' + Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; }).map(function (k) { return '<span class="pill">' + esc(SL_REASON[k] || k.replace(/_/g, ' ').toLowerCase()) + ' ' + counts[k] + '</span>'; }).join('') + '</div>' +
      (lastEv ? '<div class="note">Last event ' + esc(lastEv.et) + ' · ' + esc(SL_REASON[lastEv.reason] || lastEv.reason) + ' · ' + f(lastEv.dur_s, 1) + ' s</div>' : '') + '</button>';
    return html;
  }

  /* Starlink Uptime / Latency / Power / Throughput tiles open a full-width in-app detail overlay. */
  function slDurShort(s) { s = Math.round(s); var d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return d ? d + ' d ' + h + ' h' : (h ? h + ' h ' + m + ' min' : m + ' min'); }
  function slAvg(ser, k) { var a = (ser || []).filter(function (p) { return num(p[k]); }); if (!a.length) return null; return a.reduce(function (t, p) { return t + Number(p[k]); }, 0) / a.length; }
  function slTapCard(kind, title, icon, body) {
    return '<button type="button" class="card slcard cctile sltap' + (kind === 'throughput' ? ' slthru' : '') + '" data-sldet="' + kind + '" aria-haspopup="dialog">' +
      '<div class="ch"><span class="ic">' + (icon || '') + '</span><h2>' + esc(title) + '</h2><span class="go" aria-hidden="true">\u203a</span></div>' + body + '</button>';
  }
  function slDetailChart(series, key, o) {
    o = o || {};
    var W = 360, Hh = 210, L = 40, R = 10, T = 12, B = 28;
    var vals = [];
    series.forEach(function (p) { if (num(p[key])) vals.push(p[key]); if (o.maxKey && num(p[o.maxKey])) vals.push(p[o.maxKey]); });
    if (vals.length < 2) return '<div class="note">No history</div>';
    var mn = o.min !== undefined ? o.min : Math.min.apply(null, vals), mx = o.max !== undefined ? o.max : Math.max.apply(null, vals);
    if (o.max === undefined) mx = mx + (mx - mn) * 0.1;
    if (o.floorSpan && mx - mn < o.floorSpan) mn = mx - o.floorSpan;
    if (o.min === undefined && o.floorSpan === undefined) mn = mn - (mx - mn) * 0.05;
    if (mx - mn < 1e-9) mx = mn + 1;
    var n = series.length;
    var X = function (i) { return L + (W - L - R) * i / (n - 1); };
    var Y = function (v) { return T + (Hh - T - B) * (1 - (Math.max(mn, Math.min(mx, v)) - mn) / (mx - mn)); };
    var col = o.color || 'var(--cc-navy)';
    var fmt = o.fmt || function (v) { return Math.round(v); };
    var sv = '<svg class="sldetchart" viewBox="0 0 ' + W + ' ' + Hh + '" style="width:100%;height:auto;display:block">';
    [0, 0.25, 0.5, 0.75, 1].forEach(function (g) {
      var y = T + (Hh - T - B) * g, v = mx - (mx - mn) * g;
      sv += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y.toFixed(1) + '" y2="' + y.toFixed(1) + '" stroke="var(--cc-grid)" stroke-width="1" vector-effect="non-scaling-stroke"/>';
      sv += '<text x="' + (L - 6) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="end" font-size="11" fill="var(--cc-muted)">' + fmt(v) + '</text>';
    });
    if (o.maxKey) series.forEach(function (p, i) { if (!num(p[o.maxKey])) return; var x = X(i), y = Y(p[o.maxKey]); var bw = Math.max(1, (W - L - R) / n * 0.6); sv += '<rect x="' + (x - bw / 2).toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + Math.max(0, Hh - B - y).toFixed(1) + '" fill="' + col + '" fill-opacity=".22"/>'; });
    var segs = [], cur = [];
    series.forEach(function (p, i) { if (num(p[key])) cur.push([X(i), Y(p[key])]); else { if (cur.length) segs.push(cur); cur = []; } });
    if (cur.length) segs.push(cur);
    segs.forEach(function (sg) {
      if (sg.length < 2) return;
      var line = sg.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ');
      if (o.fill !== false) sv += '<path d="M' + sg[0][0].toFixed(1) + ',' + (Hh - B) + ' L' + line.replace(/ /g, ' L') + ' L' + sg[sg.length - 1][0].toFixed(1) + ',' + (Hh - B) + ' Z" fill="' + col + '" fill-opacity=".12"/>';
      sv += '<polyline points="' + line + '" fill="none" stroke="' + col + '" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>';
    });
    var t0 = series[0].t, t1 = series[n - 1].t;
    [0, 0.25, 0.5, 0.75, 1].forEach(function (g, i) {
      var x = L + (W - L - R) * g, a = i === 0 ? 'start' : (i === 4 ? 'end' : 'middle');
      sv += '<text x="' + x.toFixed(1) + '" y="' + (Hh - 8) + '" text-anchor="' + a + '" font-size="11" fill="var(--cc-muted)">' + (g === 1 ? 'now' : slEt(t0 + (t1 - t0) * g)) + '</text>';
    });
    return sv + '</svg>';
  }
  function slDetailBody(kind) {
    if (!SL || !SL.ok) return '<div class="note">Starlink data unavailable</div>';
    var st = SL.status, ser = SL.series_24h || [];
    var big = function (v, u) { return '<div class="cctbig"><span class="cctnum slbig">' + v + '</span><span class="cctunit">' + u + '</span></div>'; };
    var kv = function (k, v) { return '<div class="kv"><span class="k">' + k + '</span><span class="v">' + v + '</span></div>'; };
    if (kind === 'uptime') {
      var up = SL.uptime_24h_pct;
      return big(num(up) ? up.toFixed(1) : '--', '%') +
        slDetailChart(ser.map(function (p) { return { t: p.t, ok: num(p.drop) ? 100 * (1 - p.drop) : null }; }), 'ok', { color: 'var(--cc-teal)', floorSpan: 1, fmt: function (v) { return v.toFixed(1); } }) +
        kv('Uptime, last 24 h', num(up) ? up.toFixed(2) + '%' : '--') +
        kv('Dish up since last boot', num(st.uptime_s) ? slDur(st.uptime_s) : '--') +
        kv('Outages, last 24 h', (SL.outages_24h || []).length);
    }
    if (kind === 'latency') {
      var lv = ser.filter(function (p) { return num(p.lat); }).map(function (p) { return Number(p.lat); });
      return big(num(st.latency_ms) && st.latency_ms >= 0 ? Math.round(st.latency_ms) : '--', 'ms') +
        slDetailChart(ser, 'lat', { min: 0 }) +
        kv('24 h average', num(SL.latency_24h_avg_ms) ? Math.round(SL.latency_24h_avg_ms) + ' ms' : '--') +
        kv('24 h lowest', lv.length ? Math.round(Math.min.apply(null, lv)) + ' ms' : '--') +
        kv('24 h highest', lv.length ? Math.round(Math.max.apply(null, lv)) + ' ms' : '--');
    }
    if (kind === 'power') {
      var pw = SL.power || {}, p24 = SL.power_24h || {};
      return big(num(pw.w) ? Math.round(pw.w) : '--', 'W') +
        slDetailChart(ser, 'power', { min: 0, maxKey: 'power_max' }) +
        kv('24 h average', num(p24.avg) ? Math.round(p24.avg) + ' W' : '--') +
        kv('24 h range', num(p24.min) ? Math.round(p24.min) + '\u2013' + Math.round(p24.max) + ' W' : '--') +
        (pw.et ? '<div class="note">Reading ' + esc(pw.et) + '</div>' : '');
    }
    var dm = slAvg(ser, 'down'), um = slAvg(ser, 'up');
    return '<div class="cctbig"><span class="cctnum slbig">' + slMbps(st.down_bps) + '</span><span class="cctunit">Mbps down</span>' +
      '<span class="cctnum slbig slup">' + slMbps(st.up_bps) + '</span><span class="cctunit">Mbps up</span></div>' +
      slDetailChart(ser, 'down', { min: 0, maxKey: 'down_max', fmt: function (v) { return v >= 10 ? Math.round(v) : v.toFixed(1); } }) +
      kv('24 h average download', dm !== null ? slMbps(dm * 1e6) + ' Mbps' : '--') +
      kv('24 h average upload', um !== null ? slMbps(um * 1e6) + ' Mbps' : '--') +
      '<div class="note">Reading ' + esc(st.et) + '</div>';
  }
  var SLDET_TITLE = { uptime: 'Uptime \u00b7 24 h', latency: 'Latency \u00b7 24 h', power: 'Power \u00b7 24 h', throughput: 'Throughput \u00b7 24 h' };
  /* tapping the Starlink Events card opens an Events overlay modeled on the Starlink app's Events screen:
     1-day tick timeline ("-1 day" ... "Now"), the selected event's name and a short description, and a newest-first list; tapping a row selects it.
     Data: SL.events_24h from /api/starlink (the dish event log the Events card uses). */
  var SL_EV_INFO = {
    OUTAGE_OBSTRUCTED: ['Obstructed', 'The dish lost its connection because something blocked its view of the sky, such as rigging, a mast or trees.'],
    OUTAGE_NO_PINGS: ['No pings', 'The dish got no replies from the Starlink network for a moment, so the connection dropped briefly.'],
    OUTAGE_NO_DOWNLINK: ['No downlink', 'The dish received no data from the satellite for a moment, so the connection dropped briefly.'],
    OUTAGE_UNKNOWN: ['Unknown outage', 'The connection dropped briefly, and the dish did not record a specific cause.'],
    OUTAGE_BOOTING: ['Booting', 'The dish was starting up, so there was no connection until it came online.'],
    OUTAGE_NO_SCHEDULE: ['No schedule', 'The dish had no satellite schedule for a moment, so the connection dropped.'],
    OUTAGE_SKY_SEARCH: ['Searching for satellites', 'The dish was searching the sky for satellites, so there was no connection yet.'],
    HIGH_DOWNLINK_PACKET_LOSS: ['High downlink packet loss', 'Many incoming data packets were lost. Downloads, calls and video can stutter during this.'],
    UT_ALERT_RAIN_SNR_PERSISTENTLY_LOW: ['Weather interference', 'Rain or heavy weather weakened the satellite signal for a while.'],
    UT_ALERT_ETH_NO_LINK: ['Ethernet unplugged', 'The dish lost its wired Ethernet link to the router.']
  };
  function slEvInfo(e) { var i = SL_EV_INFO[e.reason]; return i || [SL_REASON[e.reason] || String(e.reason || '').replace(/_/g, ' ').toLowerCase(), 'Recorded by the dish event log.']; }
  function slEvKey(e) { return e.start_utc + '|' + e.reason; }
  var SL_EV_SEL = null, SL_EV_W2 = 0;
  function slEvList() { return ((SL && SL.events_24h) || []).slice().sort(function (a, b) { return b.t - a.t; }); }
  function slEvEnd() { return (SL && SL.status) ? new Date(SL.status.utc).getTime() / 1000 : Date.now() / 1000; }
  function slEvSelIdx(list) { for (var i = 0; i < list.length; i++) if (slEvKey(list[i]) === SL_EV_SEL) return i; return 0; }
  function slEvTimeline(list, sel, pxW) {
    var W = Math.round(pxW || SL_EV_W2 || 320), Hh = 58, L = 2, R = 2, base = 40, t1 = slEvEnd(), t0 = t1 - 86400;
    var X = function (t) { return L + (W - L - R) * Math.max(0, Math.min(1, (t - t0) / 86400)); };
    var s = '<svg class="slevtlsvg" data-w="' + W + '" viewBox="0 0 ' + W + ' ' + Hh + '" style="width:100%;height:' + Hh + 'px;display:block" role="img" aria-label="Events timeline, last day">';
    s += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + base + '" y2="' + base + '" stroke="var(--cc-grid)" stroke-width="1"/>';
    list.forEach(function (e, i) {
      if (i === sel) return;
      var x = X(e.t).toFixed(1);
      s += '<line x1="' + x + '" x2="' + x + '" y1="' + (base - 12) + '" y2="' + base + '" stroke="var(--cc-muted)" stroke-width="1.5"/>';
    });
    if (list.length) { var xs = X(list[sel].t).toFixed(1); s += '<line x1="' + xs + '" x2="' + xs + '" y1="4" y2="' + (base + 4) + '" stroke="var(--ink)" stroke-width="3" stroke-linecap="round"/>'; }
    s += '<text x="' + L + '" y="' + (Hh - 3) + '" font-size="9" fill="var(--cc-muted)">-1 day</text>';
    s += '<text x="' + (W - R) + '" y="' + (Hh - 3) + '" text-anchor="end" font-size="9" fill="var(--cc-muted)">Now</text>';
    return s + '</svg>';
  }
  function slEventsDetail() {
    if (!SL || !SL.ok) return '<div class="note">Starlink data unavailable</div>';
    var list = slEvList();
    if (!list.length) return '<div class="slevtl">' + slEvTimeline(list, 0) + '</div><div class="note">No events in the last 24 hours</div>';
    var sel = slEvSelIdx(list), e = list[sel], info = slEvInfo(e);
    var h = '<div class="slevtl">' + slEvTimeline(list, sel) + '</div>';
    h += '<div class="slevsel"><div class="slevname">' + esc(info[0]) + '</div><div class="slevdesc">' + esc(info[1]) +
      (num(e.dur_s) ? ' Lasted ' + f(e.dur_s, 1) + ' s.' : '') + '</div></div>';
    h += '<div class="slevlist" role="listbox" aria-label="Events, newest first">' + list.map(function (x, i) {
      return '<button type="button" class="slevrow' + (i === sel ? ' sel' : '') + '" data-slevrow="' + i + '" role="option" aria-selected="' + (i === sel) + '">' +
        '<span class="slevtime">' + esc(slEt(x.t)) + '</span><span class="slevnm">' + esc(slEvInfo(x)[0]) + '</span></button>';
    }).join('') + '</div>';
    h += '<div class="note slevfoot">' + list.length + ' events in the last 24 hours, from the dish event log \u00b7 reading ' + esc(SL.status.et) + '.</div>';
    return h;
  }
  function slFitEvTl() {
    var svg = document.querySelector('#sldetwrap svg.slevtlsvg');
    if (!svg || !svg.parentNode) return;
    var w = Math.round(svg.getBoundingClientRect().width);
    if (!w) return;
    SL_EV_W2 = w;
    if (Math.abs(w - (+svg.getAttribute('data-w') || 0)) < 2) return;
    var list = slEvList(), tmp = document.createElement('div');
    tmp.innerHTML = slEvTimeline(list, list.length ? slEvSelIdx(list) : 0, w);
    if (tmp.firstChild) svg.parentNode.replaceChild(tmp.firstChild, svg);
  }
  function slEvRefreshBody() {
    var bd = document.querySelector('#sldetwrap .sldetbody'); if (!bd) return;
    var ls = bd.querySelector('.slevlist'), top = ls ? ls.scrollTop : 0;
    bd.innerHTML = slEventsDetail(); slFitEvTl();
    ls = bd.querySelector('.slevlist'); if (ls) ls.scrollTop = top;
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-slevrow]'); if (!b) return;
    var list = slEvList(), x = list[+b.getAttribute('data-slevrow')]; if (!x) return;
    SL_EV_SEL = slEvKey(x); slEvRefreshBody();
  });
  window.addEventListener('resize', function () { setTimeout(slFitEvTl, 50); });
  function closeSlDetail() { var w = document.getElementById('sldetwrap'); if (w) w.remove(); }
  function openSlDetail(kind) {
    closeSlDetail();
    var w = document.createElement('div');
    w.id = 'sldetwrap'; w.className = 'infowrap sldetwrap'; w.setAttribute('data-kind', kind);
    var ttl = kind === 'events' ? 'Events' : (SLDET_TITLE[kind] || 'Starlink');
    if (kind === 'events') SL_EV_SEL = null;
    w.innerHTML = '<div class="infosheet" role="dialog" aria-modal="true" aria-label="' + esc(ttl) + '">' +
      '<div class="infohd"><h2>' + esc(ttl) + '</h2><button type="button" class="infoclose" aria-label="Close">\u2715</button></div>' +
      '<div class="sldetbody">' + (kind === 'events' ? slEventsDetail() : slDetailBody(kind)) + '</div></div>';
    w.addEventListener('click', function (e) { if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) closeSlDetail(); });
    document.body.appendChild(w);
    if (kind === 'events') slFitEvTl();  // measure only once the overlay is in the page
  }
  document.addEventListener('click', function (e) { var b = e.target.closest && e.target.closest('[data-sldet]'); if (b) { e.preventDefault(); openSlDetail(b.getAttribute('data-sldet')); } });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeSlDetail(); });
  function slRender() { var el = $('starlinkp'); if (el) { el.innerHTML = pageStarlink(); } slFitEvents(); var dw = document.getElementById('sldetwrap'); if (dw) { var bd = dw.querySelector('.sldetbody'); if (bd) { if (dw.getAttribute('data-kind') === 'events') slEvRefreshBody(); else bd.innerHTML = slDetailBody(dw.getAttribute('data-kind')); } } var sh = document.querySelector('#sldevwrap .infosheet'); if (sh) sh.innerHTML = slDevicesSheet(); }

  /* ---------- Devices connected (live, Dec 16, 2026; the owner 4:17 AM ET "Add a devices connected tile. Clickable to show these details"). Display only.
     Data: /api/starlink -> devices_connected, from the Pi's read-only router client log (~/starlink-clients.jsonl, wifi_get_clients every minute).
     Band from the logged interface (ra0 = 2.4 GHz, rax0/rai0 = 5 GHz, none = Wired). Paused count from a read-only router wifi_get_config query
     (permanently blocked clients); if it cannot be read, no paused count is shown. Makers from the MAC vendor (IEEE OUI list); private-address
     iPhones/iPads show "Apple" as in the Starlink app. Connection badges follow the Starlink app: Wired and 2.4 GHz only. ---------- */
  function slDev() { return (SL && SL.devices_connected && SL.devices_connected.ok) ? SL.devices_connected : null; }
  var SL_DEV_ICON = {
    wifi: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 9.5a14 14 0 0 1 19 0"/><path d="M5.5 12.8a9.5 9.5 0 0 1 13 0"/><path d="M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1" fill="currentColor"/></svg>',
    wired: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="5" cy="12" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="19" cy="18" r="2"/><path d="M7 12h4m0 0 6-6m-6 6 6 6"/></svg>',
    paused: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M10 9v6M14 9v6"/></svg>'
  };
  function slPausedTxt(D) { return (D && num(D.paused) && D.paused > 0) ? (D.paused + ' paused · ') : ''; }
  function slDevicesTile() {
    var D = slDev();
    if (!D) return '<button type="button" class="card slcard sldevtile" id="sldevtile" aria-haspopup="dialog">' +
      '<div class="ch"><span class="ic">' + SL_DEV_ICON.wifi + '</span><h2>Devices connected</h2><span class="go" aria-hidden="true">›</span></div>' +
      '<div class="cctbig"><span class="cctnum slbig">--</span><span class="cctunit">devices</span></div>' +
      '<div class="note sldevsub">Device list unavailable</div></button>';
    var n = D.devices.length;
    var stale = D.age_s > 600 ? ' · last reading ' + esc(D.et) : '';
    return '<button type="button" class="card slcard sldevtile" id="sldevtile" aria-haspopup="dialog">' +
      '<div class="ch"><span class="ic">' + SL_DEV_ICON.wifi + '</span><h2>Devices connected</h2><span class="go" aria-hidden="true">›</span></div>' +
      '<div class="cctbig"><span class="cctnum slbig">' + n + '</span><span class="cctunit">' + (n === 1 ? 'device' : 'devices') + '</span></div>' +
      '<div class="note sldevsub">' + slPausedTxt(D) + 'tap for the list' + stale + '</div></button>';
  }
  function slDevBadge(conn) { return (conn === 'Wired' || conn === '2.4 GHz') ? '<span class="sldevbadge">' + esc(conn) + '</span>' : ''; }
  function slDevicesSheet() {
    var D = slDev();
    if (!D) return '<div class="infohd"><h2>Devices connected</h2><button type="button" class="infoclose" aria-label="Close">✕</button></div>' +
      '<div class="note sldevnote">The device list is unavailable right now.</div>';
    var rows = D.devices.map(function (d) {
      return '<div class="sldevrow"><span class="sldevic" aria-hidden="true">' + (SL_DEV_ICON[d.icon] || SL_DEV_ICON.wifi) + '</span>' +
        '<span class="sldevtxt"><span class="sldevname" style="display:block">' + esc(d.name) + '</span><span class="sldevmeta" style="display:block">' + esc(d.maker || '') + '</span></span>' +
        slDevBadge(d.conn) + '</div>';
    }).join('');
    if (num(D.paused) && D.paused > 0) rows += '<div class="sldevrow sldevpaused"><span class="sldevic" aria-hidden="true">' + SL_DEV_ICON.paused + '</span>' +
      '<span class="sldevtxt"><span class="sldevname">' + D.paused + (D.paused === 1 ? ' paused device' : ' paused devices') + '</span></span></div>';
    var pz = num(D.paused) ? ' Paused count from the router\'s saved client settings (read-only' + (D.paused_et ? ', read ' + esc(D.paused_et) : '') + ').' : '';
    return '<div class="infohd"><h2>Devices connected · ' + D.devices.length + (D.devices.length === 1 ? ' device' : ' devices') + '</h2><button type="button" class="infoclose" aria-label="Close">✕</button></div>' +
      '<div class="sldevhd">' + esc(D.router || 'Main Router') + '</div><div class="sldevlist">' + rows + '</div>' +
      '<div class="note sldevnote">Reading ' + esc(D.et) + (pz ? ' ·' + pz : '') + '</div>';
  }
  function closeSlDevices() { var w = document.getElementById('sldevwrap'); if (w) w.remove(); }
  function openSlDevices() {
    closeSlDevices();
    var w = document.createElement('div');
    w.id = 'sldevwrap'; w.className = 'infowrap sldevwrap';
    w.innerHTML = '<div class="infosheet" role="dialog" aria-modal="true" aria-label="Devices connected">' + slDevicesSheet() + '</div>';
    w.addEventListener('click', function (e) { if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) closeSlDevices(); });
    document.body.appendChild(w);
  }
  document.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('#sldevtile')) openSlDevices(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeSlDevices(); });


  /* The owner, Dec 16 2:58 PM / approved 4:20 PM: past alerts overlay from the Home attention chip.
     History is recorded on the Pi (attention_hist_ext.py, same data-status rules as the chip) and read from /api/attention-history. */
  function closeAttnHist() { var w = document.getElementById('attnwrap'); if (w) w.remove(); }
  function attnEt(t, withDay) {
    var d = new Date((t - 5 * 3600) * 1000);
    var h = d.getUTCHours(), m = d.getUTCMinutes();
    var hm = (h % 12 || 12) + ':' + (m < 10 ? '0' : '') + m + ' ' + (h < 12 ? 'AM' : 'PM') + ' ET';
    if (!withDay) return hm;
    var days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'], mon = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return days[d.getUTCDay()] + ' ' + mon[d.getUTCMonth()] + ' ' + d.getUTCDate() + ', ' + hm;
  }
  function attnDur(sec) {
    sec = Math.max(0, Math.round(sec));
    if (sec < 60) return 'under 1 min';
    var m = Math.round(sec / 60), dd = Math.floor(m / 1440), h = Math.floor(m % 1440 / 60), mm = m % 60;
    if (dd) return dd + ' d ' + h + ' h';
    if (h) return h + ' h ' + mm + ' min';
    return mm + ' min';
  }
  function attnHistBody(j) {
    var evs = (j && j.events) || [];
    var since = j && j.since ? 'History since ' + attnEt(j.since, true) : 'History has not started yet';
    if (!evs.length) return '<p class="attnhist">' + esc(since) + '. No attention items have been recorded.</p>';
    var nowDay = attnEt(j.now || Date.now() / 1000, true).slice(0, 12);
    var rows = evs.map(function (e) {
      var st = attnEt(e.start, true);
      var cl = e.active ? '<span class="ahact">Active</span>' : esc(attnEt(e.clear, true));
      return '<div class="ahrow"><div class="ahitem">' + esc(e.item) + '</div>' +
        '<div class="ahmeta"><span><span class="ahk">Started</span> ' + esc(st) + '</span><span><span class="ahk">Cleared</span> ' + cl + '</span>' +
        '<span><span class="ahk">Duration</span> ' + esc(attnDur(e.duration_s)) + (e.active ? ' so far' : '') + '</span></div></div>';
    }).join('');
    return '<div class="ahlist">' + rows + '</div><p class="attnhist">' + esc(since) + '</p>';
  }
  function openAttnHist() {
    closeAttnHist();
    var w = document.createElement('div');
    w.id = 'attnwrap'; w.className = 'infowrap';
    w.innerHTML = '<div class="infosheet" role="dialog" aria-modal="true" aria-label="Past alerts">' +
      '<div class="infohd"><h2>Past alerts</h2><button type="button" class="infoclose" aria-label="Close">\u2715</button></div>' +
      '<div id="attnbody"><p class="attnhist">Loading\u2026</p></div></div>';
    w.addEventListener('click', function (e) { if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) closeAttnHist(); });
    document.body.appendChild(w);
    fetch('/api/attention-history', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { var b = document.getElementById('attnbody'); if (b) b.innerHTML = attnHistBody(j); })
      .catch(function () { var b = document.getElementById('attnbody'); if (b) b.innerHTML = '<p class="attnhist">Past alerts are unavailable right now.</p>'; });
  }
  document.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('#attnbtn')) openAttnHist(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeAttnHist(); });

  /* Grok usage tile at the bottom of Home, from /api/grok-usage (data/grok_usage.json, re-read on each request). */
  var GROK = null;
  function grokEt(iso, withDay) {
    var t = Date.parse(iso); if (!isFinite(t)) return '';
    return attnEt(t / 1000, withDay);
  }
  function grokCard() {
    var g = GROK;
    if (!g || typeof g !== 'object' || !num(g.weekly_used_pct)) return '';
    var pct = Number(g.weekly_used_pct);
    var cls = pct >= 95 ? ' guhigh' : (pct >= 85 ? ' guwarn' : '');
    var reset = '';
    var rt = g.resets_at ? Date.parse(g.resets_at) : NaN;
    if (isFinite(rt)) {
      var left = rt - Date.now();
      if (left <= 0) reset = 'Reset due \u00b7 awaiting refresh';
      else {
        var mins = Math.floor(left / 60000), h = Math.floor(mins / 60), m = mins % 60;
        var dd = new Date((rt / 1000 - 5 * 3600) * 1000), days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
        reset = 'Resets ' + days[dd.getUTCDay()] + ' ' + grokEt(g.resets_at, false) + ' \u00b7 in ' + (h >= 24 ? Math.floor(h / 24) + 'd ' + (h % 24) + 'h ' : h + 'h ') + m + 'm';
      }
    }
    var foot = [];
    if (g.plan) foot.push(String(g.plan));
    if (num(g.credits_left_usd) && Number(g.credits_left_usd) > 0) foot.push('$' + (Math.round(Number(g.credits_left_usd) * 100) / 100) + ' credits');
    if (g.checked_at && grokEt(g.checked_at, false)) foot.push('updated ' + grokEt(g.checked_at, false));
    return '<div class="card cctile grokuse"><div class="cctname">GROK USAGE</div>' +
      '<div class="guval' + cls + '"><span class="gunum">' + (Math.round(pct * 10) / 10) + '<span class="u">%</span></span><span class="gulab">Weekly used</span></div>' +
      '<div class="gbar' + cls + '"><i style="width:' + Math.max(0, Math.min(100, pct)).toFixed(1) + '%"></i></div>' +
      (reset ? '<div class="gureset">' + esc(reset) + '</div>' : '') +
      (foot.length ? '<div class="note gufoot">' + esc(foot.join(' \u00b7 ')) + '</div>' : '') + '</div>';
  }
  function grokPlace() { var el = document.getElementById('grokuse'); if (el) { var h = grokCard(); if (el.innerHTML !== h) el.innerHTML = h; } }
  function grokFetch() {
    return fetch('/api/grok-usage', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { GROK = j; grokPlace(); }).catch(function () {});
  }

  // AT-218 (the owner approved Dec 16, 2026): background pollers run only while the page is visible and their tab is showing.
  // The anchor alarm status keeps polling on every tab while the page is visible (safety display); it pauses only when hidden.
  function pollWhen(pages, fn) {
    return function () {
      if (document.hidden) return;
      if (pages && pages.indexOf(currentPage()) < 0) return;
      return fn.apply(null, arguments);
    };
  }
  function refreshVisibleTab(includeData) {
    if (document.hidden) return;
    var pg = currentPage();
    if (includeData !== false) { load(); loadAlarm(); }
    if (pg === 'home' || pg === 'weather') { loadWind(); loadEnv(); }
    if (pg === 'home') { loadWM(); loadPower(); loadAnchorLight(); grokFetch(); loadTides(); loadAnchorView(); }
    if (pg === 'weather') { loadWeather(); loadTides(); }
    if (pg === 'power') { loadPower(); loadPowerCtl(); loadGenHistory(); }
    if (pg === 'anchor') { loadAnchorView(); loadNB(); }
    if (pg === 'fridge') { loadDuty(); loadFDuty(); loadFzSet(); }
    if (pg === 'water') { loadWM(); loadWmHistory(); }
    if (pg === 'engines') { loadEngHours(); }
    if (pg === 'starlink') { slFetch(); }
    if (pg === 'music') { muFetch(); }
    if (pg === 'reports') { rpFetch(); }
    if (pg === 'polars') { polFetch(true); }
  }
  setInterval(pollWhen(['home'], grokFetch), 60000);
  setInterval(pollWhen(['home'], grokPlace), 30000);
  setInterval(pollWhen(['starlink'], slFetch), 30000);
//# sourceURL=/js/starlink.js
