/* Boat dashboard app - js/engines.js: Engines tab.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Engines tab. Display only. Charge = live alternator current per engine; the rest are placeholders until engine sensors exist. ---------- */
  function pageEngines(d) {
    var en = d.engines || {}, al = d.alternators || {};
    function one(title, side) {
      var st = en.value || '--', on = /^(on|running|yes)$/i.test(String(st));
      var amps = num(al[side + '_a']) ? Math.round(al[side + '_a']) + ' A' : '--';
      var EH = ENG_H && ENG_H[side] ? ENG_H[side] : {};
      var hrs = num(EH.hours) ? Number(EH.hours).toFixed(1) + ' h' : '--';
      // live start battery voltage per engine.
      var esb = (d.start_batteries || {})[side] || {};
      var ebatt = num(esb.value) ? Number(esb.value).toFixed(2) + ' V' : '--';
      var rows = [['Charge', amps], ['Start battery', ebatt], ['Fuel burn', '--'], ['Hours', hrs]];
      var engOn = num(EH.rpm) ? Number(EH.rpm) > 0 : on;
      var showTemp = engOn && num(EH.coolant_f);
      var tst = '--', tcls = '';
      if (showTemp) {
        var tf = Number(EH.coolant_f);
        if (tf > 200) { tst = 'Hot'; tcls = ' bad'; } else if (tf >= 160) { tst = 'Warm'; tcls = ' ok'; } else { tst = 'Cool'; }
      }
      var oil = (ENG_H && ENG_H.oil) || {}, oc = oil[side] || {};
      var oilV = '-- h left', oilCls = '', oilNote = 'last change not set';
      if (num(oc.last_change_h) && num(oil.interval_h) && num(EH.hours)) {
        var rem = Number(oc.last_change_h) + Number(oil.interval_h) - Number(EH.hours);
        oilNote = '';
        if (rem <= 0) { oilV = 'OVERDUE by ' + Math.abs(rem).toFixed(1) + ' h'; oilCls = ' oilbad'; }
        else { oilV = rem.toFixed(1) + ' h left'; if (rem < 25) oilCls = ' oilwarn'; }
      }
      return card(title, I.engine, '<div class="engst"><span class="pill' + (on ? ' ok' : '') + '">' + esc(st) + '</span></div>' +
        '<div class="kv"><span class="k">RPM</span><span class="v">' + (num(EH.rpm) ? String(Math.round(EH.rpm)) : '--') + '</span></div>' +
        '<div class="kv"><span class="k">Temperature</span><span class="v">' + (showTemp ? Math.round(EH.coolant_f) + ' \u00b0F' : '--') + '</span></div>' +
        (showTemp ? '<div class="engtst"><span class="pill' + tcls + '">' + tst + '</span></div>' : '') +
        rows.map(function (r) { return '<div class="kv"><span class="k">' + r[0] + '</span><span class="v">' + esc(r[1]) + '</span></div>' +
          (r[0] === 'Hours' && num(EH.hours) ? '<div class="note engdue">' + (EH.hours_src === 'live' ? 'live' : 'last run ' + esc(EH.last_run_label || '?')) + '</div>' : ''); }).join('') +
        '<div class="kv"><span class="k">Next oil change</span><span class="v' + oilCls + '">' + esc(oilV) + '</span></div>' + (oilNote ? '<div class="note engdue">' + oilNote + '</div>' : '') +
        asof([['Engines', en], ['Alternators', al]].concat(num(esb.value) ? [['Start battery', esb]] : [])), null, 'engcard');
    }
    // Diesel fuel card at the bottom, same source as the Home Fuel section (/api/data fuel).
    var fu = d.fuel || {};
    // AT-218 (the owner approved Dec 16, 2026): gallons beside the % on one line, label line reads only "Fuel", as on Home.
    var diesel = card('Fuel', I.drop, '<div class="kv engfuel"><span class="k">Fuel</span><span class="engfuelrow"><span class="v">' + (num(fu.value) ? Number(fu.value).toFixed(1) + '<span class="u"> %</span>' : '--') + '</span>' +
      (num(fuelGal(fu)) ? '<span class="engfuelgal">' + f(fuelGal(fu), 1) + ' gal</span>' : '') + '</span></div>' +
      asof([['Fuel', fu]]), null, 'engcard dieselfuel');
    return '<div class="engcols">' + one('Port engine', 'port') + one('Starboard engine', 'stbd') + '</div>' + enginesGeneratorCard(d) + diesel;
  }
  var GEN_HIST_OPEN = false;
  function enginesGeneratorCard(d) {
    try {
      var G = (d && d.generator_card) || {};
      var gen = (d && d.generator) || {};
      var sb = ((d && d.start_batteries) || {}).generator || {};
      var on = G.running === true || /^(yes|on|running)$/i.test(String(gen.value || ''));
      var st = G.running === true || G.running === false ? (on ? 'On' : 'Off') : (gen.value === 'Yes' ? 'On' : (gen.value === 'No' ? 'Off' : '--'));
      var hrs = num(G.hours) ? Number(G.hours).toFixed(1) + ' h' : '--';
      var hrsNote = '';
      if (num(G.hours) && G.hours_basis_label) {
        hrsNote = (G.hours_estimated ? 'estimated · ' : '') + 'based on ' + G.hours_basis_label + ' reading';
      } else if (G.note) {
        hrsNote = G.note;
      }
      var oilV = '-- h left', oilCls = '', oilNote = '';
      if (num(G.oil_hours_left)) {
        var rem = Number(G.oil_hours_left);
        if (rem <= 0) { oilV = 'OVERDUE by ' + Math.abs(rem).toFixed(1) + ' h'; oilCls = ' oilbad'; }
        else { oilV = rem.toFixed(1) + ' h left'; if (rem < 25) oilCls = ' oilwarn'; }
      } else if (G.oil_last_change_h == null) {
        oilNote = 'last change not set';
      }
      var cool = num(G.coolant_f) ? Math.round(G.coolant_f) + ' \u00b0F' : '--';
      var coolNote = G.coolant_label ? G.coolant_label + ' reading' : '';
      var oilp = num(G.oil_psi) ? Math.round(G.oil_psi) + ' psi' : '--';
      var oilpNote = G.oil_psi_label ? G.oil_psi_label + ' reading' : '';
      var bv = num(G.start_batt_v) ? G.start_batt_v : (num(sb.value) ? sb.value : null);
      var batt = num(bv) ? Number(bv).toFixed(2) + ' V' : '--';
      var hist = Array.isArray(G.readings) ? G.readings : [];
      var histBtn = '<button type="button" class="genhistbtn" id="genhistbtn" aria-expanded="' + (GEN_HIST_OPEN ? 'true' : 'false') + '">' +
        (GEN_HIST_OPEN ? 'Hide past readings' : 'Past readings') + '</button>';
      var histHtml = '';
      if (GEN_HIST_OPEN) {
        if (!hist.length) histHtml = '<div class="note">No past panel readings.</div>';
        else histHtml = '<div class="genhist">' + hist.slice().reverse().map(function (r) {
          var bits = [];
          if (num(r.hours)) bits.push(Number(r.hours).toFixed(1) + ' h');
          if (num(r.coolant_f)) bits.push(Math.round(r.coolant_f) + ' \u00b0F');
          if (num(r.oil_psi)) bits.push(Math.round(r.oil_psi) + ' psi');
          if (num(r.panel_batt_v)) bits.push(Number(r.panel_batt_v).toFixed(1) + ' V panel');
          return '<div class="genhistrow"><div class="genhistwhen">' + esc(r.when_label || r.date_label || '') + '</div>' +
            '<div class="genhistvals">' + esc(bits.join(' · ') || '--') + (r.note ? ' · ' + esc(r.note) : '') + '</div></div>';
        }).join('') + '</div>';
      }
      var asofParts = [];
      if (sb && (sb.value !== null && sb.value !== undefined)) asofParts.push(['Start battery', sb]);
      return card('Generator', I.engine,
        '<div class="engst"><span class="pill' + (on ? ' ok' : '') + '">' + esc(st) + '</span></div>' +
        '<div class="gengrid">' +
          '<div class="kv"><span class="k">Generator hours</span><span class="v">' + esc(hrs) + '</span>' +
            (hrsNote ? '<div class="note engdue">' + esc(hrsNote) + '</div>' : '') + '</div>' +
          '<div class="kv"><span class="k">Next oil change</span><span class="v' + oilCls + '">' + esc(oilV) + '</span>' +
            (oilNote ? '<div class="note engdue">' + esc(oilNote) + '</div>' : '') + '</div>' +
          '<div class="kv"><span class="k">Coolant</span><span class="v">' + cool + '</span>' +
            (coolNote ? '<div class="note engdue">' + esc(coolNote) + '</div>' : '') + '</div>' +
          '<div class="kv"><span class="k">Oil pressure</span><span class="v">' + oilp + '</span>' +
            (oilpNote ? '<div class="note engdue">' + esc(oilpNote) + '</div>' : '') + '</div>' +
          '<div class="kv"><span class="k">Start battery</span><span class="v">' + esc(batt) + '</span></div>' +
        '</div>' + histBtn + histHtml + asof(asofParts), null, 'engcard gencardeng');
    } catch (e) {
      return card('Generator', I.engine, '<div class="note">Generator readings unavailable.</div>', null, 'engcard gencardeng');
    }
  }
  document.addEventListener('click', function (ev) {
    var t = ev.target;
    while (t && t !== document) {
      if (t.id === 'genhistbtn') {
        GEN_HIST_OPEN = !GEN_HIST_OPEN;
        if (DATA) { var ep = document.getElementById('enginesp'); if (ep) ep.innerHTML = pageEngines(DATA.data || {}); }
        return;
      }
      t = t.parentNode;
    }
  });
  function pageWater(d) {
    var wa = d.fresh_water || {};
    var daysTxt = (wa.days_left !== null && wa.days_left !== undefined ? '<div class="fwstrip-days">About ' + wa.days_left + (wa.days_left === 1 ? ' day' : ' days') + ' left at current usage</div>' : '');
    /* compact full-width Fresh water strip (circle graph, %, gallons, days left) over full-width current/last production card. */
    var fwHtml = '<div class="card fwstrip"><div class="ch"><span class="ic">' + I.drop + '</span><h2>Fresh water</h2></div>' +
      '<div class="fwstrip-row"><div class="fwstrip-main">' + smallRing(num(wa.pct) ? wa.pct / 100 : 0) +
      '<div class="wfvalrow"><div class="val md">' + (num(wa.pct) ? wa.pct + '<span class="u">%</span>' : '--') + '</div>' +
      (num(wa.value) ? '<span class="wfgal">' + f(wa.value, 1) + ' gal</span>' : '') + '</div></div>' +
      daysTxt + '</div>' + asof([['Fresh water', wa]]) + '</div>';
    var h = fwHtml + waterMakerSection();
    h += '<div id="wmhistbox" class="wmhistbox">' + wmHistoryHtml() + '</div>';
    return h;
  }
//# sourceURL=/js/engines.js
