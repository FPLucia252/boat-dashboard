/* Boat dashboard app - js/polars.js: Polars tab.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Polars tab (the owner approved, Dec 21, 2026): read-only, /api/polars ----------
     Plot (default) | Table toggle, wind-speed chips, points-of-sail coverage, Selected cell inspector. */
  var POL = null, POL_T = 0, POL_BUSY = false, POL_RS = 0;
  function polGet(k, d) { try { var v = localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } }
  function polSet(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
  var POL_VIEW = polGet('boat.polarsView', 'plot') === 'table' ? 'table' : 'plot';
  var POL_TMODE = polGet('boat.polarsTableMode', 'boat'); if (['boat', 'base', 'delta'].indexOf(POL_TMODE) < 0) POL_TMODE = 'boat';
  var POL_ALL = [6, 8, 10, 12, 14, 16, 18, 20];
  var POL_TWS = (function () { try { var a = JSON.parse(polGet('boat.polarsTws', '[8,12,16]')); a = a.filter(function (x) { return POL_ALL.indexOf(x) >= 0; }); return a.length ? a : [8, 12, 16]; } catch (e) { return [8, 12, 16]; } })();
  var POL_SEL = { twa: 90, tws: 12 };
  function polWide() { return window.matchMedia ? window.matchMedia('(min-width: 760px)').matches : (window.innerWidth >= 760); }
  function polCol(s) { return 'var(--pt' + s + ')'; }
  function polFetch(force) {
    if (POL_BUSY) return;
    if (!force && POL && Date.now() - POL_T < 15000) { polRender(); return; }
    POL_BUSY = true;
    if (!POL) polRender();
    fetch('/api/polars', { cache: 'no-store' }).then(function (r) { return r.json(); })
      .then(function (j) { POL = j; POL_T = Date.now(); }).catch(function () {})
      .then(function () { POL_BUSY = false; if (currentPage() === 'polars') polRender(); });
  }
  function polCell(a, s) {
    if (!POL || !POL.cells) return null;
    for (var i = 0; i < POL.cells.length; i++) { var c = POL.cells[i]; if (c.twa === a && c.tws === s) return c; }
    return null;
  }
  function polF(v, n) { return num(v) ? Number(v).toFixed(n === undefined ? 1 : n) : '\u2014'; }
  function polSegPlace() {
    var pt = document.querySelector('#page-polars .ptitle');
    if (!pt) return;
    var sg = pt.querySelector('.polseg');
    if (!sg) {
      pt.insertAdjacentHTML('beforeend', '<span class="seg polseg" role="tablist" aria-label="Polar view"><button type="button" data-polview="plot">Plot</button><button type="button" data-polview="table">Table</button></span>');
      sg = pt.querySelector('.polseg');
    }
    Array.prototype.forEach.call(sg.querySelectorAll('button'), function (b) { b.classList.toggle('sel', b.dataset.polview === POL_VIEW); b.setAttribute('aria-selected', b.dataset.polview === POL_VIEW ? 'true' : 'false'); });
  }
  function polStatusPill() {
    var L = (POL && POL.live) || {};
    if (L.sailing) return '<span class="pill ok">Sailing' + (num(L.pct_of_polar) ? ' \u00b7 ' + L.pct_of_polar + '%' : '') + '</span>';
    if (L.motoring) return '<span class="pill">Motoring</span>';
    if (L.mode === 'underway') return '<span class="pill">Underway</span>';
    return '<span class="pill">' + (L.mode === 'dock' ? 'At the dock' : 'At anchor') + '</span>';
  }
  function polSub() {
    var c = POL.coverage || {};
    return '<div class="polsub">Recorded: ' + (num(c.sail_minutes) ? Number(c.sail_minutes).toLocaleString('en-US') : '--') + ' sail-only min (' + polF(c.sail_hours) + ' h)' + (c.span ? ', ' + esc(c.span) : '') +
      ' \u00b7 <b>' + c.solid + ' solid</b> \u00b7 ' + c.thin + ' thin \u00b7 ' + c.empty + ' empty of ' + c.total + ' cells' + polAdjNote() + '</div>';
  }
  function polAdjNote() {
    var a = POL && POL.recorded_adjustment;
    return a ? ' \u00b7 <i class="poladj">Nov 8\u201319 STW adjusted for Nov 19 recalibration</i>' : '';
  }
  function polLegend(wide) {
    var k = 'stroke:var(--ink)';
    return '<div class="polleg">' +
      '<span><svg viewBox="0 0 22 10"><line x1="0" y1="5" x2="22" y2="5" style="' + k + '" stroke-width="2"/></svg>BOAT DASHBOARD recorded</span>' +
      '<span><svg viewBox="0 0 22 10"><line x1="0" y1="5" x2="22" y2="5" style="' + k + '" stroke-width="1.4" stroke-dasharray="5 3"/></svg>Baseline (88%)</span>' +
      (wide ? '<span><svg viewBox="0 0 22 10"><line x1="0" y1="5" x2="22" y2="5" style="' + k + '" stroke-width="1.2" stroke-dasharray="1.5 2.5"/></svg>Factory (100%)</span>' : '') +
      '<span><svg viewBox="0 0 10 10" style="width:10px"><circle cx="5" cy="5" r="3.4" style="fill:var(--ink)"/></svg>Solid \u226515 min</span>' +
      '<span><svg viewBox="0 0 10 10" style="width:10px"><circle cx="5" cy="5" r="3.2" style="fill:var(--card-solid);' + k + '" stroke-width="1.5"/></svg>Thin 5\u201314 min</span>' +
      '<span><svg viewBox="0 0 10 10" style="width:10px"><path d="M5 1.2 8.8 5 5 8.8 1.2 5Z" style="fill:var(--card-solid);' + k + '" stroke-width="1.3"/></svg>Best VMG</span></div>';
  }
  function polSvg(W, list, o) {
    o = o || {};
    var P = POL, mini = !!o.mini, L = P.live || {};
    var vmax = 0;
    list.forEach(function (s) {
      var cv = (P.curves || {})[String(s)] || {};
      (cv.b88 || []).forEach(function (p) { vmax = Math.max(vmax, p[1]); });
      if (o.show100) (cv.b100 || []).forEach(function (p) { vmax = Math.max(vmax, p[1]); });
      P.rows.forEach(function (a) { var c = polCell(a, s); if (c && num(c.med)) vmax = Math.max(vmax, c.med); });
    });
    var liveOn = !mini && L.sailing && num(L.twa_deg) && num(L.stw_kn);
    if (liveOn) vmax = Math.max(vmax, L.stw_kn);
    var rmax = Math.max(6, Math.ceil((vmax + 0.3) / 2) * 2), step = rmax > 12 ? 4 : 2;
    var fs = mini ? 9 : 10.5;
    var KX = mini ? 1.2 : 1.08, R = Math.max(40, (W - (mini ? 30 : 44)) / KX);
    if (o.hmax) R = Math.min(R, (o.hmax - (mini ? 40 : 56)) / 2);
    var top = mini ? 20 : 30, H = Math.round(2 * R + (mini ? 40 : 56)), cy = R + top;
    var cx = (mini ? 18 : 24) + Math.max(0, (W - (mini ? 30 : 44) - KX * R) / 2);
    function xy(a, v) { var r = R * v / rmax, t = a * Math.PI / 180; return [cx + r * Math.sin(t), cy - r * Math.cos(t)]; }
    function pts(arr) { return arr.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' '); }
    var g = ['<svg width="' + Math.round(W) + '" height="' + H + '" viewBox="0 0 ' + Math.round(W) + ' ' + H + '" role="img" aria-label="Polar plot">'];
    var wt = (P.coverage || {}).wedge_to_twa;
    if (wt) {
      var wp = [[cx, cy]]; for (var a = 0; a <= wt; a += 5) wp.push(xy(a, rmax)); wp.push(xy(wt, rmax));
      g.push('<polygon points="' + pts(wp) + '" style="fill:var(--polwedge)"/>');
      if (!mini) {
        var tp = xy(wt / 2 + 1, rmax * 0.64);
        g.push('<text x="' + tp[0].toFixed(0) + '" y="' + tp[1].toFixed(0) + '" font-size="11" font-weight="700" text-anchor="middle" style="fill:var(--polwtext)">No data</text><text x="' + tp[0].toFixed(0) + '" y="' + (tp[1] + 13).toFixed(0) + '" font-size="11" font-weight="700" text-anchor="middle" style="fill:var(--polwtext)">under ' + wt + '\u00b0</text>');
      }
    }
    for (var v = step; v <= rmax; v += step) {
      var r = R * v / rmax;
      g.push('<path d="M' + cx.toFixed(1) + ',' + (cy - r).toFixed(1) + ' A' + r.toFixed(1) + ',' + r.toFixed(1) + ' 0 0 1 ' + cx.toFixed(1) + ',' + (cy + r).toFixed(1) + '" fill="none" style="stroke:var(--polgrid)" stroke-width="1"/>');
      g.push('<text x="' + (cx - 5).toFixed(0) + '" y="' + (cy - r + 4).toFixed(0) + '" font-size="' + (fs - .5) + '" text-anchor="end" style="fill:var(--faint)">' + v + '</text>');
    }
    if (!mini) g.push('<text x="' + (cx - 5).toFixed(0) + '" y="' + (cy - R - 12).toFixed(0) + '" font-size="10" text-anchor="end" style="fill:var(--faint)">kt</text>');
    for (var sa = 30; sa < 180; sa += 30) {
      var e1 = xy(sa, rmax), lb = xy(sa, rmax * (mini ? 1.14 : 1.07));
      g.push('<line x1="' + cx.toFixed(1) + '" y1="' + cy.toFixed(1) + '" x2="' + e1[0].toFixed(1) + '" y2="' + e1[1].toFixed(1) + '" style="stroke:var(--polgrid2)" stroke-width="1"/>');
      g.push('<text x="' + lb[0].toFixed(0) + '" y="' + (lb[1] + 4).toFixed(0) + '" font-size="' + fs + '" text-anchor="middle" style="fill:var(--muted)">' + sa + '\u00b0</text>');
    }
    g.push('<line x1="' + cx.toFixed(1) + '" y1="' + (cy - R).toFixed(1) + '" x2="' + cx.toFixed(1) + '" y2="' + (cy + R).toFixed(1) + '" style="stroke:var(--polaxis)" stroke-width="1"/>');
    g.push('<text x="' + (cx + 6).toFixed(0) + '" y="' + (cy + R + (mini ? 14 : 18)).toFixed(0) + '" font-size="' + fs + '" style="fill:var(--muted)">180\u00b0</text>');
    g.push('<text x="' + (cx + 6).toFixed(0) + '" y="' + (cy - R - (mini ? 8 : 14)).toFixed(0) + '" font-size="' + fs + '" style="fill:var(--muted)">' + (mini ? '0\u00b0 \u00b7 wind \u2193' : '0\u00b0 \u00b7 true wind \u2193') + '</text>');
    list.slice().sort(function (a, b) { return a - b; }).forEach(function (s) {
      var col = polCol(s), cv = (P.curves || {})[String(s)] || {};
      if (o.show100 && cv.b100 && cv.b100.length > 1) g.push('<polyline points="' + pts(cv.b100.map(function (p) { return xy(p[0], p[1]); })) + '" fill="none" style="stroke:' + col + '" stroke-width="1.1" stroke-dasharray="1.5 3" opacity=".8"/>');
      if (cv.b88 && cv.b88.length > 1) g.push('<polyline points="' + pts(cv.b88.map(function (p) { return xy(p[0], p[1]); })) + '" fill="none" style="stroke:' + col + '" stroke-width="1.4" stroke-dasharray="6 4" opacity=".9"/>');
      var seg = [], dots = [];
      P.rows.forEach(function (a) {
        var c = polCell(a, s);
        if (c && num(c.med)) { var q = xy(a, c.med); seg.push(q); dots.push([q, c]); }
        else { if (seg.length > 1) g.push('<polyline points="' + pts(seg) + '" fill="none" style="stroke:' + col + '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'); seg = []; }
      });
      if (seg.length > 1) g.push('<polyline points="' + pts(seg) + '" fill="none" style="stroke:' + col + '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>');
      dots.forEach(function (d) {
        var q = d[0], c = d[1], rr = mini ? 2.8 : 3.4;
        var tt = '<title>' + s + ' kt \u00b7 ' + c.twa + '\u00b0: ' + polF(c.med) + ' kt (' + c.min + ' min)</title>';
        if (c.min >= 15) g.push('<circle cx="' + q[0].toFixed(1) + '" cy="' + q[1].toFixed(1) + '" r="' + rr + '" style="fill:' + col + '">' + tt + '</circle>');
        else g.push('<circle cx="' + q[0].toFixed(1) + '" cy="' + q[1].toFixed(1) + '" r="' + (rr - .2) + '" style="fill:var(--card-solid);stroke:' + col + '" stroke-width="1.5">' + tt + '</circle>');
      });
      if (o.sel && o.sel.tws === s) {
        var sc = polCell(o.sel.twa, s), sv = sc ? (num(sc.med) ? sc.med : sc.b88) : null;
        if (num(sv)) { var sq = xy(o.sel.twa, sv); g.push('<circle cx="' + sq[0].toFixed(1) + '" cy="' + sq[1].toFixed(1) + '" r="6.5" fill="none" style="stroke:var(--ink)" stroke-width="1.4"/>'); }
      }
      if (!mini) {
        var vm = (P.vmg || {})[String(s)] || {};
        ['up', 'down'].forEach(function (k) {
          var t = vm[k]; if (!t) return;
          var q = xy(t.twa, t.stw);
          g.push('<path d="M' + (q[0] - 4).toFixed(1) + ',' + q[1].toFixed(1) + ' L' + q[0].toFixed(1) + ',' + (q[1] - 4).toFixed(1) + ' L' + (q[0] + 4).toFixed(1) + ',' + q[1].toFixed(1) + ' L' + q[0].toFixed(1) + ',' + (q[1] + 4).toFixed(1) + 'Z" style="fill:var(--card-solid);stroke:' + col + '" stroke-width="1.3"><title>Best ' + (k === 'up' ? 'upwind' : 'downwind') + ' VMG at ' + s + ' kt: ' + t.twa + '\u00b0 @ ' + polF(t.stw) + ' kt</title></path>');
        });
      }
    });
    if (liveOn) {
      var lq = xy(Math.min(180, Math.max(0, L.twa_deg)), L.stw_kn);
      g.push('<circle cx="' + lq[0].toFixed(1) + '" cy="' + lq[1].toFixed(1) + '" r="7" style="fill:var(--red)" opacity=".22"/><circle cx="' + lq[0].toFixed(1) + '" cy="' + lq[1].toFixed(1) + '" r="3.6" style="fill:var(--red)"><title>Now: ' + L.twa_deg + '\u00b0 \u00b7 ' + polF(L.stw_kn) + ' kt</title></circle>');
    }
    g.push('</svg>');
    return g.join('');
  }
  function polPosCard() {
    var c = POL.coverage || {}, ov = POL.overall || {}, tot = c.total || 1;
    var rows = (POL.points_of_sail || []).map(function (p) {
      var pill = p.status === 'solid' ? '<span class="pill ok polpill">Solid</span>' : (p.status === 'thin' ? '<span class="pill polpill">Thin</span>' : '<span class="pill warn polpill">Need data</span>');
      var rt = num(p.ratio88) ? '<b>' + Number(p.ratio88).toFixed(2) + '\u00d7</b> baseline \u00b7 ' + p.minutes + ' min' : 'no data yet';
      return '<div class="polrow"><span class="nm"><b>' + esc(p.name) + '</b><span>' + esc(p.range) + '</span></span><span class="rt">' + rt + '</span>' + pill + '</div>';
    }).join('');
    var bar = '<div class="polcov"><span>Polar coverage</span><span class="pill polpill ' + (c.filled_pct >= 70 ? 'ok' : 'warn') + '">' + c.filled_pct + '% filled</span></div>' +
      '<div class="polbar"><i style="width:' + (100 * c.solid / tot).toFixed(1) + '%;background:var(--teal)"></i><i style="width:' + (100 * c.thin / tot).toFixed(1) + '%;background:color-mix(in srgb, var(--teal) 40%, transparent)"></i></div>' +
      '<div class="polnote" style="margin-top:0">' + c.solid + ' solid \u00b7 ' + c.thin + ' thin \u00b7 ' + c.empty + ' empty of ' + c.total + ' cells (TWA 40\u2013180\u00b0 \u00d7 TWS 6\u201320 kt)</div>';
    var foot = num(ov.ratio88) ? '<div class="polnote">Overall BOAT DASHBOARD sails at <b>' + Number(ov.ratio88).toFixed(2) + '\u00d7 the 88% baseline</b>' + (num(ov.ratio100) ? ' (\u2248' + Number(ov.ratio100).toFixed(2) + '\u00d7 factory)' : '') + '.</div>' : '';
    return card('BOAT DASHBOARD vs baseline by point of sail', I.nav, bar + '<div class="polrows">' + rows + '</div>' + foot, null, 'polpos');
  }
  function polNextCard() {
    var gaps = (POL.gaps || []).map(function (gp) {
      var cls = gp.status === 'No data' ? 'warn' : '';
      return '<div class="polrow"><span class="nm"><b>' + esc(gp.title) + '</b><div class="polnm2">' + esc(gp.detail) + '</div></span><span class="pill polpill ' + cls + '">' + esc(gp.status) + '</span></div>';
    }).join('');
    return card('Next time you sail', I.wind, '<div class="poltip">' + esc(POL.next_tip || '') + '</div>' + (gaps ? '<div class="polrows" style="margin-top:6px">' + gaps + '</div>' : ''), null, 'polnext');
  }
  function polTargetsCard() {
    var list = POL_TWS.slice().sort(function (a, b) { return a - b; });
    var rows = list.map(function (s) {
      var v = (POL.vmg || {})[String(s)] || {}, up = v.up, dn = v.down, bm = v.beam || {}, rn = v.run || {};
      return '<tr><td><b style="color:' + polCol(s) + '">' + s + ' kt</b></td>' +
        '<td>' + (up ? up.twa + '\u00b0 \u00b7 ' + polF(up.stw) : '\u2014') + '</td>' +
        '<td>' + polF(bm.boat) + ' <span class="mu">/ ' + polF(bm.b88) + '</span></td>' +
        '<td>' + polF(rn.boat) + ' <span class="mu">/ ' + polF(rn.b88) + '</span></td>' +
        '<td>' + (dn ? dn.twa + '\u00b0 \u00b7 ' + polF(dn.stw) : '\u2014') + '</td></tr>';
    }).join('');
    return card('Targets', I.gauge, '<div class="poltgt"><table><thead><tr><th>TWS</th><th>Upwind VMG</th><th>Beam 90\u00b0</th><th>Run 170\u00b0</th><th>Downwind VMG</th></tr></thead><tbody>' + (rows || '<tr><td colspan="5">Pick a wind speed above.</td></tr>') + '</tbody></table></div>' +
      '', null, 'poltgtcard polwideonly');
  }
  function polLiveNote() {
    var L = POL.live || {};
    if (L.sailing && num(L.stw_kn)) {
      return '<div class="polnote polnow"><b>Now</b> \u00b7 TWS ' + polF(L.tws_kn) + ' kt \u00b7 TWA ' + L.twa_deg + '\u00b0 \u00b7 STW ' + polF(L.stw_kn) + ' kt' +
        (num(L.target_kn) ? ' \u00b7 target ' + polF(L.target_kn) + ' kt (' + L.pct_of_polar + '% of 88% polar)' : '') + '</div>';
    }
    if (L.motoring) return '<div class="polnote">Motoring now</div>';
    return '';
  }
  function polPlotView() {
    var wide = polWide();
    var chips = POL_ALL.map(function (s) {
      var on = POL_TWS.indexOf(s) >= 0;
      return '<button type="button" class="polchip' + (on ? ' on' : '') + '" data-poltws="' + s + '" aria-pressed="' + on + '"' + (on ? ' style="background:' + polCol(s) + '"' : '') + '>' + s + ' kt</button>';
    }).join('');
    var vm = (POL.vmg || {})['12'] || {};
    var vline = (vm.up && vm.down) ? '<div class="polnote">Best VMG at 12 kt (baseline): upwind ' + vm.up.twa + '\u00b0 @ ' + polF(vm.up.stw) + ' kt \u00b7 downwind ' + vm.down.twa + '\u00b0 @ ' + polF(vm.down.stw) + ' kt</div>' : '';
    var main = '<div class="card polmain"><div class="ch"><span class="ic">' + I.nav + '</span><h2>BOAT DASHBOARD polar vs baseline</h2>' + polStatusPill() + '</div>' +
      polSub() + '<div class="polchips" role="group" aria-label="Wind speeds">' + chips + '</div>' +
      '<div id="polplot" class="polplot"></div>' + polLegend(wide) + vline + polLiveNote() + '</div>';
    return '<div class="polgrid">' + main + '<div class="polside">' + polTargetsCard() + polPosCard() + polNextCard() + '</div></div>';
  }
  function polClass(c) {
    if (!c || !num(c.ratio88)) return '';
    var r = c.ratio88;
    return r >= 1.05 ? 'pc-fast' : (r >= 0.97 ? 'pc-on' : (r >= 0.90 ? 'pc-slow' : 'pc-vslow'));
  }
  function polTable() {
    var wide = polWide(), P = POL;
    var h = '<table class="poltab"><thead><tr><th class="tw">TWA</th>' + P.cols.map(function (s) { return '<th>' + s + '</th>'; }).join('') + '</tr></thead><tbody>';
    P.rows.forEach(function (a) {
      h += '<tr><td class="a">' + a + '\u00b0</td>';
      P.cols.forEach(function (s) {
        var c = polCell(a, s) || {}, has = num(c.med), cls = [], body;
        if (POL_TMODE === 'base') {
          body = num(c.b88) ? polF(c.b88) + (wide && num(c.b100) ? '<span class="s">' + polF(c.b100) + '</span>' : '') : '\u00b7';
          if (!num(c.b88)) cls.push('g');
        } else if (POL_TMODE === 'delta') {
          if (has && num(c.ratio88)) { var d = Math.round((c.ratio88 - 1) * 100); body = '<b>' + (d > 0 ? '+' : (d < 0 ? '\u2212' : '')) + Math.abs(d) + '</b>'; cls.push(polClass(c)); }
          else { body = '\u00b7'; cls.push('g'); }
        } else {
          if (has) { body = '<b>' + polF(c.med) + '</b>' + (wide ? '<span class="s">' + (num(c.b88) ? polF(c.b88) : '\u2013') + '</span>' : ''); cls.push(polClass(c)); }
          else { body = num(c.b88) ? polF(c.b88) : '\u00b7'; cls.push('g'); }
        }
        if (has && c.min < 15 && POL_TMODE !== 'base') cls.push('thin');
        if (POL_SEL.twa === a && POL_SEL.tws === s) cls.push('sel');
        h += '<td class="' + cls.join(' ') + '" data-pc="' + a + ',' + s + '" role="button" tabindex="0" aria-label="' + a + ' degrees at ' + s + ' knots">' + body + '</td>';
      });
      h += '</tr>';
    });
    return h + '</tbody></table>';
  }
  function polInspector(mode) {
    var c = polCell(POL_SEL.twa, POL_SEL.tws) || { twa: POL_SEL.twa, tws: POL_SEL.tws, min: 0 };
    var pill = c.min >= 15 ? '<span class="pill ok polpill">Solid</span>' : (c.min >= 5 ? '<span class="pill polpill">Thin</span>' : '<span class="pill warn polpill">Need data</span>');
    var nums = '<div class="polnums"><div><span class="big">' + polF(c.med) + '<span class="u">kt</span></span><small>BOAT DASHBOARD median</small></div>' +
      '<div><span class="mid">' + polF(c.b88) + '</span><small>Baseline 88%</small></div><div><span class="mid fa">' + polF(c.b100) + '</span><small>Factory 100%</small></div></div>';
    var line = '<div class="polnote">' + (c.min || 0) + ' sail-only min' + (num(c.ratio88) ? ' \u00b7 ' + Number(c.ratio88).toFixed(2) + '\u00d7 baseline' : '') + (num(c.p75) ? ' \u00b7 p75 ' + polF(c.p75) + ' kt' : '') +
      (c.min < 5 ? ' \u00b7 sail it for 15+ min to fill this cell' : '') + '</div>';
    var head = '<div class="ch"><span class="ic">' + I.gauge + '</span><h2>Selected \u00b7 ' + c.twa + '\u00b0 @ ' + c.tws + ' kt</h2>' + pill + '</div>';
    if (mode === 'narrow') return '<div class="card polins polnarrowonly">' + head + '<div class="polinsrow"><div>' + nums + line + '</div><div class="polmini" data-mini="1"></div></div></div>';
    return '<div class="card polins polwideonly">' + head + nums + line + '<div class="polminihd">' + c.tws + ' kt curve</div><div class="polmini" data-mini="1"></div></div>';
  }
  function polTableView() {
    var segs = [['boat', 'BOAT DASHBOARD'], ['base', 'Baseline'], ['delta', '\u0394 %']].map(function (m) { return '<button type="button" data-poltm="' + m[0] + '" class="' + (POL_TMODE === m[0] ? 'sel' : '') + '">' + m[1] + '</button>'; }).join('');
    var LEG = '<div class="polleg poltleg"><span><i class="sw pc-fast"></i>\u22655% faster</span><span><i class="sw pc-on"></i>On baseline</span><span><i class="sw pc-slow"></i>3\u201310% slow</span><span><i class="sw pc-vslow"></i>&gt;10% slow</span><span><i class="sw thin"></i>Thin data</span><span><span class="gnum">5.4</span>Grey = baseline only</span></div>';
    var hint = POL_TMODE === 'base' ? '88% planning baseline, kt' + (polWide() ? ' (small: factory 100%)' : '') + '.' : (POL_TMODE === 'delta' ? 'BOAT DASHBOARD vs the 88% baseline, % faster (+) or slower (\u2212).' : 'Bold = BOAT DASHBOARD median STW' + (polWide() ? ', small = 88% baseline' : '') + '.');
    var tcard = '<div class="card poltcard"><div class="ch"><span class="ic">' + I.gauge + '</span><h2>Speed table \u00b7 kt</h2><span class="seg polseg2">' + segs + '</span></div>' + polSub() +
      '<div class="poltwrap">' + polTable() + '</div>' + (POL_TMODE === 'base' ? '' : LEG) + '<div class="polnote">Tap a cell for details</div></div>';
    return '<div class="polgrid">' + '<div class="polcolA">' + polInspector('narrow') + tcard + '</div><div class="polside">' + polInspector('wide') + polPosCard() + polNextCard() + '</div></div>';
  }
  function polDraw() {
    if (!POL || !POL.available) return;
    var wide = polWide();
    var pp = document.getElementById('polplot');
    if (pp && pp.clientWidth) pp.innerHTML = polSvg(pp.clientWidth, POL_TWS, { show100: wide, hmax: wide ? 640 : 560 });
    Array.prototype.forEach.call(document.querySelectorAll('#polarsp .polmini'), function (m) {
      if (!m.offsetParent || !m.clientWidth) return;
      m.innerHTML = polSvg(m.clientWidth, [POL_SEL.tws], { mini: true, sel: POL_SEL, hmax: wide ? 380 : 230 });
    });
  }
  function polRender() {
    var host = document.getElementById('polarsp');
    if (!host) return;
    polSegPlace();
    if (!POL) { host.innerHTML = '<div class="card"><div class="lab">Loading polars\u2026</div></div>'; return; }
    if (!POL.available) { host.innerHTML = '<div class="card"><div class="lab">Polar data is not available right now.</div></div>'; return; }
    host.innerHTML = POL_VIEW === 'table' ? polTableView() : polPlotView();
    polDraw();
  }
  function polSelect(a, s) {
    POL_SEL = { twa: a, tws: s };
    Array.prototype.forEach.call(document.querySelectorAll('#polarsp .poltab td.sel'), function (t) { t.classList.remove('sel'); });
    var td = document.querySelector('#polarsp .poltab td[data-pc="' + a + ',' + s + '"]'); if (td) td.classList.add('sel');
    var n = document.querySelector('#polarsp .polins.polnarrowonly'), w = document.querySelector('#polarsp .polins.polwideonly');
    if (n) n.outerHTML = polInspector('narrow');
    if (w) w.outerHTML = polInspector('wide');
    polDraw();
  }
  document.addEventListener('click', function (e) {
    var t = e.target.closest ? e.target : null; if (!t) return;
    var b = t.closest('[data-polview]');
    if (b) { POL_VIEW = b.dataset.polview === 'table' ? 'table' : 'plot'; polSet('boat.polarsView', POL_VIEW); polRender(); return; }
    b = t.closest('[data-poltws]');
    if (b) {
      var s = +b.dataset.poltws, i = POL_TWS.indexOf(s);
      if (i >= 0) { if (POL_TWS.length > 1) POL_TWS.splice(i, 1); } else POL_TWS.push(s);
      POL_TWS.sort(function (x, y) { return x - y; }); polSet('boat.polarsTws', JSON.stringify(POL_TWS)); polRender(); return;
    }
    b = t.closest('[data-poltm]');
    if (b) { POL_TMODE = b.dataset.poltm; polSet('boat.polarsTableMode', POL_TMODE); polRender(); return; }
    b = t.closest('#polarsp td[data-pc]');
    if (b) { var p = b.dataset.pc.split(','); polSelect(+p[0], +p[1]); }
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    var b = e.target && e.target.closest ? e.target.closest('#polarsp td[data-pc]') : null;
    if (b) { e.preventDefault(); var p = b.dataset.pc.split(','); polSelect(+p[0], +p[1]); }
  });
  window.addEventListener('resize', function () {
    clearTimeout(POL_RS);
    POL_RS = setTimeout(function () { if (currentPage() === 'polars' && POL) polRender(); }, 150);
  });
  setInterval(function () { if (currentPage() === 'polars' && !document.hidden) polFetch(true); }, 30000);
//# sourceURL=/js/polars.js
