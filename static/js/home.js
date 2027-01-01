/* Boat dashboard app - js/home.js: Home pages.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- home pages ---------- */
  function homeAnchor(d) {
    // while anchored, show the AC-input card (Generator or Shore power) whenever AC is connected.
    var acA = d.ac_input || {};
    var acCardA = acA.present ? card(acA.from_generator ? 'Generator' : 'Shore power', I.plug, shoreBody(d), '#/power') : '';
    return windHeroCard(d) + homeGpsStrip() + anchorCard(d, '#/anchor') + acCardA + socHero(d, '#/power') +
      fridgeSmall(d, '#/fridge') + seaCard(d) + waterSmall(d, '#/water') + envCards(d) + tideCard();
  }
  function baroStrip(d) {
    var b = d.baro || {};
    var bt = b.trend_3h ? '3 h trend: ' + b.trend_3h + (num(b.change_3h_inhg) && b.trend_3h !== 'steady' ? ', ' + (b.change_3h_inhg > 0 ? '+' : '−') + Math.abs(b.change_3h_inhg).toFixed(2) + ' inHg' : '') : '';
    return card('Barometer', I.gauge, '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:10px"><div class="val md">' + V(b.value, 2, 'inHg') + '</div><div class="note">' + esc(bt) + '</div></div>' + asof([['Barometer', b]]), '#/weather');
  }
  function homeUnderway(d) {
    var nav = d.nav || {}, en = d.engines || {}, al = d.alternators || {}, ais = d.ais_nearest || {};
    var dk = d.depth_under_keel || {};
    var cls = num(dk.value) ? (dk.value < 3 ? ' vshallow' : (dk.value < 5 ? ' shallow' : '')) : '';
    var h = '';
    h += card('Navigation', I.nav, '<div class="grid g3">' +
      '<div><div class="lab">SOG</div><div class="val">' + V(nav.sog_kn, 1, 'kn') + '</div></div>' +
      '<div><div class="lab">COG</div><div class="val md">' + (num(nav.cog_deg) ? nav.cog_deg + '°<span class="u">T</span>' : '--') + '</div><div class="note">' + esc(nav.cog_compass || '') + '</div></div>' +
      '<div><div class="lab">Heading</div><div class="val md">' + (num(nav.heading_deg) ? nav.heading_deg + '°<span class="u">T</span>' : '--') + '</div><div class="note">' + esc(nav.heading_compass || '') + '</div></div></div>' +
      (num(nav.sog_kn) && nav.sog_kn < 0.5 ? '<div class="note">COG is not meaningful at this speed.</div>' : '') +
      (nav.stale ? '<div class="asof"><span class="stale staleamber">Navigation: stale, as of ' + esc(nav.as_of_et || '?') + '</span></div>' : ''), '#/anchor');
    h += '<div class="grid g2 mb"><div class="card depth-big' + cls + '"><div class="ch"><span class="ic">' + I.depth + '</span><h2>Depth</h2></div>' +
      '<div class="val">' + V(dk.value, 1, 'ft') + '</div><div class="note">under the keel</div>' +
      '<div class="note">' + (num((d.depth_water || {}).value) ? f(d.depth_water.value, 1) + ' ft of water' : '') + '</div>' + asof([['Depth', dk]]) + '</div>' +
      card('Engines', I.engine, '<div class="val md">' + esc(en.value || '--') + '</div>' +
        '<div style="margin-top:8px"><div class="lab">Alternators</div><div class="val sm">' + V(al.value, 0, 'A') + '</div>' +
        '<div class="note">port ' + f(al.port_a, 0) + ' A · stbd ' + f(al.stbd_a, 0) + ' A</div></div>' + asof([['Engines', en], ['Alternators', al]])) + '</div>';
    h += windCard(d, '#/weather', true);
    h += socHero(d, '#/power');
    var aisBody;
    if (ais.value) {
      aisBody = '<div class="val sm">' + esc(ais.value) + '</div><div class="note">' + f(ais.range_nm, 2) + ' nm' + (num(ais.bearing_deg) ? ', bearing ' + ais.bearing_deg + '° T (' + esc(ais.bearing_compass) + ')' : '') + '</div>' +
        '<div class="note">' + (num(ais.cpa_nm) ? 'CPA ' + f(ais.cpa_nm, 2) + ' nm' + (num(ais.tcpa_min) ? ', TCPA ' + ais.tcpa_min + ' min' : '') : 'CPA not available') + '</div>' + asof([['AIS', ais]]);
    } else aisBody = '<div class="note">No AIS targets logged in the last 10 min</div>';
    var fr = d.fridge || {};
    h += card('Nearest AIS target', I.ais, aisBody) + fridgeSmall(d, '#/fridge');
    h += seaCard(d);
    return h;
  }
  function shoreBody(d) {
    var ac = d.ac_input || {}, inv = d.inverter || {};
    var src = ac.present ? (ac.from_generator ? 'Generator present' : 'Shore power present') : 'No AC input';
    return '<div class="val sm">' + esc(src) + '</div>' +
      '<div class="grid" style="grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:10px">' +
      '<div><div class="lab">Voltage</div><div class="val sm">' + V(ac.voltage_v, 0, 'V') + '</div></div>' +
      '<div><div class="lab">Current</div><div class="val sm">' + V(ac.current_a, 1, 'A') + '</div></div>' +
      '<div><div class="lab">Frequency</div><div class="val sm">' + V(ac.frequency_hz, 1, 'Hz') + '</div></div>' +
      '<div><div class="lab">Input limit</div><div class="val sm">' + V(ac.current_limit_a, 0, 'A') + '</div></div></div>' +
      '<div class="kv" style="margin-top:8px"><span class="k">Inverter</span><span class="v">' + esc(inv.value || '--') + '</span></div>' +
      '<div class="kv"><span class="k">Quattro charge state</span><span class="v">' + esc(ac.quattro_charge_state || '--') + '</span></div>' +
      '<div class="kv"><span class="k">Quattro charge rate</span><span class="v">' + (num(ac.quattro_dc_a) ? Number(ac.quattro_dc_a).toFixed(1) + ' A' : '--') + '</span></div>' +
      (ac.phoenix || num(ac.phoenix_port_a) ? '<div class="kv"><span class="k">Phoenix port</span><span class="v">' + (num(ac.phoenix_port_a) ? Number(ac.phoenix_port_a).toFixed(1) + ' A' : '--') + '</span></div>' : '') +
      (ac.phoenix || num(ac.phoenix_stbd_a) ? '<div class="kv"><span class="k">Phoenix starboard</span><span class="v">' + (num(ac.phoenix_stbd_a) ? Number(ac.phoenix_stbd_a).toFixed(1) + ' A' : '--') + '</span></div>' : '') +
      (ac.stale ? '<div class="asof"><span class="stale staleamber">AC input: stale, as of ' + esc(ac.as_of_et || '?') + '</span></div>' : '');
  }
  function homeDock(d) {
    return card((d.ac_input || {}).from_generator ? 'Generator' : 'Shore power', I.plug, shoreBody(d), '#/power') + socHero(d, '#/power') +
      fridgeSmall(d, '#/fridge') + seaCard(d) + waterSmall(d, '#/water') +
      windCard(d, '#/weather') + baroStrip(d) +
      '<div class="card"><div class="kv"><span class="k">Depth under keel</span><span class="v">' + f((d.depth_under_keel || {}).value, 1) + ' ft</span></div></div>';
  }
  /* AT-304 (Dec 24, 2026): Sea and cabin card on Home (Sea / Inside / Humidity tiles). the owner, Dec 24 2:0x PM:
     "Don't need the graph, just the individual tiles" then "Better yet...click on the tiles to get the graphs?"
     Default: tiles only. Tapping a tile opens that reading's 24 h graph below the tiles; tapping it again closes it.
     SEA_OPEN remembers the open graph across the 60 s auto-refresh redraws. */
  var SEA_OPEN = null;
  function seaSeries(kind, d) {
    if (kind === 'sea') return ((d.sea || {}).hist_24h || []).slice();
    var sp = (typeof DATA !== 'undefined' && DATA && DATA.sparklines) || {};
    var arr = kind === 'cab' ? sp.inside_f : sp.inside_rh_pct;
    return (arr || []).map(function (p) { return Array.isArray(p) ? p[1] : p; });
  }
  function seaSpark(kind, d) {
    var meta = { sea: ['Sea temperature', '\u00b0', 1], cab: ['Inside temperature', '\u00b0', 1], hum: ['Inside humidity', '%', 0] }[kind];
    var h = seaSeries(kind, d);
    var vals = h.filter(num).map(Number);
    var cap = '<div class="seacap"><span class="seacapdot"></span>' + meta[0] + ', last 24 h';
    if (vals.length < 3) return '<div class="seachart" id="seachart">' + cap + '</div><div class="note" style="margin-top:4px">No 24 h history yet</div></div>';
    var W = 600, Hh = 118, L = 6, R = 594, top = 14, bot = 100;
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    var minSpan = kind === 'hum' ? 4 : 1.0;
    if (hi - lo < minSpan) { var m = (hi + lo) / 2; lo = m - minSpan / 2; hi = m + minSpan / 2; } else { var pad = (hi - lo) * 0.15; lo -= pad; hi += pad; }
    var n = h.length;
    var X = function (k) { return L + (R - L) * k / Math.max(1, n - 1); };
    var Y = function (v) { return bot - (bot - top) * (v - lo) / (hi - lo); };
    var segs = [], c = [];
    h.forEach(function (v, k) { if (!num(v)) { if (c.length) segs.push(c); c = []; return; } c.push([X(k), Y(Number(v)), Number(v), k]); });
    if (c.length) segs.push(c);
    function smooth(sg) {
      var dd = 'M' + sg[0][0].toFixed(1) + ' ' + sg[0][1].toFixed(1);
      for (var i = 0; i < sg.length - 1; i++) {
        var p0 = sg[i - 1] || sg[i], p1 = sg[i], p2 = sg[i + 1], p3 = sg[i + 2] || p2;
        dd += ' C' + (p1[0] + (p2[0] - p0[0]) / 6).toFixed(1) + ' ' + (p1[1] + (p2[1] - p0[1]) / 6).toFixed(1) + ' ' +
          (p2[0] - (p3[0] - p1[0]) / 6).toFixed(1) + ' ' + (p2[1] - (p3[1] - p1[1]) / 6).toFixed(1) + ' ' + p2[0].toFixed(1) + ' ' + p2[1].toFixed(1);
      }
      return dd;
    }
    var gid = 'seag' + (++uid);
    var s = '<svg class="seaspark" viewBox="0 0 ' + W + ' ' + Hh + '" preserveAspectRatio="none" role="img" aria-label="' + meta[0] + ', last 24 hours">';
    s += '<defs><linearGradient id="' + gid + '" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--sea)" stop-opacity=".34"/><stop offset="1" stop-color="var(--sea)" stop-opacity=".02"/></linearGradient></defs>';
    [top, (top + bot) / 2, bot].forEach(function (y) { s += '<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + R + '" y2="' + y.toFixed(1) + '" stroke="var(--sea)" stroke-opacity=".14" stroke-width="1" vector-effect="non-scaling-stroke"/>'; });
    segs.forEach(function (sg) {
      if (sg.length < 2) return;
      var dd = smooth(sg);
      s += '<path d="' + dd + ' L' + sg[sg.length - 1][0].toFixed(1) + ' ' + bot + ' L' + sg[0][0].toFixed(1) + ' ' + bot + ' Z" fill="url(#' + gid + ')"/>';
      s += '<path d="' + dd + '" fill="none" stroke="var(--sea)" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>';
    });
    s += '</svg>';
    var marks = '';
    var all = [];
    segs.forEach(function (sg) { sg.forEach(function (p) { all.push(p); }); });
    var dlo = Math.min.apply(null, vals), dhi = Math.max.apply(null, vals);
    function fmt(v) { return Number(v).toFixed(meta[2]) + meta[1]; }
    if (all.length) {
      var pLo = all.reduce(function (a, b) { return b[2] < a[2] ? b : a; });
      var pHi = all.reduce(function (a, b) { return b[2] > a[2] ? b : a; });
      var last = all[all.length - 1];
      function mk(p, cls) {
        var xp = (p[0] / W * 100).toFixed(2), yp = p[1].toFixed(1);
        return '<i class="seadot ' + cls + '" style="left:' + xp + '%;top:' + yp + 'px"></i>';
      }
      if (pHi[2] !== pLo[2]) { marks += mk(pHi, 'hi'); marks += mk(pLo, 'lo'); }
      marks += mk(last, 'now');
    }
    // subtle y scale: 24 h high at the top gridline, 24 h low at the bottom gridline (HTML so text stays the same size on every screen)
    var scale = '<span class="seay hi" style="top:' + top + 'px">' + fmt(dhi) + '</span><span class="seay lo" style="top:' + bot + 'px">' + fmt(dlo) + '</span>';
    var nowv = all.length ? fmt(all[all.length - 1][2]) : '';
    return '<div class="seachart" id="seachart">' + cap + (nowv ? '<span class="seanow">now ' + nowv + '</span>' : '') + '</div>' +
      '<div class="seaplot">' + s + marks + scale + '</div>' +
      '<div class="seaaxis"><span>24 h ago</span><span>12 h ago</span><span>now</span></div></div>';
  }
  function seaCard(d) {
    /* AT-304 (Dec 24, 2026, the owner 1:5x PM): "Add sea temp and the other missing environmental data here", between
       Refrigeration and Water and fuel. Sea temperature, cabin (Inside RuuviTag) temperature and humidity. */
    var sea = d.sea || {}, cab = d.cabin || {}, hu = d.cabin_humidity || {};
    var seaOk = num(sea.value) && !sea.stale;
    var sub1 = '';
    if (num(sea.low_24h) && num(sea.high_24h)) {
      sub1 = '<span class="envk">24 h</span> ' + Number(sea.low_24h).toFixed(1) + '\u00b0 \u2013 ' + Number(sea.high_24h).toFixed(1) + '\u00b0';
      if (num(sea.change_24h)) {
        var ch = Number(sea.change_24h);
        sub1 += '<span class="envtrend"><span class="envsep">\u00b7</span>' + (Math.abs(ch) < 0.05 ? 'steady' : '<span class="envarr">' + (ch > 0 ? '\u25b2' : '\u25bc') + '</span> ' + (ch > 0 ? '+' : '\u2212') + Math.abs(ch).toFixed(1) + '\u00b0') + '</span>';
      }
    }
    var sub2 = num(hu.dew_point_f) ? '<span class="envk">Dew point</span> ' + Math.round(hu.dew_point_f) + '\u00b0' : '';
    function cell(key, label, icon, val, unit, sub, cls) {
      var open = SEA_OPEN === key;
      return '<button type="button" class="envcell ' + (cls || '') + (open ? ' open' : '') + '" data-seatile="' + key + '" aria-expanded="' + (open ? 'true' : 'false') + '"' + (open ? ' aria-controls="seachart"' : '') + ' aria-label="' + label + ', show 24 hour graph">' +
        '<span class="envlab"><span class="envico">' + icon + '</span>' + label + '</span>' +
        '<span class="envval">' + val + (val === '--' ? '' : '<span class="u">' + unit + '</span>') + '</span>' +
        '<span class="envsub">' + (sub || '') + '</span></button>';
    }
    var body = '<div class="envgrid">' +
      cell('sea', 'Sea', I.wave, seaOk ? Number(sea.value).toFixed(1) : '--', '\u00b0F', sub1, 'sea') +
      cell('cab', 'Inside', I.home, num(cab.value) && !cab.stale ? Number(cab.value).toFixed(1) : '--', '\u00b0F', '', 'cab') +
      cell('hum', 'Humidity', I.drop, num(hu.value) && !hu.stale ? String(Math.round(hu.value)) : '--', '%', sub2, 'hum') +
      '</div>' + (SEA_OPEN ? seaSpark(SEA_OPEN, d) : '') + asof([['Sea temperature', sea], ['Inside', cab], ['Humidity', hu]]);
    return '<div class="card seacard"><div class="ch"><span class="ic">' + I.temp + '</span><h2>Sea and cabin</h2></div>' + body + '</div>';
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('button[data-seatile]') : null;
    if (!b) return;
    e.preventDefault();
    var k = b.getAttribute('data-seatile');
    SEA_OPEN = SEA_OPEN === k ? null : k;
    if (typeof window.__boatRedraw === 'function') window.__boatRedraw();
    var nb = document.querySelector('button[data-seatile="' + k + '"]');
    if (nb && nb.focus) { try { nb.focus({ preventScroll: true }); } catch (x) { nb.focus(); } }
  });
//# sourceURL=/js/home.js
