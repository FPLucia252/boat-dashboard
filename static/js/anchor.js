/* Boat dashboard app - js/anchor.js: Anchor page: swing rings, AIS, coast, anchor alarm, owner dialogs, Leaflet map, track / traffic toggles.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Anchor page view (item 14): swing rings on our refined anchor, heading-tick cloud, AIS, coast ---------- */
  var AV = null, AV_WIN = 24, AV_ZOOM = 1, AV_BASE_EXT = null;
  /* AIS boat name labels, tune here:
     Anchor view: names only when the visible half-extent (ext, ft) is at or below AIS_LABEL_MAX_EXT_FT.
     Map overview (Leaflet): permanent name labels only at zoom AIS_LABEL_MIN_ZOOM or closer; otherwise on tap. */
  var AIS_LABEL_MAX_EXT_FT = 600;
  var AIS_LABEL_MIN_ZOOM = 17;
  /* Anchor view map height: about 72% of the viewport height, never wider than the card, at least square */
  var AV_MAP_VH = 0.72;
  function avMapVBH() {
    var vw = window.innerWidth || 390, vh = window.innerHeight || 844;
    var cardW = Math.min(vw, 980) - 28 - 34;   // main padding 14 each side, card padding 16 each side + borders
    if (vw >= 760) cardW = Math.min(vw, 980) - 28 - 34;   // Anchor view spans both columns on wide screens
    var r = AV_MAP_VH * vh / Math.max(200, cardW);
    return Math.round(360 * Math.min(2.0, Math.max(1, r)));
  }
  /* furthest zoom-out: the map half-width reaches the farthest included AIS boat, or 0.5 nm, whichever is larger */
  function avMinZoom() {
    if (!AV || !AV_BASE_EXT) return 0.5;
    var far = 0.5 * 6076.12;
    aisBoats().forEach(function (b) {
      var p = b.pts && b.pts[b.pts.length - 1];
      if (p) far = Math.max(far, Math.hypot(p[1], p[2]));
    });
    return Math.min(1, AV_BASE_EXT / (far * 1.08));
  }
  function swingStats() {
    if (AV && AV.swing && num(AV.swing.p98_ft)) return AV.swing;
    return null;
  }
  var MAP_TOUCHES = 0, AV_PENDING = null;
  function mapBusy() { return MAP_TOUCHES > 0; }
  function applyAnchorView(j) {
    if (mapBusy()) { AV_PENDING = j; return; }   // never redraw mid-pinch
    AV_PENDING = null;
    AV = j; if (DATA) render(DATA);
  }
  document.addEventListener('touchstart', function (e) { if (e.target && e.target.closest && e.target.closest('#almap')) MAP_TOUCHES = e.touches.length; }, { passive: true, capture: true });
  function mapTouchEnd(e) {
    if (!MAP_TOUCHES) return;
    MAP_TOUCHES = e.touches ? e.touches.length : 0;
    if (!MAP_TOUCHES && AV_PENDING) { var j = AV_PENDING; setTimeout(function () { if (!mapBusy() && AV_PENDING === j) applyAnchorView(j); }, 400); }
  }
  document.addEventListener('touchend', mapTouchEnd, { passive: true, capture: true });
  document.addEventListener('touchcancel', mapTouchEnd, { passive: true, capture: true });
  function loadAnchorView() {
    fetch('/api/anchor-view', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(applyAnchorView).catch(function () {});
  }
  function liveAnchorTick() {
    if (document.hidden) return;
    if (currentPage() === 'anchor') { loadAnchorView(); return; }
    if (currentPage() === 'home') loadAnchorView();   // Home anchor tile pill uses the same swing basis
  }
  setInterval(liveAnchorTick, 30000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden && (currentPage() === 'anchor' || currentPage() === 'home')) loadAnchorView(); });
  function ddm(v, pos, neg) {
    if (!num(v)) return '--';
    var h = v >= 0 ? pos : neg, a = Math.abs(v), dg = Math.floor(a), m = (a - dg) * 60;
    return dg + '° ' + m.toFixed(3) + "' " + h;
  }
  // AIS boats: one entry per vessel (by MMSI, else name), keeping the newest.
  function aisBoats() {
    var best = {}, order = [];
    (AV && AV.ais || []).forEach(function (b) {
      var key = b.mmsi ? 'm:' + b.mmsi : 'n:' + String(b.name || '').toUpperCase();
      var t = b.pts && b.pts.length ? b.pts[b.pts.length - 1][0] : -Infinity;
      if (!(key in best)) { best[key] = b; order.push(key); return; }
      var o = best[key], ot = o.pts && o.pts.length ? o.pts[o.pts.length - 1][0] : -Infinity;
      if (t >= ot) best[key] = b;
    });
    // Dec 16 7:09 PM rebuild: registered neighbors (incl. AIS-dark ones) merged in; boats that left removed (nbMerge).
    return nbMerge(order.map(function (k) { return best[k]; }));
  }
  // Latest AIS point: prefer the newest point inside the window, else the newest overall.
  function aisLatest(b, now, winS) {
    var pts = b.pts || [];
    return pts.length ? pts[pts.length - 1] : null;   // latest fix as of this refresh
  }
  // Icon sizes: Boat dashboard triangle to the real hull length (example catamaran, ~39 ft LOA), clamped.
  var BOAT_LOA_FT = 39;
  function clampPx(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  // pxPerFt: screen pixels per foot. The AIS triangle path is 7 units long (tip -4 to base +3).
  function boatTriScale(pxPerFt) { return clampPx(BOAT_LOA_FT * pxPerFt, 14, 60) / 7; }
  function anchorIconPx(pxPerFt) { return clampPx(BOAT_LOA_FT * pxPerFt * 0.5, 12, 28); }
  function leafletPxPerFt(lat) {
    var z = AL_MAP.getZoom();
    var mpp = 156543.03392 * Math.cos(lat * Math.PI / 180) / Math.pow(2, z);
    return 1 / (mpp * 3.280839895);
  }
  function hull(pts) {
    var p = pts.slice().sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
    if (p.length < 3) return p;
    function cross(o, a, b) { return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]); }
    var lo = [], up = [];
    p.forEach(function (q) { while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop(); lo.push(q); });
    for (var i = p.length - 1; i >= 0; i--) { var q = p[i]; while (up.length >= 2 && cross(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop(); up.push(q); }
    lo.pop(); up.pop();
    return lo.concat(up);
  }
  function knownRodeFt() {
    var c = (typeof AM !== 'undefined' && AM && AM.certainty) ? AM.certainty : null;
    if (c && num(c.captain_rode_ft)) return Number(c.captain_rode_ft);
    if (c && num(c.rode_ft)) return Number(c.rode_ft);
    var a = AV && AV.anchor;
    if (a && num(a.rode_ft)) return Number(a.rode_ft);
    return null;
  }
  function scopeRode(wd) {
    var c = (typeof AM !== 'undefined' && AM && AM.certainty) ? AM.certainty : null;
    var cap = 250;
    if (c && num(c.rode_max_ft)) cap = Number(c.rode_max_ft);
    if (c && c.rode_est_ready && num(c.reach_est_ft) && wd !== null && wd + 4 > 0) {
      var reach = Number(c.reach_est_ft);
      var rode = Math.sqrt(reach * reach + (wd + 4) * (wd + 4));
      if (rode > cap) rode = cap;
      return { ft: rode, approx: true };
    }
    var guess = knownRodeFt();
    if (num(guess)) return { ft: Number(guess), approx: false };
    return { ft: null, approx: false };
  }
  // shared GPS quality for the Anchor title line and the Home strip. AV.gnss: hdop, sats, method, t.
  function gpsQuality() {
    var g = (typeof AV !== 'undefined' && AV) ? AV.gnss : null;
    if (!(g && num(g.hdop) && num(g.t) && (Date.now() / 1000 - Number(g.t)) <= 120)) return { ok: false, cls: 'gpsmuted', html: 'GPS --', tier: null };
    var h = Number(g.hdop);
    var tier = h < 1 ? 'Excellent' : h < 2 ? 'Good' : h <= 5 ? 'Fair' : 'Poor';
    var cls = (tier === 'Excellent' || tier === 'Good') ? 'gpsgood' : tier === 'Fair' ? 'gpsfair' : 'gpspoor';
    var html = 'GPS ±' + Math.round(h * 16) + ' ft · <b class="' + cls + '">' + tier + '</b>' + (num(g.sats) ? ' · ' + Math.round(g.sats) + ' sats' : '');
    return { ok: true, cls: cls, html: html, tier: tier, method: g.method || '' };
  }
  // Home GPS strip opens a details panel styled like the circled-i panels. Details from /api/gnss (cached 15 s on the Pi).
  var GNSS = null;
  function gpsRow(k, v) { return '<div class="kv"><span class="k">' + esc(k) + '</span><span class="v">' + v + '</span></div>'; }
  function gpsDetailsHtml() {
    var g = GNSS, av = (typeof AV !== 'undefined' && AV && AV.gnss) || {};
    var q = gpsQuality();
    if (!g || g.ok === false) return '<p class="note">' + (g ? 'GPS details unavailable right now.' : 'Loading GPS details…') + '</p>' +
      gpsRow('Accuracy', q.ok ? '±' + q.html.replace(/^GPS ±/, '').split(' ')[0] + ' ft' : '--');
    var n = function (v, d) { return num(v) ? Number(v).toFixed(d) : '--'; };
    var age = '';
    if (g.horizontalDilution_ts) { var a = Math.round(Date.now() / 1000 - Date.parse(g.horizontalDilution_ts) / 1000); age = a + ' s'; } else age = '--';
    var h = '<div class="gpsdet">' +
      gpsRow('Quality', q.ok ? q.html.replace(/^GPS /, '') : 'GPS --') +
      gpsRow('Fix type', esc(g.methodQuality || av.method || '--')) +
      gpsRow('System', esc(g.type || '--')) +
      gpsRow('HDOP', n(g.horizontalDilution, 2)) +
      gpsRow('PDOP', n(g.positionDilution, 2)) +
      gpsRow('Accuracy', num(g.horizontalDilution) ? '±' + Math.round(g.horizontalDilution * 16) + ' ft' : '--') +
      gpsRow('Satellites used (Garmin)', num(g.satellites) ? String(Math.round(g.satellites)) : '--') +
      gpsRow('In view', num(g.in_view_count) ? String(g.in_view_count) : '--') +
      gpsRow('Fix age', age) + '</div>';
    var list = g.in_view || [];
    if (list.length) {
      h += '<div class="lab" style="margin-top:8px">Satellites in view</div><table class="gpssats"><tr><th>PRN</th><th>Elev</th><th>Az</th><th>SNR</th></tr>' +
        list.slice().sort(function (a, b) { return (a.prn || 0) - (b.prn || 0); }).map(function (x) {
          return '<tr><td>' + esc(x.prn) + '</td><td>' + (num(x.elev_deg) ? Math.round(x.elev_deg) + '°' : '--') + '</td><td>' + (num(x.az_deg) ? Math.round(x.az_deg) + '°' : '--') + '</td><td>' + (num(x.snr) ? Math.round(x.snr) : '--') + '</td></tr>';
        }).join('') + '</table>';
    }
    return h;
  }
  function closeGps() { var w = document.getElementById('gpswrap'); if (w) w.remove(); }
  function renderGps() {
    var b = document.getElementById('gpsbody'); if (b) b.innerHTML = gpsDetailsHtml();
  }
  function openGps() {
    closeGps();
    var w = document.createElement('div');
    w.id = 'gpswrap'; w.className = 'infowrap';
    w.innerHTML = '<div class="infosheet" role="dialog" aria-modal="true" aria-label="GPS details">' +
      '<div class="infohd"><span class="infobtn static" aria-hidden="true">i</span><h2>GPS details</h2><button type="button" class="infoclose" aria-label="Close">✕</button></div>' +
      '<div id="gpsbody">' + gpsDetailsHtml() + '</div></div>';
    w.addEventListener('click', function (e) { if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) closeGps(); });
    document.body.appendChild(w);
    fetch('/api/gnss', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { GNSS = j; renderGps(); }).catch(function () { GNSS = { ok: false }; renderGps(); });
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('[data-gpsdetails]') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    openGps();
  });
  function homeGpsStrip() {
    var q = gpsQuality();
    return '<button type="button" class="gpsstrip" data-gpsdetails="1"><span>' + q.html + (q.ok && q.method ? ' · ' + esc(q.method) : '') + '</span><span class="gpschev">›</span></button>';
  }
  /* "Auto refine" / "Manual position" for Boat dashboard's single anchor spot.
     Fresh drop starts in Manual position on the manual pin. The server promotes to Auto refine
     once the swing arc and 95% uncertainty pass the thresholds and the drag guardrails.
     One pin: the map dot, rode line, drag sector, swing circle, alarm radius circle and the alarm
     itself all centre on the same alarm pin (AL.anchor). AV.anchor is the track/coast frame and
     matches that pin after Auto lock-in. Each falls back to the other if missing.
     Shared across devices via /api/anchor-mode. Saving a dragged dot, "Set anchor at boat now" or a manual
     "Set anchor" starts Manual position so the manual pin stays selected. */
  var ANCHOR_MODE = 'manual';
  var AM = null;
  function hasLL(p) { return !!(p && num(p.lat) && num(p.lon)); }
  function applyAnchorMode(j) {
    if (!j) return;
    AM = j.anchor_mode && j.anchor_mode.mode ? j.anchor_mode : j;
    if (AM && (AM.mode === 'auto' || AM.mode === 'manual')) ANCHOR_MODE = AM.mode;
    try { localStorage.setItem('boat_anchor_mode', ANCHOR_MODE); } catch (e) {}
  }
  function chosenAnchor() {
    var ref = AV && AV.anchor, man = AL && AL.anchor;
    // One source of truth for the drawn center: the alarm pin. Auto and Manual
    // both use it so the map cannot sit on a different spot from the alarm.
    if (hasLL(man)) return man;
    return hasLL(ref) ? ref : null;
  }
  function chainReachFt() {
    if (AV && num(AV.chain_reach_ft) && Number(AV.chain_reach_ft) > 0) return Number(AV.chain_reach_ft);
    if (AM && AM.thresholds && num(AM.thresholds.chain_reach_ft)) return Number(AM.thresholds.chain_reach_ft);
    return 111;
  }
  function setAnchorMode(m) {
    ANCHOR_MODE = m === 'manual' ? 'manual' : 'auto';
    try { localStorage.setItem('boat_anchor_mode', ANCHOR_MODE); } catch (e) {}
  }
  function loadAnchorMode() {
    fetch('/api/anchor-mode', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { applyAnchorMode(j); if (DATA && currentPage() === 'anchor') render(DATA); else if (AL_MAP) updateLeaflet(); }).catch(function () {});
  }
  // Bow-roller distance and bearing (anchor -> boat) from the selected anchor spot.
  function rollerFromChosen(c) {
    var ch = chosenAnchor(), geo = (AV && hasLL(AV.anchor)) ? AV.anchor : null;
    if (!c || !ch || !geo || !num(c.n) || !num(c.e)) return null;
    var FT = 111320 * 3.280839895;
    var n = Number(c.n) - (ch.lat - geo.lat) * FT;
    var e = Number(c.e) - (ch.lon - geo.lon) * FT * Math.cos(geo.lat * Math.PI / 180);
    return { dist_ft: Math.hypot(n, e), bearing_deg: (Math.atan2(e, n) * 180 / Math.PI + 360) % 360 };
  }
  function anchorReadout(d) {
    var c = AV && AV.current;
    var an = d.anchor || {};
    var stale = '';
    if (c && c.age_s > 120) stale = '<div class="asof"><span class="stale staleamber">Position: stale, ' + Math.round(c.age_s) + ' s old</span></div>';
    else if (!c) stale = asof([['Distance', an]]);
    var dk = d.depth_under_keel || {}, dw = d.depth_water || {};
    function dep(o) { return (o && num(o.value) && !o.stale) ? Number(o.value).toFixed(1) + '<span class="u">ft</span>' : '--'; }
    var nav = d.nav || {};
    // one row of four tiles: SOG, From anchor, Bearing, Under keel (Heading, COG and Water depth removed).
    // fifth tile Scope = rode / (water depth at the boat + 4 ft bow roller); water depth = under keel + 4.5 ft draft.
    var wd = (dw && num(dw.value) && !dw.stale) ? Number(dw.value) : ((dk && num(dk.value) && !dk.stale) ? Number(dk.value) + 4.5 : null);
    var rodeInfo = scopeRode(wd);
    var scope = (num(rodeInfo.ft) && wd !== null && wd + 4 > 0) ? ((rodeInfo.approx ? '~' : '') + (Number(rodeInfo.ft) / (wd + 4)).toFixed(1) + '<span class="u">:1</span>') : '--';
    var rc = rollerFromChosen(c);
    var fromFt = rc ? rc.dist_ft : (c ? c.dist_ft : null), brgBoat = rc ? rc.bearing_deg : (c ? c.bearing_deg : null);
    return '<div class="avstack">' +
      '<div class="avbig"><div class="lab">From anchor</div><div class="val">' + (c && num(fromFt) ? Math.round(fromFt) : '--') + '<span class="u">ft</span></div></div>' +
      '<div class="avbig"><div class="lab avlab2">Bearing<br>to anchor</div><div class="val">' + (c && num(brgBoat) ? (Math.round(Number(brgBoat) + 180) % 360) + '<span class="u">° T</span>' : '--') + '</div></div>' +
      '<div class="avbig"><div class="lab">Under keel</div><div class="val">' + dep(dk) + '</div></div>' +
      '<div class="avbig"><div class="lab">SOG</div><div class="val">' + V(nav.sog_kn, 1, 'kn') + '</div></div>' +
      '<div class="avbig"><div class="lab">Scope</div><div class="val">' + scope + '</div></div>' +
      '</div>' + stale;
  }
  /* SOG / COG / Heading tiles, same d.nav values as the Navigation card */
  function navTiles(d) {
    var nav = d.nav || {};
    function deg(v) { return num(v) ? Math.round(v) + '<span class="u">° T</span>' : '--'; }
    return '<div class="avnav">' +
      '<div class="avnavt"><div class="lab">SOG</div><div class="val sm">' + V(nav.sog_kn, 1, 'kn') + '</div></div>' +
      '<div class="avnavt"><div class="lab">COG</div><div class="val sm">' + deg(nav.cog_deg) + '</div></div>' +
      '<div class="avnavt"><div class="lab">Heading</div><div class="val sm">' + deg(nav.heading_deg) + '</div></div>' +
      '</div>';
  }
  function anchorMap() {
    if (!AV) return '<div class="note" style="padding:18px 0">Loading anchor view…</div>';
    var now = AV.generated, winS = AV_WIN * 3600;
    var tr = (AV.track || []).filter(function (p) { return p[0] >= now - winS; });
    var dists = tr.map(function (p) { return Math.hypot(p[1], p[2]); }).sort(function (a, b) { return a - b; });
    function pc(q) { return dists.length ? dists[Math.min(dists.length - 1, Math.round(q * (dists.length - 1)))] : null; }
    var sw = swingStats() || {};
    var inner = num(sw.inner_ft) ? sw.inner_ft : pc(0.95), outer = num(sw.p98_ft) ? sw.p98_ft : pc(0.98);
    var c = AV.current;
    // default zoom: the swing fills the map (track extent of the window, plus a small margin)
    var tmax = 0;
    tr.forEach(function (p) { tmax = Math.max(tmax, Math.hypot(p[1], p[2])); });
    var ext = Math.max(outer || 0, c ? c.dist_ft : 0, tmax, 40) * 1.12;
    var baseExt = ext;
    AV_BASE_EXT = baseExt;
    if (AV_ZOOM < avMinZoom()) AV_ZOOM = avMinZoom();
    ext = baseExt / AV_ZOOM;
    var W = 360, H = avMapVBH(), cx = W / 2, cy = H / 2, sc = (W / 2 - 8) / ext;
    function X(e) { return cx + e * sc; }
    function Y(n) { return cy - n * sc; }
    var s = '<svg class="avmap" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Anchor view, centred on our refined anchor">';
    s += '<defs><clipPath id="avclip"><rect x="0" y="0" width="' + W + '" height="' + H + '" rx="12"/></clipPath></defs>';
    s += '<rect x="0" y="0" width="' + W + '" height="' + H + '" rx="12" fill="var(--av-water)"/>';
    s += '<g clip-path="url(#avclip)">';
    // coast / land (OSM coastline; land is on the right of the line direction)
    var coast = (AV.static && AV.static.coast) || [];
    coast.forEach(function (w) {
      if (w.length < 2) return;
      var pts = w.map(function (p) { return [X(p[1]), Y(p[0])]; });
      // extend ends beyond the frame so the land side closes
      function ext2(a, b) { var dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1; return [b[0] + dx / L * 3000, b[1] + dy / L * 3000]; }
      var first = ext2(pts[1], pts[0]), last = ext2(pts[pts.length - 2], pts[pts.length - 1]);
      var line = pts;   // real coastline geometry only (no endpoint extensions)
      // land polygon: line plus a far offset to the right of direction
      var dx = last[0] - first[0], dy = last[1] - first[1], L = Math.hypot(dx, dy) || 1;
      var rx = dy / L * 6000, ry = -dx / L * 6000;   // OSM: land is on the left of the coastline direction
      var poly = line.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ') + ' ' + (last[0] + rx).toFixed(1) + ',' + (last[1] + ry).toFixed(1) + ' ' + (first[0] + rx).toFixed(1) + ',' + (first[1] + ry).toFixed(1);
      s += '<polyline points="' + line.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ') + '" fill="none" stroke="var(--av-shore)" stroke-width="7" opacity=".55" stroke-linejoin="round"/>' +
        '<polyline points="' + line.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ') + '" fill="none" stroke="var(--av-shore)" stroke-width="1.2"/>';
    });
    // depth contour and soundings (local chart tracing)
    var dep = AV.static && AV.static.depth;
    if (dep) {
      (dep.contours || []).forEach(function (w) {
        s += '<polyline points="' + w.map(function (p) { return X(p[1]).toFixed(1) + ',' + Y(p[0]).toFixed(1); }).join(' ') + '" fill="none" stroke="var(--cc-teal)" stroke-width="1" stroke-dasharray="3 3" opacity=".7"/>';
      });
      (dep.soundings || []).forEach(function (p) {
        var x = X(p[1]), y = Y(p[0]);
        if (x < 0 || x > W || y < 0 || y > H) return;
        s += '<text x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" text-anchor="middle" class="avsnd">' + p[2].toFixed(1) + '</text>';
      });
    }
    // observed swing area (hull polygon) removed entirely
    // rings
    if (outer) s += '<circle cx="' + cx + '" cy="' + cy + '" r="' + (outer * sc).toFixed(1) + '" fill="var(--cc-navy)" opacity=".07" stroke="var(--cc-navy)" stroke-width="1.2" stroke-opacity=".55"/>';
    if (inner) s += '<circle cx="' + cx + '" cy="' + cy + '" r="' + (inner * sc).toFixed(1) + '" fill="var(--cc-navy)" opacity=".08" stroke="var(--cc-navy)" stroke-width="1.2" stroke-opacity=".55" stroke-dasharray="5 3"/>';
    // AIS boats: one icon per boat at its latest position, no tracks
    aisBoats().forEach(function (b) {
      var l = aisLatest(b, now, winS);
      if (!l) return;
      var lx = X(l[2]), ly = Y(l[1]);
      if (lx > -20 && lx < W + 20 && ly > -20 && ly < H + 20) {
        if (num(l[3])) s += '<path d="M0,-4 L3,3 L-3,3 Z" transform="translate(' + lx.toFixed(1) + ',' + ly.toFixed(1) + ') rotate(' + l[3] + ')" fill="var(--av-ais)"/>';
        else s += '<circle cx="' + lx.toFixed(1) + '" cy="' + ly.toFixed(1) + '" r="3" fill="var(--av-ais)"/>';
        if (ext <= AIS_LABEL_MAX_EXT_FT) s += '<text x="' + (lx + 5).toFixed(1) + '" y="' + (ly - 4).toFixed(1) + '" class="avais">' + esc(b.name) + '</text>';
      }
    });
    // heading-tick cloud, older = fainter
    tr.forEach(function (p) {
      var age = (now - p[0]) / winS;
      var op = (0.85 - 0.65 * Math.min(1, age)).toFixed(2);
      var x = X(p[2]), y = Y(p[1]);
      if (num(p[3])) {
        var th = p[3] * Math.PI / 180, dx = Math.sin(th) * 4.5, dy = -Math.cos(th) * 4.5;
        s += '<line x1="' + (x - dx).toFixed(1) + '" y1="' + (y - dy).toFixed(1) + '" x2="' + (x + dx).toFixed(1) + '" y2="' + (y + dy).toFixed(1) + '" stroke="var(--cc-navy)" stroke-width="1.3" opacity="' + op + '"/>';
      } else s += '<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="1.2" fill="var(--cc-navy)" opacity="' + op + '"/>';
    });
    // anchor symbol
    var ancK = anchorIconPx(sc) / 20;   // symbol spans about 20 units; scales with the drawing scale, 12-28 px
    s += '<g transform="translate(' + cx + ',' + cy + ') scale(' + ancK.toFixed(3) + ')" stroke="var(--cc-navy)" stroke-width="' + (2 / ancK).toFixed(2) + '" fill="none" stroke-linecap="round">' +
      '<circle cx="0" cy="-7" r="2.6"/><line x1="0" y1="-4.5" x2="0" y2="8"/><line x1="-5" y1="-1" x2="5" y2="-1"/>' +
      '<path d="M-8,3 Q-7,9 0,9 Q7,9 8,3"/><path d="M-8,3 L-10,5 M-8,3 L-5.5,4.5 M8,3 L10,5 M8,3 L5.5,4.5"/></g>';
    // current boat marker with GPS accuracy halo
    if (c) {
      var bx = X(c.e), by = Y(c.n);
      if (AV.gnss && num(AV.gnss.hdop)) {
        var hr = Math.max(6, AV.gnss.hdop * 16 * sc);   // HDOP x ~5 m nominal accuracy, in feet
        s += '<circle cx="' + bx.toFixed(1) + '" cy="' + by.toFixed(1) + '" r="' + hr.toFixed(1) + '" fill="var(--cc-teal)" opacity=".18"/>';
      }
      var hd = num(c.hdg) ? c.hdg : 0;
      var tk = boatTriScale(sc);
      s += '<path d="M0,-4 L3,3 L-3,3 Z" transform="translate(' + bx.toFixed(1) + ',' + by.toFixed(1) + ') rotate(' + hd + ') scale(' + tk.toFixed(3) + ')" fill="var(--cc-sail)" stroke="var(--card-solid)" stroke-width="' + (1 / tk).toFixed(2) + '" stroke-linejoin="round"/>';
    }
    // scale bar top left: 0 / mid / max
    var target = ext * 0.45;
    var nice = [10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000];
    var sb = nice[0];
    nice.forEach(function (v) { if (v <= target) sb = v; });
    var px = sb * sc, x0 = 12, y0 = 22;
    s += '<rect x="6" y="6" width="' + (px + 14) + '" height="28" rx="5" fill="var(--card-solid)" opacity=".8"/>';
    s += '<line x1="' + x0 + '" x2="' + (x0 + px) + '" y1="' + y0 + '" y2="' + y0 + '" stroke="var(--cc-ink)" stroke-width="1.5"/>';
    [0, 0.5, 1].forEach(function (f) {
      var x = x0 + px * f;
      s += '<line x1="' + x + '" x2="' + x + '" y1="' + (y0 - 4) + '" y2="' + y0 + '" stroke="var(--cc-ink)" stroke-width="1.2"/>';
      s += '<text x="' + x + '" y="' + (y0 + 11) + '" text-anchor="middle" class="avsb">' + Math.round(sb * f) + (f === 1 ? ' ft' : '') + '</text>';
    });
    s += '<text x="' + (W - 10) + '" y="18" text-anchor="end" class="avsb">N ↑</text>';
    s += '</g></svg>';
    var legend = '<div class="avlegend avlegmin">' +
      '<span><span class="swatch ringd"></span>' + (sw.inner_pct || 95) + '% ' + (inner ? Math.round(inner) + ' ft' : '--') + '</span>' +
      '<span><span class="swatch rings"></span>98% ' + (outer ? Math.round(outer) + ' ft' : '--') + '</span>' +
      '<span><span class="swatch tick"></span>Heading</span>' +
      '<span><svg class="swatch aistri" viewBox="-4 -5 8 9" aria-hidden="true"><path d="M0,-4 L3,3 L-3,3 Z" fill="var(--av-ais)"/></svg>AIS</span>' +
      (dep ? '<span><span class="swatch dep"></span>Depth ' + dep.contour_ft + ' ft</span>' : '') +
      '</div>';
    return s + legend;
  }
  function mapLegend() {
    var sw = swingStats() || {}, dep = AV && AV.static && AV.static.depth;
    return '<div class="avlegend avlegmin maplegend">' +
      (AL && num(AL.radius_ft) ? '<span><span class="swatch alm"></span>Alarm radius</span>' : '') +
      '<span><span class="swatch swingc"></span>Swing circle ' + Math.round(chainReachFt()) + ' ft</span>' +
      '<span><svg class="swatch aistri" viewBox="-4 -5 8 9" aria-hidden="true"><path d="M0,-4 L3,3 L-3,3 Z" fill="var(--cc-rust)"/></svg>Boat dashboard</span>' +
      '<span><span class="swatch rusttrace"></span>Track</span>' +
      '<span><svg class="swatch aistri" viewBox="-4 -5 8 9" aria-hidden="true"><path d="M0,-4 L3,3 L-3,3 Z" fill="var(--av-ais)"/></svg>AIS boat</span>' +
      '<span><span class="swatch aisl"></span>AIS trail</span>' +
      '<span><span class="aisanch lg">⚓</span>At anchor / moored (AIS)</span>' +
      '<span><span class="aisanch lg likely">⚓</span>Likely anchored (SOG)</span>' +
      '<span><svg class="swatch aistri" viewBox="-4 -5 8 9" aria-hidden="true" opacity=".4"><path d="M0,-4 L3,3 L-3,3 Z" fill="var(--av-ais)"/></svg>Stale AIS (over 10 min)</span>' +
      '<span><span class="swatch" style="display:inline-block;width:16px;height:10px;background:rgba(214,47,139,.18);border:1px dashed #b0226f;vertical-align:middle;margin-right:4px"></span>Drag sector</span>' +
      '<span><span class="swatch shore"></span>Shoreline</span>' +
      (dep ? '<span><span class="swatch dep"></span>Depth ' + dep.contour_ft + ' ft</span>' : '') +
      '</div>';
  }
  function fmtAnchored(iso) {
    var t = new Date(iso);
    if (isNaN(t)) return iso;
    return t.toLocaleString('en-US', { timeZone: 'America/Nassau', weekday: 'short', month: 'short', day: 'numeric' }) + ', ' +
      t.toLocaleString('en-US', { timeZone: 'America/Nassau', hour: 'numeric', minute: '2-digit' }) + ' ET';
  }
  function anchorModeBar() {
    var autoOn = ANCHOR_MODE === 'auto';
    var lit = autoOn && AM && AM.locked && !AM.manual_override;
    function btn(m, t) {
      var on = ANCHOR_MODE === m;
      var extra = (m === 'auto' && lit) ? ' alit' : '';
      var dot = (m === 'auto' && lit) ? '<span class="aldot autoon" aria-hidden="true"></span>' : '';
      return '<button type="button" data-anchormode="' + m + '" class="' + (on ? 'sel' : '') + extra + '" aria-pressed="' + (on ? 'true' : 'false') + '">' + dot + t + '</button>';
    }
    var status = (AM && AM.status_text) ? AM.status_text : 'Auto refine: waiting (fit not ready)';
    return '<div class="almodebar">' +
      '<div class="seg almodeseg" role="group" aria-label="Anchor position">' +
      btn('auto', 'Auto refine') + btn('manual', 'Manual position') + '</div>' +
      '<div class="almodestatus" id="almodestatus">' + esc(status) + '</div></div>';
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('.almodeseg button[data-anchormode]') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    var want = b.dataset.anchormode === 'manual' ? 'manual' : 'auto';
    if (!isOwner()) return;
    postJSON('/api/anchor-mode', { mode: want }).then(function (j) {
      applyAnchorMode(j);
      loadAlarm();
      if (DATA) render(DATA); else if (AL_MAP) updateLeaflet();
    }).catch(function () {});
  });
  function anchorViewCard(d) {
    // 12/24/48/72 h buttons and the +/- Zoom group removed; the window is fixed at 24 h and zoom is by pinch.
    // Drawn view and its toggle removed; the Leaflet map is the only anchor picture.
    var body = '<div class="avcols"><div class="avleft">' + anchorReadout(d) + '</div><div class="avright">' + alarmInner() + '</div></div>' + anchorModeBar() + '<div id="almap" class="almap avmapbox"></div><div class="note" id="almapnote"></div>' + mapLegend();
    if (AV && AV.anchored_since) body += '<div class="note sinceanch">Since anchored ' + esc(fmtAnchored(AV.anchored_since)) + (AV.anchored_since_partial ? ' (earliest recorded)' : '') + '</div>';
    var nm = d && d.anchor && d.anchor.anchor_name ? ' · ' + d.anchor.anchor_name : '';
    var out = card('Anchor view' + nm, I.anchor, body, null, 'avcard');
    var an0 = d && d.anchor || {}; var rf = ((an0.anchor_refit_day || '') + ' ' + (an0.anchor_refit_et || '')).trim();
    // Refit time moved to the Anchor view title line; the Anchor fix card is removed.
    // GPS quality readout next to the Refit time (AV.gnss), via the shared gpsQuality() helper
    var gq = gpsQuality();
    var gtxt = gq.html, gcls = gq.cls;
    out = out.replace('</h2>', '</h2><span class="avmeta">' + (rf ? '<span class="avrefit">Refit ' + esc(rf) + '</span>' : '') + '<span class="avgps ' + (gcls === 'gpsmuted' ? 'gpsmuted' : '') + '">' + gtxt + '</span></span>');
    return out;
  }


  /* ---------- Anchor alarm (item 15, owner-approved exception to display-only) ---------- */
  var AL = null, AL_MAP = null, AL_VIEW = 'map', AL_PENDING = null, AL_RADIUS_EDIT = false;
  function loadAlarm() {
    fetch('/api/anchor-alarm', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { AL = j; applyAnchorMode(j); if (DATA && !AL_PENDING && !AL_RADIUS_EDIT && currentPage() === 'anchor') render(DATA); else if (AL_MAP) updateLeaflet(); }).catch(function () {});
  }
  function isOwner() { return SESSION && SESSION.role === 'owner'; }
  function alarmBanner() {
    var lab = AL ? AL.label : '…';
    var cls = lab === 'ALARM' ? 'alarm' : lab === 'Silenced' ? 'silenced' : lab === 'GPS lost' ? 'gpslost' : lab === 'Armed' ? 'armed' : 'disarmed';
    var sub = '';
    if (AL) sub = (num(AL.radius_ft) ? 'radius ' + AL.radius_ft + ' ft' : 'no radius set') + ' · boat ' + (num(AL.dist_ft) ? Math.round(AL.dist_ft) + ' ft from anchor' : 'position unknown');
    return '<div class="albanner ' + cls + '"><span class="aldot"></span><b>' + esc(lab) + '</b><span class="alsub">' + esc(sub) + '</span></div>';
  }
  function alarmInner() {  // alarm card contents moved into the right column at the top of the Anchor view
    return '<div class="alcol"><div class="alcolhd"><span class="ic">' + I.anchor + '</span><h2>Anchor alarm</h2></div>' + alarmBody() + '</div>';
  }
  function alarmCard(d) {
    return card('Anchor alarm', I.anchor, alarmBody(), null, 'alcard');
  }
  function alarmBody() {
    var body = alarmBanner();
    // Drawn view / Map overview toggle moved to the top of the Anchor view card.
    if (isOwner()) {
      var alarming = AL && AL.label === 'ALARM';
      body += '<div class="alctl">' +
        '<button type="button" class="albtn silence' + (alarming ? ' big' : '') + '" data-alcmd="silence">Silence</button>' +
        (AL && AL.armed ? '<button type="button" class="albtn" data-alcmd="disarm">Disarm</button>' : '<button type="button" class="albtn arm" data-aldlg="arm">Arm</button>') +
        '<button type="button" class="albtn" data-aldlg="set">Set anchor</button>' +
        '<button type="button" class="albtn" data-alcmd="set-here">Set anchor at boat now</button>' +
        '</div>' +
        '<div class="note">Alarm radius: ' + (AL && num(AL.radius_ft) ? AL.radius_ft + ' ft' : 'not set') + '</div>' +
        (AL && AL.anchor && AL.anchor.source ? '<div class="note">Anchor: ' + esc(AL.anchor.source) + '</div>' : '') +
        '<div id="alpending"></div><p class="note" id="almsg"></p>';
    } else {
      body += '<div class="note">Alarm controls are for owners. This phone sees the alarm status only.</div>';
    }
    if (AL && AL.history && AL.history.length) {
      body += '<details class="alhist"><summary>Recent alarm events</summary>' + AL.history.slice().reverse().map(function (h) {
        return '<div class="note">' + esc(fmtEt(h.et)) + ' · ' + esc(h.event) + ' <span class="alfaint">(' + esc(h.by) + ')</span></div>';
      }).join('') + '</details>';
    }
    return body;
  }
  function sendAlarm(cmd, body) {
    return postJSON('/api/anchor-alarm/' + cmd, body || {}).then(function (j) { AL = j; AL_PENDING = null;
      applyAnchorMode(j);
      if (j && (cmd === 'move' || cmd === 'set-here' || cmd === 'set-relative')) setAnchorMode('manual');   // a saved manual pin starts Manual position
      render(DATA); return j; })
      .catch(function (e) { var m = document.getElementById('almsg'); if (m) m.textContent = e.message; });
  }
  document.addEventListener('focusin', function (e) { if (e.target && e.target.id === 'alradius') AL_RADIUS_EDIT = true; });
  document.addEventListener('click', function (e) {
    var v = e.target.closest ? e.target.closest('button[data-alview]') : null;
    if (v) { AL_VIEW = v.dataset.alview; if (AL_MAP) { AL_MAP.remove(); AL_MAP = null; } render(DATA); return; }
    var b = e.target.closest ? e.target.closest('button[data-alcmd]') : null;
    if (b) {
      var cmd = b.dataset.alcmd;
      if (cmd === 'radius') { var inp = document.getElementById('alradius'); AL_RADIUS_EDIT = false; sendAlarm('radius', { radius_ft: inp ? inp.value : null }); return; }
      if (cmd === 'set-here' && !confirm('Set the anchor at the boat\'s current bow position?')) return;
      sendAlarm(cmd);
      return;
    }
    var c = e.target.closest ? e.target.closest('button[data-alconfirm]') : null;
    if (c) {
      if (c.dataset.alconfirm === 'yes' && AL_PENDING) sendAlarm('move', AL_PENDING);
      else { AL_PENDING = null; render(DATA); }
    }
  });
  function showPending() {
    var el = document.getElementById('alpending');
    if (!el) return;
    if (!AL_PENDING) { el.innerHTML = ''; return; }
    el.innerHTML = '<div class="alconfirm">Move the anchor to the dragged position?' +
      '<div><button type="button" class="albtn arm" data-alconfirm="yes">Save new anchor</button> <button type="button" class="albtn" data-alconfirm="no">Cancel</button></div></div>';
  }

  // ---- owner dialogs: Arm (radius entered by the owner) and Set anchor (distance + bearing from bow roller)
  var AL_DLG = null, AL_PREVIEW = null, AL_ARM_R = '', AL_SET_D = '', AL_SET_B = null;
  function twdNow() {
    var w = DATA && DATA.data && DATA.data.wind;
    return w && num(w.dir_deg) && !w.stale ? Math.round(w.dir_deg) % 360 : null;
  }
  function closeDlg() { AL_DLG = null; AL_PREVIEW = null; var d = document.getElementById('aldialog'); if (d) d.remove(); if (DATA) render(DATA); }
  function showDlg(kind) {
    AL_DLG = kind;
    if (kind === 'arm') AL_ARM_R = (AL && num(AL.radius_ft)) ? String(AL.radius_ft) : '';
    if (kind === 'set') { AL_SET_D = ''; AL_SET_B = twdNow(); }
    paintDlg();
  }
  function dlgPreviewSvg() {
    var dist = parseFloat(AL_SET_D), brg = parseFloat(AL_SET_B);
    var c = AV && AV.current;
    if (!c || !AV.anchor) return '<div class="note">Preview unavailable: no boat position.</div>';
    var W = 300, H = 220, FT = 1;
    var bn = c.n, be = c.e;
    var pts = [[0, 0], [bn, be]];
    var pn = null, pe = null;
    if (isFinite(dist) && dist > 0 && isFinite(brg)) {
      pn = bn + dist * Math.cos(brg * Math.PI / 180); pe = be + dist * Math.sin(brg * Math.PI / 180);
      pts.push([pn, pe]);
    }
    var tr = (AV.track || []).filter(function (p) { return p[0] >= AV.generated - 24 * 3600; });
    tr.forEach(function (p) { pts.push([p[1], p[2]]); });
    var ns = pts.map(function (p) { return p[0]; }), es = pts.map(function (p) { return p[1]; });
    var n0 = Math.min.apply(null, ns), n1 = Math.max.apply(null, ns), e0 = Math.min.apply(null, es), e1 = Math.max.apply(null, es);
    var pad = 18, sc = Math.min((W - 2 * pad) / Math.max(20, e1 - e0), (H - 2 * pad) / Math.max(20, n1 - n0));
    var cn = (n0 + n1) / 2, ce = (e0 + e1) / 2;
    var X = function (e) { return W / 2 + (e - ce) * sc; }, Y = function (n) { return H / 2 - (n - cn) * sc; };
    var o = '<svg class="aldlgmap" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Preview of the new anchor position">';
    o += '<rect x="0" y="0" width="' + W + '" height="' + H + '" rx="10" fill="var(--av-water)"/>';
    if (tr.length > 1) o += '<polyline points="' + tr.map(function (p) { return X(p[2]).toFixed(1) + ',' + Y(p[1]).toFixed(1); }).join(' ') + '" fill="none" stroke="var(--cc-navy)" stroke-width="0.8" opacity=".35"/>';
    o += '<g transform="translate(' + X(0).toFixed(1) + ',' + Y(0).toFixed(1) + ')"><circle r="7" fill="none" stroke="var(--cc-muted)" stroke-width="1.2"/><text y="3.5" text-anchor="middle" font-size="10" fill="var(--cc-muted)">⚓</text></g>';
    var hd = num(c.hdg) ? c.hdg : 0;
    o += '<path d="M0,-9 L6,7 L0,3.5 L-6,7 Z" transform="translate(' + X(be).toFixed(1) + ',' + Y(bn).toFixed(1) + ') rotate(' + hd + ')" fill="var(--cc-navy)"/>';
    if (pn !== null) {
      o += '<line x1="' + X(be).toFixed(1) + '" y1="' + Y(bn).toFixed(1) + '" x2="' + X(pe).toFixed(1) + '" y2="' + Y(pn).toFixed(1) + '" stroke="var(--cc-rust)" stroke-width="1.4" stroke-dasharray="4 3"/>';
      o += '<g transform="translate(' + X(pe).toFixed(1) + ',' + Y(pn).toFixed(1) + ')"><circle r="9" fill="#fff" stroke="var(--cc-rust)" stroke-width="2"/><text y="4" text-anchor="middle" font-size="12" fill="var(--cc-rust)">⚓</text></g>';
    }
    o += '<text x="' + (W - 8) + '" y="16" text-anchor="end" class="avsb">N ↑</text></svg>';
    o += '<div class="note">Grey ring: anchor now. Arrow: boat. ' + (pn !== null ? 'Red anchor: preview, ' + Math.round(dist) + ' ft at ' + Math.round(brg) + '° T from the bow roller.' : 'Enter a distance to preview.') + '</div>';
    return o;
  }
  function paintDlg() {
    var old = document.getElementById('aldialog'); if (old) old.remove();
    if (!AL_DLG || !isOwner()) return;
    var el = document.createElement('div'); el.id = 'aldialog'; el.className = 'aldlgwrap';
    var h;
    if (AL_DLG === 'arm') {
      h = '<div class="aldlg card"><div class="ch"><h2>Arm anchor alarm</h2></div>' +
        '<label class="aldlglab">Alarm radius <input id="alarmradius" type="number" inputmode="numeric" min="20" max="2000" step="5" value="' + esc(AL_ARM_R) + '" placeholder="ft"> ft</label>' +
        '<p class="note" id="aldlgmsg"></p>' +
        '<div class="aldlgbtns"><button type="button" class="albtn" data-aldlgx="cancel">Cancel</button>' +
        '<button type="button" class="albtn arm" id="alarmgo" data-aldlgx="arm"' + (AL_ARM_R === '' ? ' disabled' : '') + '>Arm</button></div></div>';
    } else {
      var tw = twdNow();
      h = '<div class="aldlg card"><div class="ch"><h2>Set anchor</h2></div>' +
        '<label class="aldlglab">Distance from bow roller <input id="alsetdist" type="number" inputmode="decimal" min="1" max="2000" step="1" value="' + esc(AL_SET_D) + '" placeholder="ft"> ft</label>' +
        '<label class="aldlglab">Bearing from bow roller <input id="alsetbrg" type="number" inputmode="numeric" min="0" max="359" step="1" value="' + (AL_SET_B === null ? '' : esc(String(AL_SET_B))) + '"> °T</label>' +
        '<p class="note">' + (tw === null ? 'True wind direction unavailable; enter the bearing.' : 'Defaults to directly upwind: true wind direction ' + tw + '° T (10 min average).') + '</p>' +
        '<div id="alsetprev">' + dlgPreviewSvg() + '</div>' +
        '<p class="note" id="aldlgmsg"></p>' +
        '<div class="aldlgbtns"><button type="button" class="albtn" data-aldlgx="cancel">Cancel</button>' +
        '<button type="button" class="albtn arm" id="alsetgo" data-aldlgx="set"' + (AL_SET_D === '' ? ' disabled' : '') + '>Confirm and save</button></div></div>';
    }
    el.innerHTML = h;
    document.body.appendChild(el);
    var f = document.getElementById(AL_DLG === 'arm' ? 'alarmradius' : 'alsetdist'); if (f && !window.__aldlgshot) f.focus();
  }
  document.addEventListener('input', function (e) {
    var t = e.target; if (!t) return;
    if (t.id === 'alarmradius') { AL_ARM_R = t.value; var g = document.getElementById('alarmgo'); if (g) g.disabled = !(parseFloat(t.value) >= 20); }
    if (t.id === 'alsetdist' || t.id === 'alsetbrg') {
      AL_SET_D = document.getElementById('alsetdist').value; AL_SET_B = document.getElementById('alsetbrg').value;
      var pv = document.getElementById('alsetprev'); if (pv) pv.innerHTML = dlgPreviewSvg();
      var g2 = document.getElementById('alsetgo'); if (g2) g2.disabled = !(parseFloat(AL_SET_D) > 0 && AL_SET_B !== '' && isFinite(parseFloat(AL_SET_B)));
    }
  });
  document.addEventListener('click', function (e) {
    var o = e.target.closest ? e.target.closest('button[data-aldlg]') : null;
    if (o) { showDlg(o.dataset.aldlg); return; }
    var x = e.target.closest ? e.target.closest('button[data-aldlgx]') : null;
    if (!x) return;
    var k = x.dataset.aldlgx;
    if (k === 'cancel') { closeDlg(); return; }
    var msg = document.getElementById('aldlgmsg');
    if (k === 'arm') {
      var r = parseFloat(AL_ARM_R);
      if (!(r >= 20 && r <= 2000)) { if (msg) msg.textContent = 'Enter a radius from 20 to 2000 ft.'; return; }
      sendAlarm('arm', { radius_ft: r }).then(function () { closeDlg(); });
      return;
    }
    if (k === 'set') {
      var d = parseFloat(AL_SET_D), b = parseFloat(AL_SET_B);
      if (!(d > 0) || !isFinite(b)) { if (msg) msg.textContent = 'Enter a distance and a bearing.'; return; }
      sendAlarm('set-relative', { dist_ft: d, bearing_deg: ((b % 360) + 360) % 360 }).then(function (j) { if (j) { applyAnchorMode(j); setAnchorMode('manual'); } closeDlg(); });
    }
  });
  (function () {
    var q = new URLSearchParams(location.search).get('aldlg');
    if (q === 'arm' || q === 'set') {
      window.__aldlgshot = true;
      var tries = 0, iv = setInterval(function () {
        tries++;
        if (AL && SESSION && DATA && (q === 'arm' || AV)) { clearInterval(iv); showDlg(q); if (q === 'set') { AL_SET_D = '120'; paintDlg(); } }
        else if (tries > 40) clearInterval(iv);
      }, 250);
    }
  })();

  // ---- Leaflet overview
  var LF_LAYERS = null, LF_CANVAS = null, LF_FITTED = false;
  function ftToLatLon(n, e, alat, alon) {
    var FT = 111320 * 3.280839895;
    return [alat + n / FT, alon + e / (FT * Math.cos(alat * Math.PI / 180))];
  }
  function initLeaflet() {
    var el = document.getElementById('almap');
    if (!el || typeof L === 'undefined' || !AL || !AL.anchor || !num(AL.anchor.lat)) return;
    if (AL_MAP) { AL_MAP.remove(); AL_MAP = null; }
    var c0 = chosenAnchor() || AL.anchor;   // north-up, centred on the single alarm pin
    var map = L.map(el, { zoomControl: false, touchZoom: true, doubleClickZoom: true, dragging: true, attributionControl: true, fadeAnimation: false, maxZoom: 22 }).setView([c0.lat, c0.lon], 18);
    AL_MAP = map;
    var osm = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 22, maxNativeZoom: 19, attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' });
    // Satellite base = Esri World Imagery (Chart | Satellite toggle), OpenSeaMap seamarks stay on top
    var sat = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', { maxZoom: 22, maxNativeZoom: 19, attribution: 'Imagery © Esri, Maxar, Earthstar Geographics' });
    OSM_LAYER = osm; SAT_LAYER = sat;
    var sea = L.tileLayer('https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png', { maxZoom: 22, maxNativeZoom: 18, attribution: '© <a href="https://www.openseamap.org">OpenSeaMap</a>' });
    SEA_LAYER = sea;
    var errs = 0;
    osm.on('tileerror', function () { errs++; if (errs >= 3) { var n = document.getElementById('almapnote'); if (n) n.textContent = 'Map tiles did not load. Check the internet connection.'; } });
    (BASE_MODE === 'satellite' ? sat : osm).addTo(map); sea.addTo(map);
    el.classList.toggle('alsat', BASE_MODE === 'satellite');
    L.control.scale({ imperial: true, metric: false, position: 'topleft' })  /* bottom-left was hidden behind the attribution strip */.addTo(map);
    LF_LAYERS = L.layerGroup().addTo(map);
    LF_CANVAS = L.canvas({ padding: 0.5 });
    LF_FITTED = false;
    map.on('zoomend', function () { updateLeaflet(); });
    updateLeaflet();
    // open zoomed to the swing: fit the 98% swing ring (plus a margin), else the alarm radius
    try {
      var sw0 = swingStats() || {}, ref0 = (AV && AV.anchor) || AL.anchor;
      var rad = num(sw0.p98_ft) ? sw0.p98_ft : (num(AL.radius_ft) ? AL.radius_ft : null);
      if (rad && ref0 && num(ref0.lat)) {
        var FIT = 111320 * 3.280839895, dla = rad * 1.25 / FIT, dlo = rad * 1.25 / (FIT * Math.cos(ref0.lat * Math.PI / 180));
        map.fitBounds([[ref0.lat - dla, ref0.lon - dlo], [ref0.lat + dla, ref0.lon + dlo]], { animate: false });
        if (AV && AV.anchor && num(AV.anchor.lat)) LF_FITTED = true;
      }
    } catch (e) {}
    setTimeout(function () { map.invalidateSize(); }, 100);
    renderTrafficCtl();
  }
  function updateLeaflet() {
    if (!AL_MAP || !LF_LAYERS || !AL || !AV) return;
    LF_LAYERS.clearLayers();
    var a = AL.anchor;
    var ll = function (n, e) { return ftToLatLon(n, e, a.lat, a.lon); };
    var FT = 111320 * 3.280839895;
    // observed swing area (hull polygon) removed entirely
    var now = AV.generated;
    var tr = (AV.track || []).slice();   // whole stay since anchored (server decides the start), the owner Dec 15, 2026
    if (OWN_TRACK_WIN !== 'all') { var otw0 = now - (OWN_TRACK_WIN === '6' ? 6 : 24) * 3600; tr = tr.filter(function (p) { return p[0] >= otw0; }); }   // Boat dashboard's own drawn track 6 h / 24 h (default) / All; anchor fit and swing rings stay on the full stay
    // track points are relative to the refined anchor; shift to alarm anchor
    // one anchor spot for Boat dashboard = the auto-refined anchor (AV.anchor); the Signal K alarm pin (a) only if the refined anchor is missing.
    var geo = (AV.anchor && num(AV.anchor.lat) && num(AV.anchor.lon)) ? AV.anchor : a;   // frame of the track, coast, depth and AIS offsets
    // the anchor spot follows the Auto refine / Manual position toggle.
    var ref = chosenAnchor() || geo;
    var dn = (geo.lat - a.lat) * FT, de = (geo.lon - a.lon) * FT * Math.cos(a.lat * Math.PI / 180);
    // depth contour and soundings, same source and style as the Anchor view (relative to the refined anchor)
    var cs = getComputedStyle(document.documentElement);
    var navy = cs.getPropertyValue('--cc-navy').trim() || '#1b4a62';
    var teal = cs.getPropertyValue('--cc-teal').trim() || '#2a7a8a';
    var aisCol = cs.getPropertyValue('--av-ais').trim() || '#8a9099';
    var rl = function (n, e) { return ftToLatLon(n, e, geo.lat, geo.lon); };
    var rc = function (n, e) { return ftToLatLon(n, e, ref.lat, ref.lon); };   // offsets from the selected anchor spot
    // shoreline from the saved chart tracing (wide faint stroke plus thin line, no land fill), relative to the refined anchor
    var shore = cs.getPropertyValue('--av-shore').trim() || '#c9b68a';
    ((AV.static && AV.static.coast) || []).forEach(function (w) {
      if (w.length < 2) return;
      var lls = w.map(function (p) { return rl(p[0], p[1]); });
      L.polyline(lls, { color: shore, weight: 7, opacity: 0.55, lineJoin: 'round', interactive: false }).addTo(LF_LAYERS);
      L.polyline(lls, { color: shore, weight: 1.2, interactive: false }).addTo(LF_LAYERS);
    });
    var dep = AV.static && AV.static.depth;
    if (dep) {
      (dep.contours || []).forEach(function (w) {
        if (w.length > 1) L.polyline(w.map(function (p) { return rl(p[0], p[1]); }), { color: teal, weight: 1, dashArray: '3 3', opacity: 0.7, interactive: false }).addTo(LF_LAYERS);
      });
      (dep.soundings || []).forEach(function (p) {
        L.marker(rl(p[0], p[1]), { interactive: false, keyboard: false, icon: L.divIcon({ className: 'alsnd', html: Number(p[2]).toFixed(1), iconSize: [30, 12], iconAnchor: [15, 6] }) }).addTo(LF_LAYERS);
      });
    }
    // Example island B trace style in rust: one continuous thin polyline (1.35 px, round joins, full opacity)
    // through Boat dashboard's positions for the whole stay since anchored (server track, downsampled), replacing the fading dots.
    (function () {
      var rustT = cs.getPropertyValue('--cc-rust').trim() || '#b5532f';
      var pts = tr, MAXP = 3000;
      if (pts.length > MAXP) { var stp = Math.ceil(pts.length / MAXP); pts = pts.filter(function (p, i) { return i % stp === 0 || i === tr.length - 1; }); }
      if (pts.length > 1) L.polyline(pts.map(function (p) { return rl(p[1], p[2]); }), { renderer: LF_CANVAS || undefined, color: rustT, weight: 1.35, opacity: 1, lineJoin: 'round', lineCap: 'round', interactive: false }).addTo(LF_LAYERS);
    })();
    // 95% and 98% swing rings removed from the map; only the alarm radius circle is drawn around Boat dashboard.
    // Fix 26: dynamic drag sector, wind box. Drawn under the AIS boats. (Rode swing circle removed Dec 25, 2026.)
    (function () {
      var ds = AV.drag_sector;
      if (ds && num(ds.lo) && num(ds.hi) && num(ds.radius_ft)) {
        var span = (Number(ds.hi) - Number(ds.lo) + 360) % 360;
        var poly = [[ref.lat, ref.lon]], steps = Math.max(8, Math.ceil(span / 3));
        for (var k = 0; k <= steps; k++) {
          var bb = (Number(ds.lo) + span * k / steps) * Math.PI / 180;
          poly.push(rc(Number(ds.radius_ft) * Math.cos(bb), Number(ds.radius_ft) * Math.sin(bb)));
        }
        poly.push([ref.lat, ref.lon]);
        L.polygon(poly, { renderer: LF_CANVAS || undefined, color: '#b0226f', weight: 1.3, opacity: 0.9, dashArray: '6 4', fillColor: '#d62f8b', fillOpacity: 0.10, interactive: false }).addTo(LF_LAYERS);
      }
      renderWindBox(AV.wind);
    })();
    // nearby AIS boats: one icon per boat at its latest position, no tracks
    // gray AIS triangles sized to Boat dashboard's rust hull (same length and width), same zoom basis and clamps.
    var hullApx = clampPx(BOAT_LOA_FT * leafletPxPerFt(ref && typeof ref.lat === 'number' ? ref.lat : window.BOAT_CONFIG.BOAT_DEFAULT_LAT), 14, 60) * 0.65, hullK = hullApx / 22;
    // one shared triangle size for Boat dashboard and the AIS boats, AIS triangle path, uniform scale.
    var aisL = 16.7 * hullK * 1.5, aisW = aisL * 6 / 7;   // every boat icon 1.5x         // length kept from the earlier hull-length match; width follows the triangle
    var aisSX = aisL / 7, aisSY = aisL / 7;               // AIS triangle path: 6 wide, 7 long
    // other (AIS/neighbor) boat icons 1.5x larger than Boat dashboard's; Boat dashboard keeps aisL/aisSX/aisSY.
    var NB_ICON_K = 1.5;
    var nbL = aisL * NB_ICON_K, nbW = aisW * NB_ICON_K, nbSX = aisSX * NB_ICON_K, nbSY = aisSY * NB_ICON_K;
    var ab2 = Math.ceil(Math.sqrt(nbL * nbL + nbW * nbW)) + 2;
    var winS = AV_WIN * 3600;
    drawNeighborCircles(rl);   // under the boat icons
    var AIS_HITS = [];
    aisBoats().forEach(function (b) {
      var l = aisLatest(b, now, winS);
      if (!l) return;
      var pos = nbBowPos(b, l, rl);
      var staleOp = b.stale ? ' opacity="0.4"' : '';
      // a boat with a computed anchor gets its anchor as a separate marker at that spot (drawNeighborCircles), not in the icon.
      var anchorMk = nbHasAnchor(b) ? '' : aisAnchorMark(b, nbW, NB_ICON_K);
      var bCol = nbNearColor(b) || aisCol;   // Example anchorage C colors within 1 nm
      var icon = num(l[3])
        ? L.divIcon({ className: 'alaistri', html: '<svg' + staleOp + ' viewBox="' + (-ab2 / 2) + ' ' + (-ab2 / 2) + ' ' + ab2 + ' ' + ab2 + '" width="' + ab2 + '" height="' + ab2 + '" style="overflow:visible"><path d="M0,-4 L3,3 L-3,3 Z" transform="rotate(' + Number(l[3]) + ') scale(' + nbSX.toFixed(3) + ' ' + nbSY.toFixed(3) + ')" fill="' + bCol + '" stroke="var(--card-solid)" stroke-width="' + (1.0 / nbSX).toFixed(2) + '" stroke-linejoin="round"/>' + anchorMk + '</svg>', iconSize: [ab2, ab2], iconAnchor: [ab2 / 2, ab2 / 2] })
        : L.divIcon({ className: 'alaistri', html: '<svg' + staleOp + ' viewBox="' + (-ab2 / 2) + ' ' + (-ab2 / 2) + ' ' + ab2 + ' ' + ab2 + '" width="' + ab2 + '" height="' + ab2 + '" style="overflow:visible"><ellipse cx="0" cy="0" rx="' + (nbW / 2).toFixed(2) + '" ry="' + (nbL / 2).toFixed(2) + '" fill="' + bCol + '"/>' + anchorMk + '</svg>', iconSize: [ab2, ab2], iconAnchor: [ab2 / 2, ab2 / 2] });
      // Fix 15: 30-min thin gray motion trail for moving boats only
      var trail = aisTrailPts(b, l);
      if (trail) {   // never draw long straight jumps between distant fixes
        var tseg = [], tsegs = [];
        trail.forEach(function (q, qi) {
          if (qi > 0 && Math.hypot(q[1] - trail[qi - 1][1], q[2] - trail[qi - 1][2]) > 600) { if (tseg.length > 1) tsegs.push(tseg); tseg = []; }
          tseg.push(q);
        });
        if (tseg.length > 1) tsegs.push(tseg);
        tsegs.forEach(function (sg) { L.polyline(sg.map(function (q) { return rl(q[1], q[2]); }), { renderer: LF_CANVAS || undefined, color: aisCol, weight: 1.2, opacity: 0.7, lineCap: 'round', lineJoin: 'round', interactive: false }).addTo(LF_LAYERS); });
      }
      // Fix 16a: generous ~30 px hit area (at least the icon box), tap opens the AIS detail panel
      var hb = Math.max(44, ab2);   // tap targets at least 44 px
      var inner = icon.options.html;
      var hitIcon = L.divIcon({ className: 'alaistri alaishit', html: '<span class="aishitbox" style="width:' + hb + 'px;height:' + hb + 'px"><span style="position:absolute;left:' + ((hb - ab2) / 2) + 'px;top:' + ((hb - ab2) / 2) + 'px">' + inner + '</span></span>', iconSize: [hb, hb], iconAnchor: [hb / 2, hb / 2] });
      (function (boat) {
        AIS_HITS.push({ boat: boat, pos: pos, hb: hb });
        L.marker(pos, { icon: hitIcon, keyboard: false }).on('click', function (ev) {
          if (ev && ev.originalEvent) L.DomEvent.stopPropagation(ev.originalEvent);
          // overlapping tap boxes -> the boat whose icon centre is nearest the tap wins
          var pick = boat;
          try {
            if (ev && ev.containerPoint && AL_MAP) {
              var best = Infinity;
              AIS_HITS.forEach(function (h) {
                var q = AL_MAP.latLngToContainerPoint(h.pos);
                var dx = Math.abs(q.x - ev.containerPoint.x), dy = Math.abs(q.y - ev.containerPoint.y);
                if (dx <= h.hb / 2 + 1 && dy <= h.hb / 2 + 1) { var dd = dx * dx + dy * dy; if (dd < best) { best = dd; pick = h.boat; } }
              });
            }
          } catch (e) { pick = boat; }
          openAisPanel(pick);
        }).addTo(LF_LAYERS);
      })(b);
      if (AL_MAP.getZoom() >= AIS_LABEL_MIN_ZOOM) L.marker(pos, { interactive: false, keyboard: false, icon: L.divIcon({ className: 'alais', html: '<span' + (nbNearColor(b) ? ' class="nbcol" style="color:' + nbNearColor(b) + '"' : '') + '>' + esc(b.name || 'Unnamed vessel') + (nbDarkSince(b) ? ', AIS dark since ' + esc(nbDarkText(nbDarkSince(b))) : '') + '</span>', iconSize: [0, 0], iconAnchor: [-(nbW / 2 + 3).toFixed(1), 12] }) }).addTo(LF_LAYERS);
    });
    if (num(AL.radius_ft)) L.circle([ref.lat, ref.lon], { radius: AL.radius_ft / 3.280839895, color: '#b5532f', weight: 1.5, fill: false, dashArray: '6 4' }).bindTooltip('Alarm radius ' + AL.radius_ft + ' ft').addTo(LF_LAYERS);
    L.circle([ref.lat, ref.lon], { renderer: LF_CANVAS || undefined, radius: chainReachFt() / 3.280839895, color: teal, weight: 1.3, opacity: 0.95, dashArray: '5 3', fill: false, interactive: false }).bindTooltip('Swing circle ' + Math.round(chainReachFt()) + ' ft').addTo(LF_LAYERS);
    var ancPx = anchorIconPx(leafletPxPerFt(ref.lat));
    // Boat dashboard's anchor is a rust dot with a crisp white ring (same style as the neighbor anchor dots); 30 px box keeps it easy to drag.
    var ownCol = cs.getPropertyValue('--cc-rust').trim() || '#b5532f';
    var anchorIcon = L.divIcon({ className: 'alanchor', html: '<svg width="30" height="30" viewBox="0 0 30 30" style="display:block" aria-hidden="true"><circle cx="15" cy="15" r="5.5" fill="' + ownCol + '" stroke="#ffffff" stroke-width="2"/></svg>', iconSize: [30, 30], iconAnchor: [15, 15] });
    var mk = L.marker([ref.lat, ref.lon], { icon: anchorIcon, draggable: !!isOwner(), autoPan: true }).addTo(LF_LAYERS);
    mk.bindTooltip('Anchor' + (isOwner() ? ' (drag to move)' : ''));
    mk.on('dragend', function () {
      var p = mk.getLatLng();
      AL_PENDING = { lat: p.lat, lon: p.lng };
      showPending();
    });
    var c = AV.current;
    // While the server rebuilds the anchor history after a restart, use the live position already loaded for the alarm.
    if (!c && AV.loading && AL && !AL.gps_lost && AL.boat && num(AL.boat.n) && num(AL.boat.e) &&
        (!num(AL.boat.age_s) || Number(AL.boat.age_s) <= 600)) {
      c = { n: Number(AL.boat.n) - dn, e: Number(AL.boat.e) - de, hdg: AL.boat.hdg };
    }
    if (c) {
      var bp = ll(c.n + dn, c.e + de);
      var hd = num(c.hdg) ? c.hdg : 0;
      var ppf2 = leafletPxPerFt(bp[0]);
      // GPS accuracy halo: HDOP x ~5 m (16 ft), at least the 6 px equivalent, teal at 0.18
      if (AV.gnss && num(AV.gnss.hdop)) {
        var hrFt = Math.max(6 / ppf2, AV.gnss.hdop * 16);
        L.circle(bp, { radius: hrFt / 3.280839895, stroke: false, fillColor: teal, fillOpacity: 0.18, interactive: false }).addTo(LF_LAYERS);
      }
      // rust hull, ~65% of the old arrow: short rounded bow, slightly squared stern, centreline; rotates with heading. Bold rust "BOAT DASHBOARD" label with white halo beside it.
      // The owner chose Option 1, Classic Chartplotter Arrow: marine gold, notched stern, dark charcoal outline, subtle white halo; neighbor icon scale (nbSX).
      var abox = Math.ceil(nbL * 1.45) + 8;   // neighbor-size arrow, room for outline and halo
      var hull = '<g style="filter:drop-shadow(0 0 0.22px #fff) drop-shadow(0 0 0.22px #fff) drop-shadow(0 0.12px 0.12px rgba(0,0,0,.45))"><path d="M0,-4 L1.95,3 L0,1.6 L-1.95,3 Z" fill="#f59e0b" stroke="#2b2f33" stroke-width="0.17" stroke-linejoin="round" paint-order="stroke"/></g>';
      // thin dark rode line from the refined anchor to Boat dashboard (Example island B map: #111, 1.4)
      if (ref && num(ref.lat)) L.polyline([[ref.lat, ref.lon], bp], { renderer: LF_CANVAS || undefined, color: '#111111', weight: 1.4, opacity: 1, lineCap: 'round', interactive: false }).addTo(LF_LAYERS);
      L.marker(bp, { icon: L.divIcon({ className: 'alboat', html: '<svg viewBox="' + (-abox / 2) + ' ' + (-abox / 2) + ' ' + abox + ' ' + abox + '" width="' + abox + '" height="' + abox + '" style="overflow:visible"><g transform="rotate(' + hd + ') scale(' + nbSX.toFixed(3) + ' ' + nbSY.toFixed(3) + ')">' + hull + '</g>' + '</svg>', iconSize: [abox, abox], iconAnchor: [abox / 2, abox / 2] }), interactive: false, keyboard: false, zIndexOffset: 100000 }).addTo(LF_LAYERS);
    }
    // fit to the swing around the refined anchor once, if the anchor view data arrived after the map opened
    if (!LF_FITTED && AV.anchor && num(AV.anchor.lat)) {
      try {
        var sw1 = swingStats() || {};
        var rad1 = num(sw1.p98_ft) ? sw1.p98_ft : (num(AL.radius_ft) ? AL.radius_ft : null);
        if (rad1) {
          var dla1 = rad1 * 1.25 / FT, dlo1 = rad1 * 1.25 / (FT * Math.cos(AV.anchor.lat * Math.PI / 180));
          AL_MAP.fitBounds([[AV.anchor.lat - dla1, AV.anchor.lon - dlo1], [AV.anchor.lat + dla1, AV.anchor.lon + dlo1]], { animate: false });
          LF_FITTED = true;
        }
      } catch (e) {}
    }
  }


  /* ---------- Anchor map Boat dashboard track window toggle ----------
     6 h / 24 h / All for Boat dashboard's own drawn track around the anchor; default 24 h; the pick is remembered in localStorage.
     The rust track line and every neighbor's track line are filtered; anchor fits, anchor dots, swing rings and uncertainty areas stay on the full stay. */
  var OWN_TRACK_WIN = (function () { try { var v = localStorage.getItem('boat-anchor-trackwin'); return (v === '6' || v === 'all') ? v : '24'; } catch (e) { return '24'; } })();
  var OWN_TRACK_CTL = null;
  function renderOwnTrackCtl() {
    var el = document.getElementById('almap');
    if (!el || !AL_MAP) return;
    if (!OWN_TRACK_CTL || OWN_TRACK_CTL.parentNode !== el) {
      OWN_TRACK_CTL = document.createElement('div');
      OWN_TRACK_CTL.className = 'seg altrackseg';
      OWN_TRACK_CTL.setAttribute('role', 'group');
      OWN_TRACK_CTL.setAttribute('aria-label', 'Boat dashboard track history');
      L.DomEvent.disableClickPropagation(OWN_TRACK_CTL);
      L.DomEvent.disableScrollPropagation(OWN_TRACK_CTL);
      el.appendChild(OWN_TRACK_CTL);
    }
    OWN_TRACK_CTL.innerHTML = [['6', '6 h'], ['24', '24 h'], ['all', 'All']].map(function (o) {
      return '<button type="button" data-trackwin="' + o[0] + '" class="' + (OWN_TRACK_WIN === o[0] ? 'sel' : '') + '" aria-pressed="' + (OWN_TRACK_WIN === o[0] ? 'true' : 'false') + '">' + o[1] + '</button>';
    }).join('');
  }
  function setOwnTrackWin(v) {
    OWN_TRACK_WIN = (v === '6' || v === 'all') ? v : '24';
    try { localStorage.setItem('boat-anchor-trackwin', OWN_TRACK_WIN); } catch (e) {}
    renderOwnTrackCtl();
    updateLeaflet();   // redraws the overlay layers only; the map centre and zoom are untouched
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('.altrackseg button') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    setOwnTrackWin(b.dataset.trackwin);
  });

  /* ---------- Anchor map Chart | Traffic toggle ----------
     outside traffic service removed. Both views use only the boat's own Signal K AIS (the neighbor layer:
     same icons, trails, anchor/stale markers, tap panels and AIS list). Chart shows the nautical chart overlay
     (OpenSeaMap seamarks); Traffic hides it and shows the AIS boats on the plain base map. */
  var TRAFFIC_MODE = (function () { try { return localStorage.getItem('boat-anchor-layer') === 'traffic' ? 'traffic' : 'chart'; } catch (e) { return 'chart'; } })();
  var TRAFFIC_CTL = null, SEA_LAYER = null;
  /* Chart | Satellite base map toggle on the Anchor map; remembered in localStorage, default Chart. */
  var BASE_MODE = (function () { try { return localStorage.getItem('boat-anchor-base') === 'satellite' ? 'satellite' : 'chart'; } catch (e) { return 'chart'; } })();
  var OSM_LAYER = null, SAT_LAYER = null, BASE_CTL = null;
  function applyBaseMode() {
    if (!AL_MAP || !OSM_LAYER || !SAT_LAYER) return;
    var want = BASE_MODE === 'satellite' ? SAT_LAYER : OSM_LAYER, other = BASE_MODE === 'satellite' ? OSM_LAYER : SAT_LAYER;
    try {
      if (AL_MAP.hasLayer(other)) AL_MAP.removeLayer(other);
      if (!AL_MAP.hasLayer(want)) want.addTo(AL_MAP);
      if (want.bringToBack) want.bringToBack();
      if (SEA_LAYER && AL_MAP.hasLayer(SEA_LAYER) && SEA_LAYER.bringToFront) SEA_LAYER.bringToFront();
    } catch (e) {}
    var el = document.getElementById('almap'); if (el) el.classList.toggle('alsat', BASE_MODE === 'satellite');
  }
  function renderBaseCtl() {
    var el = document.getElementById('almap');
    if (!el || !AL_MAP) return;
    if (!BASE_CTL || BASE_CTL.parentNode !== el) {
      BASE_CTL = document.createElement('div');
      BASE_CTL.className = 'seg albaseseg';
      BASE_CTL.setAttribute('role', 'group');
      BASE_CTL.setAttribute('aria-label', 'Map background');
      L.DomEvent.disableClickPropagation(BASE_CTL);
      L.DomEvent.disableScrollPropagation(BASE_CTL);
      el.appendChild(BASE_CTL);
    }
    BASE_CTL.innerHTML = '<button type="button" data-base="chart" class="' + (BASE_MODE === 'chart' ? 'sel' : '') + '" aria-pressed="' + (BASE_MODE === 'chart') + '">Chart</button>' +
      '<button type="button" data-base="satellite" class="' + (BASE_MODE === 'satellite' ? 'sel' : '') + '" aria-pressed="' + (BASE_MODE === 'satellite') + '">Satellite</button>';
  }
  function setBaseMode(m) {
    BASE_MODE = m === 'satellite' ? 'satellite' : 'chart';
    try { localStorage.setItem('boat-anchor-base', BASE_MODE); } catch (e) {}
    applyBaseMode();
    renderBaseCtl();
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('.albaseseg button') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    setBaseMode(b.dataset.base);
  });
  function applyLayerMode() {
    if (!AL_MAP || !SEA_LAYER) return;
    try {
      if (TRAFFIC_MODE === 'traffic') { if (AL_MAP.hasLayer(SEA_LAYER)) AL_MAP.removeLayer(SEA_LAYER); }
      else if (!AL_MAP.hasLayer(SEA_LAYER)) SEA_LAYER.addTo(AL_MAP);
    } catch (e) {}
  }
  function renderTrafficCtl() {
    var el = document.getElementById('almap');
    if (!el || !AL_MAP) return;
    if (!TRAFFIC_CTL || TRAFFIC_CTL.parentNode !== el) {
      TRAFFIC_CTL = document.createElement('div');
      TRAFFIC_CTL.className = 'seg altrafficseg';
      TRAFFIC_CTL.setAttribute('role', 'group');
      TRAFFIC_CTL.setAttribute('aria-label', 'Map layer');
      L.DomEvent.disableClickPropagation(TRAFFIC_CTL);
      L.DomEvent.disableScrollPropagation(TRAFFIC_CTL);
      el.appendChild(TRAFFIC_CTL);
      if (!el.querySelector('.aislistbtn')) {
        var lb = document.createElement('button');
        lb.type = 'button'; lb.className = 'aislistbtn'; lb.textContent = 'AIS list';
        L.DomEvent.disableClickPropagation(lb);
        el.appendChild(lb);
      }
      if (!el.querySelector('.nbinfobtn')) {   // the owner, Dec 16 7:18 PM
        var nbb = document.createElement('button');
        nbb.type = 'button'; nbb.className = 'nbinfobtn'; nbb.textContent = 'Anchored boats information';
        L.DomEvent.disableClickPropagation(nbb);
        el.appendChild(nbb);
      }
    }
    TRAFFIC_CTL.innerHTML = '<button type="button" data-layer="chart" class="' + (TRAFFIC_MODE === 'chart' ? 'sel' : '') + '">Chart</button>' +
      '<button type="button" data-layer="traffic" class="' + (TRAFFIC_MODE === 'traffic' ? 'sel' : '') + '">Traffic</button>';
    applyLayerMode();
    applyBaseMode();
    renderBaseCtl();
    renderOwnTrackCtl();
  }
  function setTrafficMode(m) {
    TRAFFIC_MODE = m === 'traffic' ? 'traffic' : 'chart';
    try { localStorage.setItem('boat-anchor-layer', TRAFFIC_MODE); } catch (e) {}
    renderTrafficCtl();
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('.altrafficseg button') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    setTrafficMode(b.dataset.layer);
  });

  var AIS_TRAIL_S = 1800;   // 30 min
  function aisTrailPts(b, l) {
    var sog = num(l[4]) ? Number(l[4]) : 0;
    if (!(sog > 2.0)) return null;   // over 2 kn
    var st = String(b.state || '').toLowerCase();
    if (st === 'anchored' || st === 'moored') return null;
    var t0 = l[0] - AIS_TRAIL_S;
    var pts = (b.pts || []).filter(function (q) { return q[0] >= t0 && q[0] <= l[0]; });
    return pts.length >= 2 ? pts : null;
  }
  var AIS_STATE_TEXT = { anchored: 'At anchor', moored: 'Moored', motoring: 'Under way (motoring)', sailing: 'Sailing',
    'not under command': 'Not under command', 'restricted manoeuverability': 'Restricted manoeuvrability', 'restricted maneuverability': 'Restricted manoeuvrability',
    'constrained by draft': 'Constrained by draught', aground: 'Aground', fishing: 'Fishing', 'under way sailing': 'Sailing' };
  function aisStateText(st) {
    if (st === null || st === undefined) return null;
    var k = String(st).toLowerCase().trim();
    if (!k || k === 'default' || k === 'undefined') return null;
    return AIS_STATE_TEXT[k] || (k.charAt(0).toUpperCase() + k.slice(1));
  }
  function aisAgeText(sec) {
    if (!num(sec)) return '--';
    sec = Math.max(0, Math.round(sec));
    if (sec < 90) return sec + ' s ago';
    if (sec < 5400) return Math.round(sec / 60) + ' min ago';
    return (sec / 3600).toFixed(1) + ' h ago';
  }

  /* Fix 25: AIS anchor-watch layer. */
  var AIS_ANCHOR_SVG = '⚓';
  function aisAnchorMark(b, aisW, k) {
    k = k || 1;
    var w = b.watch;
    if (w !== 'anchored' && w !== 'moored' && w !== 'likely') return '';
    var x = (aisW / 2 + 2).toFixed(1);
    var cls = w === 'likely' ? 'aisanch likely' : 'aisanch';
    var fade = b.stale ? ' opacity=".45"' : '';
    return '<text class="' + cls + '" x="' + x + '" y="' + (4 * k).toFixed(1) + '" font-size="' + (11 * k).toFixed(1) + '"' + fade + '>' + AIS_ANCHOR_SVG + '</text>';
  }
  function aisWatchText(b) {
    if (b.watch === 'anchored') return 'At anchor (AIS)';
    if (b.watch === 'moored') return 'Moored (AIS)';
    if (b.watch === 'likely') return 'Likely anchored (SOG)';
    return null;
  }
  function aisClock(t) {
    try { return new Date(t * 1000).toLocaleTimeString('en-US', { timeZone: 'America/Nassau', hour: 'numeric', minute: '2-digit' }).replace(' AM', ' a').replace(' PM', ' p'); } catch (e) { return ''; }
  }
  /* Fix 26: wind box, top-right of the map (clear of the top-left scale bar and the bottom attribution/controls). */
  function renderWindBox(w) {
    var el = document.getElementById('almap');
    if (!el) return;
    var box = el.querySelector('.alwindbox');
    if (!box) {
      box = document.createElement('div');
      box.className = 'alwindbox';
      box.setAttribute('aria-label', 'Wind');
      el.appendChild(box);
    }
    var ok = w && num(w.from_deg);
    if (!ok) { box.innerHTML = '<div class="alwindhd">Wind</div><div class="alwindval">--</div>'; return; }
    var from = Math.round(Number(w.from_deg)) % 360;
    var spd = num(w.speed_kn) ? Number(w.speed_kn).toFixed(1) + ' kn' : '-- kn';
    // arrow points into the wind, toward the wind-from bearing
    box.innerHTML = '<div class="alwindhd">Wind from</div><div class="alwindrow"><svg viewBox="-10 -10 20 20" width="22" height="22" aria-hidden="true"><g transform="rotate(' + (from % 360) + ')"><path d="M0,-8 L4,4 L0,1.5 L-4,4 Z" fill="currentColor"/></g></svg>' +
      '<span class="alwindval">' + from + '° T</span></div><div class="alwindspd">' + spd + '</div>';
  }
  function aisInfo(b) {
    var l = aisLatest(b, AV && AV.generated, AV_WIN * 3600);
    if (!l) return null;
    var c = AV && AV.current, ref = AV && AV.anchor;
    var bn = c && num(c.n) ? c.n : 0, be = c && num(c.e) ? c.e : 0;
    var dn = l[1] - bn, de = l[2] - be;
    var rng = Math.hypot(dn, de);
    var brg = (Math.atan2(de, dn) * 180 / Math.PI + 360) % 360;
    var nowT = Math.max((AV && AV.generated) || 0, Date.now() / 1000);
    return { name: (b.name && String(b.name) !== String(b.mmsi)) ? b.name : 'Unnamed vessel', mmsi: b.mmsi || '--',
      sog: num(l[4]) ? Number(l[4]).toFixed(1) + ' kn' : '--',
      range: rng < 0.5 * 6076.12 ? Math.round(rng) + ' ft' : (rng / 6076.12).toFixed(2) + ' nm', range_ft: rng,
      bearing: Math.round(brg) + '° T', state: aisStateText(b.state), age: aisAgeText(nowT - l[0]), pos: [l[1], l[2]],
      watch: aisWatchText(b), stale: !!b.stale, seen: aisClock(l[0]) };
  }
  function aisRow(k, v) { return '<div class="aiskv"><span>' + esc(k) + '</span><b>' + v + '</b></div>'; }
  function closeAisPanel() { var w = document.getElementById('aiswrap'); if (w) w.remove(); }
  function openAisPanel(b) {
    closeAisPanel(); closeAisList();
    var i = aisInfo(b); if (!i) return;
    var w = document.createElement('div');
    w.id = 'aiswrap'; w.className = 'infowrap';
    w.innerHTML = '<div class="infosheet" role="dialog" aria-modal="true" aria-label="AIS boat">' +
      '<div class="infohd"><span class="aisdot" aria-hidden="true"></span><h2>' + esc(i.name) + '</h2><button type="button" class="infoclose" aria-label="Close">✕</button></div>' +
      '<div class="aisdetail">' + aisRow('Speed over ground', esc(i.sog)) +
      aisRow('Range from Boat dashboard', esc(i.range)) + aisRow('Bearing from Boat dashboard', esc(i.bearing)) +
      (i.watch ? aisRow('Anchor watch', esc(i.watch)) : (i.state ? aisRow('Nav status', esc(i.state)) : '')) +
      (b.in_sector ? aisRow('Drag sector', '<span class="aisdrag">In drag sector</span>') : '') +
      (function () { var n = nbFor(b); if (!nbAnchored(b)) return '';
        if (!n || !n.ok) return aisRow('Estimated anchor (anchormap)', 'not enough settled fixes yet');
        return aisRow('Estimated anchor (anchormap)', num(n.from_boat_ft) ? Math.round(n.from_boat_ft) + ' ft from boat' : 'estimated') +
          aisRow('Rode est.', esc(Math.round(n.rode_ft) + ' \u00b1 ' + Math.round(n.rode_pm_ft || 0) + ' ft')) +
          aisRow('Swing radius', esc(Math.round(n.r_ft) + ' ft')) +
          ''; })() +
      (nbDarkSince(b) ? aisRow('AIS dark since', esc(nbDarkText(nbDarkSince(b)))) : '') + (i.stale ? aisRow('Last seen', esc(i.seen) + ' · ' + esc(i.age) + ' (stale)') : aisRow('Last seen', esc(i.age))) + '</div></div>';
    w.addEventListener('click', function (e) { if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) closeAisPanel(); });
    document.body.appendChild(w);
  }
  /* neighbor estimated anchors / swing circles / rode (anchormap routine, computed on the Pi). */
  var NB = null, NB_T = 0;
  function loadNB() {
    if (Date.now() - NB_T < 60000) return;
    NB_T = Date.now();
    fetch('/api/neighbor-anchors', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (!j) return;
      var changed = JSON.stringify(j.boats || {}) !== JSON.stringify((NB && NB.boats) || {});
      NB = j;
      if (changed && DATA) render(DATA);
    }).catch(function () {});
  }
  /* Dec 16, 2026 7:09 PM rebuild (the owner: "start over from scratch"). Neighbors come only from the helper's registry
     (saved anchormap routine, neighbor_anchor_ext.py): every registered neighbor keeps her anchor mark, dashed swing
     circle, dashed rode line and faint drift track on every refresh, whatever the live "likely anchored" flag says,
     and stays when her AIS goes dark (label "AIS dark since <time>", the owner Nov 22). Boats that left disappear entirely
     (the owner Dec 16 3:10 PM and 5:55 PM). */
  var NB_DARK_S = 1800, NB_STALE_S = 600;
  function nbRegistered(b) {
    var n = (NB && NB.boats && b && b.mmsi) ? (NB.boats[String(b.mmsi)] || null) : null;
    return (n && n.ok && num(n.lat) && num(n.lon)) ? n : null;
  }
  /* a registered neighbor that has got under way is drawn as under way right away, without waiting
     for the hourly neighbor rebuild. Speed is the primary trigger (the owner: a speed rule must never be explainable by wind
     drift): latest live fix SOG > 3 kn, or SOG > 1 kn on 2 consecutive fixes, or a fix outside her anchor area
     (max(2 x swing radius, 300 ft)) at SOG >= 0.8 kn, or an explicit under-way nav state. Only fixes after her last
     stop inside her anchor area count, so a boat that comes back and stops inside her swing is anchored again. */
  function nbAreaFt(n) { return Math.max(2 * Number(n.r_ft || 0), 300); }
  function nbDistFromAnchorFt(n, p) {
    var ref = AV && AV.anchor;
    if (!ref || !num(ref.lat) || !p) return null;
    var FT = 111320 * 3.280839895, k = FT * Math.cos(ref.lat * Math.PI / 180);
    return Math.hypot((Number(n.lat) - ref.lat) * FT - Number(p[1]), (Number(n.lon) - ref.lon) * k - Number(p[2]));
  }
  function nbLiveUnderway(b, n) {
    if (!b || !n || !b.pts || !b.pts.length) return false;
    var pts = b.pts, R = nbAreaFt(n), i, p, d, s;
    function sog(q) { return (q && num(q[4])) ? Number(q[4]) : 0; }
    function stoppedInside(q) { d = nbDistFromAnchorFt(n, q); return d != null && d <= R && sog(q) < 0.8; }
    var last = pts[pts.length - 1];
    if (stoppedInside(last)) return false;          // stopped inside her swing: anchored
    var from = 0;
    for (i = pts.length - 1; i >= 0; i--) { if (stoppedInside(pts[i])) { from = i + 1; break; } }
    var st = String(b.state || '').trim().toLowerCase();
    if (st.indexOf('under way') === 0 || st.indexOf('underway') === 0 || st === 'motoring' || st === 'sailing') return true;
    if (sog(last) > 3.0) return true;
    var run = 0;
    for (i = from; i < pts.length; i++) {
      p = pts[i]; s = sog(p);
      run = (s > 1.0) ? run + 1 : 0;
      if (run >= 2) return true;
      d = nbDistFromAnchorFt(n, p);
      if (d != null && d > R && s >= 0.8) return true;
    }
    return false;
  }
  function nbFor(b) {
    var n = nbRegistered(b);
    return (n && !nbLiveUnderway(b, n)) ? n : null;
  }
  function nbAnchored(b) { return !!nbFor(b); }
  function nbWatch(b) { return !!nbFor(b); }
  function nbHasAnchor(b) { return !!nbFor(b); }
  function nbLastPt(b) { return b && b.pts && b.pts.length ? b.pts[b.pts.length - 1] : null; }
  function nbStopped(b) {
    var l = nbLastPt(b), st = String((b && b.state) || '').toLowerCase();
    return !!((l && num(l[4]) && Number(l[4]) < 0.5) || b.watch === 'anchored' || b.watch === 'moored' || st === 'anchored' || st === 'moored');
  }
  // A quiet boat that is not a registered neighbor stays only if she was stopped when last heard (she may be dark at
  // anchor); under way when last heard = she left. A boat the helper saw leave goes once she is no longer heard live.
  function nbGone(b) {
    if (!b || nbFor(b) || !b.stale) return false;
    // a registered neighbor drawn as under way keeps her last position (as an under-way boat).
    if (nbRegistered(b)) return false;
    var m = b.mmsi ? String(b.mmsi) : null;
    if (m && NB && NB.removed && NB.removed[m]) return true;
    return !nbStopped(b);
  }
  function nbMerge(list) {
    var ref = AV && AV.anchor;
    if (NB && NB.boats && ref && num(ref.lat)) {
      var FT = 111320 * 3.280839895, nowS = Date.now() / 1000, idx = {};
      list.forEach(function (b, i) { if (b.mmsi) idx[String(b.mmsi)] = i; });
      Object.keys(NB.boats).forEach(function (m) {
        var n = NB.boats[m], L = n && n.last;
        if (!n || !n.ok || !L || !num(L.lat) || !num(L.lon) || !num(L.t)) return;
        var p = [L.t, (L.lat - ref.lat) * FT, (L.lon - ref.lon) * FT * Math.cos(ref.lat * Math.PI / 180), num(L.hdg) ? L.hdg : null, num(L.sog) ? L.sog : null];
        if (m in idx) {
          var b = list[idx[m]], l = nbLastPt(b);
          if (!l || L.t > l[0]) list[idx[m]] = Object.assign({}, b, { pts: (b.pts || []).concat([p]), last_seen: L.t, stale: nowS - L.t > NB_STALE_S });
        } else list.push({ mmsi: m, name: n.name || null, pts: [p], last_seen: L.t, stale: nowS - L.t > NB_STALE_S, nb_only: true });
      });
    }
    return list.filter(function (b) {
      // hide only NEIGHBOR 101 until she transmits after her Dec 5 fix.
      var n = NB && NB.boats && b.mmsi ? NB.boats[String(b.mmsi)] : null;
      if (String(b.name || '').trim().toUpperCase() === 'NEIGHBOR 101' || (n && String(n.name || '').trim().toUpperCase() === 'NEIGHBOR 101')) {
        var l = nbLastPt(b);
        if (!l || !(Number(l[0]) > 1796509104)) return false;
      }
      return !nbGone(b);
    });
  }
  function nbDarkSince(b) {
    var l = nbLastPt(b);
    if (!l || !(nbFor(b) || nbStopped(b))) return null;
    return (Date.now() / 1000 - l[0]) > NB_DARK_S ? l[0] : null;
  }
  function nbDarkText(t) {   // anchormap style: "2:29 PM Wed"
    try {
      var d = new Date(t * 1000);
      return d.toLocaleTimeString('en-US', { timeZone: 'America/Nassau', hour: 'numeric', minute: '2-digit' }) + ' ' +
        d.toLocaleDateString('en-US', { timeZone: 'America/Nassau', weekday: 'short' });
    } catch (e) { return ''; }
  }
  // split a lat/lon track into segments wherever consecutive fixes jump more than 600 ft (never draw long straight jumps)
  // The owner, Dec 20, 2026 (4:11 AM ET): the Anchor map track window (6 h / 24 h default / All) applies to every neighbor's
  // drawn track as well as Boat dashboard's. Only the track line is filtered: her icon, label, anchor dot, uncertainty area and
  // dashed swing circle stay, even for an AIS-dark boat with no track points inside the window. track_t[i] (epoch s)
  // is the time of track[i]; without matching track_t her full track is drawn.
  function nbTrackWin(n) {
    var tr = (n && n.track) || [];
    if (OWN_TRACK_WIN === 'all') return tr;
    var tt = n && n.track_t;
    if (!tt || tt.length !== tr.length) return tr;
    var cut = ((AV && AV.generated) || Math.floor(Date.now() / 1000)) - (OWN_TRACK_WIN === '6' ? 6 : 24) * 3600;
    return tr.filter(function (p, i) { return tt[i] >= cut; });
  }
  function nbSplitTrack(tr, tt) {
    var segs = [], cur = [];
    for (var i = 0; i < tr.length; i++) {
      if (i > 0) {
        var dft = Math.hypot((tr[i][0] - tr[i - 1][0]) * 364173, (tr[i][1] - tr[i - 1][1]) * 364173 * Math.cos(tr[i][0] * Math.PI / 180));
        var dt = (tt && tt[i] != null && tt[i - 1] != null) ? (tt[i] - tt[i - 1]) : 0;
        if (dft > 600 || dt > 1800) { if (cur.length > 1) segs.push(cur); cur = []; }
      }
      cur.push(tr[i]);
    }
    if (cur.length > 1) segs.push(cur);
    return segs;
  }
  // Merge live 6 h AV.ais points newer than neighbor_anchors.json (rebuilt hourly) into the neighbor's track,
  // shifted to her bow to match n.track (track_ref=bow), splitting on >30 min AIS-dark gaps or >600 ft jumps.
  function nbTrackSegs(n, b, rl) {
    var tr = (n && n.track) || [];
    var tt = (n && n.track_t && n.track_t.length === tr.length) ? n.track_t : null;
    var cut = OWN_TRACK_WIN === 'all' ? 0 : (((AV && AV.generated) || Math.floor(Date.now() / 1000)) - (OWN_TRACK_WIN === '6' ? 6 : 24) * 3600);
    var pts = [], times = [], lastT = (tt && tt.length) ? tt[tt.length - 1] : 0;
    for (var i = 0; i < tr.length; i++) {
      if (!tt || tt[i] >= cut) { pts.push(tr[i]); times.push(tt ? tt[i] : null); }
    }
    var live = (b && b.pts) || [];
    for (var j = 0; j < live.length; j++) {
      var p = live[j];
      if (p && p[0] > lastT && p[0] >= cut) {
        pts.push(nbBowPos(b, p, rl));
        times.push(p[0]);
        lastT = p[0];
      }
    }
    return pts.length > 1 ? nbSplitTrack(pts, times) : [];
  }
  function nbRodeText(b) {
    var n = nbFor(b);
    return (n && num(n.rode_ft)) ? 'Rode ' + Math.round(n.rode_ft) + ' \u00b1 ' + Math.round(n.rode_pm_ft || 0) + ' ft' : 'Rode \u2014';
  }
  var NB_ANCHOR_SVG = '<svg viewBox="0 0 24 24" width="16" height="16" style="display:block" aria-hidden="true">' +
    '<g fill="none" style="stroke:var(--cc-navy, #1b4a62)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
    '<circle cx="12" cy="4.5" r="2"/><path d="M12 6.5V21"/><path d="M8 10h8"/><path d="M4.5 14.5c0 4 3.4 6.5 7.5 6.5s7.5-2.5 7.5-6.5"/><path d="M4.5 14.5l-2-2.2M4.5 14.5l2.6-1.4M19.5 14.5l2-2.2M19.5 14.5l-2.6-1.4"/></g></svg>';
  // a neighbor whose anchor is more than 1 nm from our anchor is drawn as her boat icon only
  // (no anchor mark, swing circle, rode line or track); she stays in the Anchored boats information table.
  var NB_DRAW_MAX_FT = 6076.12;
  function nbAnchorFromOursFt(n) {
    var ref = AV && AV.anchor;
    if (!n || !ref || !num(ref.lat)) return null;
    var FT = 111320 * 3.280839895;
    return Math.hypot((n.lat - ref.lat) * FT, (n.lon - ref.lon) * FT * Math.cos(ref.lat * Math.PI / 180));
  }
  /* boats within 1 nm use the Example anchorage C anchor-watch icons and palette (anchormap core.py):
     each neighbor in her own color (named COL, else _PAL in discovery order; assigned once on the Pi, so stable),
     filled triangle and name label in her color, dashed swing circle (lw 1.3), drift track, dashed rode line, and a
     filled dot in her color with a white ring at her estimated anchor (was an X until Dec 21, 2026). Supersedes the Dec 15 blue-gray rule. */
  var NB_PAL = ['#2f7d32', '#c0392b', '#1f5fa8', '#8e44ad', '#d35400', '#16a085', '#7f8c8d', '#b8860b'];
  function nbColorOf(n) { return (n && /^#[0-9a-fA-F]{6}$/.test(String(n.color || ''))) ? n.color : null; }
  function nbNearColor(b) {   // her color when her anchor is within 1 nm of ours, else null (boat icon stays as is)
    var n = nbFor(b); if (!n) return null;
    var dA = nbAnchorFromOursFt(n);
    return (num(dA) && dA <= NB_DRAW_MAX_FT) ? nbColorOf(n) : null;
  }
  // anchor dot: fixed pixel size so it stays visible at low zoom; a fixed anchor (95% under 10 ft) is a slightly smaller dot.
  // anchor positions are filled dots in each boat's own color with a crisp white ring
  // (was the thin X). Fixed anchors (95% within 10 ft) get a slightly smaller dot.
  function nbDotIcon(col, fixed) {
    var r = fixed ? 4.5 : 5.2, sz = 18, c = sz / 2;
    return { html: '<svg width="' + sz + '" height="' + sz + '" viewBox="0 0 ' + sz + ' ' + sz + '" style="display:block" aria-hidden="true"><circle cx="' + c + '" cy="' + c + '" r="' + r + '" fill="' + col + '" stroke="#ffffff" stroke-width="1.9"/></svg>', sz: sz };
  }
  // fit the circle to the bow and draw anchored neighbors at their bow.
  function nbBowPos(b, l, rl) {
    var raw = rl(l[1], l[2]), n = nbFor(b);
    if (!n || !num(n.r_ft) || !num(n.antenna_from_bow_ft) || !(Number(n.antenna_from_bow_ft) > 0)) return raw;
    var st = String(b.state || '').trim().toLowerCase();
    if (st.indexOf('under way') === 0 || st.indexOf('underway') === 0 || st === 'motoring' || st === 'sailing') return raw;
    if (num(l[4]) && Number(l[4]) > 2) return raw;
    var explicit = st === 'anchored' || st === 'moored' || b.watch === 'anchored' || b.watch === 'moored';
    if (!explicit && !num(l[4]) && b.watch !== 'likely') return raw;
    var FT = 111320 * 3.280839895, k = FT * Math.cos(raw[0] * Math.PI / 180);
    var dn = (Number(n.lat) - raw[0]) * FT, de = (Number(n.lon) - raw[1]) * k;
    var d = Math.hypot(dn, de);
    if (!(d > 0) || d > Math.max(2 * Number(n.r_ft), 300)) return raw;
    var f = Math.min(Number(n.antenna_from_bow_ft), d) / d;
    return [raw[0] + dn * f / FT, raw[1] + de * f / k];
  }
  function drawNeighborCircles(rl) {
    if (!AL_MAP || !NB || !NB.boats || !rl) return;
    aisBoats().forEach(function (b) {
      var n = nbFor(b);
      if (!n || !num(n.r_ft)) return;
      var dA = nbAnchorFromOursFt(n);
      if (!num(dA) || dA > NB_DRAW_MAX_FT) return;
      var col = nbColorOf(n) || '#6b7f99';
      var l = nbLastPt(b);
      if (!l) return;
      var bp = nbBowPos(b, l, rl);   // same spot the boat icon is drawn
      // faint drift track: her AIS fixes since swing start plus live points newer than neighbor_anchors.json
      nbTrackSegs(n, b, rl).forEach(function (seg) { L.polyline(seg, { renderer: LF_CANVAS || undefined, color: col, weight: 1.1, opacity: 0.6, lineCap: 'round', lineJoin: 'round', interactive: false }).addTo(LF_LAYERS); });
      // dashed swing circle centred on her anchor (99% of her swing, anchormap)
      L.circle([n.lat, n.lon], { renderer: LF_CANVAS || undefined, radius: Number(n.r_ft) / 3.280839895, color: col, weight: 1.3, opacity: 0.95, dashArray: '5 3', fill: false, interactive: false }).addTo(LF_LAYERS);
      // The owner, Dec 16 8:09/8:13 PM (rule of Nov 19-20, Nov 30): estimated anchor = colored dot + shaded 95% area in her color, as
      // anchormap draws it: refine_lib region_paths (95% swing-fit oval clipped by the min/max-reach rule) with
      // _draw_region (fill alpha 0.16, dashed edge), else draw_uncertainty's oval (up/cross, axis). Fixed (95% under
      // 10 ft, KNOWN_WITHIN_FT): no area.
      var u0 = n.unc;
      if (u0 && !u0.known) {
        var areaSty = { renderer: LF_CANVAS || undefined, color: col, weight: 1.3, opacity: 0.85, dashArray: '3 2', fillColor: col, fillOpacity: 0.16, interactive: false };
        if (u0.region && u0.region.length) u0.region.forEach(function (pg) { if (pg && pg.length > 2) L.polygon(pg, areaSty).addTo(LF_LAYERS); });
        else if (num(u0.up_ft) && num(u0.cr_ft) && num(u0.axis_deg)) {
          var FTd = 111320 * 3.280839895, th = Number(u0.axis_deg) * Math.PI / 180, ov = [];
          for (var q = 0; q < 72; q++) {
            var t = q / 72 * 2 * Math.PI, a1 = Number(u0.up_ft) * Math.cos(t), c1 = Number(u0.cr_ft) * Math.sin(t);
            var de = a1 * Math.sin(th) + c1 * Math.cos(th), dn = a1 * Math.cos(th) - c1 * Math.sin(th);
            ov.push([n.lat + dn / FTd, n.lon + de / (FTd * Math.cos(n.lat * Math.PI / 180))]);
          }
          L.polygon(ov, areaSty).addTo(LF_LAYERS);
        }
      }
      // dashed rode line from the boat to her anchor (never when she is beyond her anchor area, the owner Dec 31, 2026)
      var rodeD = nbDistFromAnchorFt(n, l);
      if (!(rodeD != null && rodeD > nbAreaFt(n))) L.polyline([bp, [n.lat, n.lon]], { renderer: LF_CANVAS || undefined, color: col, weight: 1.1, opacity: 0.9, dashArray: '3 3', interactive: false }).addTo(LF_LAYERS);
      // her anchor mark at the computed anchor, its own marker; plain mark, no disc
      (function (boat) {
        var u = n.unc, fixed = !!(u && u.known);
        var xi = nbDotIcon(col, fixed);
        L.marker([n.lat, n.lon], { keyboard: false, icon: L.divIcon({ className: 'alnbanchor', html: xi.html, iconSize: [xi.sz, xi.sz], iconAnchor: [xi.sz / 2, xi.sz / 2] }), zIndexOffset: 1000 })
          .bindTooltip((fixed ? 'Anchor (fixed, 95% within 10 ft)' : 'Estimated anchor') + (boat.name ? ' \u00b7 ' + esc(boat.name) : ''))
          .on('click', function (ev) { if (ev && ev.originalEvent) L.DomEvent.stopPropagation(ev.originalEvent); openAisPanel(boat); }).addTo(LF_LAYERS);
      })(b);
    });
  }
  /* the anchored-boats table (Example anchorage C map layout) lives behind an "Anchored boats information"
     button, not on the Anchor page. */
  var NB_COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
  function nbInSector(b, l) {
    if (b && b.in_sector !== undefined && !b.nb_only) return !!b.in_sector;
    var ds = AV && AV.drag_sector;
    if (!ds || !num(ds.lo) || !num(ds.hi) || !num(ds.radius_ft) || !l) return false;
    if (Math.hypot(l[1], l[2]) > Number(ds.radius_ft)) return false;
    var brg = (Math.atan2(l[2], l[1]) * 180 / Math.PI + 360) % 360, span = (Number(ds.hi) - Number(ds.lo) + 360) % 360;
    return ((brg - Number(ds.lo) + 360) % 360) <= span;
  }
  function nbInfoRows() {
    var c = AV && AV.current, bn = c && num(c.n) ? c.n : 0, be = c && num(c.e) ? c.e : 0;
    return aisBoats().filter(function (b) {
      return nbFor(b) || b.watch === 'anchored' || b.watch === 'moored' || b.watch === 'likely' || !!nbDarkSince(b);
    }).map(function (b) {
      var l = nbLastPt(b); if (!l) return null;
      var n = nbFor(b), dn = l[1] - bn, de = l[2] - be;
      var rng = Math.hypot(dn, de), brg = (Math.atan2(de, dn) * 180 / Math.PI + 360) % 360;
      var dk = nbDarkSince(b), notes = [];
      if (n) {
        if (dk) notes.push('AIS dark since ' + nbDarkText(dk) + '; last fix shown');
        notes.push('swing ' + Math.round(n.r_ft) + ' ft');
        if (n.downwind_edge) notes.push('hook upwind of last AIS (steady wind)');
        notes.push(n.verdict === 'outside circle - check' ? 'OUTSIDE - check' : 'holding');
        var dA = nbAnchorFromOursFt(n);
        if (num(dA) && dA > NB_DRAW_MAX_FT) notes.push('anchor over 1 nm away, not drawn');
      } else notes.push(dk ? 'limited AIS data; broadcast ended ' + nbDarkText(dk) + '; no anchor guess possible' : 'limited AIS data; no anchor guess yet');
      if (nbInSector(b, l)) notes.push('IN SECTOR');
      return { b: b, name: (b.name && String(b.name) !== String(b.mmsi)) ? b.name : 'Unnamed vessel', rng: rng, brg: brg,
        rode: (n && num(n.rode_ft)) ? Math.round(n.rode_ft) + ' \u00b1 ' + Math.round(n.rode_pm_ft || 0) : '\u2014', note: notes.join('; '), sector: nbInSector(b, l) };
    }).filter(function (x) { return x; }).sort(function (x, y) { return x.rng - y.rng; });
  }
  /* over 0.75 nm show x.x nm, else feet. */
  function nbRangeText(ft) { return ft > 0.75 * 6076.12 ? (ft / 6076.12).toFixed(1) + ' nm' : Math.round(ft).toLocaleString('en-US') + ' ft'; }
  function closeNbInfo() { var w = document.getElementById('nbinfowrap'); if (w) w.remove(); }
  function openNbInfo() {
    closeNbInfo(); closeAisList(); closeAisPanel();
    var rows = nbInfoRows();
    var asof = '';
    try { asof = new Date().toLocaleTimeString('en-US', { timeZone: 'America/Nassau', hour: 'numeric', minute: '2-digit' }) + ' ET'; } catch (e) {}
    var body = rows.length ? '<div class="nbtblwrap"><table class="nbtbl"><thead><tr><th class="nbtri" aria-label="Color"></th><th>Boat</th><th class="r">Range</th><th>Bearing (\u00b0)</th><th>Est. rode (ft)</th><th>Note</th></tr></thead><tbody>' +
      rows.map(function (x, k) {
        var tc = nbColorOf(nbFor(x.b));
        return '<tr data-nbidx="' + k + '"><td class="nbtri">' + (tc ? '<svg width="12" height="12" viewBox="-4 -4.5 8 8.5" aria-hidden="true"><path d="M0,-4 L3.6,3.6 L-3.6,3.6 Z" fill="' + tc + '" stroke="#fff" stroke-width=".6"/></svg>' : '') + '</td><td class="nbn">' + esc(x.name) + '</td><td class="r">' + nbRangeText(x.rng) + '</td><td>' +
          Math.round(x.brg) % 360 + '\u00b0 ' + NB_COMPASS[Math.round(x.brg / 22.5) % 16] + '</td><td>' + esc(x.rode) + '</td><td class="nbnote">' +
          esc(x.note).replace('IN SECTOR', '<span class="aisdrag">IN SECTOR</span>') + '</td></tr>';
      }).join('') + '</tbody></table></div>' : '<div class="note">No anchored boats right now.</div>';
    var w = document.createElement('div');
    w.id = 'nbinfowrap'; w.className = 'infowrap';
    w.innerHTML = '<div class="infosheet nbinfosheet" role="dialog" aria-modal="true" aria-label="Anchored boats information">' +
      '<div class="infohd"><span class="aisdot" aria-hidden="true"></span><h2>Anchored boats information</h2><button type="button" class="infoclose" aria-label="Close">\u2715</button></div>' +
      '<div class="note nbinfosub">' + rows.length + ' anchored boats \u00b7 ' + esc(asof) + '</div>' + body +
      '<div class="note nbfoot" style="display:none">Range/Bearing = latest AIS position from us (their antenna to our GPS).<br>' +
      'Colors and icons as the Example anchorage C anchor-watch map. Colored dot + shaded = est. anchor (95% area, clipped by min/max reach); smaller colored dot, no shading = fixed (95% within 10 ft). Anchor at the centre of her dashed swing circle. Swing = 99% of her swing. Est. rode = \u221a(swing\u00b2 + depth\u00b2).<br>' +
      'holding = her bow stayed inside her circle over her last 30 min of fixes; OUTSIDE - check = mostly more than 15 ft beyond it. ' +
      'Hook upwind of last AIS = steady wind (8+ kn): her last fixes are the downwind edge of her swing.<br>' +
      'Anchors more than 1 nm from ours are not drawn on the map (boat icon only).<br>' +
      'IN SECTOR = inside our drag sector. AIS dark = no AIS for 30+ min; last fix shown.<br>' +
      'Boats that left are removed after 30+ min outside 2\u00d7 their swing (at least 300 ft) from their anchor.</div></div>';
    w.addEventListener('click', function (e) {
      if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) { closeNbInfo(); return; }
      var r = e.target.closest ? e.target.closest('tr[data-nbidx]') : null;
      if (!r) return;
      var x = rows[Number(r.dataset.nbidx)];
      closeNbInfo();
      if (!x || !AL_MAP) return;
      var l = nbLastPt(x.b), ref = AV && AV.anchor;
      if (l && ref && num(ref.lat)) AL_MAP.panTo(ftToLatLon(l[1], l[2], ref.lat, ref.lon), { animate: false });
      openAisPanel(x.b);
    });
    document.body.appendChild(w);
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('.nbinfobtn') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    openNbInfo();
  });
  /* "populate the ais to show relevant info from NFL, if available". Cached NoForeignLand info
     from /api/ais-nfl (lookups run in the background on the Pi). Keyed by MMSI, then by normalized name. */
  var NFL = null, NFL_T = 0;
  function loadNFL(cb) {
    if (NFL && Date.now() - NFL_T < 120000) { if (cb) cb(false); return; }
    NFL_T = Date.now();
    fetch('/api/ais-nfl', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (!j) { if (cb) cb(false); return; }
      var changed = JSON.stringify(j.by_mmsi || {}) !== JSON.stringify((NFL && NFL.by_mmsi) || {}) ||
        JSON.stringify(j.by_name || {}) !== JSON.stringify((NFL && NFL.by_name) || {});
      NFL = j;
      if (cb) cb(changed);
    }).catch(function () { if (cb) cb(false); });
  }
  function nflNorm(name) {
    var s = String(name || '');
    try { s = s.normalize('NFKD').replace(/[\u0300-\u036f]/g, ''); } catch (e) {}
    s = s.toLowerCase().replace(/&/g, ' and ').replace(/[\u2018\u2019]/g, "'");
    s = s.replace(/^\s*(s\/?v|m\/?v|s\/?y|m\/?y|t\/?t)\s+/, '');
    s = s.replace(/[^a-z0-9']+/g, ' ').replace(/'/g, '').trim().replace(/\s+/g, ' ');
    s = s.replace(/\b(ii|2)\b/g, '2').replace(/\b(iii|3)\b/g, '3').replace(/\b(iv|4)\b/g, '4');
    return s;
  }
  function nflFor(b, name) {
    if (!NFL || !name || name === 'Unnamed vessel') return null;
    var m = b && b.mmsi ? String(b.mmsi) : '';
    if (m && NFL.by_mmsi && NFL.by_mmsi[m]) return NFL.by_mmsi[m];
    var k = nflNorm(name);
    return (k && NFL.by_name && NFL.by_name[k]) || null;
  }
  /* "insert a similar cute pet icon" - add a pet emoji to the NFL Crew text when it names a pet
     but has no pet emoji of its own (SHAPOWZA's "Bailey 🐕‍🦺" is left as the crew wrote it). Word boundaries only. */
  var NFL_PET_EMOJI = /[\u{1F400}-\u{1F43F}\u{1F980}-\u{1F9AE}\u{1F9A1}-\u{1F9A8}\u{1FAB0}-\u{1FAB4}\u{1F54A}\u{1F40C}\u{1F41F}\u{1F420}\u{1F421}\u{1F424}-\u{1F427}\u{1F330}]|\u{1F415}\u200D\u{1F9BA}/u;
  var NFL_PETS = [
    ['\u{1F436}', /\b(?:dogs?|doggie|doggies|doggy|pupp(?:y|ies)|pups?|pooch(?:es)?|hounds?|canines?|(?:golden|labra|schn|berne)?doodles?|schnoodles?|labradoodles?|goldendoodles?|poodles?|retrievers?|labradors?|labs|terriers?|dachshunds?|beagles?|bulldogs?|spaniels?|shepherds?|corgis?|husk(?:y|ies)|chihuahuas?|pugs?|boxers?|greyhounds?|maltese|shih[- ]?tzus?|schnauzers?|shelties|cockapoos?|cavapoos?|maltipoos?|bichons?|collies?|whippets?)\b/i],
    ['\u{1F431}', /\b(?:kitt(?:y|ies|ens?)|felines?|(?:the|our|my|their|and|with)\s+cats?|cats?\s+(?:named|called))\b/i],
    ['\u{1F99C}', /\b(?:birds?|parrots?|macaws?|cockatoos?|budgies?|parakeets?|cockatiels?|lovebirds?)\b/i],
    ['\u{1F430}', /\b(?:rabbits?|bunn(?:y|ies))\b/i],
    ['\u{1F422}', /\b(?:turtles?|tortoises?)\b/i],
    ['\u{1F420}', /\b(?:goldfish|(?:the|our|my|their)\s+fish)\b/i],
    ['\u{1F43E}', /\b(?:pets?|fur[- ]?bab(?:y|ies)|furry\s+(?:crew|friends?|family)|four[- ]legged|4[- ]legged)\b/i]
  ];
  function nflPetCrew(crew) {
    var s = String(crew || '');
    if (!s || NFL_PET_EMOJI.test(s)) return s;
    for (var k = 0; k < NFL_PETS.length; k++) {
      var mm = NFL_PETS[k][1].exec(s);
      if (!mm) continue;
      var end = mm.index + mm[0].length, icon = ' ' + NFL_PETS[k][0];
      // inside "(...)" -> put the icon just before that closing parenthesis
      var open = s.lastIndexOf('(', mm.index), closePrev = s.lastIndexOf(')', mm.index), close = s.indexOf(')', end);
      if (open > closePrev && close !== -1) return s.slice(0, close).replace(/\s+$/, '') + icon + s.slice(close);
      return s.slice(0, end) + icon + s.slice(end);
    }
    return s;
  }
  function nflLine(b, name) {
    var n = nflFor(b, name);
    if (!n) return '';
    var bits = [];
    if (n.desc) bits.push(esc(n.desc));
    if (num(n.length_ft)) bits.push(Math.round(n.length_ft) + ' ft');
    var s = bits.join(' \u00b7 ');
    var more = [];
    if (n.crew) more.push('Crew: ' + esc(nflPetCrew(n.crew)));
    if (n.flag) more.push(esc(n.flag));
    if (more.length) s += (s ? '<br>' : '') + more.join(' \u00b7 ');
    var link = '';
    if (n.url && /^https:\/\/www\.noforeignland\.com\//.test(n.url)) {
      link = (s ? ' \u00b7 ' : '') + '<a class="aisnfllink" href="' + esc(n.url) + '" target="_blank" rel="noopener noreferrer">NFL \u2197</a>';
    }
    if (!s && !link) return '';
    return '<span class="aislistnfl">' + s + link + '</span>';
  }
  var AIS_SORT = (function () { try { return localStorage.getItem('boat-ais-sort') === 'name' ? 'name' : 'distance'; } catch (e) { return 'distance'; } })();
  function aisSorted() {
    var rows = aisBoats().map(function (b) { return { b: b, i: aisInfo(b) }; }).filter(function (x) { return x.i; });
    if (AIS_SORT === 'name') {
      // A-Z, case-insensitive; "Unnamed vessel" last, then by distance
      rows.sort(function (x, y) {
        var xu = x.i.name === 'Unnamed vessel', yu = y.i.name === 'Unnamed vessel';
        if (xu !== yu) return xu ? 1 : -1;
        if (!xu) { var c = x.i.name.toLowerCase().localeCompare(y.i.name.toLowerCase()); if (c) return c; }
        return x.i.range_ft - y.i.range_ft;
      });
    } else rows.sort(function (x, y) { return x.i.range_ft - y.i.range_ft; });
    return rows;
  }
  function closeAisList() { var w = document.getElementById('aislistwrap'); if (w) w.remove(); }
  function openAisList(keepScroll) {
    var prev = document.querySelector('#aislistwrap .infosheet');
    var scrollTop = keepScroll === true && prev ? prev.scrollTop : 0;
    closeAisList(); closeAisPanel();
    loadNFL(function (changed) { if (changed && document.getElementById('aislistwrap')) openAisList(true); });
    var rows = aisSorted();
    var w = document.createElement('div');
    w.id = 'aislistwrap'; w.className = 'infowrap';
    var body = rows.length ? rows.map(function (x, k) {
      var i = x.i;
      return '<button type="button" class="aislistrow" data-aisidx="' + k + '"><span class="aislistname">' + esc(i.name) + '</span>' +
        '<span class="aislistmeta">' + esc(i.range) + ' · ' + esc(i.bearing) + ' · ' + esc(i.sog) + (nbWatch(x.b) ? ' · ' + esc(nbRodeText(x.b)) : (i.watch ? ' · ' + esc(i.watch) : (i.state ? ' · ' + esc(i.state) : ''))) + ' · ' + (i.stale ? 'stale, last seen ' + esc(i.seen) + ' (' + esc(i.age) + ')' : esc(i.age)) + (x.b.in_sector ? ' · <span class="aisdrag">In drag sector</span>' : '') + '</span>' +
        nflLine(x.b, i.name) +
        '</button>';
    }).join('') : '<div class="note">No AIS boats on the map right now.</div>';
    w.innerHTML = '<div class="infosheet" role="dialog" aria-modal="true" aria-label="AIS list">' +
      '<div class="infohd"><span class="aisdot" aria-hidden="true"></span><h2>AIS list</h2><button type="button" class="infoclose" aria-label="Close">✕</button></div>' +
      '<div class="seg aissortseg" role="group" aria-label="Sort AIS list"><button type="button" data-aissort="distance" class="' + (AIS_SORT === 'distance' ? 'sel' : '') + '">Distance</button><button type="button" data-aissort="name" class="' + (AIS_SORT === 'name' ? 'sel' : '') + '">Name</button></div>' +
      '<div class="aislist">' + body + '</div></div>';
    w.addEventListener('click', function (e) {
      if (e.target.closest && e.target.closest('.aisnfllink')) return;   // NFL link: open profile, keep the list
      if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) { closeAisList(); return; }
      var sb_ = e.target.closest ? e.target.closest('.aissortseg button') : null;
      if (sb_) { AIS_SORT = sb_.dataset.aissort === 'name' ? 'name' : 'distance'; try { localStorage.setItem('boat-ais-sort', AIS_SORT); } catch (e2) {} openAisList(); return; }
      var r = e.target.closest ? e.target.closest('.aislistrow') : null;
      if (!r) return;
      var x = rows[Number(r.dataset.aisidx)];
      closeAisList();
      if (!x || !AL_MAP) return;
      var a = AL.anchor, ref = (AV && AV.anchor) || a;
      var FT = 111320 * 3.280839895;
      var dn = (ref.lat - a.lat) * FT, de = (ref.lon - a.lon) * FT * Math.cos(a.lat * Math.PI / 180);
      var pos = ftToLatLon(x.i.pos[0] + dn, x.i.pos[1] + de, a.lat, a.lon);
      AL_MAP.panTo(pos, { animate: false });
      openAisPanel(x.b);
    });
    document.body.appendChild(w);
    if (scrollTop) { var sh = w.querySelector('.infosheet'); if (sh) sh.scrollTop = scrollTop; }
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('.aislistbtn') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    openAisList();
  });
//# sourceURL=/js/anchor.js
