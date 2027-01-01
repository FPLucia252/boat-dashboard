/* Boat dashboard app - js/owner.js: Enrollment, welcome card, owner page.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- enrollment, welcome card, owner page ---------- */
  var SESSION = null;
  function csrf() { return (SESSION && SESSION.csrf) || ''; }
  function postJSON(url, body) {
    return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-Boat-CSRF': csrf() },
      body: JSON.stringify(body || {}) }).then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status)); return j; }); });
  }
  function loadSession() {
    return fetch('/api/session', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { return r.json(); })
      .then(function (j) { SESSION = j; showWelcome(); showPinGate(); renderTabs(); var _h0 = (location.hash || '').replace(/^#\/?/, '').split('?')[0].split('/')[0]; if (_h0 === 'cameras' || _h0 === 'maintenance') route(); if (currentPage() === 'owner') renderOwner(); else if (typeof DATA !== 'undefined' && DATA) render(DATA); if (typeof rpRender === 'function' && RP_OWNER_SEEN !== rpOwner()) rpRender(); }).catch(function () {});
  }
  function fmtEt(iso) {
    if (!iso) return '--';
    var d = new Date(iso);
    if (isNaN(d)) return esc(iso);
    return d.toLocaleString('en-US', { timeZone: 'America/Nassau', weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) + ' ET';
  }
  // Global owner PIN gate: an owner-tier device without a recent PIN sees this on every tab.
  function showPinGate() {
    var old = document.getElementById('pingate');
    // Hidden on the Owners page, which has its own PIN box (Dec 15, 2026).
    var need = !!(SESSION && SESSION.device && SESSION.device.tier === 'owner' && SESSION.role !== 'owner' && SESSION.pin_set !== false) && currentPage() !== 'owner';
    if (!need) { if (old) old.remove(); return; }
    if (old) return;
    var el = document.createElement('div');
    el.id = 'pingate';
    el.className = 'card pingate';
    el.innerHTML = '<div class="ch"><h2>Owner PIN needed</h2></div>' +
      '<p class="note">' + esc(SESSION.device.name) + ' is an owner device. Enter the owner PIN to unlock the controls.</p>' +
      '<div class="pinrow"><input id="gatepin" type="password" inputmode="numeric" autocomplete="off" placeholder="Owner PIN"><button type="button" class="wbtn" id="gatebtn">Unlock</button></div>' +
      '<p class="note" id="gatemsg"></p>';
    var main = document.querySelector('main') || document.body;
    var ban = document.getElementById('banner');
    main.insertBefore(el, ban ? ban.nextSibling : main.firstChild);
    function go() {
      postJSON('/api/pin', { pin: document.getElementById('gatepin').value })
        .then(function (j) { SESSION = Object.assign(SESSION, j); el.remove(); return loadSession(); })
        .catch(function (e) { document.getElementById('gatemsg').textContent = e.message; });
    }
    document.getElementById('gatebtn').onclick = go;
    document.getElementById('gatepin').onkeydown = function (e) { if (e.key === 'Enter') go(); };
  }
  function showWelcome() {
    var old = document.getElementById('welcome');
    var q = new URLSearchParams(location.search);
    var want = q.get('welcome') === '1' || (SESSION && SESSION.device && SESSION.device.welcome_pending);
    if (!want || !SESSION || !SESSION.device) { if (old) old.remove(); return; }
    if (old) return;
    var el = document.createElement('div');
    el.id = 'welcome';
    el.className = 'card welcome';
    el.innerHTML = '<div class="ch"><h2>Welcome aboard, ' + esc(SESSION.device.name) + '</h2></div>' +
      '<p class="note">This phone is enrolled on Boat dashboard as ' + esc(SESSION.device.tier) + '. To get back here, open:</p>' +
      '<div class="kv"><span class="k">On the boat Wi-Fi</span><span class="v"><a href="' + esc((window.BOAT_CONFIG.BOAT_LOCAL_URL || (location.origin + '/'))) + '">' + esc((window.BOAT_CONFIG.BOAT_LOCAL_URL || (location.origin + '/'))) + '</a></span></div>' +
      (SESSION.device.tier === 'owner' || SESSION.tailscale ? '<div class="kv"><span class="k">Owners, over Tailscale</span><span class="v">' + (window.BOAT_CONFIG.BOAT_TAILSCALE_URL ? '<a href="' + esc(window.BOAT_CONFIG.BOAT_TAILSCALE_URL) + '">' + esc(window.BOAT_CONFIG.BOAT_TAILSCALE_URL) + '</a>' : 'Not configured') + '</span></div>' : '') +
      '<p class="note">Tip: to add this to your Home Screen, in Safari tap Share, then Add to Home Screen. In Chrome, tap the three-dot menu, then Add to Home Screen (or Install app).</p>' +
      '<button type="button" class="wbtn" id="wclose">Got it</button>';
    var main = document.querySelector('main') || document.body;
    main.insertBefore(el, main.firstChild);
    document.getElementById('wclose').onclick = function () {
      el.remove();
      fetch('/api/welcome-seen', { method: 'POST', credentials: 'same-origin' }).catch(function () {});
      if (q.get('welcome')) { q.delete('welcome'); history.replaceState(null, '', location.pathname + (q.toString() ? '?' + q : '') + location.hash); }
    };
  }
  function ownerShell() {
    var s = document.getElementById('page-owner');
    if (!s) {
      s = document.createElement('section');
      s.className = 'page';
      s.id = 'page-owner';
      s.innerHTML = '<div class="ptitle">Owners</div><div id="ownerp" class="detail-cols"></div>';
      document.getElementById('page-water').parentNode.appendChild(s);
    }
    return document.getElementById('ownerp');
  }
  function owThisDevice() {
    var dv = SESSION.device, role = SESSION.role === 'owner' ? 'Owner' : 'Guest', why, cls = SESSION.role === 'owner' ? 'own' : '';
    if (SESSION.tailscale && SESSION.ts_node && SESSION.ts_node.name) why = 'Owner \u2014 recognized by Tailscale as ' + SESSION.ts_node.name + (SESSION.ts_node.user ? ' (' + SESSION.ts_node.user + ')' : '');
    else if (SESSION.tailscale) why = 'Owner access over Tailscale' + (dv ? '' : ' (this device is not enrolled)');
    else if (dv && dv.tier === 'owner' && SESSION.role === 'owner') why = 'Enrolled owner device, PIN entered';
    else if (dv && dv.tier === 'owner') why = 'Enrolled owner device, PIN needed';
    else if (dv) why = 'Enrolled as a guest device';
    else why = 'Not enrolled';
    return card('This device', I.owners,
      (dv ? '<div class="owbig">' + esc(dv.name) + '</div>' : '') +
      '<div style="margin-top:6px"><span class="pill ' + cls + '">' + role + '</span></div>' +
      '<div class="note owhy">' + esc(why) + '</div>');
  }
  function owPinCard() {
    if (SESSION.role === 'owner' || !(SESSION.device && SESSION.device.tier === 'owner')) return '';
    return card('Owner PIN', I.nav,
      '<div class="pinrow"><input id="pin" type="password" inputmode="numeric" autocomplete="off" placeholder="Owner PIN"><button type="button" class="wbtn" id="pinbtn">Unlock</button></div><p class="note" id="pinmsg"></p>');
  }
  function owSteps() {
    return card('Add another device', I.nav,
      '<ol class="owsteps">' +
      '<li>On an owner device, tap Enroll a new device.</li>' +
      '<li>Open the link on the new phone while it\u2019s on the boat Wi-Fi.</li>' +
      '<li>Type a name and tap Enroll.</li>' +
      '<li>On an owner device, set the new device to Owner.</li>' +
      '<li>On the new device, open Owners and enter the PIN.</li>' +
      '</ol>' +
      '<p class="note">Home Screen: in Safari, tap Share, then Add to Home Screen. In Chrome, tap the three-dot menu, then Add to Home Screen (or Install app).</p>');
  }
  function owBindPin() {
    var b = document.getElementById('pinbtn');
    if (!b) return;
    function go() {
      postJSON('/api/pin', { pin: document.getElementById('pin').value }).then(function (j) { SESSION = Object.assign(SESSION, j); loadSession().then(renderOwner); })
        .catch(function (e) { document.getElementById('pinmsg').textContent = e.message; });
    }
    b.onclick = go;
    document.getElementById('pin').onkeydown = function (e) { if (e.key === 'Enter') go(); };
  }
  function owActive(dv) {
    var t = dv.last_seen_epoch ? dv.last_seen_epoch * 1000 : (dv.last_seen_et ? new Date(dv.last_seen_et).getTime() : NaN);
    return !dv.revoked && !isNaN(t) && (Date.now() - t) < 5 * 60 * 1000;
  }
  function renderOwner() {
    var el = ownerShell();
    if (!SESSION) { el.innerHTML = '<div class="card"><div class="note">Checking access\u2026</div></div>'; return; }
    if (SESSION.role !== 'owner') {
      el.innerHTML = owThisDevice() + owPinCard() +
        card('Enrolled devices', I.nav, '<div class="note">Owner access required</div>') +
        owSteps();
      owBindPin();
      return;
    }
    var keepPin = (document.getElementById('pinnew') || {}).value, keepCur = (document.getElementById('pincur') || {}).value;
    fetch('/api/owner/devices', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
      var me = SESSION.device && SESSION.device.id;
      var rows = (j.devices || []).map(function (dv) {
        var acts = dv.revoked ? '<span class="note">revoked ' + fmtEt(dv.revoked_et) + '</span>' :
          '<label class="sw"><input type="checkbox" data-tier="' + esc(dv.id) + '"' + (dv.tier === 'owner' ? ' checked' : '') + '> owner</label> ' +
          '<button type="button" class="wbtn small" data-revoke="' + esc(dv.id) + '">Revoke</button>';
        return '<div class="devrow' + (dv.revoked ? ' revoked' : '') + '"><div><b>' + esc(dv.name) + '</b>' + (dv.id === me ? ' <span class="note">(this device)</span>' : '') +
          ' <span class="pill' + (dv.tier === 'owner' ? ' own' : '') + '">' + esc(dv.tier) + '</span>' +
          (owActive(dv) ? ' <span class="pill active">Active now</span>' : '') +
          '<div class="note">enrolled ' + fmtEt(dv.enrolled_et) + '</div><div class="note">last seen ' + fmtEt(dv.last_seen_et) + '</div></div><div class="devacts">' + acts + '</div></div>';
      }).join('') || '<div class="note">No devices enrolled yet.</div>';
      // Tailscale-recognized devices: listed without Revoke; managed in Tailscale.
      var tsRows = (j.ts_devices || []).map(function (t) {
        return '<div class="devrow"><div><b>' + esc(t.name) + '</b>' + (t.id === j.ts_me ? ' <span class="note">(this device)</span>' : '') +
          ' <span class="pill own">Via Tailscale</span>' +
          (t.user ? '<div class="note">' + esc(t.user) + '</div>' : '') +
          '<div class="note">last seen ' + fmtEt(t.last_seen_et) + '</div></div><div class="devacts"><span class="note">Managed in Tailscale</span></div></div>';
      }).join('');
      if (tsRows) rows += '<div class="note" style="margin-top:8px">Recognized via Tailscale</div>' + tsRows;
      el.innerHTML = owThisDevice() +
        owShareWifi() +
        card('Enrolled devices', I.nav, rows + '<p class="note" id="ownmsg"></p>') +
        card('Enroll a new device', I.nav, '<button type="button" class="wbtn" id="invite">Enroll a new device</button>' +
          '<p class="note">The new device\u2019s name is typed on its own enroll page.</p><div id="qrbox"></div>') +
        owSteps() +
        card('Owner PIN', I.nav, '<p class="note">' + (j.pin_set ? 'A PIN is set.' : 'No PIN yet.') + '</p>' +
          (j.pin_set ? '<input class="pinin" id="pincur" type="password" inputmode="numeric" placeholder="Current PIN">' : '') +
          '<input class="pinin" id="pinnew" type="password" inputmode="numeric" placeholder="New PIN, 4 to 12 digits"><button type="button" class="wbtn" id="pinset">Save PIN</button><p class="note" id="pinsetmsg"></p>') +
        '<div id="alertlimits"></div>' +
      '<div class="note" style="padding:0 6px">Owner access: ' + esc(j.via || '') + '.</div>';
      if (typeof alertsLoad === 'function') alertsLoad();
      if (keepPin && document.getElementById('pinnew')) document.getElementById('pinnew').value = keepPin;
      if (keepCur && document.getElementById('pincur')) document.getElementById('pincur').value = keepCur;
      pvBindShare();
      pvLoad();
      document.getElementById('invite').onclick = function () {
        postJSON('/api/owner/invite', {}).then(function (r) {
          var qf = window.BOATQR || window.qrcodeQR; if (!qf) throw new Error('QR library did not load. Close and reopen the app.'); var q = qf(r.url), n = q.getModuleCount(), sc = 6, pad = 4, size = (n + pad * 2) * sc;
          var svg = '<svg class="qr" width="' + size + '" height="' + size + '" viewBox="0 0 ' + size + ' ' + size + '" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/>';
          for (var y = 0; y < n; y++) for (var x = 0; x < n; x++) if (q.isDark(y, x)) svg += '<rect x="' + (x + pad) * sc + '" y="' + (y + pad) * sc + '" width="' + sc + '" height="' + sc + '" fill="#000"/>';
          svg += '</svg>';
          document.getElementById('qrbox').innerHTML = svg + '<div class="note qrlink"><a href="' + esc(r.url) + '">' + esc(r.url) + '</a></div><div class="note">Works once and expires in 30 minutes.</div>';
        }).catch(function (e) { document.getElementById('qrbox').textContent = e.message; });
      };
      document.getElementById('pinset').onclick = function () {
        var cur = document.getElementById('pincur');
        postJSON('/api/owner/pin', { pin: document.getElementById('pinnew').value, current: cur ? cur.value : null })
          .then(function () { document.getElementById('pinsetmsg').textContent = 'PIN saved.'; })
          .catch(function (e) { document.getElementById('pinsetmsg').textContent = e.message; });
      };
    }).catch(function () { el.innerHTML = owThisDevice() + '<div class="card"><div class="note">Could not load the Owners page.</div></div>'; });
  }
  document.addEventListener('change', function (e) {
    var t = e.target;
    if (t && t.dataset && t.dataset.tier) {
      postJSON('/api/owner/tier', { id: t.dataset.tier, tier: t.checked ? 'owner' : 'guest' }).then(renderOwner)
        .catch(function (er) { var m = document.getElementById('ownmsg'); if (m) m.textContent = er.message; });
    }
  });
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('button[data-revoke]') : null;
    if (!b) return;
    if (!confirm('Revoke this phone? It will go back to guest access.')) return;
    postJSON('/api/owner/revoke', { id: b.dataset.revoke }).then(renderOwner).catch(function (er) { var m = document.getElementById('ownmsg'); if (m) m.textContent = er.message; });
  });

  /* ---------- Public Visitors + share read-only link/QR + guest Starlink Wi-Fi QR (the owner asked, Dec 22, 2026). Owner-only. ---------- */
  var PV_URL = window.BOAT_CONFIG.BOAT_PUBLIC_URL || (location.origin + '/');
  var PV_REF = '';
  function pvLink(ref) { ref = String(ref || '').trim(); return PV_URL + (ref ? '?ref=' + encodeURIComponent(ref) : ''); }
  function pvCopyText(text) {
    // navigator.clipboard is unavailable on plain HTTP (boat Wi-Fi http://boat-pi.local:8088), so fall back to execCommand.
    return new Promise(function (resolve) {
      function fallback() {
        var ok = false, ta = document.createElement('textarea');
        ta.value = text; ta.setAttribute('readonly', '');
        ta.style.position = 'fixed'; ta.style.top = '0'; ta.style.left = '0'; ta.style.opacity = '0'; ta.style.fontSize = '16px';
        document.body.appendChild(ta);
        try {
          ta.focus(); ta.select(); ta.setSelectionRange(0, text.length);
          ok = document.execCommand('copy');
        } catch (e) { ok = false; }
        document.body.removeChild(ta);
        resolve(ok);
      }
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function () { resolve(true); }, fallback);
      } else fallback();
    });
  }
  function pvFlash(btn, ok) {
    if (!btn) return;
    var old = btn.getAttribute('data-label') || btn.textContent;
    btn.setAttribute('data-label', old);
    btn.textContent = ok ? 'Copied' : 'Select and copy';
    clearTimeout(btn._pvT);
    btn._pvT = setTimeout(function () { btn.textContent = old; }, 1800);
    if (!ok) { var f = document.getElementById('pvurl'); if (f) { f.focus(); f.select(); } }
  }
  function owShareWifi() {
    return card('Share read-only app', I.nav,
      '<div class="pvshare">' +
      '<div class="pvurlrow"><input id="pvurl" class="pvurl" type="text" readonly value="' + esc(pvLink(PV_REF)) + '" aria-label="Public read-only app link">' +
      '<button type="button" class="wbtn pvcpy" id="pvcopy">Copy link</button></div>' +
      '<div class="pvtagrow"><label class="pvtaglab" for="pvref">Tagged share link (optional)</label>' +
      '<input id="pvref" class="pvref" type="text" maxlength="32" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Friend or boat name" value="' + esc(PV_REF) + '"></div>' +
      '<div class="pvqrs">' +
      '<div class="pvqr"><div class="pvqrh">Read-only app</div><div class="pvqrbox"><img id="pvqrapp" class="pvqrimg" alt="QR code for the read-only app link" src="/api/owner/public-qr.svg' + (PV_REF ? '?ref=' + encodeURIComponent(PV_REF) : '') + '"></div>' +
      '<div class="note pvqrs_">Scan to open the public read-only app</div></div>' +
      '<div class="pvqr" id="pvwifiwrap"><div class="pvqrh">Guest Starlink Wi-Fi</div><div class="pvqrbox"><img id="pvqrwifi" class="pvqrimg" alt="QR code for the guest Starlink Wi-Fi" src="/api/owner/wifi-qr.svg"></div>' +
      '<div class="note pvqrs_" id="pvwifissid"></div><div class="note pvqrs_">Scan with a phone camera to join Boat dashboard\u2019s Starlink Wi-Fi</div></div>' +
      '</div></div>', null, 'pvsharecard') +
    card('Public visitors', I.owners,
      '<div class="pvsum" id="pvsum"><div class="pvsumc"><div class="pvsumh">Today</div><div class="pvsumv">--</div></div>' +
      '<div class="pvsumc"><div class="pvsumh">7 Days</div><div class="pvsumv">--</div></div>' +
      '<div class="pvsumc"><div class="pvsumh">30 Days</div><div class="pvsumv">--</div></div></div>' +
      '<div class="pvrecent" id="pvrecent"><div class="note">Loading\u2026</div></div>' +
      '<div class="pvfoot"><button type="button" class="wbtn small pvrefresh" id="pvrefresh">Refresh</button><span class="note" id="pvmsg"></span></div>', null, 'pvcard');
  }
  function pvBindShare() {
    var url = document.getElementById('pvurl'), ref = document.getElementById('pvref'), cp = document.getElementById('pvcopy');
    if (!url || !cp) return;
    url.onclick = function () { url.select(); };
    function upd() {
      PV_REF = String(ref.value || '').replace(/[^A-Za-z0-9 ._-]+/g, '').slice(0, 32);
      url.value = pvLink(PV_REF.trim());
      var img = document.getElementById('pvqrapp');
      if (img) img.src = '/api/owner/public-qr.svg' + (PV_REF.trim() ? '?ref=' + encodeURIComponent(PV_REF.trim()) : '');
    }
    if (ref) ref.oninput = upd;
    cp.onclick = function () { pvCopyText(url.value).then(function (ok) { pvFlash(cp, ok); }); };
    var rb = document.getElementById('pvrefresh');
    if (rb) rb.onclick = function () { pvLoad(); };
    var wf = document.getElementById('pvqrwifi');
    if (wf) wf.onerror = function () { var w = document.getElementById('pvwifiwrap'); if (w) w.innerHTML = '<div class="note">Wi-Fi QR code not available.</div>'; };
  }
  function pvDur(s) {
    s = Number(s) || 0;
    if (s < 60) return s < 5 ? 'under 1 min' : s + ' s';
    var m = Math.round(s / 60);
    if (m < 60) return m + ' min';
    return Math.floor(m / 60) + ' h ' + (m % 60) + ' min';
  }
  function pvWhen(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return esc(iso);
    return d.toLocaleString('en-US', { timeZone: 'America/Nassau', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) + ' ET';
  }
  var PV_SHOW_BOTS = false;  // bots/scanners hidden by default (the owner asked, Dec 24, 2026)
  var PV_LAST = null;
  function pvRender(j) {
    var sm = document.getElementById('pvsum'), rc = document.getElementById('pvrecent');
    if (!sm || !rc) return;
    var S = j.summary || {};
    sm.innerHTML = [['today', 'Today'], ['d7', '7 Days'], ['d30', '30 Days']].map(function (k) {
      var v = S[k[0]] || {};
      var u = Number(v.unique) || 0, n = Number(v.visits) || 0;
      return '<div class="pvsumc"><div class="pvsumh">' + k[1] + '</div><div class="pvsumv">' + u + '</div>' +
        '<div class="pvsuml">' + (u === 1 ? 'visitor' : 'visitors') + '</div>' +
        '<div class="pvsums">' + n + (n === 1 ? ' visit' : ' visits') + '</div></div>';
    }).join('');
    PV_LAST = j;
    var all = j.recent || [];
    var bots = all.filter(function (v) { return v.is_bot; });
    var rows = PV_SHOW_BOTS ? all : all.filter(function (v) { return !v.is_bot; });
    var toggle = bots.length ? '<button type="button" class="wbtn small pvbottoggle" id="pvbottoggle" aria-pressed="' + (PV_SHOW_BOTS ? 'true' : 'false') + '">' +
      (PV_SHOW_BOTS ? 'Hide bots (' : 'Show bots (') + bots.length + ')</button>' : '';
    if (!all.length) {
      rc.innerHTML = '<div class="note pvempty">No public visits logged yet. Visits to the read-only link will show up here.</div>';
    } else if (!rows.length) {
      rc.innerHTML = '<div class="pvreshrow"><div class="pvresh">Recent visits</div>' + toggle + '</div>' +
        '<div class="note pvempty">No visits from people in the recent log.' + (bots.length ? ' Bot and scanner hits are hidden.' : '') + '</div>';
    } else {
      rc.innerHTML = '<div class="pvreshrow"><div class="pvresh">Recent visits</div>' + toggle + '</div>' + rows.map(function (v) {
        var loc = v.location ? esc(v.location) : 'Location pending';
        return '<div class="pvrow' + (v.is_bot ? ' pvbot' : '') + '"><div class="pvrowtop"><b>' + esc(v.device || 'Other') + '</b>' +
          (v.is_bot ? ' <span class="pill pvbotpill">' + (v.blocked ? 'Bot \u00b7 blocked' : 'Not a person') + '</span>' : '') +
          (v.ref ? ' <span class="pill pvrefpill">ref: ' + esc(v.ref) + '</span>' : '') +
          '<span class="pvtime">' + pvWhen(v.first_seen) + '</span></div>' +
          '<div class="note pvrowsub">' + loc + ' \u00b7 ' + pvDur(v.duration_s) + ' \u00b7 ' + (Number(v.hits) || 0) + ' requests</div>' +
          ((v.tabs && v.tabs.length) ? '<div class="pvtabs">' + v.tabs.map(function (t) { return '<span class="pvtab">' + esc(t) + '</span>'; }).join('') + '</div>' : '') +
          '</div>';
      }).join('');
    }
    var ss = document.getElementById('pvwifissid');
    if (ss && j.wifi_ssid) ss.innerHTML = 'Network: <b>' + esc(j.wifi_ssid) + '</b>';
    var m = document.getElementById('pvmsg');
    if (m) m.textContent = 'Updated ' + pvWhen(j.generated) + (j.bot_visits_30d ? ' \u00b7 ' + j.bot_visits_30d + ' link previews/bots in 30 days not counted' : '');
  }
  function pvLoad() {
    if (!document.getElementById('pvrecent')) return;
    fetch('/api/owner/visitors', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function (j) {
      pvRender(j);
      var rc = document.getElementById('pvrecent');
      if (rc && !rc._pvBotBound) {
        rc._pvBotBound = true;
        rc.addEventListener('click', function (ev) {
          var b = ev.target && ev.target.closest ? ev.target.closest('#pvbottoggle') : null;
          if (!b) return;
          PV_SHOW_BOTS = !PV_SHOW_BOTS;
          if (PV_LAST) pvRender(PV_LAST);
        });
      }
    }).catch(function (e) {
      var rc = document.getElementById('pvrecent');
      if (rc) rc.innerHTML = '<div class="note">Could not load public visitors (' + esc(e.message) + ').</div>';
    });
  }

  function compassJS(dg) { var C = 'N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW'.split(' '); return C[Math.round(((dg % 360) + 360) % 360 / 22.5) % 16]; }
//# sourceURL=/js/owner.js
