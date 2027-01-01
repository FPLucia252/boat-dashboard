/* Boat dashboard app - js/power-detail.js: Detail pages, Power generator card sparklines, generator card, Power history, refrigeration settings dialogs.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- detail pages ---------- */


  /* Generator card sparklines (Option 1, right-side Y-axis scale; the owner, Dec 21, 2026). Read-only data from /api/power run_sparklines. */
  var GSPARK = {};
  function gsClock(ms) {
    try { return new Date(ms).toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' }).replace(/\s?[AP]M$/, ''); } catch (e) { return ''; }
  }
  function gsClockFull(ms) {
    try { return new Date(ms).toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' }); } catch (e) { return ''; }
  }
  function gsF1(v) { return num(v) ? Number(v).toFixed(1) : '--'; }
  function gsTick(v) { return Math.abs(v - Math.round(v)) < 0.05 ? String(Math.round(v)) : Number(v).toFixed(1); }
  function gsScale(vals, minSpan, stepPref) {
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
    if (mx - mn < minSpan) { var c = (mn + mx) / 2; mn = c - minSpan / 2; mx = c + minSpan / 2; }
    else { var pad = (mx - mn) * 0.08; mn -= pad; mx += pad; }
    var step = stepPref || ((mx - mn) <= 6 ? 1 : ((mx - mn) <= 30 ? 5 : 10));
    var lo = Math.floor(mn / step + 1e-9) * step, hi = Math.ceil(mx / step - 1e-9) * step;
    if (hi - lo < step) hi = lo + step;
    // make the span an even number of steps so the middle tick is a clean value
    if (Math.round((hi - lo) / step) % 2 === 1) { if (mn - lo >= hi - mx) hi += step; else lo -= step; }
    return { lo: lo, hi: hi, mid: (lo + hi) / 2 };
  }
  function genSparkHtml(key, label) {
    var S = PWR && PWR.run_sparklines;
    var pts = S && S.running && S.series ? S.series[key] : null;
    if (!pts || pts.length < 2) return '';
    var st = (S.stats && S.stats[key]) || null;
    var vals = pts.map(function (p) { return p[1]; });
    var first = st ? st.first : vals[0], firstMs = st ? st.first_ms : pts[0][0];
    var last = st ? st.last : vals[vals.length - 1];
    var mn = st ? st.min : Math.min.apply(null, vals), mx = st ? st.max : Math.max.apply(null, vals);
    GSPARK[key] = { pts: pts, t0: S.start_ms, t1: Math.max(S.end_ms || 0, pts[pts.length - 1][0]), minSpan: key.indexOf('quattro') === 0 ? 10 : 2, color: key.indexOf('quattro') === 0 ? 'var(--navy)' : 'var(--teal)', label: label };
    return '<div class="gspark" data-gs="' + key + '"><div class="gspark-plot"><svg role="img" aria-label="' + esc(label) + ' since generator start"><title>' + esc(label) + '</title></svg><div class="gspark-tip" hidden></div></div>' +
      '</div>';
  }
  /* Per-Quattro Port (L1) / Starboard (L2) rows. Read-only data from /api/power quattros. */
  function qKw(w) { if (!num(w)) return '--'; var a = Math.abs(w); return a >= 1000 ? (w / 1000).toFixed(2) + ' kW' : Math.round(w) + ' W'; }
  function qSubHtml(u, which, Q) {
    var line = function (t) { return '<span class="qsub">' + esc(t) + '</span>'; };
    if (!Q || Q.source === 'unavailable') return line('Cerbo data unavailable');
    if (!u || !Q.live) return line(Q.mode === 'off' ? 'Quattros switched off · no live readings' : 'No live readings');
    var vi = function (a, v) { return (num(a) || num(v)) ? ' (' + (num(a) ? Number(a).toFixed(1) + ' A' : '--') + ' · ' + (num(v) ? Math.round(v) + ' V' : '--') + ')' : ''; };
    var lines = [], any = false;
    if (num(u.ac_in_v) || num(u.ac_in_w)) { lines.push('AC in ' + qKw(u.ac_in_w) + vi(u.ac_in_a, u.ac_in_v)); any = true; }
    if (num(u.ac_out_w) && (which === 'port' || Math.abs(u.ac_out_w) >= 20 || !lines.length)) { lines.push('Out ' + qKw(u.ac_out_w) + vi(u.ac_out_a, u.ac_out_v)); any = true; }
    else if (!num(u.ac_in_v) && num(u.ac_out_v)) { lines.push('Out ' + Math.round(u.ac_out_v) + ' V'); any = true; }
    if (num(u.dc_term_v)) { lines.push(Number(u.dc_term_v).toFixed(2) + ' V term' + (num(u.dc_ripple_v) ? ' · ripple ' + Number(u.dc_ripple_v).toFixed(2) + ' V' : '')); any = true; }
    if (!any) return line('No live readings');
    return lines.map(line).join('');
  }
  function qValHtml(u, Q, fallback) {
    if (Q && Q.charging && u && num(u.est_dc_a)) return Math.round(u.est_dc_a) + ' A';
    return fallback || '--';
  }
  function genQuattroRow(key, label, u, which, Q, fallback) {
    return genChargerRow(key, label, qValHtml(u, Q, fallback));
  }
  function genChargerRow(key, label, valHtml) {
    var sp = genSparkHtml(key, label);
    if (!sp) return '<div class="kv"><span class="k">' + label + '</span><span class="v">' + valHtml + '</span></div>';
    return '<div class="kv gsrow"><span class="k">' + label + '</span>' + sp + '<span class="v">' + valHtml + '</span></div>';
  }
  function gsDraw(el) {
    var key = el.getAttribute('data-gs'), G = GSPARK[key];
    var svg = el.querySelector('svg');
    if (!G || !svg) return;
    var W = Math.round(svg.clientWidth || el.clientWidth), H = Math.round(svg.clientHeight || 66);
    if (W < 60) return;
    var R = W < 300 ? 38 : 42, L = 3, T = 9, B = 9;
    var x0 = L, x1 = W - R, y0 = T, y1 = H - B;
    var vals = G.pts.map(function (p) { return p[1]; });
    var sc = gsScale(vals, G.minSpan);
    var span = Math.max(1, G.t1 - G.t0);
    var X = function (t) { return x0 + Math.min(1, Math.max(0, (t - G.t0) / span)) * (x1 - x0); };
    var Y = function (v) { return y1 - (v - sc.lo) / (sc.hi - sc.lo) * (y1 - y0); };
    var g = '';
    [sc.hi, sc.mid, sc.lo].forEach(function (tv) {
      var y = Y(tv).toFixed(1);
      g += '<line x1="' + x0 + '" x2="' + x1 + '" y1="' + y + '" y2="' + y + '" stroke="var(--stroke)" stroke-width="1" vector-effect="non-scaling-stroke" />';
      g += '<text x="' + (x1 + 6) + '" y="' + (Y(tv) + 4.3).toFixed(1) + '" text-anchor="start">' + gsTick(tv) + '</text>';
    });
    g += '<line x1="' + x1 + '" x2="' + x1 + '" y1="' + y0 + '" y2="' + y1 + '" stroke="var(--stroke)" stroke-width="1" vector-effect="non-scaling-stroke" />';
    var dPath = G.pts.map(function (p, i) { return (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ',' + Y(p[1]).toFixed(1); }).join(' ');
    g += '<path d="' + dPath + '" fill="none" stroke="' + G.color + '" stroke-width="1.5" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round" />';
    var lp = G.pts[G.pts.length - 1];
    g += '<circle cx="' + X(lp[0]).toFixed(1) + '" cy="' + Y(lp[1]).toFixed(1) + '" r="2.6" fill="' + G.color + '" />';
    g += '<g class="gscur" style="display:none"><line y1="' + y0 + '" y2="' + y1 + '" stroke="var(--faint)" stroke-width="1" vector-effect="non-scaling-stroke" /><circle r="3.2" fill="' + G.color + '" stroke="var(--card-solid)" stroke-width="1.4" /></g>';
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    svg.setAttribute('preserveAspectRatio', 'xMinYMin meet');
    svg.innerHTML = g;
    svg._gs = { X: X, Y: Y, x0: x0, x1: x1, W: W };
  }
  function gsPointer(svg, ev) {
    var el = svg.closest('.gspark'), G = el && GSPARK[el.getAttribute('data-gs')], m = svg._gs;
    if (!G || !m) return;
    var rect = svg.getBoundingClientRect();
    var px = (ev.clientX - rect.left) * (m.W / Math.max(1, rect.width));
    var best = 0;
    for (var i = 1; i < G.pts.length; i++) if (Math.abs(m.X(G.pts[i][0]) - px) < Math.abs(m.X(G.pts[best][0]) - px)) best = i;
    var p = G.pts[best], x = m.X(p[0]), y = m.Y(p[1]);
    var cur = svg.querySelector('.gscur');
    if (cur) { cur.style.display = ''; var ln = cur.querySelector('line'), c = cur.querySelector('circle'); ln.setAttribute('x1', x); ln.setAttribute('x2', x); c.setAttribute('cx', x); c.setAttribute('cy', y); }
    var tip = el.querySelector('.gspark-tip');
    if (tip) {
      tip.hidden = false;
      tip.textContent = gsClockFull(p[0]) + ' ET · ' + gsF1(p[1]) + ' A';
      var w = tip.offsetWidth || 120, left = Math.min(Math.max(x, w / 2 + 2), rect.width - w / 2 - 2);
      tip.style.left = left + 'px';
    }
  }
  function gsHide(svg) {
    var cur = svg.querySelector('.gscur'); if (cur) cur.style.display = 'none';
    var el = svg.closest('.gspark'), tip = el && el.querySelector('.gspark-tip'); if (tip) tip.hidden = true;
  }
  function gsFitAll() {
    var list = document.querySelectorAll('.gencard .gspark');
    Array.prototype.forEach.call(list, function (el) {
      gsDraw(el);
      var svg = el.querySelector('svg');
      if (svg && !svg._gsBound) {
        svg._gsBound = true;
        svg.addEventListener('pointermove', function (e) { gsPointer(svg, e); });
        svg.addEventListener('pointerdown', function (e) { gsPointer(svg, e); });
        svg.addEventListener('pointerleave', function () { gsHide(svg); });
        svg.addEventListener('pointerup', function (e) { if (e.pointerType !== 'mouse') setTimeout(function () { gsHide(svg); }, 2500); });
        svg.addEventListener('pointercancel', function () { gsHide(svg); });
      }
    });
  }
  var GS_RT = null;
  window.addEventListener('resize', function () { clearTimeout(GS_RT); GS_RT = setTimeout(gsFitAll, 120); });
  /* ---------- Generator card (Power tab, display only; the owner, Dec 15 1:11 PM) ----------
     Full card only while the generator is running; otherwise one compact "Next scheduled charge" line.
     ?gen=run shows a MOCK running card built from the Dec 14, 2026 run (8:00 PM ET sample) for review. */
  function genDur(sec) {
    if (!num(sec) || sec < 0) return '--';
    var m = Math.floor(sec / 60), h = Math.floor(m / 60); m = m % 60;
    return (h ? h + ' h ' : '') + m + ' min';
  }
  function genNextLine() {
    var pr = PWR && PWR.projection, note = pr && pr.note ? String(pr.note) : '';
    var m = /Next scheduled charge:\s*([^(]+?)\s*(?:\(|$)/.exec(note);
    var when = m ? m[1].trim() : (pr && pr.next_label ? pr.next_label : '--');
    var sun = pr && pr.sunset_et ? ', ' + pr.sunset_et + ' ET' : '';
    return '<div class="card gennext"><span class="lab">Next scheduled charge</span> <b>' + esc(when + sun) + '</b></div>';
  }
  function generatorCard(d) {
    var gen = d.generator || {}, ac = d.ac_input || {};
    var mock = new URLSearchParams(location.search).get('gen') === 'run';
    var running = gen.value === 'Yes';
    if (!running && !mock) return '';  // duplicate Next scheduled charge line removed; the tan box at the top stays.
    var G = (PWR && PWR.generator_run) || {};
    var soc = d.soc || {};
    var elapsed = G.elapsed_s, started = G.start_et, socNow = soc.value, genA = G.gen_charge_a;
    if ((!num(genA) || genA <= 0) && num((d.current || {}).value) && d.current.value > 0) genA = d.current.value;
    var qState = ac.quattro_charge_state, vAc = ac.voltage_v, aAc = ac.current_a, hz = ac.frequency_hz, lim = ac.current_limit_a;
    var QQ = (PWR && PWR.quattros) || null;
    var qComb = QQ && num(QQ.combined_dc_a) ? QQ.combined_dc_a : (num(ac.quattro_dc_a) ? ac.quattro_dc_a : null);
    var phP = num(G.phoenix_port_a) ? G.phoenix_port_a : (PCTL && PCTL.phoenix_port ? PCTL.phoenix_port.a : null);
    var phS = num(G.phoenix_stbd_a) ? G.phoenix_stbd_a : (PCTL && PCTL.phoenix_stbd ? PCTL.phoenix_stbd.a : null);
    if (mock) {
      // Dec 14 run: first sample >= 13.3 V at 6:44 PM ET; sample at 8:00 PM ET
      elapsed = 76 * 60; started = '6:44 PM'; socNow = 55.9; genA = 321.1;
      qState = 'bulk'; vAc = null; aAc = null; hz = null; lim = ac.current_limit_a;
      phP = 49.9; phS = 49.4;
    }
    var toGo = '';
    if (num(socNow) && num(genA) && genA > 1) {
      if (socNow >= 95.5) toGo = 'at 95.5%';
      else {
        var hrs = (95.5 - socNow) / 100 * 1200 / genA;
        var base = mock ? Date.parse('2026-12-14T20:00:00-05:00') : Date.now();
        var end = new Date(base + hrs * 3600 * 1000);
        var clk = end.toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' });
        toGo = genDur(hrs * 3600) + ', about ' + clk;
      }
    } else if (num(socNow) && socNow >= 95.5) toGo = 'at 95.5%';
    else toGo = '--';
    var body = (mock ? '<div class="mocktag">MOCK · Dec 14 run, 8:00 PM ET sample</div>' : '') +
      '<div class="pwtop"><div><div class="pwbig genbig">' + genDur(elapsed) + '</div><div class="note">running' + (started ? ', started ' + esc(started) + ' ET' : '') + '</div></div>' +
      '<div class="pwkv"><div><span class="lab">Charge now</span><b>' + (num(socNow) ? Math.round(socNow) + '%' : '--') + '</b><span class="note">stop 95.5%</span></div>' +
      '<div><span class="lab">Generator charge</span><b>' + (num(genA) ? Math.round(genA) + ' A' : '--') + '</b></div></div></div>' +
      '<div class="kv"><span class="k">Projected to 95.5%</span><span class="v">' + esc(toGo) + '</span></div>' +
      '<div class="grid" style="grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:10px">' +
      '<div><div class="lab">AC voltage</div><div class="val sm">' + V(vAc, 0, 'V') + '</div></div>' +
      '<div><div class="lab">AC current</div><div class="val sm">' + V(aAc, 1, 'A') + '</div></div>' +
      '<div><div class="lab">Frequency</div><div class="val sm">' + V(hz, 1, 'Hz') + '</div></div>' +
      '<div><div class="lab">Input limit</div><div class="val sm">' + V(lim, 0, 'A') + '</div></div></div>' +
      '<div class="kv" style="margin-top:8px"><span class="k">Quattro charge state</span><span class="v">' + esc(qState || '--') + (num(qComb) && qComb > 1 ? ' · ' + Number(qComb).toFixed(0) + ' A combined' : '') + '</span></div>' +
      genQuattroRow('quattro_port', 'Quattro port', QQ.port, 'port', QQ, '') +
      genQuattroRow('quattro_stbd', 'Quattro starboard', QQ.stbd, 'stbd', QQ, '') +
      genChargerRow('phoenix_port', 'Phoenix port', (num(phP) ? Number(phP).toFixed(1) + ' A' : '--')) +
      genChargerRow('phoenix_stbd', 'Phoenix starboard', (num(phS) ? Number(phS).toFixed(1) + ' A' : '--'));
    return card('Generator', I.bolt, body, null, 'gencard');
  }
  /* ---------- Power tab History section: generator charge runs (read only, /api/gen/history) + Typical use ---------- */
  var GENH = null, GENH_OPEN = {}, GENH_RETRY = null;
  function loadGenHistory() {
    if (GENH_RETRY) { clearTimeout(GENH_RETRY); GENH_RETRY = null; }
    fetch('/api/gen/history', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { GENH = j; if (DATA && currentPage() === 'power') $('power').innerHTML = pagePower(DATA.data, DATA); })
      .catch(function () {
        if (!GENH || !GENH.runs || !GENH.runs.length) {
          GENH = { runs: [], available: false, error: true };
          if (DATA && currentPage() === 'power') $('power').innerHTML = pagePower(DATA.data, DATA);
        }
        GENH_RETRY = setTimeout(loadGenHistory, 5000);
      });
  }
  function gDur(m) { if (!num(m)) return '--'; var h = Math.floor(m / 60), mm = Math.round(m % 60); return h + 'h ' + (mm < 10 ? '0' : '') + mm + 'm'; }
  function gClock(t) { return String(t || '').replace(/:\d\d(?= [AP]M)/, ''); }
  function genHistoryHtml() {
    if (!GENH) return '<div class="note" style="padding:10px 0">Loading generator runs…</div>';
    if (GENH.error) return '<div class="note" style="padding:10px 0">Could not load generator runs — retrying…</div>';
    var runs = GENH.runs || [];
    if (!runs.length) return '<div class="note">No generator runs recorded.</div>';
    var h = '<div class="runhint">Tap a run for details</div><div class="wmh gh head"><span>Date</span><span>Start</span><span>Duration</span><span>SOC</span><span>Ah in</span><span></span></div>';
    runs.forEach(function (r, i) {
      var open = !!GENH_OPEN[i];
      var tag = r.kind === 'trial' ? '<span class="ghkind">trial</span>' : (r.kind === 'excluded' ? '<span class="ghkind">excluded</span>' : '');
      h += '<button type="button" class="wmh gh row" data-gh="' + i + '" aria-expanded="' + open + '">' +
        '<span class="d">' + esc(r.label) + tag + '</span>' +
        '<span>' + esc(gClock(r.start_et)) + '</span>' +
        '<span>' + gDur(r.minutes) + '</span>' +
        '<span>' + (num(r.soc_start) ? Math.round(r.soc_start) : '--') + '% → ' + (num(r.soc_end) ? Math.round(r.soc_end) : '--') + '%</span>' +
        '<span>' + (num(r.ah_in) ? r.ah_in + ' Ah' : '--') + '</span><span class="chev" aria-hidden="true">›</span></button>';
      if (open) {
        var kv2 = function (k, v) { return '<div class="kv"><span class="k">' + k + '</span><span class="v">' + v + '</span></div>'; };
        h += '<div class="wmhdet">' +
          kv2('Start', esc(r.label + ' ' + (r.start_et || ''))) +
          kv2('Stop', esc(r.stop_et || '--')) +
          kv2('Average generator-only current, 29–95% SOC', num(r.gen_only_a) ? r.gen_only_a.toFixed(1) + ' A' : '--') +
          kv2('Minutes from 29% to 95%', num(r.minutes_29_95) ? Math.round(r.minutes_29_95) + ' min' : '--') +
          (r.stop_reason ? kv2('Stop reason', esc(r.stop_reason)) : '') +
          (num(r.port_reg_peak_f) ? kv2('Peak port alternator regulator', r.port_reg_peak_f.toFixed(1) + ' °F') : '') +
          (num(r.stbd_reg_peak_f) ? kv2('Peak starboard alternator regulator', r.stbd_reg_peak_f.toFixed(1) + ' °F') : '') +
          (num(r.cell_peak_f) ? kv2('Peak hottest cell', r.cell_peak_f.toFixed(1) + ' °F') : '') +
          (num(r.ah_solar) && r.ah_solar > 0 ? kv2('Of which solar', r.ah_solar + ' Ah') : '') +
          '</div>';
      } else h += '<div class="wmhstop"></div>';
    });
    return h;
  }
  /* Day/Night average draw: amp-hours from /api/power divided by the window hours, amps only. */
  function dnHrs() { var t = Date.now() / 1000, sod = ((t + etOffset(t)) % 86400 + 86400) % 86400; return (22 * 3600 - sod) / 3600; }
  function dnAh(v) { return num(v) ? ' <span class="dnah">' + Math.round(v) + ' Ah</span>' : ''; }
  function dnNowLabel() { return etHM(Date.now() / 1000); }
  function dnAmp(ahv, hrs) { return num(ahv) && num(hrs) && hrs >= 0.25 ? (Number(ahv) / hrs).toFixed(1) + ' A' : '--'; }
  function typicalUseHtml() {
    var dn = PWR && PWR.day_night;
    if (!dn) return '<div class="note">Loading…</div>';
    var dy = dn.day || {}, nt = dn.night || {};
    return '<div class="typuse"><div class="dncol"><div class="dnh">Day</div>' +
      ('<div class="dnbig">' + dnAmp(num(dy.cons_ah) ? dy.cons_ah : dy.net_ah, 15) + dnAh(num(dy.cons_ah) ? dy.cons_ah : dy.net_ah) + '</div><div class="note">7 AM to 10 PM</div>') + '</div>' +
      '<div class="dncol"><div class="dnh">Night</div><div class="dnbig">' + dnAmp(num(nt.cons_ah) ? nt.cons_ah : nt.ah, 9) + dnAh(num(nt.cons_ah) ? nt.cons_ah : nt.ah) + '</div><div class="note">10 PM to 7 AM</div></div></div>';
  }
  function powerHistorySection() {
    return '<div class="card pwhist"><div class="ch"><span class="ic">' + I.bolt + '</span><h2>History</h2></div>' +
      '<h3>Generator runs</h3>' + genHistoryHtml() +
      '</div>';  // bottom Typical use section removed; the Day and Night tiles at the top stay.
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('button[data-gh]') : null;
    if (!b) return;
    var i = b.dataset.gh; GENH_OPEN[i] = !GENH_OPEN[i];
    if (DATA) $('power').innerHTML = pagePower(DATA.data, DATA);
  });

  /* Power tab owner buttons (the owner approved live, Dec 15, 2026 7:02 PM ET, by voice): Quattro opens a list of all four
     modes (the owner, Dec 16, 2026 4:44 AM ET; replaced the step-through cycle), laid out like the VRM picker: On, Charger only,
     Inverter only, Off, then Cancel or Set, Phoenix Charger port / starboard On/Off, Orion On/Off.
     Owner tier only, a confirm tap, the server reads back the real state (up to ~5 s) and logs every command to
     ~/boat-dashboard-app/power-commands.log. Live state and the card numbers come from /api/power-ctl (power_ctl_ext.py). */
  var PCTL = null, PCTL_MSG = '', PCTL_BUSY = false;
  function loadPowerCtl() {
    fetch('/api/power-ctl', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { PCTL = j; if (DATA && currentPage() === 'power' && !PCTL_BUSY) render(DATA); }).catch(function () {});
  }
  // display names Port Phoenix / Starboard Phoenix (display text only)
  function pwLabelText(t) { return String(t || '').replace(/Phoenix Charger port/g, 'Port Phoenix').replace(/Phoenix Charger starboard/g, 'Starboard Phoenix'); }  // the owner, Dec 15 8:35 PM
  var PCTL_DEVS = [['quattro', 'Quattro'], ['phoenix_port', 'Phoenix Charger port'], ['phoenix_stbd', 'Phoenix Charger starboard'], ['orion', 'Orion']];
  function powerBand() {
    var owner = isOwner(), needPin = !owner && !!(SESSION && SESSION.device && SESSION.device.tier === 'owner');
    var btns = PCTL_DEVS.map(function (dv) {
      var o = (PCTL && PCTL[dv[0]]) || {}, st = PCTL ? (o.state || '--') : '…';
      var lbl;
      if (!PCTL) lbl = '…';
      else if (dv[0] === 'quattro') lbl = { 1: 'Charger', 2: 'Inverter', 3: 'Both', 4: 'Off' }[o.mode] || 'Offline';
      else lbl = o.mode === 1 ? 'On' : (dv[0] === 'orion' ? o.mode === 4 : o.mode === 0) ? 'Off' : 'Offline';
      var inner = esc(lbl);  // the button label is the live readback state
      var onCls = PCTL && (dv[0] === 'quattro' ? [1, 2, 3].indexOf(o.mode) >= 0 : o.mode === 1) ? ' pwon' : '';
      if (owner) return '<button type="button" class="pwbtn' + onCls + '" data-pwctl="' + dv[0] + '"' + (PCTL_BUSY || !PCTL ? ' disabled' : '') + '>' + inner + '</button>';
      if (needPin) return '<button type="button" class="wmghost' + onCls + '" data-needpin="1">' + inner + '</button>';
      return '<button type="button" class="wmghost' + onCls + '" disabled tabindex="-1" aria-disabled="true">' + inner + '</button>';
    }).join('');
    return '<div class="card pwband"><div class="lab">Controls' + (owner ? '' : ' (owners only)') + '</div><div class="pwbandbtns">' + btns + '</div>' +
      (PCTL_MSG ? '<div class="note pwctlmsg">' + esc(PCTL_MSG) + '</div>' : '') + '</div>';
  }
  // In-app confirm for the four Power buttons. Resolves true only on OK; Cancel, backdrop tap and Escape resolve false (nothing sent).
  function pwConfirmDialog(text) {
    return new Promise(function (resolve) {
      var old = document.getElementById('pwcfwrap'); if (old) old.remove();
      var parts = String(text || 'Send?').split(/\n\s*\n/);
      var w = document.createElement('div');
      w.id = 'pwcfwrap'; w.className = 'infowrap pwcfwrap';
      w.innerHTML = '<div class="infosheet pwcfbox" role="alertdialog" aria-modal="true" aria-labelledby="pwcfq">' +
        '<div class="infohd"><h2>Confirm power change</h2></div>' +
        '<div class="pwcfq" id="pwcfq">' + esc(parts[0]) + '</div>' +
        (parts.length > 1 ? '<div class="pwcfnote">' + parts.slice(1).map(esc).join('<br>') + '</div>' : '') +
        '<div class="pwcfbtns"><button type="button" class="pwcfcancel" data-pwcf="0">Cancel</button><button type="button" class="pwcfok" data-pwcf="1">OK</button></div></div>';
      var done = false;
      function finish(ok) { if (done) return; done = true; document.removeEventListener('keydown', onKey, true); w.remove(); resolve(ok); }
      function onKey(ev) { if (ev.key === 'Escape') { ev.preventDefault(); finish(false); } }
      w.addEventListener('click', function (ev) {
        var b = ev.target.closest ? ev.target.closest('[data-pwcf]') : null;
        if (b) { finish(b.getAttribute('data-pwcf') === '1'); return; }
        if (ev.target === w) finish(false);
      });
      document.addEventListener('keydown', onKey, true);
      document.body.appendChild(w);
      var c = w.querySelector('.pwcfcancel'); if (c) c.focus();
    });
  }
  // Quattro mode picker (the owner, Dec 16, 2026 4:44 AM ET: "Use a list of all four modes, including Off"; 4:50 AM ET: "Match the VRM picker:
  // same order, select a mode, then Set or Cancel"). Order On, Charger only, Inverter only, Off. Selecting a mode only marks it; Set applies
  // the selected mode (Set is the confirmation, no second dialog); Cancel, backdrop tap and Escape send nothing. The current mode starts
  // selected, and Set with it still selected sends nothing. Owner only.
  var QMODES_LIST = [[3, 'On'], [1, 'Charger only'], [2, 'Inverter only'], [4, 'Off']];
  function quattroModeList() {
    return new Promise(function (resolve) {
      var old = document.getElementById('pqmwrap'); if (old) old.remove();
      var q = (PCTL && PCTL.quattro) || {}, cur = q.mode, sel = cur;
      var acBlocked = q.ac_input !== false;
      var acWhy = q.ac_input ? 'Blocked while AC input is connected (generator or shore)' : 'Blocked: AC input can\'t be ruled out';
      var w = document.createElement('div');
      w.id = 'pqmwrap'; w.className = 'infowrap pwcfwrap';
      w.innerHTML = '<div class="infosheet pwcfbox" role="dialog" aria-modal="true" aria-labelledby="pqmh">' +
        '<div class="infohd"><h2 id="pqmh">Quattro mode</h2></div>' +
        '<div class="pqmlist" role="radiogroup" aria-labelledby="pqmh">' + QMODES_LIST.map(function (m) {
          var isCur = m[0] === cur, blocked = m[0] === 2 && acBlocked && !isCur;
          return '<button type="button" role="radio" aria-checked="' + (isCur ? 'true' : 'false') + '" class="' + (isCur ? 'pqmsel' : '') + (blocked ? ' pqmblocked' : '') +
            '" data-pqm="' + m[0] + '"' + (blocked ? ' aria-disabled="true"' : '') + '><span class="pqmleft"><span class="pqmradio"></span><span>' + esc(m[1]) +
            (blocked ? '<span class="pqmwhy">' + esc(acWhy) + '</span>' : '') + '</span></span>' +
            (isCur ? '<span class="pqmtag">Current</span>' : '') + '</button>';
        }).join('') + '</div>' +
        '<div class="pqmwarn">Switching Off cuts the AC outlets unless the generator or shore power is on.</div>' +
        '<div class="pqmbtns"><button type="button" class="pqmcancel" data-pqmcancel="1">Cancel</button><button type="button" class="pqmset" data-pqmset="1">Set</button></div></div>';
      function paint() {
        Array.from(w.querySelectorAll('[data-pqm]')).forEach(function (b) {
          var on = Number(b.getAttribute('data-pqm')) === sel;
          b.classList.toggle('pqmsel', on); b.setAttribute('aria-checked', on ? 'true' : 'false');
        });
      }
      var done = false;
      function finish(v) { if (done) return; done = true; document.removeEventListener('keydown', onKey, true); w.remove(); resolve(v); }
      function onKey(ev) { if (ev.key === 'Escape') { ev.preventDefault(); finish(null); } }
      w.addEventListener('click', function (ev) {
        if (ev.target.closest && ev.target.closest('[data-pqmcancel]')) { finish(null); return; }
        if (ev.target.closest && ev.target.closest('[data-pqmset]')) { finish(sel === cur ? null : sel); return; }
        var b = ev.target.closest ? ev.target.closest('[data-pqm]') : null;
        if (b) {
          if (b.getAttribute('aria-disabled') === 'true') return;
          sel = Number(b.getAttribute('data-pqm')); hapticTap(); paint(); return;
        }
        if (ev.target === w) finish(null);
      });
      document.addEventListener('keydown', onKey, true);
      document.body.appendChild(w);
      var c = w.querySelector('.pqmcancel'); if (c) c.focus();
    });
  }
  async function quattroChoose() {
    var m = await quattroModeList();
    if (m === null || m === undefined) return;
    PCTL_BUSY = true;
    Array.from(document.querySelectorAll('button[data-pwctl="quattro"]')).forEach(function (b) { b.disabled = true; });
    // Set is the confirmation: send the selected mode directly, no second dialog. The server re-checks the Inverter only safeguard and reads back.
    postJSON('/api/power-ctl/quattro', { confirm: true, target: m }).then(function (r) {
      var t = pwLabelText(r.message || ''); PCTL_MSG = (r.ok !== false && / now reads /.test(t)) ? '' : t;
    }).catch(function (err) { PCTL_MSG = err.message || 'Not sent.'; })
      .then(function () { PCTL_BUSY = false; loadPowerCtl(); if (DATA) render(DATA); });
  }
  document.addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('button[data-pwctl]') : null;
    if (!btn || !isOwner() || PCTL_BUSY) return;
    var dev = btn.dataset.pwctl;
    hapticTap();
    if (dev === 'quattro') { quattroChoose(); return; }
    PCTL_BUSY = true; btn.disabled = true;
    postJSON('/api/power-ctl/' + dev, { preview: true }).then(async function (p) {
      // Dec 16, 2026: in-app confirm sheet instead of the browser popup (the owner 4:38 AM ET: "This is clumsy.")
      if (!(await pwConfirmDialog(pwLabelText(p.confirm) || 'Send?'))) return;
      return postJSON('/api/power-ctl/' + dev, { confirm: true, target: p.target }).then(function (r) {
        // no redundant success line ("<device> now reads X"); the button shows the readback. Errors, refusals and mismatches stay.
        var m = pwLabelText(r.message || ''); PCTL_MSG = (r.ok !== false && / now reads /.test(m)) ? '' : m; });
    }).catch(function (err) { PCTL_MSG = err.message || 'Not sent.'; })
      .then(function () { PCTL_BUSY = false; loadPowerCtl(); if (DATA) render(DATA); });
  });
  // Victron device state codes (VE.Direct StateOfOperation / dbus_modbustcp attributes.csv), the owner Dec 15 7:36 PM
  var STAGE_CODES = { 0: 'Off', 1: 'Low power', 2: 'Fault', 3: 'Bulk', 4: 'Absorption', 5: 'Float', 6: 'Storage', 7: 'Equalize', 8: 'Passthru', 9: 'Inverting',
    10: 'Power assist', 11: 'Power supply', 244: 'Sustain', 245: 'Starting up', 246: 'Repeated absorption', 247: 'Auto equalize', 248: 'BatterySafe', 249: 'Load detect', 250: 'Blocked', 252: 'External control', 255: 'Unavailable' };
  function stageName(s) {
    if (s === null || s === undefined || s === '') return '';
    var t = String(s).trim();
    if (/^\d+$/.test(t) && STAGE_CODES[Number(t)]) return STAGE_CODES[Number(t)];
    return t;
  }
  function chgHead(o) {
    var stg = o ? stageName(o.stage) : '';
    return '<div class="chgst"><div class="val md">' + esc((o && o.state) || '--') + '</div>' + (stg ? '<span class="chgstage">' + esc(stg) + '</span>' : '') + '</div>';
  }
  function chgNum(lab, v, u) { return '<div><div class="lab">' + lab + '</div><div class="val sm">' + Math.round(v) + ' ' + u + '</div></div>'; }
  function chgAW(o) {
    return (o && num(o.a)) ? '<div class="chgnums">' + chgNum('Output', o.a, 'A') + (num(o.w) ? chgNum('Power', o.w, 'W') : '') + '</div>' : '';
  }
  function chargersSection(d) {
    var P = PCTL || {}, q = P.quattro || {}, gen = d.generator || {}, inv = d.inverter || {};
    var qn = '';
    if (PCTL && q.mode !== 4) {
      if (num(q.ac_out_a)) qn += chgNum('AC out', q.ac_out_a, 'A');
      if (num(q.ac_out_w)) qn += chgNum('AC out', q.ac_out_w, 'W');
      if (num(q.dc_charge_a)) qn += chgNum('Charging', q.dc_charge_a, 'A');
    }
    var qb = chgHead(PCTL ? q : { state: inv.value }) + (qn ? '<div class="chgnums">' + qn + '</div>' : '') +
      '<div class="kv" style="margin-top:8px"><span class="k">Generator running</span><span class="v">' + esc(gen.value || '--') + '</span></div>' +
      asof([['Inverter', inv], ['Generator', gen]]);
    var ph = function (k) { var o = P[k] || {}; return chgHead(PCTL ? o : null) + chgAW(o); };
    var o = P.orion || {}, orr = PWR && PWR.orion;
    var ob = chgHead(PCTL ? o : (orr && orr.mode ? { state: orr.mode.charAt(0).toUpperCase() + orr.mode.slice(1) } : null)) + chgAW(o) +
      (orr && num(orr.in_v) ? '<div class="note">input ' + orr.in_v.toFixed(2) + ' V</div>' : '');
    return '<div class="chgsec"><h3>Inverter and chargers</h3><div class="chggrid">' +
      card('Inverter', I.bolt, qb, null, 'chgcard') + card('Port Phoenix', I.plug, ph('phoenix_port'), null, 'chgcard') +
      card('Starboard Phoenix', I.plug, ph('phoenix_stbd'), null, 'chgcard') + card('Orion', I.battery, ob, null, 'chgcard') + '</div></div>';
  }
  // each device is one card at the top: control button (label = live state, teal when active) plus its status.
  function devButton(dev, name) {
    var owner = isOwner(), needPin = !owner && !!(SESSION && SESSION.device && SESSION.device.tier === 'owner');
    var o = (PCTL && PCTL[dev]) || {};
    var lbl;
    if (!PCTL) lbl = '…';
    else if (dev === 'quattro') lbl = { 1: 'Charger', 2: 'Inverter', 3: 'Both', 4: 'Off' }[o.mode] || 'Offline';
    else lbl = o.mode === 1 ? 'On' : (dev === 'orion' ? o.mode === 4 : o.mode === 0) ? 'Off' : 'Offline';
    var onCls = PCTL && (dev === 'quattro' ? [1, 2, 3].indexOf(o.mode) >= 0 : o.mode === 1) ? ' pwon' : '';
    var inner = esc(lbl);
    if (owner) return '<div class="devbtn"><button type="button" class="pwbtn' + onCls + '" data-pwctl="' + dev + '" aria-label="' + esc(name + ' ' + lbl) + '"' + (PCTL_BUSY || !PCTL ? ' disabled' : '') + '>' + inner + '</button></div>';
    if (needPin) return '<div class="devbtn"><button type="button" class="wmghost' + onCls + '" data-needpin="1">' + inner + '</button></div>';
    return '<div class="devbtn"><button type="button" class="wmghost' + onCls + '" disabled tabindex="-1" aria-disabled="true">' + inner + '</button></div>';
  }
  function devStage(o, dev) {
    var stg = o ? stageName(o.stage) : '';
    // AT-210: hide the charge stage when it only repeats the button's label (e.g. Off under Off); a different real stage stays visible.
    if (stg && dev && PCTL) {
      var d = PCTL[dev] || {}, lbl;
      if (dev === 'quattro') lbl = { 1: 'Charger', 2: 'Inverter', 3: 'Both', 4: 'Off' }[d.mode] || 'Offline';
      else lbl = d.mode === 1 ? 'On' : (dev === 'orion' ? d.mode === 4 : d.mode === 0) ? 'Off' : 'Offline';
      if (String(stg).trim().toLowerCase() === String(lbl).toLowerCase()) stg = '';
    }
    return '<div class="devstage">' + (stg ? '<span class="chgstage">' + esc(stg) + '</span>' : '') + '</div>';
  }
  function devStatRow(lab, a, w) {
    var parts = [];
    if (num(a)) parts.push(Math.round(a) + ' A');
    if (num(w)) parts.push(Math.round(w) + ' W');
    if (!parts.length) return '';
    return '<div><div class="lab">' + lab + '</div><div class="val sm">' + parts.join(' · ') + '</div></div>';
  }
  function deviceCards(d) {
    var owner = isOwner();
    var P = PCTL || {}, q = P.quattro || {}, gen = d.generator || {}, inv = d.inverter || {};
    var qn = '';
    if (PCTL && q.mode !== 4) {
      if (num(q.dc_charge_a)) qn += devStatRow('Charging', q.dc_charge_a, null);
      if (num(q.ac_out_a) || num(q.ac_out_w)) qn += devStatRow('AC out', q.ac_out_a, q.ac_out_w);
    }
    // "Generator running" row removed from the Quattro card display only.
    var qb = devButton('quattro', 'Quattro') + devStage(PCTL ? q : null, 'quattro') + (qn ? '<div class="chgnums">' + qn + '</div>' : '');
    var devChg = function (o) {
      var r = (o && (num(o.a) || num(o.w))) ? devStatRow('Charging', o.a, o.w) : '';
      return r ? '<div class="chgnums">' + r + '</div>' : '';
    };
    var ph = function (k, nm) { var o = P[k] || {}; return devButton(k, nm) + devStage(PCTL ? o : null, k) + devChg(o); };
    var o = P.orion || {}, orr = PWR && PWR.orion;
    // Orion input voltage line removed.
    var ob = devButton('orion', 'Orion') + devStage(PCTL ? o : null, 'orion') + devChg(o);
    return '<div class="devsec"><div class="devgrid">' +
      card('Quattro', I.bolt, qb, null, 'devcard') + card('Port Phoenix', I.plug, ph('phoenix_port', 'Port Phoenix'), null, 'devcard') +
      card('Starboard Phoenix', I.plug, ph('phoenix_stbd', 'Starboard Phoenix'), null, 'devcard') + card('Orion', I.battery, ob, null, 'devcard') + '</div>' +
      (!owner ? '<div class="note pwctlmsg">Controls: owners only</div>' : '') +
      (PCTL_MSG ? '<div class="note pwctlmsg">' + esc(PCTL_MSG) + '</div>' : '') + '</div>';
  }
  var CUR_HIST = [];  // recent live house current samples for smoothing
  function timeTile(d) {
    var soc = d.soc || {}, a = d.current || {}, CAP = 1200, cur = null, basis = 'live';
    if (num(a.value) && !a.stale) {
      var key = a.time_utc || '';
      if (!CUR_HIST.length || CUR_HIST[CUR_HIST.length - 1].k !== key) CUR_HIST.push({ k: key, v: Number(a.value) });
      if (CUR_HIST.length > 5) CUR_HIST.shift();
      cur = CUR_HIST.reduce(function (t, x) { return t + x.v; }, 0) / CUR_HIST.length;
    } else {
      var dy = PWR && PWR.day_night && PWR.day_night.day;
      if (dy && num(dy.net_ah)) { cur = -Math.abs(Number(dy.net_ah) / 15); basis = 'day'; }
    }
    var label = (cur !== null && cur > 0) ? 'Time to full' : 'Time to empty';
    if (cur === null || !num(soc.value) || Math.abs(cur) < 0.5) return { label: label, value: '--', basis: basis };
    var s0 = Number(soc.value);
    var ah = cur > 0 ? Math.max(0, 100 - s0) / 100 * CAP : Math.max(0, s0) / 100 * CAP;
    var mins = Math.round(ah / Math.abs(cur) * 60);
    return { label: label, value: Math.floor(mins / 60) + 'h ' + String(mins % 60).padStart(2, '0') + 'm', basis: basis };
  }
  // House power = house battery V x A (no power path in the page data), sign kept, whole watts
  function housePower(d) {
    var v = d.voltage || {}, a = d.current || {};
    if (!num(v.value) || !num(a.value) || v.stale || a.stale) return '--';
    var w = Math.round(Number(v.value) * Number(a.value));
    return (w < 0 ? '−' : '') + Math.abs(w) + '<span class="u">W</span>';
  }
  function powerTopTiles(d) {
    var soc = d.soc || {}, a = d.current || {};
    var tt = timeTile(d);
    return card('SOC', I.battery, '<div class="pwbig">' + (num(soc.value) ? Math.round(soc.value) : '--') + '<span class="u">%</span></div>', null, 'pwtile') +
      card('House current', I.bolt, '<div class="pwbig">' + V(a.value, 1, 'A', true) + '</div>', null, 'pwtile') +
      card('House power', I.bolt, '<div class="pwbig">' + housePower(d) + '</div>', null, 'pwtile') +
      card(tt.label, I.clock || I.bolt, '<div class="pwbig">' + tt.value + '</div>', null, 'pwtile');
  }
  function powerTop(d) {
    var soc = d.soc || {}, a = d.current || {}, pr = PWR && PWR.projection;
    var genRunning = (d.generator || {}).value === 'Yes';
    var G = (PWR && PWR.generator_run) || {};
    var bannerNote = genRunning
      ? ('Charge underway' + (G.start_et ? ' · started ' + G.start_et + ' ET' : '') + '.')
      : (pr && pr.note ? pr.note : '');
    // three compact tiles, SOC / House current / Time to empty (or Time to full while charging)
    var tt = timeTile(d);
    return '<div class="pwhead pwcompact">' + powerTopTiles(d).replace('<h2>House current</h2>', '<h2>Current</h2>').replace('<h2>House power</h2>', '<h2>Power</h2>') + '</div>'  /* Power summary labels CURRENT / POWER */ + deviceCards(d) + (bannerNote ? '<div class="pwnote pwnotetop">' + esc(bannerNote) + '</div>' : '');
  }
  /* ARCO Zeus regulators: Amps, RPM, Duty, Alternator temp for Port and Starboard,
     shown inside Engines and alternators only while an engine is running. Amps = each alternator's own output. */
  function arcoZeusHtml(d) {
    var z = d.arco_zeus;
    if (!z || !z.show || !z.available) return '';
    function col(side, title) {
      var a = z[side];
      if (!a) return '<div class="zeuscol"><div class="zeusname">' + title + '</div><div class="note">unavailable</div></div>';
      var row = function (k, v) { return '<div class="kv"><span class="k">' + k + '</span><span class="v">' + v + '</span></div>'; };
      return '<div class="zeuscol"><div class="zeushead"><span class="zeusname">' + title + '</span></div>' +
        (a.mode_label ? '<div class="zeusmode note">' + esc(a.mode_label) + '</div>' : '') +
        row('Amps', num(a.amps) ? Math.round(a.amps) + ' A' : '--') +
        row('RPM', num(a.rpm) ? String(Math.round(a.rpm)) : '--') +
        row('Duty', num(a.duty_pct) ? Math.round(a.duty_pct) + '%' : '--') +
        row('Alternator temp', num(a.temp_f) ? Math.round(a.temp_f) + ' °F' : '--') + '</div>';
    }
    return '<div class="zeusblk"><div class="lab zeuslab">ARCO Zeus alternators</div><div class="zeusgrid">' +
      col('port', 'Port') + col('stbd', 'Starboard') + '</div></div>';
  }
  function pagePower(d, j) {
    var soc = d.soc || {}, v = d.voltage || {}, a = d.current || {}, s = d.solar || {}, inv = d.inverter || {}, gen = d.generator || {}, sb = d.start_batteries || {};
    var sp = j.sparklines || {};
    var h = powerTop(d) + powerHouseCard(d);
    h += generatorCard(d);
    if ((d.ac_input || {}).shore && !(d.ac_input || {}).from_generator && (d.generator || {}).value !== 'Yes' && new URLSearchParams(location.search).get('gen') !== 'run') h += card('Shore power', I.plug, shoreBody(d));
    h += solarRangeCard(d);
    var en = d.engines || {}, al = d.alternators || {};
    // each alternator's amps only while it is above about 1 A; otherwise just the status.
    var altOn = [['Port', al.port_a], ['Starboard', al.stbd_a]].filter(function (x) { return num(x[1]) && x[1] > 1; });
    var altHtml = altOn.length ? '<div class="altnums">' + altOn.map(function (x) { return '<div><div class="val sm">' + Math.round(x[1]) + ' A</div><div class="note">' + x[0] + '</div></div>'; }).join('') + '</div>'
      : '<div class="val md">Not charging</div>';
    var engCard = card('Engines and alternators', I.engine, '<div class="grid g2"><div><div class="lab">Engines</div><div class="val md">' + esc(en.value || '--') + '</div></div>' +
      '<div><div class="lab">Alternators</div>' + altHtml + '</div></div>' + arcoZeusHtml(d) + asof([['Engines', en], ['Alternators', al]]));
    h += '<div class="pwpair">' + startBattCard(d) + engCard + '</div>';
    h += powerHistorySection();
    // 'Charge, last 24 h' tile removed from the Power tab.
    return h;
  }
  function pageAnchor(d, j) {
    var an = d.anchor || {}, dk = d.depth_under_keel || {}, dw = d.depth_water || {}, nav = d.nav || {};
    var h = anchorViewCard(d);  // alarm card moved into the top right column
    // bottom Depth card removed; the top readout row shows Under keel and Water depth.
    // Navigation card removed from the Anchor page; SOG stays in the top row, Heading and COG tiles removed.
    return h;
  }
  /* Weather tab: rendered by static/weather.js (PassageBot-owned). The shared helpers are passed in
     because they live inside this closure. If weather.js is missing or throws, show an error card only. */
  var WX = null;
  function loadWeather() {
    fetch('/api/weather', { cache: 'no-store' }).then(function (r) { return r.json(); })
      .then(function (w) { WX = w; })
      .catch(function () { WX = { ok: false, available: false, error: 'Weather feed unavailable' }; });
  }
  function weatherError(msg) {
    return card('Weather', I.wind, '<div class="note">' + esc(msg) + '</div>');
  }
  function renderWeather(d, j) {
    var el = $('weather');
    try {
      if (!window.BoatWeather || typeof window.BoatWeather.render !== 'function') {
        el.innerHTML = weatherError('Weather tab unavailable: weather.js did not load.');
        return;
      }
      el.innerHTML = window.BoatWeather.render(d, j, { card: card, V: V, esc: esc, num: num, asof: asof, I: I,
        windHeroCard: windHeroCard, weather: WX });
    } catch (e) {
      el.innerHTML = weatherError('Weather tab unavailable: ' + (e && e.message ? e.message : e));
    }
  }
  /* E2 fridge compressor duty badge, same wording and thresholds as the conditions card */
  var DUTY = null;
  var _renderRaf = 0;
  function scheduleRender() {
    if (_renderRaf || !DATA) return;
    _renderRaf = requestAnimationFrame(function () { _renderRaf = 0; if (DATA) render(DATA); });
  }
  function loadDuty() {
    fetch('/api/fridge-badge', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { DUTY = j; if (currentPage() === 'fridge') scheduleRender(); }).catch(function () {});
  }
  var FDUTY = null;
  function loadFDuty() {
    fetch('/api/freezer-duty', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { FDUTY = j; if (currentPage() === 'fridge') scheduleRender(); }).catch(function () {});
  }
  function dutyBadge() {
    if (!DUTY) return '';
    if (!DUTY.available) return '<div class="dutyb unavail"><div class="dl2">' + esc(String(DUTY.line1 || 'Fridge compressor runs: unavailable').replace(/^Compressor runs/, 'Fridge compressor runs')) + '</div></div>';
    var lv = DUTY.level === 'amber' ? ' amber' : DUTY.level === 'red' ? ' red' : '';
    var l1 = String(DUTY.line1 || '').replace(/^Compressor runs/, 'Fridge compressor runs');
    return '<div class="dutyb' + lv + '"><div class="dl1">' + esc(l1) + '</div><div class="dl2">' + esc(DUTY.line2) + '</div>' +
      '<div class="dl3">' + esc(DUTY.status) + '</div></div>';
  }
  /* Refrigeration graphs: same sparkline style, plus a °F axis and ET time labels; identical layout for all three. */
  function fridgeChart(series, sp, label, expected) {
    if (!series || !series.length) return '<div class="note">No data</div>';
    var vals = series.map(function (p) { return p[1]; }).filter(function (v) { return v !== null; });
    if (vals.length < 2) return '<div class="note">No data</div>';
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
    var exp = (expected && expected.length === series.length) ? expected : null;
    if (exp) exp.forEach(function (p) { if (p[1] !== null && p[1] !== undefined) { mn = Math.min(mn, p[1]); mx = Math.max(mx, p[1]); } });
    if (mx - mn < 1e-9) { mx += 0.5; mn -= 0.5; }
    var pad = 4, Hh = 64;
    // side labels stay whole degrees unless the whole-degree labels would repeat;
    // then use one decimal (two if one decimal still repeats) so the three labels are distinct.
    var tickPts = [0.25, 0.5, 0.75].map(function (g) {
      g = (4 + 56 * g) / 64;
      return { g: g, v: mn + (mx - mn) * (1 - g) };
    });
    var tickDec = 0;
    for (var td = 0; td < 2; td++) {
      var tl = tickPts.map(function (q) { return q.v.toFixed(td); });
      if (tl[0] !== tl[1] && tl[1] !== tl[2] && tl[0] !== tl[2]) break;
      tickDec = td + 1;
    }
    var ticks = tickPts.map(function (q) {
      return '<span style="top:' + (q.g * 100).toFixed(1) + '%">' + q.v.toFixed(tickDec) + '°</span>';
    });
    var t0 = Date.parse(sp.start_utc) / 1000, t1 = Date.parse(sp.end_utc) / 1000;
    var axf = (t1 - t0) > 26 * 3600 ? function (t) { return etDay(t) + ' ' + etDate(t).getUTCDate() + ' ' + etHM(t); } : etHM;
    var ax = '<div class="sparkcap frax"><span>' + axf(t0) + '</span><span>' + axf(t0 + (t1 - t0) / 2) + '</span><span>' + axf(t1) + '</span></div>';
    var html = spark(series, '°F', 1, label, [mn, mx]).replace('preserveAspectRatio="none"', 'preserveAspectRatio="none" vector-effect="non-scaling-stroke"');
    // drop spark()'s stretched last-point circle (oval under preserveAspectRatio none); the round HTML frnowring stays.
    html = html.replace(/<circle cx="[^"]*" cy="[^"]*" r="3\.2" fill="var\(--teal\)"\/>/, '');
    // overlay in plot percentages: dashed expected line, high (open circle) and low (filled circle), circles stay round
    var W = 320, n = series.length;
    function px(i) { return (pad + (W - 2 * pad) * i / (n - 1)) / W * 100; }
    function py(v) { return (Hh - pad - (Hh - 2 * pad) * (v - mn) / (mx - mn)) / Hh * 100; }
    var ov = '<svg class="frov" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">';
    var lab = '';
    if (exp) {
      var segs = [], cur = [], lastPt = null;
      exp.forEach(function (p, i) {
        if (p[1] === null || p[1] === undefined) { if (cur.length) segs.push(cur); cur = []; return; }
        cur.push([px(i), py(p[1])]); lastPt = [px(i), py(p[1])];
      });
      if (cur.length) segs.push(cur);
      segs.forEach(function (sg) {
        if (sg.length < 2) return;
        ov += '<polyline points="' + sg.map(function (q) { return q[0].toFixed(2) + ',' + q[1].toFixed(2); }).join(' ') + '" fill="none" stroke="var(--cc-muted)" stroke-width="1.2" stroke-dasharray="4 3" opacity=".75" vector-effect="non-scaling-stroke"/>';
      });
      // Dec 21, 2026: keep the "expected" label clear of the now ring / L-H labels at the right end: move it to the left end when they are close
      var lastS = null; for (var qi = series.length - 1; qi >= 0; qi--) if (series[qi][1] !== null) { lastS = py(series[qi][1]); break; }
      var firstPt = null; for (var si = 0; si < segs.length && !firstPt; si++) if (segs[si].length > 1) firstPt = segs[si][0];
      if (lastPt && (lastS === null || Math.abs(lastPt[1] - lastS) > 18)) lab += '<span class="frexplab" style="top:' + lastPt[1].toFixed(1) + '%">expected</span>';
      else if (firstPt) lab += '<span class="frexplab frexpl" style="left:' + (firstPt[0] + 0.6).toFixed(1) + '%;top:' + firstPt[1].toFixed(1) + '%">expected</span>';
    }
    var hi = null, lo = null, lastI = -1;
    series.forEach(function (p, i) { if (p[1] === null) return; lastI = i; if (!hi || p[1] > hi[1]) hi = [i, p[1]]; if (!lo || p[1] < lo[1]) lo = [i, p[1]]; });
    // High/Low back on the charts (off the tiles), conspicuous: warm H tick + dot, cool L tick + dot, value labels.
    function mark(pt, kind) {
      if (!pt) return;
      var x = px(pt[0]), y = py(pt[1]);
      var pos = 'left:' + x.toFixed(2) + '%;top:' + y.toFixed(2) + '%';
      lab += '<span class="frhltk ' + kind + '" style="' + pos + '"></span><span class="frhldot ' + kind + '" style="' + pos + '"></span>';
      // Label beside the mark at the same height (the line is all below a high and all above a low there), on the right unless near the right edge.
      var right = x < 78;
      var tf = right ? 'translate(11px,-50%)' : 'translate(calc(-100% - 11px),-50%)';
      lab += '<span class="frhllab ' + kind + '" style="left:' + x.toFixed(2) + '%;top:' + y.toFixed(2) + '%;transform:' + tf + '"><i>' + (kind === 'hi' ? 'H' : 'L') + '</i> ' + pt[1].toFixed(1) + '°</span>';
    }
    mark(hi, 'hi'); if (!(hi && lo && hi[0] === lo[0])) mark(lo, 'lo');
    if (lastI >= 0) lab += '<span class="frnowring" style="left:' + px(lastI).toFixed(2) + '%;top:' + py(series[lastI][1]).toFixed(2) + '%"></span>';
    ov += '</svg>';
    html = html.replace('</svg>', '</svg>' + ov + lab);
    var ci = html.indexOf('<div class="sparkcap">');
    if (ci > 0) html = '<div class="frsv">' + html.slice(0, ci) + '</div>';   // sparkcap ("low … · high …") removed, the owner Dec 15 8:29 PM
    return '<div class="frchart"><div class="fry">' + ticks.join('') + '</div><div class="frplot">' + html + ax + '</div></div>';
  }

  /* Refrigeration chart time scale: 6h | 12h | 24h | 48h | 7d, default 24h, remembered. */
  var FR_SPANS = [[6, '6h'], [12, '12h'], [24, '24h'], [48, '48h'], [168, '7d']];
  var FR_HOURS = (function () { try { var v = Number(localStorage.getItem('boat-fridge-hours')); return FR_SPANS.some(function (x) { return x[0] === v; }) ? v : 24; } catch (e) { return 24; } })();
  var FR_SPAN = {}, FR_SPAN_T = {}, FR_SPAN_BUSY = {}, FR_SPAN_OK = null;
  function frSpanLabel(h) { for (var i = 0; i < FR_SPANS.length; i++) if (FR_SPANS[i][0] === h) return FR_SPANS[i][1]; return h + 'h'; }
  function frSpanTitle(h) { return h === 168 ? 'last 7 days' : 'last ' + h + ' h'; }
  function loadFrSpan(h, force) {
    if (h === 24 || FR_SPAN_BUSY[h]) return;
    if (!force && FR_SPAN[h] && Date.now() - FR_SPAN_T[h] < 300000) return;
    FR_SPAN_BUSY[h] = true;
    fetch('/api/fridge-span?hours=' + h, { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { FR_SPAN[h] = j; FR_SPAN_T[h] = Date.now(); FR_SPAN_OK = true; })
      .catch(function () { if (FR_SPAN_OK === null) FR_SPAN_OK = false; })
      .then(function () { FR_SPAN_BUSY[h] = false; if (currentPage() === 'fridge') scheduleRender(); });
  }
  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('.frspansel button') : null;
    if (!b) return;
    FR_HOURS = Number(b.dataset.hours) || 24;
    try { localStorage.setItem('boat-fridge-hours', String(FR_HOURS)); } catch (x) {}
    if (FR_HOURS !== 24) loadFrSpan(FR_HOURS, false);
    if (DATA) render(DATA);
  });
  setInterval(function () { if (FR_HOURS !== 24 && location.hash.indexOf('fridge') >= 0 && !document.hidden) loadFrSpan(FR_HOURS, true); }, 300000);

  /* Fridge thermostat graphic (Vitrifrigo 5-LED panel; the owner: "Icon is perfect", Dec 16, 2026). 9 steps on 5 LEDs:
     odd step = one LED, even step = two adjacent LEDs; 9 = LED 5 alone = max cold. Not sensed: recorded by hand. */
  function frLeds(step) { if (step !== null && step !== undefined && step !== '' && +step === 0) return []; step = +step || 9; return step % 2 ? [(step + 1) / 2] : [step / 2, step / 2 + 1]; }
  function frStepLabel(step) { if (step !== null && step !== undefined && +step === 0) return 'Off'; return step === 9 ? 'Max cold' : step === 1 ? 'Warmest' : 'Step ' + step + ' of 9'; }
  function thermoSVG(step, uid) {
    var lit = frLeds(step), W = 132, H = 70, id = String(uid || 'm');
    var o = ['<svg class="thermo" viewBox="0 0 132 70" width="132" height="70" role="img" aria-label="Fridge thermostat, ' + esc(frStepLabel(step)) + '">'];
    o.push('<defs><linearGradient id="pnl' + id + '" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2b3444"/><stop offset="1" stop-color="#1a2130"/></linearGradient>' +
      '<linearGradient id="ledon' + id + '" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#bfeeff"/><stop offset=".5" stop-color="#4cc3ff"/><stop offset="1" stop-color="#1f8fe0"/></linearGradient>' +
      '<filter id="glow' + id + '" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="3"/></filter></defs>');
    o.push('<rect x=".5" y=".5" width="' + (W - 1) + '" height="' + (H - 1) + '" rx="4" fill="url(#pnl' + id + ')" stroke="#46536a"/>');
    var x0 = 10, pitch = 23.5, sq = 3.4, gap = 1.0, base = 31, i, r, c;
    for (i = 0; i < 5; i++) {
      var cx = x0 + i * pitch, bw = 4 * sq + 3 * gap;
      for (r = 0; r <= i; r++) for (c = 0; c < 4; c++) {
        var x = cx + (pitch - 4) / 2 - bw / 2 + c * (sq + gap) - 1, y = base - (r + 1) * sq - r * gap;
        o.push('<rect x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" width="3.4" height="3.4" rx=".4" fill="#dfe6ee" opacity=".92"/>');
      }
    }
    var ly = 41, lw = 16, lh = 16;
    for (i = 0; i < 5; i++) {
      var lx = (x0 + i * pitch + (pitch - 4) / 2 - lw / 2 - 1).toFixed(1), on = lit.indexOf(i + 1) >= 0;
      if (on) o.push('<rect x="' + lx + '" y="' + ly + '" width="16" height="16" rx="3" fill="#5cc8ff" opacity=".75" filter="url(#glow' + id + ')"/>');
      o.push('<rect x="' + lx + '" y="' + ly + '" width="16" height="16" rx="2.5" fill="' + (on ? 'url(#ledon' + id + ')' : '#14283c') + '" stroke="' + (on ? '#b9dcf2' : '#3a5068') + '" stroke-width="1.2"/>');
      if (on) o.push('<rect x="' + (+lx + lw - 4.6).toFixed(1) + '" y="' + (ly + 3) + '" width="2.4" height="' + (lh - 6) + '" rx="1.2" fill="#ffffff" opacity=".55"/>');
    }
    o.push('</svg>');
    return o.join('');
  }
  function frSettingStep() { var v = (DUTY && DUTY.setting) ? DUTY.setting.step : null; if (v === null || v === undefined || v === '') return 9; v = +v; return (v >= 0 && v <= 9) ? v : 9; }   // 0 = Off (Dec 21, 2026)
  function frIsJumpered() { return !!(DUTY && ((DUTY.setting && DUTY.setting.jumpered) || DUTY.jumpered)); }   // Dec 25, 2026: compressor jumpered C & T, 100% duty
  function frThermoBlock() {
    var st = frSettingStep(), own = isOwner();
    var since = DUTY && DUTY.setting && DUTY.setting.since_et ? ' since ' + DUTY.setting.since_et : '';
    var off = st === 0;
    if (frIsJumpered()) {
      return '<div class="frthermo frjump' + (own ? ' tap' : '') + '"' + (own ? ' data-frset="1" role="button" tabindex="0"' : '') +
        ' title="' + esc('Fridge compressor jumpered on terminals C & T, 100% duty' + since + (own ? '. Tap to change when the jumper is pulled.' : '')) + '">' +
        '<div class="frjumpbox"><div class="frjumpline">C and T Jumpered</div>' +
        '<div class="frjumpsub">100% duty' + (own ? ' · tap to change' : '') + '</div></div></div>';
    }
    return '<div class="frthermo' + (own ? ' tap' : '') + (off ? ' froff' : '') + '"' + (own ? ' data-frset="1" role="button" tabindex="0"' : '') +
      ' title="' + esc((off ? 'Fridge Off' : frStepLabel(st)) + since + (own ? (off ? '. Tap to record the setting when it is back on.' : '. Tap to match the lights on the fridge.') : '')) + '">' + thermoSVG(st, 'fr') +
      '<div class="frthcap">' + esc(off ? 'Off' : frStepLabel(st)) + (own ? ' · tap to set' : '') + '</div></div>';
  }
  function frOpenSetDlg() {
    if (!isOwner() || document.querySelector('.frsetdlg')) return;
    var cur = frSettingStep(), jump = frIsJumpered(), opts = '';
    for (var st = 9; st >= 1; st--) opts += '<button type="button" class="frsetopt' + (!jump && st === cur ? ' sel' : '') + '" data-frstep="' + st + '">' + thermoSVG(st, 'p' + st) + '<span>' + esc(frStepLabel(st)) + '</span></button>';
    opts += '<button type="button" class="frsetopt froffopt' + (!jump && cur === 0 ? ' sel' : '') + '" data-frstep="0" aria-pressed="' + (!jump && cur === 0) + '">' + thermoSVG(0, 'p0') + '<span>Off</span></button>';   // record the fridge switched off (defrost)
    opts += '<button type="button" class="frsetopt frjumpopt' + (jump ? ' sel' : '') + '" data-frjump="1" aria-pressed="' + jump + '"><span class="frjumpbadge">Jumpered</span><span class="frjumpoptsub">C–T, 100% duty</span></button>';   // compressor jumpered on terminals C & T
    var el = document.createElement('div');
    el.className = 'frsetdlg';
    el.innerHTML = '<div class="frsetbox" role="dialog" aria-label="Record fridge thermostat setting"><div class="frsethd">Which lights are on?</div>' +
      '<div class="frsetnote">Tap the pattern that matches the fridge panel. This only records the setting so the duty cycle is compared with the usual for it. It does not change the fridge. Tap Off if the fridge is switched off, for example for a defrost. Tap Jumpered if the compressor is jumpered on terminals C &amp; T (100% duty); tap the thermostat step again once the jumper is pulled.</div>' +
      '<div class="frsetgrid">' + opts + '</div><div class="frsetft"><span class="frseterr"></span><button type="button" data-frclose="1">Cancel</button></div></div>';
    document.body.appendChild(el);
    el.addEventListener('click', function (ev) {
      var t = ev.target;
      if (t === el || (t.closest && t.closest('[data-frclose]'))) { el.remove(); return; }
      var jb = t.closest ? t.closest('[data-frjump]') : null;
      var b = t.closest ? t.closest('[data-frstep]') : null;
      if ((!b && !jb) || el.dataset.busy) return;
      el.dataset.busy = '1';
      el.querySelector('.frseterr').textContent = 'Saving…';
      postJSON('/api/fridge-setting', jb ? { jumpered: true } : { step: +b.dataset.frstep }).then(function (j) {
        DUTY = j; el.remove(); if (DATA) render(DATA);
      }).catch(function (e) { delete el.dataset.busy; el.querySelector('.frseterr').textContent = 'Not saved: ' + (e && e.message ? e.message : e); });
    });
  }
  document.addEventListener('click', function (ev) {
    var t = ev.target && ev.target.closest ? ev.target.closest('[data-frset]') : null;
    if (t) frOpenSetDlg();
  });
  /* Freezer dial knob (Isotherm CR90F; the owner, Dec 16, 2026: dial 0 = off, 7 = max cold). Not sensed: recorded by hand. */
  var FZSET = null;
  function loadFzSet() {
    fetch('/api/freezer-setting', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { FZSET = j; if (currentPage() === 'fridge') scheduleRender(); }).catch(function () {});
  }
  function fzSetValue() { var v = FZSET && FZSET.setting ? +FZSET.setting.value : 5; return (v >= 0 && v <= 7) ? v : 5; }
  function fzLabel(v) { return v === 0 ? 'Off' : v === 7 ? 'Max cold' : 'Setting ' + v + ' of 7'; }
  function knobSVG(v, uid) {
    var cx = 44, cy = 43, i, o = [];
    function pt(r, k) { var a = (-135 + k * (270 / 7)) * Math.PI / 180; return [cx + r * Math.sin(a), cy - r * Math.cos(a)]; }
    o.push('<svg class="knob" viewBox="0 0 88 84" width="88" height="84" role="img" aria-label="Freezer dial, ' + esc(v + ' of 7, ' + fzLabel(v)) + '">');
    for (i = 0; i <= 7; i++) {
      var t1 = pt(25, i), t2 = pt(28.5, i), n = pt(36.5, i);
      o.push('<line class="ktick" x1="' + t1[0].toFixed(1) + '" y1="' + t1[1].toFixed(1) + '" x2="' + t2[0].toFixed(1) + '" y2="' + t2[1].toFixed(1) + '" stroke-width="' + (i === v ? 2 : 1.2) + '"/>');
      o.push('<text class="knum' + (i === v ? ' cur' : '') + '" x="' + n[0].toFixed(1) + '" y="' + (n[1] + 3.4).toFixed(1) + '" text-anchor="middle" font-size="' + (i === v ? 11 : 9.5) + '">' + i + '</text>');
    }
    o.push('<circle class="kface" cx="' + cx + '" cy="' + cy + '" r="21" stroke-width="1.2"/>');
    o.push('<circle cx="' + cx + '" cy="' + cy + '" r="16.5" fill="none" stroke="#ffffff" stroke-opacity=".07"/>');
    var p1 = pt(6, v), p2 = pt(18, v);
    o.push('<line class="kptr" x1="' + p1[0].toFixed(1) + '" y1="' + p1[1].toFixed(1) + '" x2="' + p2[0].toFixed(1) + '" y2="' + p2[1].toFixed(1) + '" stroke-width="3.2" stroke-linecap="round"/>');
    o.push('<circle class="kdot" cx="' + cx + '" cy="' + cy + '" r="2.6"/>');
    o.push('</svg>');
    return o.join('');
  }
  function fzKnobBlock() {
    var v = fzSetValue(), own = isOwner();
    var since = FZSET && FZSET.setting && FZSET.setting.since_et ? ' since ' + FZSET.setting.since_et : '';
    return '<div class="fzknob' + (own ? ' tap' : '') + '"' + (own ? ' data-fzset="1" role="button" tabindex="0"' : '') +
      ' title="' + esc('Freezer dial ' + v + ': ' + fzLabel(v) + since + (own ? '. Tap to match the dial on the freezer.' : '')) + '">' + knobSVG(v, 'fz') +
      '<div class="frthcap">Dial ' + v + (v === 0 ? ' · off' : v === 7 ? ' · max' : '') + (own ? ' · tap to set' : '') + '</div></div>';
  }
  function fzOpenSetDlg() {
    if (!isOwner() || document.querySelector('.frsetdlg')) return;
    var cur = fzSetValue(), opts = '';
    for (var v = 0; v <= 7; v++) opts += '<button type="button" class="frsetopt' + (v === cur ? ' sel' : '') + '" data-fzval="' + v + '">' + knobSVG(v, 'fp' + v) + '<span>' + v + ' · ' + esc(fzLabel(v)) + '</span></button>';
    var el = document.createElement('div');
    el.className = 'frsetdlg';
    el.innerHTML = '<div class="frsetbox" role="dialog" aria-label="Record freezer dial setting"><div class="frsethd">Where is the freezer dial?</div>' +
      '<div class="frsetnote">Tap the position that matches the freezer dial. 0 is off, 7 is max cold. This only records the setting. It does not change the freezer.</div>' +
      '<div class="fzsetgrid">' + opts + '</div><div class="frsetft"><span class="frseterr"></span><button type="button" data-fzclose="1">Cancel</button></div></div>';
    document.body.appendChild(el);
    el.addEventListener('click', function (ev) {
      var t = ev.target;
      if (t === el || (t.closest && t.closest('[data-fzclose]'))) { el.remove(); return; }
      var b = t.closest ? t.closest('[data-fzval]') : null;
      if (!b || el.dataset.busy) return;
      el.dataset.busy = '1';
      el.querySelector('.frseterr').textContent = 'Saving…';
      postJSON('/api/freezer-setting', { value: +b.dataset.fzval }).then(function (j) {
        FZSET = j; el.remove(); if (DATA) render(DATA);
      }).catch(function (e) { delete el.dataset.busy; el.querySelector('.frseterr').textContent = 'Not saved: ' + (e && e.message ? e.message : e); });
    });
  }
  document.addEventListener('click', function (ev) {
    var t = ev.target && ev.target.closest ? ev.target.closest('[data-fzset]') : null;
    if (t) fzOpenSetDlg();
  });
//# sourceURL=/js/power-detail.js
