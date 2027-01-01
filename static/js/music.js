/* Boat dashboard app - js/music.js: Music tab: Fusion MS-RA210 stereo, Home mini player.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Music tab: Fusion MS-RA210 stereo via Signal K (added Dec 19, 2026) ---------- */
  var MU = null, MU_ERR = null, MU_MSG = '', MU_BUSY = false, MU_DRAG = {};
  function muFetch() {
    return fetch('/api/music', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { MU = j; MU_ERR = null; muRender(); }).catch(function (e) { MU_ERR = String(e.message || e); muRender(); });
  }
  function muCmd(action, body) {
    if (MU_BUSY) return;
    MU_BUSY = true; MU_MSG = '';
    postJSON('/api/music/' + action, body || {}).then(function () { MU_MSG = ''; })
      .catch(function (e) { MU_MSG = e.message || 'Command failed'; })
      .then(function () { MU_BUSY = false; setTimeout(muFetch, 500); muRender(); });
  }
  function muTime(s) { if (!num(s) || s < 0) return ''; s = Math.round(s); return Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2); }
  function muOwnerNote() {
    if (isOwner()) return '';
    if (SESSION && SESSION.device && SESSION.device.tier === 'owner') return '<div class="note muowner">Enter the owner PIN on the Owners tab to use the stereo controls.</div>';
    return '<div class="note muowner">Stereo controls are for owners only.</div>';
  }
  /* Album art (the owner asked, Dec 21, 2026): cached cover from /api/music/art, music-note badge while loading / no match / FM-Aux. */
  var MU_ART = {};  // art URL -> 'ok' | 'miss' | 'load'
  var MU_ART_NOTE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18V5.5l11-2V16"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/></svg>';
  function muArtUrl(t) {
    if (!t) return '';
    if (t.art_url) return t.art_url;  // Boat Player artwork (YouTube thumbnail / Pandora cover), Dec 22, 2026
    var artist = String(t.artist || '').trim(), album = String(t.album || '').trim(), track = String(t.title || '').trim();
    if (!album && !track) return '';
    if (!artist && !album) return '';
    return '/api/music/art?artist=' + encodeURIComponent(artist) + '&album=' + encodeURIComponent(album) + '&track=' + encodeURIComponent(track);
  }
  function muArtHtml(t, cls) {
    var url = muArtUrl(t), st = url ? MU_ART[url] : 'miss', img = '';
    if (url && st !== 'miss') {
      if (st !== 'ok') MU_ART[url] = 'load';
      // URL depends only on artist/album/track, so re-renders reuse the browser-cached image.
      img = '<img class="muartimg' + (st === 'ok' ? ' on' : '') + '" src="' + esc(url) + '" alt="" decoding="sync" draggable="false">';
    }
    return '<span class="muart ' + cls + '" data-art="' + esc(url) + '"><span class="muartph">' + MU_ART_NOTE + '</span>' + img + '</span>';
  }
  function muArtFail(im) {
    var url = im.getAttribute('src'); MU_ART[url] = 'miss';
    var all = document.querySelectorAll('img.muartimg');
    for (var i = 0; i < all.length; i++) if (all[i].getAttribute('src') === url) all[i].remove();
  }
  function muArtSweep(root) {  // mark images already complete (from cache) so they show without a fade
    if (!root) return;
    var imgs = root.querySelectorAll('img.muartimg');
    for (var i = 0; i < imgs.length; i++) {
      var im = imgs[i];
      if (im.complete) {
        if (im.naturalWidth > 0) { MU_ART[im.getAttribute('src')] = 'ok'; im.classList.add('on'); }
        else muArtFail(im);
      }
    }
  }
  document.addEventListener('load', function (e) {
    var im = e.target; if (!im || !im.classList || !im.classList.contains('muartimg')) return;
    MU_ART[im.getAttribute('src')] = 'ok'; im.classList.add('on');
  }, true);
  document.addEventListener('error', function (e) {
    var im = e.target; if (!im || !im.classList || !im.classList.contains('muartimg')) return;
    muArtFail(im);
  }, true);
  function muArtKeep(container, sel) {  // reuse the existing art element when the track has not changed (no flash on re-render)
    var old = container.querySelector(sel);
    return old ? { node: old, url: old.getAttribute('data-art') } : null;
  }
  function muArtRestore(container, sel, keep) {
    if (!keep) return;
    var now = container.querySelector(sel);
    if (now && now !== keep.node && now.getAttribute('data-art') === keep.url && keep.node.querySelector('img.muartimg.on')) now.replaceWith(keep.node);
  }
  /* Boat Player shown in the main Now Playing card + Home mini player (the owner, Dec 22, 2026: Aux1 sends no track info, so the main card said "Nothing playing"). */
  function bpNowActive() {
    var b = BP;
    if (!b || !b.engine) return false;
    if (!(b.state === 'playing' || b.state === 'paused' || b.state === 'buffering' || b.state === 'loading')) return false;
    var src = (MU && MU.source) || {};
    var onAux = src.id === 'source3';
    var t = (MU && MU.track) || {};
    var noMeta = !(t.title || t.artist || t.station);
    return onAux || noMeta;
  }
  function bpNowInfo() {
    var b = BP || {}, eng = b.engine;
    var playing = !(b.paused || b.state === 'paused');
    var info = { engine: eng, title: '', sub: '', art: null, playing: playing, elapsed: null, length: null,
                 canPrev: eng === 'yt', canNext: eng === 'yt' || eng === 'pandora',
                 label: eng === 'yt' ? 'YouTube Music' : eng === 'radio' ? 'Internet Radio' : 'Pandora' };
    if (eng === 'radio') {
      var stn = (b.station && b.station.name) || b.title || 'Internet Radio';
      var icy = String(b.artist || '').replace(/\b[A-Za-z_][A-Za-z0-9_]*="[^"]*"/g, '').replace(/\s+/g, ' ').replace(/^[\s\-\u2013|\u00b7:]+|[\s\-\u2013|\u00b7:]+$/g, '').trim();
      if (/^(spot\s*block(\s*(start|end))?|commercial(\s*break)?|ad[\s_-]*break|break|unknown|null)$/i.test(icy)) icy = '';
      var sub0 = (b.station && b.station.sub) || '';
      var m = icy && icy !== sub0 ? icy.match(/^(.{1,120}?)\s+[-\u2013]\s+(.+)$/) : null;
      if (m) {
        info.title = m[2].trim();
        info.sub = m[1].trim() + ' \u00b7 ' + stn;
        info.art = { artist: m[1].trim(), title: m[2].trim() };
      } else if (icy && icy !== sub0 && icy !== stn) {
        info.title = stn; info.sub = icy;
      } else {
        info.title = stn; info.sub = sub0 && sub0 !== 'Custom' ? sub0 : 'Internet Radio';
      }
    } else {
      info.title = b.title || (eng === 'yt' ? 'YouTube Music' : 'Pandora');
      var art = b.artist || '';
      info.sub = art;
      if (eng === 'yt' && b.queue && b.queue_index >= 0 && b.queue[b.queue_index]) {
        info.art = { art_url: '/api/player/art?v=' + encodeURIComponent(b.queue[b.queue_index].id) };
      } else if (b.thumb) {
        info.art = { art_url: b.thumb };
      } else if (art) {
        info.art = { artist: art, title: info.title };
      }
      if (eng === 'yt' && b.duration) { info.elapsed = b.elapsed || 0; info.length = b.duration; }
    }
    return info;
  }
  function bpTransport(action) {
    if (!isOwner()) return;
    bpPost(action, {}).then(function () { setTimeout(muFetch, 400); });
  }
  function pageMusic() {
    if (!MU) return '<div class="card"><div class="note">' + (MU_ERR ? 'Music data unavailable' : 'Loading stereo…') + '</div></div>';
    var own = isOwner(), dis = own ? '' : ' disabled';
    var on = MU.available && MU.power === 'on';
    var pill = !MU.available ? '<span class="pill warn">Unavailable</span>' : (on ? '<span class="pill ok">On</span>' : '<span class="pill">Off</span>');
    var stereoCard = card('Stereo', I.music, '<div class="muhead"><div><div class="muname">' + esc(MU.name || MU.model) + '</div>' +
      (MU.state_et ? '<div class="note">Status ' + esc(MU.state_et) + '</div>' : '') + '</div>' +
      '<div class="muright">' + pill + '<button type="button" class="mupower' + (on ? ' on' : '') + '" data-mu="power" data-val="' + (on ? 'off' : 'on') + '"' +
      (dis || !MU.available ? ' disabled' : '') + '>' + (on ? 'Turn off' : 'Turn on') + '</button></div></div>' +
      (MU_MSG ? '<div class="note muerr">' + esc(MU_MSG) + '</div>' : '') + muOwnerNote(), null, 'mustereo');
    var muCols = function (left, right) { return '<div class="mucol">' + left + '</div><div class="mucol mucolr">' + right + '</div>'; };
    if (!on) {
      var offCard = card('Now playing', I.music, '<div class="muoff">' + esc(!MU.available ? (MU.reason || 'Stereo unavailable') : 'Stereo is off') + '</div>' +
        '<div class="note">' + (!MU.available ? 'The stereo is not reporting on NMEA 2000.' : 'Turn the stereo on to see what is playing and use the controls.') + '</div>', null, 'munowcard');
      return stereoCard + offCard;  // portrait/DOM order; wide screens place cards by grid area
    }
    var t = MU.track || {}, src = MU.source || {};
    var playing = MU.playback === true || MU.playback === 'Playing';
    var bpN = (typeof bpNowActive === 'function' && bpNowActive()) ? bpNowInfo() : null;
    var tpPrev = 'data-mu="prev"', tpNext = 'data-mu="next"';
    var tpPP = 'data-mu="' + (playing ? 'pause' : 'play') + '"';
    if (bpN) {
      t = bpN.art || {};
      playing = bpN.playing;
      tpPrev = 'data-bpctl="prev"' + (bpN.canPrev ? '' : ' disabled');
      tpNext = 'data-bpctl="next"' + (bpN.canNext ? '' : ' disabled');
      tpPP = 'data-bpctl="playpause"';
    }
    var title = bpN ? bpN.title : (t.title || t.station || (num(t.frequency) ? (t.frequency >= 1000 ? (t.frequency / 1000).toFixed(2) + ' MHz' : t.frequency) : '') || 'Nothing playing');
    if (bpN && bpN.length) { t = { artist: t.artist, album: t.album, title: t.title, art_url: t.art_url, elapsed_s: bpN.elapsed, length_s: bpN.length }; }
    var prog = (num(t.elapsed_s) && num(t.length_s) && t.length_s > 0) ?
      '<div class="muprog"><i style="width:' + Math.min(100, 100 * t.elapsed_s / t.length_s).toFixed(1) + '%"></i></div>' +
      '<div class="mutimes"><span>' + muTime(t.elapsed_s) + '</span><span>' + muTime(t.length_s) + '</span></div>' : '';
    var nowCard = card('Now playing', I.music, '<div class="munow">' + muArtHtml(t, 'muartbig') + '<div class="mutitle">' + esc(title) + '</div>' +
      (bpN ? (bpN.sub ? '<div class="muartist">' + esc(bpN.sub) + '</div>' : '') : (t.artist ? '<div class="muartist">' + esc(t.artist) + '</div>' : '')) +
      (bpN ? '' : (t.album ? '<div class="note">' + esc(t.album) + '</div>' : '')) +
      '<div class="musrc">' + (src.name ? '<span class="pill">' + esc(src.name) + '</span>' : '') +
      (MU.playback !== null && MU.playback !== undefined ? '<span class="pill' + (playing ? ' ok' : '') + '">' + (playing ? 'Playing' : 'Paused') + '</span>' : '') +
      (MU.muted ? '<span class="pill warn">Muted</span>' : '') + '</div>' + prog + '</div>' +
      '<div class="mutransport">' +
      '<button type="button" class="mubtn" ' + tpPrev + ' aria-label="Previous"' + dis + '>&#9198;</button>' +
      '<button type="button" class="mubtn mumain" ' + tpPP + ' aria-label="' + (playing ? 'Pause' : 'Play') + '"' + dis + '>' + (playing ? '&#10074;&#10074;' : '&#9654;') + '</button>' +
      '<button type="button" class="mubtn" ' + tpNext + ' aria-label="Next"' + dis + '>&#9197;</button>' +
      '<button type="button" class="mubtn mumute' + (MU.muted ? ' on' : '') + '" data-mu="mute" data-val="' + (MU.muted ? '0' : '1') + '"' + dis + '>' + (MU.muted ? 'Unmute' : 'Mute') + '</button>' +
      '</div>', null, 'munowcard');
    var srcs = (MU.sources || []).filter(function (s) {
      // hide unused SiriusXM and DAB unless one is the active source.
      return s.current || !/^(sirius\s*xm|dab)$/i.test(String(s.name || '').trim());
    });
    var sourceCard = card('Source', I.music, srcs.length ? '<div class="musources">' + srcs.map(function (s) {
        return '<button type="button" class="musrbtn' + (s.current ? ' sel' : '') + '" data-mu="source" data-val="' + esc(s.id) + '"' + dis + '>' + esc(s.name) + '</button>';
      }).join('') + '</div>' : '<div class="note">Source list not reported yet.</div>', null, 'musrccard');
    var zs = (MU.zones || []).filter(function (z) { return z.n === 1 || z.n === 2; });  // MS-RA210 is 2-zone
    var mv = (MU_DRAG.master !== undefined) ? MU_DRAG.master : miniGlobalVol();
    var masterRow = zs.length > 1
      ? '<div class="muzone" style="margin-top:10px;padding-top:10px;border-top:1px solid var(--stroke)"><div class="muzrow"><span class="k">Master</span><span class="v" id="muv-master">' + (num(mv) ? mv : '--') + '<small> / ' + MU.vol_max + '</small></span></div>' +
        '<input type="range" min="0" max="' + MU.vol_max + '" step="1" value="' + (num(mv) ? mv : 0) + '" data-muzone="master" aria-label="Master volume"' + (dis || !num(mv) ? ' disabled' : '') + '></div>'
      : '';
    var volumeCard = card('Volume', I.music, zs.length ? zs.map(function (z) {
        var v = (MU_DRAG[z.id] !== undefined) ? MU_DRAG[z.id] : z.volume;
        return '<div class="muzone"><div class="muzrow"><span class="k">' + esc(z.name) + '</span><span class="v" id="muv-' + z.id + '">' + (num(v) ? v : '--') + '<small> / ' + MU.vol_max + '</small></span></div>' +
          '<input type="range" min="0" max="' + MU.vol_max + '" step="1" value="' + (num(v) ? v : 0) + '" data-muzone="' + z.id + '" aria-label="' + esc(z.name) + ' volume"' + (dis || !num(v) ? ' disabled' : '') + '></div>';
      }).join('') + masterRow : '<div class="note">Zone volumes not reported yet.</div>', null, 'muvolcard');
    return stereoCard + nowCard + volumeCard + sourceCard;  // portrait Stereo, Now playing, Volume, Source; wide screens: left Stereo/Volume/Source, right Now playing  // Volume under Stereo, Source at bottom left
  }
  function muRender() {
    miniPlace();
    var el = $('musicp'); if (!el) return;
    if (el.querySelector('input[type=range]:active')) return;
    var keepArt = muArtKeep(el, '.muartbig');
    el.innerHTML = pageMusic();
    muArtRestore(el, '.muartbig', keepArt);
    muArtSweep(el);
  }
  (function () {
    var el = $('musicp'); if (!el) return;
    el.addEventListener('click', function (e) {
      var bc = e.target.closest ? e.target.closest('button[data-bpctl]') : null;
      if (bc) { if (!bc.disabled) bpTransport(bc.dataset.bpctl); return; }
      var b = e.target.closest ? e.target.closest('button[data-mu]') : null;
      if (!b || b.disabled) return;
      var a = b.dataset.mu, v = b.dataset.val;
      if (a === 'power') return muCmd('power', { value: v });
      if (a === 'mute') return muCmd('mute', { value: v === '1' });
      if (a === 'source') return muCmd('source', { value: v });
      muCmd(a, {});
    });
    el.addEventListener('input', function (e) {
      var r = e.target; if (!r.dataset || !r.dataset.muzone) return;
      var z = r.dataset.muzone, v = Number(r.value), vmax = MU ? MU.vol_max : 24;
      MU_DRAG[z] = v;
      var lab = document.getElementById('muv-' + z); if (lab) lab.innerHTML = v + '<small> / ' + vmax + '</small>';
      if (z === 'master') {
        el.querySelectorAll('input[data-muzone]').forEach(function (inp) {
          if (inp.dataset.muzone !== 'master') {
            inp.value = v;
            var zl = document.getElementById('muv-' + inp.dataset.muzone);
            if (zl) zl.innerHTML = v + '<small> / ' + vmax + '</small>';
          }
        });
      }
    });
    el.addEventListener('change', function (e) {
      var r = e.target; if (!r.dataset || !r.dataset.muzone) return;
      var z = r.dataset.muzone, v = Number(r.value);
      delete MU_DRAG[z];
      if (z === 'master') return muCmd('global_volume', { value: v });
      muCmd('volume', { zone: z, value: v });
    });
  })();

  /* ---------- Home mini player (the owner, Dec 19, 2026 7:51 PM ET "Add MiniPlayer to Home Screen") ---------- */
  var MINI_DRAG = null;
  var MINI_SPK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/><path d="M15.5 9a4 4 0 0 1 0 6"/><path d="M18 6.5a7.5 7.5 0 0 1 0 11"/></svg>';
  var MINI_SPK_OFF = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/><path d="M16 9.5l5 5M21 9.5l-5 5"/></svg>';
  function miniGlobalVol() {  // global level = louder of Saloon (zone 1) and STERN (zone 2)
    var zs = ((MU && MU.zones) || []).filter(function (z) { return (z.n === 1 || z.n === 2) && num(z.volume); });
    if (!zs.length) return null;
    return Math.max.apply(null, zs.map(function (z) { return Number(z.volume); }));
  }
  function miniHtml() {
    if (!MU) return '';
    var own = isOwner();
    var on = MU.available && MU.power === 'on';
    var ic = '<span class="ic miniic">' + I.music + '</span>';
    if (on) ic = muArtHtml(MU.track || {}, 'muartmini');
    if (!on) {
      return '<div class="card miniplayer minioff" data-miniopen="1" role="link" tabindex="0">' + ic +
        '<span class="minitxt"><b>Fusion</b> \u00b7 ' + esc(!MU.available ? 'Unavailable' : 'Off') + '</span>' +
        (own && MU.available ? '<button type="button" class="mupower minibtn" data-mu="power" data-val="on">Turn on</button>' : '') +
        '<span class="minigo">\u203a</span></div>';
    }
    var t = MU.track || {}, src = MU.source || {};
    var playing = MU.playback === true || MU.playback === 'Playing';
    var bpN = (typeof bpNowActive === 'function' && bpNowActive()) ? bpNowInfo() : null;
    var tpPrev = 'data-mu="prev"', tpNext = 'data-mu="next"';
    var tpPP = 'data-mu="' + (playing ? 'pause' : 'play') + '"';
    if (bpN) {
      t = bpN.art || {};
      playing = bpN.playing;
      ic = muArtHtml(t, 'muartmini');
      tpPrev = 'data-bpctl="prev"' + (bpN.canPrev ? '' : ' disabled');
      tpNext = 'data-bpctl="next"' + (bpN.canNext ? '' : ' disabled');
      tpPP = 'data-bpctl="playpause"';
    }
    var title = bpN ? bpN.title : (t.title || t.station || 'Nothing playing');
    var sub = bpN ? bpN.sub : [t.artist, src.name].filter(function (x) { return !!x; }).join(' \u00b7 ');
    var btns = own ? '<span class="minibtnsw">' +
      '<button type="button" class="minibtn" ' + tpPrev + ' aria-label="Previous">&#9198;</button>' +
      '<button type="button" class="minibtn minimain" ' + tpPP + ' aria-label="' + (playing ? 'Pause' : 'Play') + '">' + (playing ? '&#10074;&#10074;' : '&#9654;') + '</button>' +
      '<button type="button" class="minibtn" ' + tpNext + ' aria-label="Next">&#9197;</button>' +
      '<button type="button" class="minibtn minimute' + (MU.muted ? ' on' : '') + '" data-mu="mute" data-val="' + (MU.muted ? '0' : '1') + '" aria-pressed="' + (MU.muted ? 'true' : 'false') + '" aria-label="' + (MU.muted ? 'Unmute' : 'Mute') + '">' +
      (MU.muted ? MINI_SPK_OFF : MINI_SPK) + '</button></span>' : '';
    var gv = miniGlobalVol();
    var volRow = '';
    if (gv !== null) {
      var shown = MINI_DRAG !== null ? MINI_DRAG : gv;
      volRow = '<div class="minivol artpad' + (MU.muted ? ' ismuted' : '') + '"><span class="minivolico" aria-hidden="true">' + (MU.muted ? MINI_SPK_OFF : MINI_SPK) + '</span>' +
        (own ? '<input type="range" min="0" max="' + MU.vol_max + '" step="1" value="' + shown + '" data-minivol="1" aria-label="Global volume, Saloon and STERN together">'
             : '<span class="minivolbar"><i style="width:' + Math.round(100 * shown / MU.vol_max) + '%"></i></span>') +
        '<span class="minivolval" id="minivolval">' + shown + '<small>/' + MU.vol_max + '</small></span></div>';
    }
    return '<div class="card miniplayer miniwithvol" data-miniopen="1">' +
      '<div class="minitop">' + ic +
      '<span class="minitxt" role="link" tabindex="0"><b class="minititle">' + esc(title) + '</b>' + (sub ? '<small>' + esc(sub) + (MU.muted ? ' \u00b7 Muted' : '') + '</small>' : '') + '</span>' +
      btns + '<span class="minigo">\u203a</span></div>' + volRow + '</div>';
  }
  function miniPlace() {
    var el = document.getElementById('homemini'); if (!el) return;
    if (MINI_DRAG !== null || el.querySelector('input[type=range]:active')) return;  // don't redraw while dragging the volume slider
    var h = miniHtml();
    if (el.innerHTML !== h) {
      var keepArt = muArtKeep(el, '.muartmini');
      el.innerHTML = h;
      muArtRestore(el, '.muartmini', keepArt);
    }
    muArtSweep(el);
  }
  (function () {
    var home = $('home'); if (!home) return;
    home.addEventListener('click', function (e) {
      var bc = e.target.closest ? e.target.closest('#homemini button[data-bpctl]') : null;
      if (bc) { e.preventDefault(); e.stopPropagation(); if (!bc.disabled) bpTransport(bc.dataset.bpctl); return; }
      var b = e.target.closest ? e.target.closest('#homemini button[data-mu]') : null;
      if (b) {
        e.preventDefault(); e.stopPropagation();
        if (b.disabled) return;
        if (b.dataset.mu === 'power') return muCmd('power', { value: b.dataset.val });
        if (b.dataset.mu === 'mute') return muCmd('mute', { value: b.dataset.val === '1' });
        return muCmd(b.dataset.mu, {});
      }
      if (e.target.closest && e.target.closest('#homemini .minivol')) { e.stopPropagation(); return; }  // volume row never navigates
      var open = e.target.closest ? e.target.closest('#homemini [data-miniopen]') : null;
      if (open) location.hash = '#/music';
    });
    ['pointerdown', 'touchstart', 'mousedown'].forEach(function (ev) {
      home.addEventListener(ev, function (e) { if (e.target.closest && e.target.closest('#homemini .minivol')) e.stopPropagation(); }, { passive: true });
    });
    home.addEventListener('input', function (e) {
      var r = e.target; if (!r.dataset || !r.dataset.minivol) return;
      MINI_DRAG = Number(r.value);
      var lab = document.getElementById('minivolval'); if (lab) lab.innerHTML = r.value + '<small>/' + (MU ? MU.vol_max : 24) + '</small>';
    });
    home.addEventListener('change', function (e) {  // send once, on release
      var r = e.target; if (!r.dataset || !r.dataset.minivol) return;
      var v = Number(r.value);
      MINI_DRAG = null;
      muCmd('global_volume', { value: v });
    });
  })();
  setInterval(pollWhen(['music'], muFetch), 3000);
  setInterval(pollWhen(['home'], muFetch), 5000);

  muFetch();
//# sourceURL=/js/music.js
