/* Boat dashboard app - js/reports.js: Reports tab.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Reports tab: links to the latest boat report, passages and boat studies (added Dec 20, 2026).
     Data: GET /api/reports, which serves ~/boat-dashboard-app/state/reports_links.json. Public, read-only (guests included). ---------- */
  var RP = null, RP_ERR = null, RP_BUSY = false;
  function rpFetch() {
    if (RP_BUSY) return Promise.resolve();
    RP_BUSY = true;
    return fetch('/api/reports', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { RP = j; RP_ERR = null; })
      .catch(function (e) { RP_ERR = String(e && e.message || e); })
      .then(function () { RP_BUSY = false; rpRender(); });
  }
  function rpUrl(u) { u = String(u || ''); return /^https:\/\//i.test(u) ? u : ''; }
  function rpOwner() { try { return typeof isOwner === 'function' && isOwner(); } catch (e) { return false; } }
  // Row: the title/main area is the link (opens in a new tab); Copy (everyone) and Delete (owners only) sit on the right.
  function rpRow(it, section, group) {
    var u = rpUrl(it && it.url);
    if (!it || !it.title || !u) return '';
    var del = rpOwner() && (section === 'passages' || section === 'studies' || section === 'live_dashboards');
    return '<div class="rprow"><a class="rplink" href="' + esc(u) + '" target="_blank" rel="noopener noreferrer">' +
      '<span class="rptext"><b>' + esc(it.title) + '</b>' + (it.subtitle ? '<small>' + esc(it.subtitle) + '</small>' : '') + '</span>' +
      '<span class="rparrow" aria-hidden="true">\u2197</span></a>' +
      '<span class="rpacts"><button type="button" class="rpact rpcopy" data-rpurl="' + esc(u) + '" aria-label="Copy link to ' + esc(it.title) + '">Copy</button>' +
      (del ? '<button type="button" class="rpact rpdel" data-rpsec="' + esc(section) + '" data-rpurl="' + esc(u) + '"' +
        (group ? ' data-rpgroup="' + esc(group) + '"' : '') + ' data-rptitle="' + esc(it.title) + '" aria-label="Remove ' + esc(it.title) + ' from the Reports page">Delete</button>' : '') +
      '</span></div>';
  }
  var RP_OWNER_SEEN = null, RP_MSG = '';
  function rpRender() {
    var host = $('reportsp');
    if (!host) return;
    if (!RP) {
      host.innerHTML = '<div class="card"><div class="note">' + (RP_ERR ? 'Reports list could not be loaded (' + esc(RP_ERR) + ').' : 'Loading reports\u2026') + '</div></div>';
      return;
    }
    RP_OWNER_SEEN = rpOwner();
    var h = '';
    var cr = RP.current_report || {};
    var cu = rpUrl(cr.url);
    h += '<div class="card rpcurrent"><div class="ch"><h2>Current boat report</h2></div>';
    if (cu) {
      h += '<div class="rpbigwrap"><a class="rpbig" href="' + esc(cu) + '" target="_blank" rel="noopener noreferrer">' +
        '<span class="rpdoc" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/><path d="M9 12h6M9 15.5h6"/></svg></span>' +
        '<span class="rptext"><b>' + esc(cr.label || cr.title || 'Latest boat report') + '</b><small>' + esc(cr.title || '') + ' \u00b7 PDF</small></span>' +
        '<span class="rpopen">Open \u2197</span></a>' +
        '<span class="rpbigacts"><button type="button" class="rpact rpcopy" data-rpurl="' + esc(cu) + '" aria-label="Copy link to the current boat report">Copy</button></span></div>';
    } else {
      h += '<div class="note">No boat report link is saved yet.</div>';
    }
    var live = (RP.live_dashboards || []).map(function (it) { return rpRow(it, 'live_dashboards'); }).join('');
    if (live) h += '<div class="rplist rplive">' + live + '</div>';
    if (RP_MSG) h += '<div class="note rpmsg">' + esc(RP_MSG) + '</div>';
    h += '</div>';
    var ps = (RP.passages || []).map(function (it) { return rpRow(it, 'passages'); }).join('');
    h += '<div class="card"><div class="ch"><h2>Passages</h2></div><div class="rplist">' + (ps || '<div class="note">No passage links yet.</div>') + '</div></div>';
    var st = RP.studies || [], groups = [], byG = {};
    st.forEach(function (it) { var g = it.group || 'Studies'; if (!byG[g]) { byG[g] = []; groups.push(g); } byG[g].push(it); });
    h += '<div class="card"><div class="ch"><h2>Boat studies</h2></div>';
    if (!groups.length) h += '<div class="note">No study links yet.</div>';
    groups.forEach(function (g) {
      h += '<div class="rpgroup">' + esc(g) + '</div><div class="rplist">' + byG[g].map(function (it) { return rpRow(it, 'studies', g); }).join('') + '</div>';
    });
    h += '</div>';
    if (RP_ERR) h += '<div class="note">Could not refresh the list (' + esc(RP_ERR) + '); showing the last loaded links.</div>';
    host.innerHTML = h;
    if (typeof logbookLoad === 'function') logbookLoad();
  }
  // Clipboard: async Clipboard API on HTTPS (Funnel); textarea + execCommand fallback for plain HTTP on Boat Wi-Fi
  // or when the Clipboard API is missing or refused. The fallback runs synchronously inside the tap so iOS allows it.
  function rpFallbackCopy(text) {
    var ta = document.createElement('textarea'), ok = false;
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.contentEditable = 'true';
    ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;padding:0;border:0;opacity:0;font-size:16px;';
    document.body.appendChild(ta);
    try {
      var sel = window.getSelection(), saved = sel && sel.rangeCount ? sel.getRangeAt(0) : null;
      ta.focus();
      ta.select();
      ta.setSelectionRange(0, text.length);
      var range = document.createRange();
      range.selectNodeContents(ta);
      if (sel) { sel.removeAllRanges(); sel.addRange(range); }
      ok = document.execCommand('copy');
      if (sel) { sel.removeAllRanges(); if (saved) sel.addRange(saved); }
    } catch (e) { ok = false; }
    ta.remove();
    return !!ok;
  }
  function rpCopiedFlash(btn, ok) {
    if (!btn) return;
    if (btn._rpTimer) clearTimeout(btn._rpTimer);
    btn.textContent = ok ? 'Copied' : 'Failed';
    btn.classList.toggle('rpcopied', !!ok);
    btn._rpTimer = setTimeout(function () { btn.textContent = 'Copy'; btn.classList.remove('rpcopied'); btn._rpTimer = null; }, 1500);
  }
  function rpCopy(url, btn) {
    if (!url) return;
    if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext) {
      navigator.clipboard.writeText(url).then(function () { rpCopiedFlash(btn, true); },
        function () { rpCopiedFlash(btn, rpFallbackCopy(url)); });
      return;
    }
    rpCopiedFlash(btn, rpFallbackCopy(url));
  }
  // In-app confirmation, same look as the Power tab confirm (.pwcfwrap). Resolves true only on Remove.
  function rpConfirmRemove(title) {
    return new Promise(function (resolve) {
      var old = document.getElementById('rpcfwrap'); if (old) old.remove();
      var w = document.createElement('div');
      w.id = 'rpcfwrap'; w.className = 'infowrap pwcfwrap';
      w.innerHTML = '<div class="infosheet pwcfbox" role="alertdialog" aria-modal="true" aria-labelledby="rpcfq">' +
        '<div class="infohd"><h2>Remove link</h2></div>' +
        '<div class="pwcfq" id="rpcfq">Remove \u2018' + esc(title) + '\u2019 from the Reports page?</div>' +
        '<div class="pwcfnote">This only removes the link from this page. The file in Google Drive or Grok Bot is not deleted.</div>' +
        '<div class="pwcfbtns"><button type="button" class="pwcfcancel" data-rpcf="0">Cancel</button><button type="button" class="pwcfok" data-rpcf="1">Remove</button></div></div>';
      var done = false;
      function finish(ok) { if (done) return; done = true; document.removeEventListener('keydown', onKey, true); w.remove(); resolve(ok); }
      function onKey(ev) { if (ev.key === 'Escape') { ev.preventDefault(); finish(false); } }
      w.addEventListener('click', function (ev) {
        var b = ev.target.closest ? ev.target.closest('[data-rpcf]') : null;
        if (b) { finish(b.getAttribute('data-rpcf') === '1'); return; }
        if (ev.target === w) finish(false);
      });
      document.addEventListener('keydown', onKey, true);
      document.body.appendChild(w);
      var c = w.querySelector('.pwcfcancel'); if (c) c.focus();
    });
  }
  function rpDelete(btn) {
    if (!rpOwner()) return;
    var sec = btn.getAttribute('data-rpsec'), url = btn.getAttribute('data-rpurl');
    var grp = btn.getAttribute('data-rpgroup'), title = btn.getAttribute('data-rptitle') || 'this link';
    rpConfirmRemove(title).then(function (ok) {
      if (!ok) return;
      var body = { section: sec, url: url };
      if (grp) body.group = grp;
      RP_MSG = '';
      btn.disabled = true;
      return postJSON('/api/reports/delete', body).then(function (j) {
        if (j && j.data) { RP = j.data; RP_ERR = null; }
        else { return rpFetch(); }
      }).catch(function (e) {
        RP_MSG = 'Could not remove \u2018' + title + '\u2019 (' + String(e && e.message || e) + ').';
      }).then(function () { rpRender(); });
    });
  }
  (function () {
    var host = $('reportsp');
    if (!host) return;
    host.addEventListener('click', function (ev) {
      var t = ev.target;
      var c = t.closest ? t.closest('.rpcopy') : null;
      if (c) { ev.preventDefault(); rpCopy(c.getAttribute('data-rpurl'), c); return; }
      var d = t.closest ? t.closest('.rpdel') : null;
      if (d) { ev.preventDefault(); rpDelete(d); }
    });
  })();

  // Startup: fetch core state + ONLY the active tab via route() -> refreshVisibleTab(false).
  // Eliminates 15+ background fetches (including 648 KB neighbor-anchors & 186 KB weather) on initial load.
  load();
  loadSession();
  loadAlarm();
  route();
  setInterval(pollWhen(['water'], loadWmHistory), 300000);
  setInterval(pollWhen(['home'], loadAnchorLight), 60000);
  setInterval(pollWhen(['anchor'], loadNB), 60000);
  setInterval(pollWhen(['engines'], loadEngHours), 60000);
  setInterval(pollWhen(['fridge'], loadDuty), 300000);
  setInterval(pollWhen(['fridge'], loadFDuty), 300000);
  setInterval(pollWhen(['fridge'], loadFzSet), 300000);
  setInterval(pollWhen(null, loadAlarm), 10000);
  setInterval(pollWhen(['anchor'], loadAnchorMode), 10000);
  setInterval(pollWhen(['home'], loadPower), 300000);
  setInterval(pollWhen(['power'], loadPowerCtl), 20000);
  setInterval(pollWhen(['power'], loadPower), 30000);  // keep generator-card sparklines current during a run (server caches 20 s)
//# sourceURL=/js/reports.js
