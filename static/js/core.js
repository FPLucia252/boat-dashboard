/* Boat dashboard app - js/core.js: Core: fetch guard, night palette, icons, routing, mode, helpers, shared card pieces.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  // Dec 16, 2026: the page's background reads could occupy all of the browser's connections to the Pi
  // (about 6), so an owner save (freezer dial, fridge setting) waited in the queue and the dialog sat on
  // "Saving…" even though the server stored the value once the request got through.
  // Keep at most 4 background GETs in flight so connections stay free for saves, and send POSTs first.
  if (window.fetch && !window.__boatFetchGuard) {
    window.__boatFetchGuard = true;
    var origFetch = window.fetch.bind(window);
    var MAX_GETS = 4, active = 0, waiting = [], GET_TIMEOUT_MS = 25000;
    var release = function () {
      active--;
      if (waiting.length) { var next = waiting.shift(); next(); }
    };
    window.fetch = function (input, init) {
      var method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
      if (method !== 'GET' && method !== 'HEAD') {
        var o = {};
        if (init) for (var k in init) o[k] = init[k];
        if (!o.priority) o.priority = 'high';
        return origFetch(input, o);
      }
      return new Promise(function (resolve, reject) {
        var run = function () {
          active++;
          // Hang fix (Dec 16, 2026): a background GET that gets no reply within GET_TIMEOUT_MS is aborted, so it
          // frees its slot and the caller's own error handling runs instead of the page waiting forever.
          var done = false, ctl = null, timer = null, opts = init;
          var finish = function () { if (done) return false; done = true; if (timer) clearTimeout(timer); release(); return true; };
          if (window.AbortController && !(init && init.signal)) {
            ctl = new AbortController();
            opts = {};
            if (init) for (var k2 in init) opts[k2] = init[k2];
            opts.signal = ctl.signal;
          }
          timer = setTimeout(function () {
            if (ctl) { try { ctl.abort(); } catch (e) {} }
            if (finish()) reject(new Error('timeout'));
          }, GET_TIMEOUT_MS);
          var p;
          try { p = origFetch(input, opts); } catch (e) { if (finish()) reject(e); return; }
          p.then(function (r) { if (finish()) resolve(r); }, function (e) { if (finish()) reject(e); });
        };
        if (active < MAX_GETS) run(); else waiting.push(run);
      });
    };
  }
  var $ = function (id) { return document.getElementById(id); };
  var DATA = null;

  /* ---------- logo fallback ---------- */
  var logo = $('logo');
  function logoFail() { logo.style.display = 'none'; $('logo-fallback').style.display = 'block'; $('brand-name').style.display = 'none'; }
  logo.addEventListener('error', logoFail);
  if (logo.complete && logo.naturalWidth === 0) logoFail();

  /* ---------- night palette, automatic ---------- */
  // automatic night palette from the end of evening civil twilight to the start of morning civil twilight
  // (sun 6 deg below the horizon, NOAA approximation as in sunriseTs), at the boat's position if known, else Example harbor.
  function civilTwilightTs(dayTs, morning) {
    var d = etDate(etMidnight(dayTs) + 12 * 3600), y = d.getUTCFullYear(), m = d.getUTCMonth();
    var n = Math.round((Date.UTC(y, m, d.getUTCDate()) - Date.UTC(y, 0, 1)) / 86400000) + 1;
    var g = 2 * Math.PI / 365 * (n - 1), rad = Math.PI / 180;
    var eq = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g) - 0.040849 * Math.cos(2 * g) - 0.014615 * Math.sin(2 * g));
    var decl = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g) + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
    var pos = boatLatLon(), lat = pos[0] * rad, lon = pos[1];
    var c = Math.cos(96 * rad) / (Math.cos(lat) * Math.cos(decl)) - Math.tan(lat) * Math.tan(decl);
    if (c < -1 || c > 1) return null;
    var ha = Math.acos(c) / rad;
    var minutes = 720 - 4 * (lon + (morning ? ha : -ha)) - eq;
    return Math.round(Date.UTC(y, m, d.getUTCDate()) / 1000 + minutes * 60);
  }
  function boatLatLon() {
    try { if (typeof AV !== 'undefined' && AV && AV.current && num(AV.current.lat) && num(AV.current.lon)) return [AV.current.lat, AV.current.lon]; } catch (e) {}
    return [window.BOAT_CONFIG.BOAT_DEFAULT_LAT, window.BOAT_CONFIG.BOAT_DEFAULT_LON];
  }
  function autoNight(nowS) {
    var dawn = civilTwilightTs(nowS, true), dusk = civilTwilightTs(nowS, false);
    if (dawn === null || dusk === null) { var h = etDate(nowS).getUTCHours(); return h >= 20 || h < 6; }
    return nowS < dawn || nowS >= dusk;
  }
  var NIGHT_KEY = 'boat-night-manual';
  function manualNight(auto) {
    try {
      var v = JSON.parse(localStorage.getItem(NIGHT_KEY) || 'null');
      if (!v) return null;
      if (v.auto !== auto) { localStorage.removeItem(NIGHT_KEY); return null; }  // next automatic twilight transition: resume auto
      return !!v.choice;
    } catch (e) { return null; }
  }
  function applyNight() {
    var nowS = Date.now() / 1000;
    var auto = autoNight(nowS);
    var night = auto;
    var man = manualNight(auto);
    if (man !== null) night = man;
    var q = new URLSearchParams(location.search).get('night');
    if (q === '1') night = true; if (q === '0') night = false;
    document.documentElement.classList.toggle('night', night);
    var b = document.getElementById('nightbtn');
    if (b) { b.textContent = night ? 'Day' : 'Night'; b.setAttribute('aria-label', night ? 'Switch to day colors' : 'Switch to night colors'); }
  }
  function toggleNight() {
    var nowS = Date.now() / 1000, auto = autoNight(nowS);
    var cur = document.documentElement.classList.contains('night');
    try { localStorage.setItem(NIGHT_KEY, JSON.stringify({ choice: !cur, auto: auto })); } catch (e) {}
    applyNight();
  }
  applyNight(); setInterval(applyNight, 60000);
  (function () { var b = document.getElementById('nightbtn'); if (b) b.addEventListener('click', toggleNight); })();

  /* ---------- icons ---------- */
  var I = {
    battery: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="2.5" y="7" width="16" height="10" rx="2.5"/><path d="M21 10v4"/><path d="M6 10v4M9.5 10v4" /></svg>',
    bolt: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2.5 4.5 13.5h6.5l-1 8 9.5-11.5H13z"/></svg>',
    warn: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;vertical-align:-3px;margin-right:5px"><path d="M12 3.5 21 19.5H3z"/><path d="M12 9.5v4.5"/><circle cx="12" cy="16.8" r=".7" fill="currentColor" stroke="none"/></svg>',
    anchor: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="5" r="2.2"/><path d="M12 7.2V21"/><path d="M8 11h8"/><path d="M4 14c0 4 3.6 7 8 7s8-3 8-7"/><path d="M4 14l-1.5 1.5M20 14l1.5 1.5"/></svg>',
    wind: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M3 8h10a2.5 2.5 0 1 0-2.5-2.5"/><path d="M3 12h15a2.5 2.5 0 1 1-2.5 2.5"/><path d="M3 16h7a2 2 0 1 1-2 2"/></svg>',
    fridge: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="6" y="2.5" width="12" height="19" rx="2.5"/><path d="M6 10h12"/><path d="M9 6v2M9 12.5v2.5"/></svg>',
    drop: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/></svg>',
    fuel: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3" width="10" height="18" rx="2"/><path d="M7 7h4v4H7z"/><path d="M14 9l3 3v6a1.5 1.5 0 0 0 3 0V8l-2-2"/></svg>',
    plug: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3v5M15 3v5"/><path d="M6 8h12v3a6 6 0 0 1-12 0z"/><path d="M12 17v4"/></svg>',
    sun: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/></svg>',
    temp: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M10 14.5V5a2 2 0 1 1 4 0v9.5a4 4 0 1 1-4 0z"/><path d="M12 17.5v-6"/></svg>',
    gauge: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 16a8 8 0 1 1 16 0"/><path d="M12 16l4-5"/></svg>',
    depth: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v13"/><path d="M7 11l5 5 5-5"/><path d="M4 20h16"/></svg>',
    nav: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 3l7 18-7-4-7 4z"/></svg>',
    engine: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10h3l2-3h5v3h3l2 2v5H6l-2-2z"/><path d="M9 7V5h5"/></svg>',
    ais: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4"/><path d="M12 12l6-6"/><circle cx="15" cy="14" r="1" fill="currentColor"/></svg>',
    home: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M3.5 11 12 4l8.5 7"/><path d="M6 9.5V20h12V9.5"/></svg>',
    power: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="7" width="16" height="10" rx="2.5"/><path d="M21 10v4"/><path d="M10.8 8.8 8.2 12.5h2.8l-.8 3.2 3-4.2h-2.8z"/></svg>',
    snow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 2.5v19M3.8 7.2l16.4 9.6M3.8 16.8l16.4-9.6"/><path d="M9.5 4 12 6.2 14.5 4M9.5 20 12 17.8 14.5 20"/></svg>',
    hist: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1"/><path d="M3.5 4.5v4h4"/><path d="M12 7.5V12l3 2"/></svg>',
    owners: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.6"/><path d="M5 20.5c.6-3.8 3.4-6 7-6s6.4 2.2 7 6"/></svg>',
    satellite: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 13.5 10.5 7.5l6 6-6 6z"/><path d="M13 5l2-2M15.5 7.5l3-3M6 15l-2.5 2.5M18 10.5a4 4 0 0 1 0 5.5M20 8.5a7 7 0 0 1 0 9.5"/></svg>',
    music: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5.5l11-2V16"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/></svg>',
    reports: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/><path d="M9 12h6M9 15.5h6M9 8.5h2"/></svg>',
    camera: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8h3l1.6-2.2h6.8L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.4"/></svg>',
    polars: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v14"/><path d="M12 4.5c3.6 2.6 5.6 6.8 5.8 11.5H12"/><path d="M10 7c-2.3 2.6-3.6 5.7-3.8 9H10"/><path d="M3.5 18.5h17l-2.2 2.5H5.7z"/></svg>',
    wave: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M3 9c2-2 4-2 6 0s4 2 6 0 4-2 6 0"/><path d="M3 15c2-2 4-2 6 0s4 2 6 0 4-2 6 0"/></svg>',
    wrench: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18a2.1 2.1 0 0 0 3 3l6.3-6.3a4 4 0 0 0 5.4-5.4L14.5 12l-2.5-2.5z"/></svg>'
  };

  /* ---------- routing ---------- */
  var PAGES = [['home', 'Home', I.home], ['power', 'Power', I.power], ['anchor', 'Anchor', I.anchor],
               ['weather', 'Weather', I.wind], ['polars', 'Polars', I.polars], ['fridge', 'Refrigeration', I.snow], ['water', 'Water', I.drop], ['engines', 'Engines', I.engine], ['maintenance', 'Maintenance', I.wrench], ['starlink', 'Starlink', I.satellite], ['music', 'Music', I.music], ['reports', 'Reports', I.reports], ['cameras', 'Cameras', I.camera], ['owner', 'Owners', I.owners]];
  // Cameras and Maintenance are owner-only: hidden until the session says owner (and always hidden for public Funnel guests).
  function visiblePages() { return PAGES.filter(function (p) { return (p[0] !== 'cameras' && p[0] !== 'maintenance') || (typeof isOwner === 'function' && isOwner()); }); }
  var TABS_KEY = '';
  function renderTabs() {
    var vp = visiblePages(), key = vp.map(function (p) { return p[0]; }).join(',');
    if (key === TABS_KEY) return;
    TABS_KEY = key;
    $('tabrow').innerHTML = vp.map(function (p) { return '<a href="#/' + p[0] + '" data-page="' + p[0] + '">' + p[2] + '<span>' + p[1] + '</span></a>'; }).join('');
  }
  function scrollActiveTab() {
    var row = $('tabrow'), a = row && row.querySelector('a.on');
    if (!row || !a || row.scrollWidth <= row.clientWidth + 1) return;
    var left = row.scrollLeft + (a.getBoundingClientRect().left - row.getBoundingClientRect().left) - (row.clientWidth - a.offsetWidth) / 2;
    left = Math.max(0, Math.min(left, row.scrollWidth - row.clientWidth));
    if (Math.abs(row.scrollLeft - left) > 2) { row.scrollLeft = left; }
  }
  renderTabs();
  function currentPage() {
    var h = (location.hash || '').replace(/^#\/?/, '').split('?')[0];
    if (h === 'owner' || h === 'owners') return 'owner';
    if (h === 'history') return 'water';  // History tab removed; watermaker run history lives on the Water tab
    var first = h.split('/')[0];
    if ((first === 'cameras' || first === 'maintenance') && typeof SESSION !== 'undefined' && SESSION && !(typeof isOwner === 'function' && isOwner())) return 'home';
    return PAGES.some(function (p) { return p[0] === first; }) ? first : 'home';
  }
  function route() {
    var pg = currentPage();
    if (pg === 'owner') { ownerShell(); }   // create the Owners section before toggling pages
    PAGES.forEach(function (p) {
      var pe = $('page-' + p[0]);
      if (pe) pe.classList.toggle('active', p[0] === pg);
    });
    var po = document.getElementById('page-owner');
    if (po) po.classList.toggle('active', pg === 'owner');
    if (pg === 'owner') renderOwner();
    placeInfoButtons();
    showPinGate();
    renderTabs();
    Array.prototype.forEach.call(document.querySelectorAll('nav.tabs a'), function (a) { a.classList.toggle('on', a.dataset.page === pg); });
    scrollActiveTab();
    if (pg === 'cameras') camFetch(false);
    if (pg === 'reports') { rpFetch(); if (typeof logbookLoad === 'function') logbookLoad(); }
    if (pg === 'polars') polFetch(false);
    if (pg === 'maintenance' && typeof mtLoad === 'function') mtLoad();
    window.scrollTo(0, 0);
    renderVisiblePage();
    if (AL_VIEW === 'map' && pg === 'anchor' && DATA) { if (!AL_MAP) initLeaflet(); else AL_MAP.invalidateSize({ pan: false }); }
    if (typeof refreshVisibleTab === 'function') refreshVisibleTab(false);
  }
  window.addEventListener('hashchange', route);
  window.addEventListener('hashchange', function () { setTimeout(slFitEvents, 0); });
  window.addEventListener('resize', function () { setTimeout(slFitEvents, 50); });
  window.addEventListener('orientationchange', function () { setTimeout(slFitEvents, 150); });

  /* ---------- mode override (browser only) ---------- */
  var MODE_KEY = 'boat.modeOverride';
  function getOverride() {
    var q = new URLSearchParams(location.search).get('mode');
    if (q && ['auto', 'underway', 'anchor', 'dock'].indexOf(q) >= 0) return q;
    try { return localStorage.getItem(MODE_KEY) || 'auto'; } catch (e) { return 'auto'; }
  }
  function setOverride(m) { try { if (m === 'auto') localStorage.removeItem(MODE_KEY); else localStorage.setItem(MODE_KEY, m); } catch (e) {} }
  var MODE_LABEL = { underway: 'Underway', anchor: 'At anchor', dock: 'At the dock' };
  $('modepill').addEventListener('click', function (e) { e.stopPropagation(); $('modesheet').classList.toggle('open'); });
  document.addEventListener('click', function () { $('modesheet').classList.remove('open'); });
  Array.prototype.forEach.call($('modesheet').querySelectorAll('button'), function (b) {
    b.addEventListener('click', function () { setOverride(b.dataset.mode); $('modesheet').classList.remove('open'); if (DATA) render(DATA); });
  });
  function activeMode() {
    var det = (DATA && DATA.data && DATA.data.mode && DATA.data.mode.detected) || 'anchor';
    var o = getOverride();
    return { mode: (o === 'auto' ? det : o), detected: det, override: o };
  }

  /* ---------- helpers ---------- */
  function num(v) { return v !== null && v !== undefined && !isNaN(v); }
  function f(v, d) { return num(v) ? Number(v).toFixed(d) : '--'; }
  function esc(s) { return String(s === null || s === undefined ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function V(v, d, unit, signed) {
    if (!num(v)) return '--';
    var s = Number(v).toFixed(d);
    if (signed && Number(v) > 0) s = '+' + s;
    if (signed && Number(v) < 0) s = '−' + s.slice(1);
    return s + (unit ? '<span class="u">' + unit + '</span>' : '');
  }
  function ageTxt(o) {
    if (!o || !num(o.age_s)) return '';
    var a = o.age_s;
    if (a < 90) return '';
    if (a < 5400) return ' (' + Math.round(a / 60) + ' min old)';
    return ' (' + (a / 3600).toFixed(1) + ' h old)';
  }
  function asof(parts) {
    return '<div class="asof">' + parts.map(function (p) {
      var o = p[1];
      if (!o || o.value === null || o.value === undefined) return '<span class="stale staleamber">' + esc(p[0]) + ': unavailable</span>';
      if (o.stale) return '<span class="stale staleamber">' + esc(p[0]) + ': stale, as of ' + esc(o.as_of_et || '?') + '</span>';
      return '';
    }).filter(function (x) { return x; }).join('') + '</div>';
  }
  function card(title, icon, body, href, cls) {
    var head = '<div class="ch"><span class="ic">' + (icon || '') + '</span><h2>' + esc(title) + '</h2>' + (href ? '<span class="go">›</span>' : '') + '</div>';
    return href ? '<a class="card tile ' + (cls || '') + '" href="' + href + '">' + head + body + '</a>'
                : '<div class="card ' + (cls || '') + '">' + head + body + '</div>';
  }
  var uid = 0;

  /* ring gauge: 270 degree arc */
  function ring(frac, text, cap, c1, c2) {
    var id = 'rg' + (++uid);
    frac = Math.max(0, Math.min(1, frac || 0));
    var R = 60, C = 2 * Math.PI * R, L = C * 0.75;
    return '<div class="ring"><svg viewBox="0 0 150 150">' +
      '<defs><linearGradient id="' + id + '" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="' + (c1 || 'var(--ring-soc1)') + '"/><stop offset="1" stop-color="' + (c2 || 'var(--ring-soc2)') + '"/></linearGradient></defs>' +
      '<circle cx="75" cy="75" r="' + R + '" fill="none" stroke="var(--track)" stroke-width="12" stroke-linecap="round" stroke-dasharray="' + L + ' ' + C + '"/>' +
      '<circle cx="75" cy="75" r="' + R + '" fill="none" stroke="url(#' + id + ')" stroke-width="12" stroke-linecap="round" stroke-dasharray="' + (L * frac) + ' ' + C + '"/>' +
      '</svg><div class="mid"><div class="big">' + text + '</div><div class="cap">' + esc(cap) + '</div></div></div>';
  }
  function smallRing(frac) {
    frac = Math.max(0, Math.min(1, frac || 0));
    var R = 30, C = 2 * Math.PI * R, L = C * 0.75;
    return '<svg viewBox="0 0 74 74"><circle cx="37" cy="37" r="' + R + '" fill="none" stroke="var(--track)" stroke-width="7" stroke-linecap="round" stroke-dasharray="' + L + ' ' + C + '"/>' +
      '<circle cx="37" cy="37" r="' + R + '" fill="none" stroke="var(--teal)" stroke-width="7" stroke-linecap="round" stroke-dasharray="' + (L * frac) + ' ' + C + '"/></svg>';
  }

  /* compass rose. dir = direction the wind comes FROM (true). boat heading optional for apparent. */
  function compass(dir, opts) {
    opts = opts || {};
    var s = '<svg class="compass" viewBox="0 0 200 200">';
    s += '<circle cx="100" cy="100" r="92" fill="none" stroke="var(--stroke)" stroke-width="1"/>';
    s += '<circle cx="100" cy="100" r="80" fill="var(--track)" opacity=".45"/>';
    for (var a = 0; a < 360; a += 10) {
      var big = a % 30 === 0, r1 = big ? 70 : 75;
      var x1 = 100 + 80 * Math.sin(a * Math.PI / 180), y1 = 100 - 80 * Math.cos(a * Math.PI / 180);
      var x2 = 100 + r1 * Math.sin(a * Math.PI / 180), y2 = 100 - r1 * Math.cos(a * Math.PI / 180);
      s += '<line x1="' + x1.toFixed(1) + '" y1="' + y1.toFixed(1) + '" x2="' + x2.toFixed(1) + '" y2="' + y2.toFixed(1) + '" stroke="var(--faint)" stroke-width="' + (big ? 1.6 : .8) + '"/>';
    }
    [['N', 0], ['E', 90], ['S', 180], ['W', 270]].forEach(function (c) {
      var x = 100 + 58 * Math.sin(c[1] * Math.PI / 180), y = 100 - 58 * Math.cos(c[1] * Math.PI / 180) + 4.5;
      s += '<text x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" text-anchor="middle" font-size="13" font-weight="' + (c[0] === 'N' ? 800 : 600) + '" fill="' + (c[0] === 'N' ? 'var(--red)' : 'var(--muted)') + '">' + c[0] + '</text>';
    });
    if (num(opts.heading)) {
      s += '<g transform="rotate(' + opts.heading + ' 100 100)"><path d="M100 22 L106 40 L94 40 Z" fill="var(--faint)"/></g>';
    }
    if (num(dir)) {
      /* arrow sits on the wind-from side and its head points outward, into the wind */
      s += '<g transform="rotate(' + dir + ' 100 100)">' +
        '<path d="M100 18 L91 38 L97 38 L97 66 L103 66 L103 38 L109 38 Z" fill="var(--teal)"/>' +
        '</g>';
    }
    if (num(opts.apparentFrom)) {
      s += '<g transform="rotate(' + opts.apparentFrom + ' 100 100)"><path d="M100 36 L107 50 L93 50 Z" fill="var(--sky)" opacity=".9"/></g>';
    }
    s += '<circle cx="100" cy="100" r="30" fill="var(--card-solid)" stroke="var(--stroke)"/>';
    if (opts.center !== undefined) {
      s += '<text x="100" y="100" text-anchor="middle" font-size="19" font-weight="750" fill="var(--ink)">' + opts.center + '</text>';
      if (opts.centersub) s += '<text x="100" y="115" text-anchor="middle" font-size="10" fill="var(--muted)">' + esc(opts.centersub) + '</text>';
    }
    s += '</svg>';
    return s;
  }

  function spark(series, unit, digits, label, rng) {
    if (!series || !series.length) return '';
    var vals = series.map(function (p) { return p[1]; }).filter(function (v) { return v !== null; });
    if (vals.length < 2) return '';
    var W = 320, Hh = 64, pad = 4, id = 'sg' + (++uid);
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
    if (rng) { mn = rng[0]; mx = rng[1]; }   // Dec 16 9:30 AM: fridgeChart passes its own range (widened by the expected line) so the line uses the same scale as the ticks and markers
    if (mx - mn < 1e-9) { mx += 0.5; mn -= 0.5; }
    var n = series.length, segs = [], cur = [];
    series.forEach(function (p, i) {
      if (p[1] === null) { if (cur.length) segs.push(cur); cur = []; return; }
      var x = pad + (W - 2 * pad) * i / (n - 1);
      var y = Hh - pad - (Hh - 2 * pad) * (p[1] - mn) / (mx - mn);
      cur.push([x, y]);
    });
    if (cur.length) segs.push(cur);
    var out = '<svg class="spark" viewBox="0 0 ' + W + ' ' + Hh + '" preserveAspectRatio="none"><defs><linearGradient id="' + id + '" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--teal)" stop-opacity=".38"/><stop offset="1" stop-color="var(--teal)" stop-opacity="0"/></linearGradient></defs>';
    [0.25, 0.5, 0.75].forEach(function (g) { var y = pad + (Hh - 2 * pad) * g; out += '<line x1="0" x2="' + W + '" y1="' + y + '" y2="' + y + '" stroke="var(--stroke)" stroke-width="1"/>'; });
    segs.forEach(function (sg) {
      if (sg.length < 2) return;
      var line = sg.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ');
      var area = 'M' + sg[0][0].toFixed(1) + ',' + (Hh - pad) + ' L' + line.replace(/ /g, ' L') + ' L' + sg[sg.length - 1][0].toFixed(1) + ',' + (Hh - pad) + ' Z';
      out += '<path d="' + area + '" fill="url(#' + id + ')"/>';
      out += '<polyline fill="none" stroke="var(--teal)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" points="' + line + '" vector-effect="non-scaling-stroke"/>';
    });
    var lastSeg = segs[segs.length - 1];
    if (lastSeg && lastSeg.length) { var lp = lastSeg[lastSeg.length - 1]; out += '<circle cx="' + lp[0].toFixed(1) + '" cy="' + lp[1].toFixed(1) + '" r="3.2" fill="var(--teal)"/>'; }
    out += '</svg><div class="sparkcap"><span>' + esc(label) + ', last 24 h</span><span>low ' + mn.toFixed(digits) + ' ' + unit + ' · high ' + mx.toFixed(digits) + ' ' + unit + '</span></div>';
    return out;
  }

  function swingBar(dist, p99, radius) {
    if (!num(dist)) return '';
    var top = Math.max(num(radius) ? radius : 0, num(p99) ? p99 : 0, dist) * 1.08;
    if (!top) return '';
    var pct = function (x) { return Math.max(0, Math.min(100, 100 * x / top)); };
    var s = '<div class="swing"><div class="bar"><div class="fill" style="width:' + pct(dist).toFixed(1) + '%"></div>';
    if (num(p99)) s += '<div class="mark" style="left:' + pct(p99).toFixed(1) + '%" title="98th percentile, last 24 h"></div>';
    s += '</div><div class="scale"><span>0 ft</span>' + (num(p99) ? '<span>marker: 98%, ' + Math.round(p99) + ' ft</span>' : '') + '<span>' + Math.round(top) + ' ft</span></div></div>';
    return s;
  }

  /* ---------- pieces ---------- */
  function socHero(d, link) {
    // Home "Electrical" card: left column the four Power-tab top-row metrics, right column a compact Solar synopsis.
    var soc = d.soc || {}, a = d.current || {}, v = d.voltage || {}, s = d.solar || {};
    var td = PWR && PWR.solar && PWR.solar.today;
    function kv(k, val) { return '<div class="kv"><span class="k">' + k + '</span><span class="v">' + val + '</span></div>'; }
    var solar = '<div class="elesolar"><div class="elehd">Solar</div>' +
      kv('Now', (num(s.value) && !s.stale ? Math.round(s.value) : '--') + ' W') +
      kv('Current', (PWR && num(PWR.solar_current) ? Number(PWR.solar_current).toFixed(1) : '--') + ' A') +
      kv('Today', (td && num(td.total_kwh) ? Number(td.total_kwh).toFixed(2) : '--') + ' kWh') +
      (PWR && num(PWR.panel_voltage) ? kv('Panel', Number(PWR.panel_voltage).toFixed(1) + ' V') : '') + '</div>';
    var body = '<div class="elecols"><div class="pwhead pwcompact elestack">' + powerTopTiles(d).replace('<h2>House current</h2>', '<h2>Current</h2>').replace('<h2>House power</h2>', '<h2>Power</h2>') + '</div>' + solar + '</div>' +  /* Home Electrical labels CURRENT / POWER */
      asof([['Charge', soc], ['Current', a], ['Voltage', v], ['Solar', s]]);
    return card('Electrical', I.battery, body, link, 'homebatt');
  }
  /* anchor light commanded state from /api/anchor-light (read-only relay files). */
  var ALIGHT = null;
  function loadAnchorLight() {
    fetch('/api/anchor-light', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { ALIGHT = j; if (DATA) render(DATA); }).catch(function () {});
  }
  function anchorLightLine() {
    var a = ALIGHT;
    if (!a || !a.available || !a.state) return '<div class="alight"><span class="pill">Anchor light: --</span></div>';
    var on = a.state === 'ON';
    var txt = 'Anchor light: ' + (on ? 'On' : 'Off') + ' (auto, sunset–sunrise)';
    var nx = a.next_change_txt ? 'Next: ' + (on ? 'off' : 'on') + ' at ' + (a.next_change_day && a.next_change_day !== 'today' ? a.next_change_day + ' ' : '') + a.next_change_txt : '';
    var h = '<div class="alight"><span class="pill' + (on ? ' ok' : '') + '">' + esc(txt) + '</span>' + (nx ? '<span class="note alightnext">' + esc(nx) + '</span>' : '') + '</div>';
    (a.warnings || []).forEach(function (w) { h += '<div class="note alightwarn">' + esc(w) + '</div>'; });
    return h;
  }
  function holdingPill(an) {
    if (!num(an.value)) return '<span class="pill">Anchor distance unavailable</span>';
    var sw = swingStats();
    var lim = sw ? sw.p98_ft : null;
    if (!num(lim)) return '';
    return an.value <= lim ? '<span class="pill ok">Within 98% swing since anchored</span>' : '<span class="pill warn">Beyond 98% swing since anchored</span>';
  }
  function anchorCard(d, link, big) {
    var an = d.anchor || {}, dp = d.depth_under_keel || {}, dw = d.depth_water || {};
    // AT-219: Home anchor card values as large as the Refrigeration values,
    // value + unit + small label beside it, bottom-aligned, in three columns across the card.
    // Scope uses the same rode and depth as the Anchor tab (anchorReadout).
    var swd = (dw && num(dw.value) && !dw.stale) ? Number(dw.value) : ((dp && num(dp.value) && !dp.stale) ? Number(dp.value) + 4.5 : null);
    var rodeInfo = typeof scopeRode === 'function' ? scopeRode(swd) : { ft: null, approx: false };
    var scope = (num(rodeInfo.ft) && swd !== null && swd + 4 > 0) ? ((rodeInfo.approx ? '~' : '') + (Number(rodeInfo.ft) / (swd + 4)).toFixed(1) + '<span class="u">:1</span>') : '—';
    // show estimated rode, then scope.
    var rode = num(rodeInfo.ft) ? ((rodeInfo.approx ? '~' : '') + Math.round(Number(rodeInfo.ft)) + '<span class="u">ft</span>') : '—';
    var body = '<div class="anchbig anch4">' +
      '<div class="abcol"><div class="abrow"><div class="val md">' + V(an.value, 0, 'ft') + '</div><div class="lab">From anchor</div></div>' +
      '<div class="note">' + (num(an.bearing_deg) ? 'bearing ' + an.bearing_deg + '° T (' + esc(an.bearing_compass) + ')' : '') + '</div></div>' +
      '<div class="abcol"><div class="abrow"><div class="val md">' + V(dp.value, 1, 'ft') + '</div><div class="lab">Under keel</div></div>' +
      '<div class="note">' + (num(dw.value) ? f(dw.value, 1) + ' ft of water' : '') + '</div></div>' +
      '<div class="abcol"><div class="abrow"><div class="val md">' + rode + '</div><div class="lab">Rode</div></div></div>' +
      '<div class="abcol"><div class="abrow"><div class="val md">' + scope + '</div><div class="lab">Scope</div></div></div></div>' +
      '<div style="margin-top:8px">' + holdingPill(an) + '</div>' +
      asof([['Distance', an], ['Depth', dp]]);
    if (link && !big) body += anchorWarn(d);
    if (link && !big) body += anchorLightLine();
    return card('Anchor', I.anchor, body, link);
  }
  function windCard(d, link, withApparent) {
    var w = d.wind || {}, aw = d.apparent_wind || {}, nav = d.nav || {};
    var appFrom = null;
    if (withApparent && num(nav.heading_deg) && num(aw.angle_deg)) appFrom = (nav.heading_deg + (aw.side === 'port' ? -aw.angle_deg : aw.angle_deg) + 360) % 360;
    var body = '<div style="display:grid;grid-template-columns:minmax(0,1fr) 140px;gap:8px;align-items:center"><div>' +
      '<div class="lab">Speed</div><div class="val">' + V(w.value, 1, 'kn') + '</div>' +
      '<div class="note">' + (num(w.dir_deg) ? 'from ' + w.dir_deg + '° T (' + esc(w.dir_compass) + ')' : '') + '</div>' +
      '<div style="margin-top:8px"><div class="lab">Gust</div><div class="val md">' + V(w.gust_kn, 1, 'kn') + '</div></div>' +
      (withApparent ? '<div style="margin-top:8px"><div class="lab">Apparent</div><div class="val sm">' + V(aw.value, 1, 'kn') + '</div><div class="note">' + (num(aw.angle_deg) ? aw.angle_deg + '° on the ' + esc(aw.side) : '') + '</div></div>' : '') +
      '</div><div>' + compass(w.dir_deg, { center: num(w.dir_deg) ? w.dir_deg + '°' : '--', centersub: w.dir_compass || '', heading: withApparent ? nav.heading_deg : null, apparentFrom: appFrom }) + '</div></div>' +
      asof([['Wind', w]]);
    return card('Wind', I.wind, body, link);
  }
  function tempCell(lab, o, size, warn) {
    return '<div><div class="lab">' + lab + '</div><div class="val ' + (size || 'md') + '">' + V(o.value, 1, '°F') + '</div>' + (warn || '') + '</div>';
  }
  function fridgeSmall(d, link, big, badge) {
    var fr = d.fridge || {}, fz = d.freezer || {}, ch = d.chest || {};
    var hw = !!link && !big;   // Home card only: warnings sit under their own device
    var body = '<div class="grid g3 temps3">' + tempCell('Fridge', fr, big ? '' : 'md', hw ? equipWarn('fridge', d) : '') + tempCell('Freezer', fz, big ? '' : 'md', hw ? equipWarn('freezer', d) : '') +
      tempCell('Chest freezer', ch, big ? '' : 'md', hw ? equipWarn('chest', d) : '') + '</div>' +
      asof([['Fridge', fr], ['Freezer', fz], ['Chest', ch]]);
    if (badge) {
      var c = card('Refrigeration', I.fridge, body, link, 'frbadge');
      return c.replace('<span class="go">›</span></div>', '</div>').replace('</h2></div>', '</h2>' + badge + '</div>');
    }
    return card('Refrigeration', I.fridge, body, link);
  }
  function waterSmall(d, link) {
    var wa = d.fresh_water || {}, fu = d.fuel || {};
    // Home water tile split into Water and Fuel sections, same style.
    function sect(label, pct, gal) {
      // gallons sit on the value line, right of the %, bottom-aligned; the label line keeps just Water / Fuel.
      return '<div class="gauge-sm wfsplit-s">' + smallRing(num(pct) ? pct / 100 : 0) + '<div><div class="lab wflab"><span>' + label + '</span></div>' +
        '<div class="wfvalrow"><div class="val md">' +
        (num(pct) ? pct + '<span class="u">%</span>' : '--') + '</div>' +
        (num(gal) ? '<span class="wfgal">' + f(gal, 1) + ' gal</span>' : '') + '</div></div></div>';
    }
    var body = '<div class="wfsplit">' + sect('Water', wa.pct, wa.value) + sect('Fuel', num(fu.value) ? Number(fu.value).toFixed(1) : fu.value, fuelGal(fu)) + '</div>' +
      asof([['Fresh water', wa], ['Fuel', fu]]);
    return card('Water and fuel', I.drop, body, link);
  }
  /* attention chip at the top of Home, tappable for past alerts. */
  function attentionTap(html) {
    return '<button type="button" class="attnbtn" id="attnbtn" aria-haspopup="dialog">' + html + '<span class="attngo" aria-hidden="true">\u203a</span></button>';
  }
  function attention(d) {
    var items = [];
    var names = { soc: 'Charge', voltage: 'Voltage', current: 'Current', solar: 'Solar', inverter: 'Inverter', generator: 'Generator', wind: 'Wind',
      baro: 'Barometer', depth: 'Depth', anchor: 'Anchor', fridge: 'Fridge', freezer: 'Freezer', chest: 'Chest freezer', outside: 'Outside air',
      sea: 'Sea', fresh_water: 'Fresh water', fuel: 'Fuel', watermaker: 'Watermaker' };
    var stale = [];
    Object.keys(names).forEach(function (k) { var o = d[k]; if (o && (o.stale || o.value === null || o.value === undefined)) stale.push(names[k]); });
    var sb = d.start_batteries || {};
    ['port', 'stbd', 'generator'].forEach(function (k) { if (sb[k] && sb[k].stale) stale.push('Start batteries'); });
    if (stale.length) items.push('<span>' + esc(stale.filter(function (x, i, a) { return a.indexOf(x) === i; }).join(', ')) + ': data is stale or unavailable</span>');
    var fr = d.fridge || {};
    var lims = (typeof alertLimits === 'function') ? alertLimits() : { fridge: 55, freezer: 42, chest: 25 };
    if (num(fr.value) && fr.value >= lims.fridge) items.push('<span class="bad">Fridge ' + f(fr.value, 1) + '°F, at or above its ' + lims.fridge + '°F limit</span>');
    var fz = d.freezer || {};
    if (num(fz.value) && fz.value >= lims.freezer) items.push('<span class="bad">Freezer ' + f(fz.value, 1) + '°F, at or above its ' + lims.freezer + '°F limit</span>');
    var ch = d.chest || {};
    if (num(ch.value) && ch.value >= lims.chest) items.push('<span class="bad">Chest freezer ' + f(ch.value, 1) + '°F, at or above its ' + lims.chest + '°F limit</span>');
    var an = d.anchor || {};
    var swa = swingStats();
    var lim = swa ? swa.p98_ft : null;
    if (num(an.value) && num(lim) && an.value > lim) items.push('<span>Anchor distance ' + Math.round(an.value) + ' ft, beyond the 98% swing distance of ' + Math.round(lim) + ' ft (since anchored)</span>');
    // equipment warnings move next to their equipment; the attention row keeps only data-status items.
    items = items.filter(function (x) { return x.indexOf(' limit</span>') === -1 && x.indexOf('Anchor distance ') === -1; });
    if (!items.length) return '<div class="attn calm"><span>No attention items</span></div>';
    return '<div class="attn">' + items.join('') + '</div>';
  }
  function equipWarn(kind, d) {
    var o = d[kind] || {}, lims = (typeof alertLimits === 'function') ? alertLimits() : { fridge: 55, freezer: 42, chest: 25 }, lim = lims[kind];
    var nm = { fridge: 'Fridge', freezer: 'Freezer', chest: 'Chest freezer' }[kind];
    if (num(o.value) && o.value >= lim) return '<div class="attn eqwarn"><span class="bad">' + nm + ' ' + f(o.value, 1) + '°F, at or above its ' + lim + '°F limit</span></div>';
    return '';
  }
  function anchorWarn(d) {
    var an = d.anchor || {}, swa = swingStats(), lim = swa ? swa.p98_ft : null;
    if (num(an.value) && num(lim) && an.value > lim) return '<div class="attn eqwarn"><span>Anchor distance ' + Math.round(an.value) + ' ft, beyond the 98% swing distance of ' + Math.round(lim) + ' ft (since anchored)</span></div>';
    return '';
  }
//# sourceURL=/js/core.js
