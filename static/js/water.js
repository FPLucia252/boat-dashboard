/* Boat dashboard app - js/water.js: Water tab: watermaker, owner Fill Tank / Stop controls.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Water tab: watermaker ---------- */
  var WM = null;
  function loadWM() {
    fetch('/api/wm', { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { WM = j; if (DATA) render(DATA); }).catch(function () {});
  }
  function hm(min) {
    if (!num(min)) return '--';
    min = Math.max(0, Math.round(min));
    return Math.floor(min / 60) + ':' + ('0' + (min % 60)).slice(-2);
  }
  /* Display only: same flush time, shown as days and hours (whole hours, rounded down). */
  function flushDH(ms) {
    var hrs = Math.floor(ms / 3600000), dd = Math.floor(hrs / 24), hh = hrs % 24;
    if (hrs < 1) return 'less than 1 hour';
    if (dd === 0) return hh + (hh === 1 ? ' hour' : ' hours');
    var t = dd + (dd === 1 ? ' day' : ' days');
    if (hh) t += ' ' + hh + (hh === 1 ? ' hour' : ' hours');
    return t;
  }
  function flushLine() {
    if (!WM) return '<div class="note">Loading watermaker status…</div>';
    if (!WM.flush_time_iso) return '<div class="note">Flush time is not available from the watermaker controller.</div>';
    var ms = new Date(WM.flush_time_iso).getTime() - Date.now();
    var txt = ms <= 0 ? 'Flush due now' : 'Flush due in ' + flushDH(ms);
    return '<div class="val md">' + txt + '</div><div class="note">Scheduled ' + esc(WM.flush_time_et || '') + (WM.flush_uncertain ? ' (uncertain)' : '') + '</div>';
  }
  function lastRunCard() {
    var lr = WM && WM.last_run;
    if (!lr) return card('Last run', I.wave, '<div class="note">No last run recorded.</div>');
    var dur = num(lr.minutes) ? Math.floor(lr.minutes / 60) + ' h ' + Math.round(lr.minutes % 60) + ' min' : '--';
    var rows = [
      // Dec 20, 2026: show Spectra reported production like the Watermaker runs table (rounded gal, 1-decimal gph); tank net gain only as a fallback.
      ['Gallons made', num(lr.spectra_gal) ? Math.round(lr.spectra_gal) + ' gal' : (num(lr.made_gal) ? f(lr.made_gal, 1) + ' gal' : '--')],
      ['Average', num(lr.spectra_gph) ? lr.spectra_gph.toFixed(1) + ' gph' : (num(lr.avg_gph_spectra) ? lr.avg_gph_spectra.toFixed(1) + ' gph' : (num(lr.avg_gph) ? f(lr.avg_gph, 1) + ' gph' : '--'))],
      ['Duration', dur],
      ['Average PPM', num(lr.ppm_avg) ? Math.round(lr.ppm_avg) + ' ppm' : (num(lr.ppm_end) ? Math.round(lr.ppm_end) + ' ppm' : '--')],
      ['Ended', lr.end_et || '--']
    ];
    return card('Last run', I.wave, rows.map(function (r) { return '<div class="kv"><span class="k">' + r[0] + '</span><span class="v">' + esc(r[1]) + '</span></div>'; }).join('') +
      (lr.stop_reason ? '<div class="note">Stopped: ' + esc(lr.stop_reason) + '</div>' : ''));
  }
  function kv(k, v) { return '<div class="kv"><span class="k">' + k + '</span><span class="v">' + v + '</span></div>'; }
  function runBlock() {
    var r = WM.run || {};
    // Stall alert: run commanded but no production, very low feed pressure, or a Spectra error state.
    // False-stall fix (Dec 20, 2026): after a normal stop (tank full + 60 min) the Spectra shuts down and
    // fresh-water flushes, so gph, feed psi and ppm read 0 while the controller still records the run for a few
    // minutes. Only judge a stall while the Spectra is actively running and no stop has been sent.
    var liveState = String(r.spectra_state != null ? r.spectra_state : (r.state || '')).toLowerCase();
    var shuttingDown = !!r.stop_sent || /^(idle|freshwater_flush|flush\w*|standby|off|stopped)$/.test(liveState);
    var stTxt = String((r.state_detail || '') + ' ' + (r.state || ''));
    var errState = !shuttingDown && /error|alarm|fault|stall|low feed|low pressure|intake/i.test(stTxt);
    var settled = num(r.elapsed_min) && r.elapsed_min >= 5;
    var noFlow = settled && num(r.gph) && r.gph < 0.5;
    var lowFeed = settled && num(r.feed_psi) && r.feed_psi < 20;
    var stall = !shuttingDown && (errState || noFlow || lowFeed);
    var stallBanner = stall ? '<div class="wmstall">\u26a0\ufe0f Watermaker stalled: ' +
      (errState ? 'the Spectra reports ' + esc(stTxt.trim()) : (noFlow ? 'no water is being made' : 'feed pressure is very low')) +
      '. The thru-hull valve is likely closed or not set to the watermaker.</div>' : '';
    var endTxt = '--';
    if (r.end_est_iso) {
      var ms = new Date(r.end_est_iso).getTime() - Date.now();
      if (ms <= 0) endTxt = 'due now';
      else {
        var tot = Math.round(ms / 60000), hh = Math.floor(tot / 60), mm = tot % 60, parts = [];
        if (hh) parts.push(hh + (hh === 1 ? ' hour' : ' hours'));
        if (mm || !hh) parts.push(mm + (mm === 1 ? ' minute' : ' minutes'));
        var clk;
        try { clk = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', hour12: true, timeZone: 'America/Nassau' }).format(new Date(Date.now() + ms)); }
        catch (e) { clk = r.end_est_et || ''; }
        endTxt = parts.join(' ') + ', approximately ' + esc(clk);
      }
    }
    /* one headline, Spectra gph primary (hero size), gallons made this run secondary on the same line */
    var h = stallBanner + '<div class="wmhead"><div class="lab">Spectra reported production</div><div class="wmheadline"><span class="val big">' +
      (num(r.gph) ? f(r.gph, 1) : '--') + '<span class="u">gph</span></span>' +
      '<span class="wmmade"> · ' + (num(r.made_gal) ? f(r.made_gal, 1) : '--') + ' gal made this run</span></div></div>';
    h += '<div style="margin-top:8px"><div class="lab">Time to run end</div><div class="val md runend">' + endTxt + '</div>' +
      (r.full_est_et ? '<div class="note">Tank full about ' + esc(r.full_est_et) + '</div>' : '') + '</div>';
    /* The owner, Dec 15 1:07 PM final order: headline, Time to run end, Feed pressure, quality, water temp, Spectra voltage, elapsed, state, mode.
       Boost, Tank, Made this run (now in the headline) and the amp draw estimate rows were removed. */
    h += '<div style="margin-top:8px">' +
      kv('Feed pressure', num(r.feed_psi) ? r.feed_psi + ' psi' : '--') +
      kv('Water quality', num(r.ppm) ? r.ppm + ' ppm' : '--') +
      kv('Water temperature', num(r.water_f) ? f(r.water_f, 1) + '°F' : '--') +
      kv('Spectra voltage', num(r.spectra_v) ? f(r.spectra_v, 1) + ' V' : '--') +
      kv('Elapsed time', num(r.elapsed_min) ? hm(r.elapsed_min) + ' (started ' + esc(r.start_et || '') + ')' : '--') +
      kv('State', shuttingDown ? esc(liveState || 'stopping') + (r.stop_sent ? ' (stop sent, shutting down)' : '') : esc(r.state_detail || r.state || '--')) +
      kv('Mode', esc(r.mode_label || '--')) +
      '</div>';
    h += wmControlsPlaceholder(true);
    return card(stall ? 'Watermaker stalled' : 'Watermaker running', I.wave, h, null, stall ? 'wmstallcard' : '');
  }
  /* LAYOUT-ONLY PLACEHOLDER. Disabled ghost buttons, no handlers, no fetch, no endpoints.
     Planned buttons, held until the owner explicitly approves them (see PLANNED-WM-CONTROLS.md):
 Fill Tank, Stop and Flush.
       Fill Tank sends a Spectra Auto Run sized to fill the tank plus 60 minutes at the current rate, with no prompt
       (the same calculation the Time to run end line uses). Stop sends the Spectra stop. The Flush button was removed
. */
  // Owner watermaker controls (the owner approved live buttons, Dec 15, 2026 4:57 PM ET): Fill Tank and Stop.
  // Fill Tank: Spectra Auto Run sized to fill the tank plus 60 minutes at the current rate, no prompt beyond the confirm tap.
  // Flush button removed entirely. Guests see disabled buttons.
  var WMCTL_MSG = '';
  function wmAutoOn() { return !!(WM && WM.fill && WM.fill.auto_fill); }
  function wmAutoBtn(owner) {
    var on = wmAutoOn();
    if (!owner) return '<button type="button" class="wmghost wmauto' + (on ? ' on' : '') + '" disabled tabindex="-1" aria-disabled="true">Auto Fill<small>' + (on ? 'ON' : 'OFF') + '</small></button>';
    return '<button type="button" class="' + (on ? 'wmlive' : 'wmlive') + ' wmauto' + (on ? ' on' : '') + '" data-wmtoggle="auto_fill" aria-pressed="' + on + '">Auto Fill<small>' + (on ? 'ON' : 'OFF') + '</small></button>';
  }
  // Controls label removed: buttons take the full row; any status message sits below them.
  function wmLeftLabel(text) { return ''; }
  // Valve warning (the owner asked for it, Dec 15 5:37 PM): shown while Auto Fill is ON, in the confirm, and in the info panel.
  function wmMsg() { return (true ? '<div class="note wmctlmsg wmvalvewarn">' + I.warn + 'Auto Fill only makes water if the thru-hull valve is set to the watermaker. If it is closed or set to the head, the water maker will stall.</div>' : '') + (WMCTL_MSG ? '<div class="note wmctlmsg">' + esc(WMCTL_MSG) + '</div>' : ''); }
  function wmControlsPlaceholder(running) {
    var fillLbl = running ? 'Fill Tank<small>RUNNING</small>' : 'Fill Tank';
    var fillCls = running ? ' wmfill on' : ' wmfill';
    if (!isOwner()) {
      // Owner-tier device that has not entered its PIN yet: taps go to the owner page to unlock.
      var needPin = !!(SESSION && SESSION.device && SESSION.device.tier === 'owner');
      if (needPin) {
        return '<div class="wmctl wmrow">' + '<div class="wmctlbtns">' +
          '<button type="button" class="wmghost' + fillCls + '" data-needpin="1">' + fillLbl + '</button>' +
          '<button type="button" class="wmghost" data-needpin="1">Stop</button>' +
          '<button type="button" class="wmghost wmauto' + (wmAutoOn() ? ' on' : '') + '" data-needpin="1">Auto Fill<small>' + (wmAutoOn() ? 'ON' : 'OFF') + '</small></button></div>' +
          wmMsg() + '</div>';
      }
      return '<div class="wmctl wmrow" aria-disabled="true">' + wmLeftLabel('Controls (owners only)') + '<div class="wmctlbtns">' +
        '<button type="button" class="wmghost' + fillCls + '" disabled tabindex="-1" aria-disabled="true">' + fillLbl + '</button>' +
        '<button type="button" class="wmghost" disabled tabindex="-1" aria-disabled="true">Stop</button>' +
        wmAutoBtn(false) + '</div>' + wmMsg() + '</div>';
    }
    function b(act, label, enabled, extraCls) {
      var cls = (enabled ? 'wmlive' : 'wmghost') + (extraCls || '');
      return enabled ? '<button type="button" class="' + cls + '" data-wmctl="' + act + '">' + label + '</button>'
        : '<button type="button" class="' + cls + '" disabled tabindex="-1" aria-disabled="true">' + label + '</button>';
    }
    return '<div class="wmctl wmrow">' + wmLeftLabel('Controls') + '<div class="wmctlbtns">' +
      b('fill', fillLbl, !running, fillCls) + b('stop', 'Stop', !!running) + wmAutoBtn(true) +
      '</div>' + wmMsg() + '</div>';
  }
  /* Light haptic on watermaker button taps. Best effort: iOS 17.4+/18 gives a tap
     when a <label> toggles a hidden <input type="checkbox" switch>; elsewhere navigator.vibrate(10).
     Never throws, never blocks or delays the command flow. */
  var HAPTIC_LABEL = null;
  function hapticTap() {
    try {
      if (!HAPTIC_LABEL) {
        var id = 'boatHapticSw';
        var inp = document.createElement('input');
        inp.type = 'checkbox'; inp.id = id; inp.setAttribute('switch', '');
        inp.setAttribute('aria-hidden', 'true'); inp.tabIndex = -1;
        inp.style.cssText = 'position:fixed;left:-9999px;top:0;width:1px;height:1px;opacity:0;pointer-events:none;';
        var lab = document.createElement('label');
        lab.htmlFor = id; lab.setAttribute('aria-hidden', 'true');
        lab.style.cssText = 'position:fixed;left:-9999px;top:0;width:1px;height:1px;opacity:0;pointer-events:none;';
        document.body.appendChild(inp); document.body.appendChild(lab);
        HAPTIC_LABEL = lab;
      }
      HAPTIC_LABEL.click();
    } catch (e) {}
    try { if (navigator.vibrate) navigator.vibrate(10); } catch (e) {}
  }
  document.addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('button[data-wmctl]') : null;
    if (!btn || !isOwner()) return;
    var act = btn.dataset.wmctl;
    hapticTap();
    btn.disabled = true;
    postJSON('/api/wm-control/' + act, { preview: true }).then(function (p) {
      if (!window.confirm(p.confirm || 'Send?')) { btn.disabled = false; return; }
      return postJSON('/api/wm-control/' + act, { confirm: true }).then(function (r) {
        WMCTL_MSG = r.message || 'Sent.'; btn.disabled = false; if (DATA) render(DATA);
      });
    }).catch(function (err) { WMCTL_MSG = err.message || 'Not sent.'; btn.disabled = false; if (DATA) render(DATA); });
  });
  document.addEventListener('click', function (e) {
    var np = e.target.closest ? e.target.closest('button[data-needpin]') : null;
    if (np) { hapticTap(); location.hash = '#/owner'; }
  });
  document.addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('button[data-wmtoggle="auto_fill"]') : null;
    if (!btn || !isOwner()) return;
    var turnOn = !wmAutoOn();
    hapticTap();
    btn.disabled = true;
    var go = turnOn ? postJSON('/api/wm-control/auto_fill', { preview: true, on: true }).then(function (p) {
      if (!window.confirm('⚠️ Auto Fill only makes water if the thru-hull valve is set to the watermaker. If it is closed or set to the head, the water maker will stall.\n\n' + (p.confirm || 'Turn Auto Fill ON?'))) return null;
      return postJSON('/api/wm-control/auto_fill', { confirm: true, on: true });
    }) : postJSON('/api/wm-control/auto_fill', { on: false });
    go.then(function (r) {
      if (r) { WMCTL_MSG = r.message || ''; if (WM && WM.fill) WM.fill.auto_fill = !!r.on; }
      btn.disabled = false; if (DATA) render(DATA);
    }).catch(function (err) { WMCTL_MSG = err.message || 'Not changed.'; btn.disabled = false; if (DATA) render(DATA); });
  });
  function waterMakerSection() {
    var idleMock = new URLSearchParams(location.search).get('wm') === 'idle';
    if (!WM) return card('Watermaker', I.wave, '<div class="note">Loading watermaker status…</div>');
    if (WM.active && !idleMock) return runBlock();
    return card('Watermaker', I.wave, flushLine() + wmControlsPlaceholder()) + lastRunCard();
  }
//# sourceURL=/js/water.js
