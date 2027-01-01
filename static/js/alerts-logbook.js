/* Boat dashboard app - js/alerts-logbook.js: owner alert limits and the self-filling logbook. */
'use strict';
  var ALERTS = null, LOGBOOK = null, LB_EDIT = null;

  function ownerNow() {
    try { return typeof isOwner === 'function' && isOwner(); } catch (e) { return false; }
  }
  function limNum(v, d) {
    var n = Number(v);
    return isFinite(n) ? n : d;
  }
  function alertLimits() {
    var d = (typeof DATA !== 'undefined' && DATA && DATA.data && DATA.data.alert_limits) || {};
    return {
      fridge: limNum(d.fridge_f, 55),
      freezer: limNum(d.freezer_f, 42),
      chest: limNum(d.chest_f, 25)
    };
  }
  function fmtLim(n) {
    var x = Number(n);
    if (!isFinite(x)) return '--';
    return (Math.round(x * 10) / 10).toString();
  }

  function alertsCardHtml(j) {
    if (!j || !j.values) return '<div class="card"><div class="note">Alert limits could not be loaded.</div></div>';
    var v = j.values, specs = j.specs || {};
    function row(key, unit, shown) {
      var spec = specs[key] || {};
      var val = shown != null ? shown : v[key];
      return '<label class="alrow"><span class="allab">' + esc(spec.label || key) + '</span>' +
        '<span class="alin"><input class="pinin alinp" data-al="' + esc(key) + '" inputmode="decimal" value="' + esc(val) + '">' +
        '<span class="alu">' + esc(unit) + '</span></span></label>';
    }
    var hist = (j.history || []).slice().reverse().slice(0, 8).map(function (h) {
      var keys = Object.keys(h.changed || {});
      var what = h.reset ? 'Reset to defaults' : (keys.length ? keys.length + ' limit' + (keys.length === 1 ? '' : 's') + ' changed' : 'Saved');
      return '<div class="note">' + esc(h.time_et || '') + ' · ' + esc(what) + '</div>';
    }).join('') || '<div class="note">No changes yet. Defaults match the current alerts.</div>';
    var on = v.baro_enabled !== false;
    var logOnly = !!v.baro_log_only;
    return card('Alert limits', I.nav,
      '<div class="algrid">' +
        row('fridge_hard_f', '°F') +
        row('fridge_margin_f', '°F') +
        row('freezer_hard_f', '°F') +
        row('chest_hard_f', '°F') +
        row('soc_caution', '%') +
        row('soc_critical', '%') +
        row('soc_high', '%') +
        row('water_low_pct', '%') +
        row('baro_notice_hpa', 'inHg', v.baro_notice_inhg) +
        row('baro_strong_hpa', 'inHg', v.baro_strong_inhg) +
      '</div>' +
      '<div class="alflags">' +
        '<label class="sw"><input type="checkbox" id="baroen"' + (on ? ' checked' : '') + '> Falling barometer alert on</label>' +
        '<label class="sw"><input type="checkbox" id="barolog"' + (logOnly ? ' checked' : '') + '> Log only, do not send</label>' +
      '</div>' +
      '<div class="albtns"><button type="button" class="wbtn" id="alsave">Save limits</button>' +
      '<button type="button" class="wbtn" id="alreset">Reset to defaults</button></div>' +
      '<p class="note" id="almsg"></p>' +
      '<div class="alhist"><div class="lab">Recent changes</div>' + hist + '</div>');
  }

  function alertsLoad() {
    if (!ownerNow()) return;
    fetch('/api/alert-thresholds', { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { if (r.status === 403) throw new Error('Owners only'); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { ALERTS = j; alertsPlace(); })
      .catch(function () { ALERTS = { error: true }; alertsPlace(); });
  }
  function alertsPlace() {
    var host = document.getElementById('alertlimits');
    if (!host) return;
    if (!ownerNow()) { host.innerHTML = ''; return; }
    host.innerHTML = ALERTS && !ALERTS.error ? alertsCardHtml(ALERTS) : '<div class="card"><div class="note">Alert limits could not be loaded.</div></div>';
    alertsBind();
  }
  function alertsCollect() {
    var body = {};
    Array.prototype.forEach.call(document.querySelectorAll('[data-al]'), function (inp) {
      var key = inp.getAttribute('data-al');
      if (key === 'baro_notice_hpa') body.baro_notice_inhg = inp.value;
      else if (key === 'baro_strong_hpa') body.baro_strong_inhg = inp.value;
      else body[key] = inp.value;
    });
    var en = document.getElementById('baroen'), lg = document.getElementById('barolog');
    if (en) body.baro_enabled = !!en.checked;
    if (lg) body.baro_log_only = !!lg.checked;
    return body;
  }
  function alertsBind() {
    var save = document.getElementById('alsave'), reset = document.getElementById('alreset');
    if (save) save.onclick = function () {
      var msg = document.getElementById('almsg');
      postJSON('/api/alert-thresholds', alertsCollect()).then(function (j) {
        ALERTS = j; alertsPlace();
        if (typeof DATA !== 'undefined' && DATA && DATA.data) DATA.data.alert_limits = j.display;
        var m = document.getElementById('almsg'); if (m) m.textContent = 'Saved.';
      }).catch(function (e) { if (msg) msg.textContent = e.message; });
    };
    if (reset) reset.onclick = function () {
      if (!confirm('Reset every alert limit to the default?')) return;
      postJSON('/api/alert-thresholds/reset', {}).then(function (j) {
        ALERTS = j; alertsPlace();
        if (typeof DATA !== 'undefined' && DATA && DATA.data) DATA.data.alert_limits = j.display;
      }).catch(function (e) { var m = document.getElementById('almsg'); if (m) m.textContent = e.message; });
    };
  }

  function stampBits(st) {
    st = st || {};
    var bits = [];
    function add(label, field, fmt) {
      if (!field || field.value === null || field.value === undefined) return;
      bits.push(label + ' ' + fmt(field));
    }
    add('Position', st.position, function (f) {
      var v = f.value || {};
      return (v.lat != null && v.lon != null) ? (Number(v.lat).toFixed(3) + ', ' + Number(v.lon).toFixed(3)) : '';
    });
    add('Wind', st.wind, function (f) { return fmtLim(f.value) + ' kn' + (f.dir_deg != null ? ' ' + f.dir_deg + '°' : ''); });
    add('Barometer', st.barometer, function (f) { return Number(f.value).toFixed(3) + ' inHg'; });
    add('Depth', st.depth, function (f) { return fmtLim(f.value) + ' ft'; });
    add('Port engine', st.port_engine_hours, function (f) { return fmtLim(f.value) + ' h'; });
    add('Starboard engine', st.starboard_engine_hours, function (f) { return fmtLim(f.value) + ' h'; });
    add('Generator hours', st.generator_hours, function (f) { return fmtLim(f.value) + ' h' + (f.estimated ? ' est.' : ''); });
    add('Charge', st.soc, function (f) { return fmtLim(f.value) + '%'; });
    add('Fuel', st.fuel, function (f) { return fmtLim(f.value) + '%'; });
    add('Water', st.water, function (f) {
      var gal = f.value != null ? fmtLim(f.value) + ' gal' : '';
      var pct = f.pct != null ? fmtLim(f.pct) + '%' : '';
      return gal && pct ? gal + ' · ' + pct : (gal || pct);
    });
    return bits;
  }
  function logbookHtml(j) {
    var checks = (j && j.checks) || [];
    var entries = (j && j.entries) || [];
    var h = '<div class="card" id="logbookcard"><div class="ch"><h2>Logbook</h2></div>';
    if (checks.length) {
      h += '<div class="lbchecks"><div class="lab">Suggested checks from the last passage</div>';
      checks.forEach(function (c) {
        h += '<div class="lbcheck"><div><b>' + esc(c.engine) + '</b> · ' + esc(c.message || c.path) +
          (c.count > 1 ? ' <span class="note">(' + c.count + ' times)</span>' : '') + '</div>' +
          '<div class="albtns"><button type="button" class="wbtn small" data-lbkeep="' + esc(c.id) + '">Keep</button>' +
          '<button type="button" class="wbtn small" data-lbdismiss="' + esc(c.id) + '">Dismiss</button></div></div>';
      });
      h += '</div>';
    }
    h += '<label class="lblab">Note<textarea id="lbnote" class="lbnote" maxlength="400" rows="3" placeholder="Added 10 gal water from jerry cans"></textarea></label>';
    h += '<label class="lblab">Time <span class="note">(leave blank for now)</span><input id="lbtime" class="pinin" type="datetime-local"></label>';
    h += '<div class="albtns"><button type="button" class="wbtn" id="lbsave">' + (LB_EDIT ? 'Save changes' : 'Save entry') + '</button>';
    if (LB_EDIT) h += '<button type="button" class="wbtn" id="lbcancel">Cancel</button>';
    h += '</div><p class="note" id="lbmsg"></p>';
    if (!entries.length) h += '<div class="note">No log entries yet.</div>';
    entries.forEach(function (e) {
      var bits = stampBits(e.stamp);
      h += '<div class="lbent"><div class="lbwhen">' + esc(e.time_et || e.time_utc || '') + (e.edited ? ' · edited' : '') + '</div>' +
        '<div class="lbnoteout">' + esc(e.note) + '</div>' +
        (bits.length ? '<div class="lbstamp">' + bits.map(function (b) { return '<span>' + esc(b) + '</span>'; }).join('') + '</div>' : '<div class="note">No recorded readings for this time.</div>') +
        '<div class="albtns"><button type="button" class="wbtn small" data-lbedit="' + esc(e.id) + '">Edit</button>' +
        '<button type="button" class="wbtn small" data-lbdel="' + esc(e.id) + '">Delete</button></div></div>';
    });
    h += '</div>';
    return h;
  }
  function logbookLoad() {
    var host = document.getElementById('logbookp');
    if (!host) return;
    if (!ownerNow()) { host.innerHTML = ''; return; }
    fetch('/api/logbook', { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { if (r.status === 403) throw new Error('Owners only'); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { LOGBOOK = j; host.innerHTML = logbookHtml(j); logbookBind(); })
      .catch(function () { host.innerHTML = ''; });
  }
  function logbookBind() {
    var save = document.getElementById('lbsave');
    if (save) save.onclick = function () {
      var note = (document.getElementById('lbnote') || {}).value;
      var tm = (document.getElementById('lbtime') || {}).value;
      var body = { note: note };
      if (tm) body.time = tm;
      var req = LB_EDIT ? postJSON('/api/logbook/edit', { id: LB_EDIT, note: note, time: tm || undefined, restamp: !!tm })
        : postJSON('/api/logbook/add', body);
      req.then(function () { LB_EDIT = null; logbookLoad(); })
        .catch(function (e) { var m = document.getElementById('lbmsg'); if (m) m.textContent = e.message; });
    };
    var cancel = document.getElementById('lbcancel');
    if (cancel) cancel.onclick = function () { LB_EDIT = null; logbookLoad(); };
  }
  document.addEventListener('click', function (e) {
    var t = e.target.closest ? e.target.closest('button') : null;
    if (!t) return;
    if (t.dataset.lbdel) {
      if (!confirm('Delete this log entry?')) return;
      postJSON('/api/logbook/delete', { id: t.dataset.lbdel }).then(logbookLoad).catch(function (er) { alert(er.message); });
    }
    if (t.dataset.lbedit && LOGBOOK) {
      var ent = (LOGBOOK.entries || []).filter(function (x) { return x.id === t.dataset.lbedit; })[0];
      if (!ent) return;
      LB_EDIT = ent.id;
      var host = document.getElementById('logbookp');
      if (host) { host.innerHTML = logbookHtml(LOGBOOK); logbookBind(); }
      var n = document.getElementById('lbnote'); if (n) n.value = ent.note || '';
    }
    if (t.dataset.lbkeep) postJSON('/api/logbook/keep-check', { id: t.dataset.lbkeep }).then(logbookLoad);
    if (t.dataset.lbdismiss) postJSON('/api/logbook/dismiss-check', { id: t.dataset.lbdismiss }).then(logbookLoad);
  });

  window.alertsPlace = alertsPlace;
  window.alertsLoad = alertsLoad;
  window.logbookLoad = logbookLoad;
  window.alertLimits = alertLimits;
//# sourceURL=/js/alerts-logbook.js
