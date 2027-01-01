/* Boat dashboard app - js/player.js: Boat Player (Aux): YouTube Music, Internet Radio, Pandora.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Boat Player (Aux): YouTube Music, Internet Radio, Pandora (the owner asked, Dec 22, 2026) ---------- */
  var BP = null, BP_TAB = 'yt', BP_RES = [], BP_Q = '', BP_MSG = '', BP_BUSY = false, BP_SEARCHING = false, BP_ADD = false, BP_TIMER = null;
  function bpOwner() { return typeof isOwner === 'function' && !!isOwner(); }
  function bpNowSig() { var b = BP || {}; return [b.engine, b.state, b.paused, b.title, b.artist, b.thumb, b.duration, b.elapsed == null ? null : Math.floor(b.elapsed / 5), b.queue_index, b.station && b.station.id].join('|'); }
  function bpFetch() {
    if (currentPage() !== 'music' && BP !== null) { /* still refresh slowly so state is ready */ }
    return fetch('/api/player/status', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) {
      var before = BP ? bpNowSig() : null;
      BP = j;
      bpRender();
      if (before !== bpNowSig() && MU) {
        var pg = currentPage();
        if (pg === 'music') muRender();
        if (pg === 'home' && typeof miniPlace === 'function') miniPlace();
      }
    }).catch(function () {});
  }
  function bpPost(action, body) {
    BP_BUSY = true; BP_MSG = ''; bpRender();
    return postJSON('/api/player/' + action, body || {}).then(function (j) { BP_BUSY = false; return bpFetch().then(function () { return j; }); })
      .catch(function (e) { BP_BUSY = false; BP_MSG = e.message || 'Player command failed'; bpRender(); });
  }
  function bpMmss(s) { if (s == null || isNaN(s)) return ''; s = Math.max(0, Math.floor(s)); var m = Math.floor(s / 60), r = s % 60; return m + ':' + (r < 10 ? '0' : '') + r; }
  function bpEngineName(e) { return e === 'yt' ? 'YouTube Music' : e === 'radio' ? 'Internet Radio' : e === 'pandora' ? 'Pandora' : ''; }
  function bpStateText(s) { return { playing: 'Playing', paused: 'Paused', loading: 'Loading…', buffering: 'Buffering…', stopped: 'Stopped' }[s] || 'Stopped'; }
  function bpArt(src) {
    if (src) return '<img class="bpart" src="' + esc(src) + '" alt="" onerror="this.outerHTML=\'<div class=&quot;bpart&quot;>♪</div>\'">';
    return '<div class="bpart">♪</div>';
  }
  function bpTrackArt(t) { return t && t.id ? '/api/player/art?v=' + encodeURIComponent(t.id) : ''; }
  function bpNowHtml(owner) {
    var b = BP || {}, active = b.engine && b.state !== 'stopped';
    var src = b.engine ? bpEngineName(b.engine) : 'Boat Player';
    var artSrc = '';
    if (b.engine === 'yt' && b.queue && b.queue_index >= 0 && b.queue[b.queue_index]) artSrc = bpTrackArt(b.queue[b.queue_index]);
    else if (b.thumb) artSrc = b.thumb;
    var title = b.title || (b.engine ? '' : 'Nothing playing');
    var artist = b.artist || '';
    if (!b.engine) artist = 'Pick YouTube Music, Internet Radio or Pandora below';
    var tm = '';
    if (b.engine === 'yt' && b.duration) tm = bpMmss(b.elapsed) + ' / ' + bpMmss(b.duration);
    var h = '<div class="bpnow">' + bpArt(artSrc) + '<div class="bpmeta"><div class="bpsrc">' + esc(src) + '</div><div class="bptitle">' + esc(title) + '</div>' +
      (artist ? '<div class="bpartist">' + esc(artist) + '</div>' : '') + (tm ? '<div class="bptime">' + esc(tm) + '</div>' : '') + '</div></div>';
    if (owner) {
      var dis = b.engine ? '' : ' disabled';
      var pp = b.paused || b.state === 'stopped' ? 'Play' : 'Pause';
      h += '<div class="bptrans"><button type="button" class="bpbtn" data-bp="prev"' + (b.engine === 'yt' ? '' : ' disabled') + '>Prev</button>' +
        '<button type="button" class="bpbtn main" data-bp="playpause"' + dis + '>' + pp + '</button>' +
        '<button type="button" class="bpbtn" data-bp="next"' + ((b.engine === 'yt' || b.engine === 'pandora') ? '' : ' disabled') + '>Skip</button>' +
        '<button type="button" class="bpbtn" data-bp="stop"' + dis + '>Stop</button></div>';
      h += '<label class="bpaux"><input type="checkbox" data-bpaux' + (b.auto_aux !== false ? ' checked' : '') + '> Auto-switch stereo to Aux when playing</label>';
    }
    if (b.error) h += '<div class="bpmsg">' + esc(b.error) + '</div>';
    return h;
  }
  /* ---------- YouTube Music browser (the owner, Dec 22, 2026: "Not very user friendly for YouTube music. Need access to playlists, etc") ---------- */
  var YT = { view: 'search', lib: null, libT: 0, libLoading: false, home: null, homeLoading: false, filter: 'songs',
             res: null, resFilter: null, resQ: '', searching: false, pl: null, plLoading: false, plStack: [], busy: '' };
  function ytGet(url) {
    return fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { return r.json().then(function (j) { if (!r.ok && !j.error) j.error = 'HTTP ' + r.status; return j; }); });
  }
  function ytSignedIn() { return !!(BP && BP.yt_signed_in); }
  function ytLoadLib(force) {
    if (YT.libLoading) return;
    if (!force && YT.lib && Date.now() - YT.libT < 60000) return;
    YT.libLoading = true;
    ytGet('/api/player/yt/library').then(function (j) { YT.libLoading = false; YT.lib = j; YT.libT = Date.now(); bpRender(); })
      .catch(function () { YT.libLoading = false; YT.lib = { error: 'Could not load your library', playlists: [], history: [] }; bpRender(); });
  }
  function ytLoadHome(force) {
    if (YT.homeLoading || (YT.home && !force)) return;
    YT.homeLoading = true;
    ytGet('/api/player/yt/home').then(function (j) { YT.homeLoading = false; YT.home = j; bpRender(); })
      .catch(function () { YT.homeLoading = false; YT.home = { error: 'Could not load mixes', shelves: [] }; bpRender(); });
  }
  function ytOpenPlaylist(id, kind) {
    if (!id) return;
    if (YT.pl) YT.plStack.push(YT.pl);
    YT.plLoading = id; YT.pl = { id: id, loading: true, kind: kind || 'playlist' }; bpRender();
    ytGet('/api/player/yt/playlist?id=' + encodeURIComponent(id)).then(function (j) {
      YT.plLoading = false;
      if (j.error) { YT.pl = { id: id, error: j.error, title: 'Playlist', tracks: [] }; }
      else YT.pl = j;
      bpRender();
    }).catch(function () { YT.plLoading = false; YT.pl = { id: id, error: 'Could not open this playlist', title: 'Playlist', tracks: [] }; bpRender(); });
  }
  function ytBack() { YT.pl = YT.plStack.length ? YT.plStack.pop() : null; bpRender(); }
  function ytSearch() {
    var q = (BP_Q || '').trim(); if (!q) return;
    YT.searching = true; BP_MSG = ''; bpRender();
    ytGet('/api/player/yt/search?q=' + encodeURIComponent(q) + '&filter=' + encodeURIComponent(YT.filter)).then(function (j) {
      YT.searching = false;
      if (j.open_playlist) { YT.res = null; YT.resQ = q; YT.plStack = []; YT.pl = j; bpRender(); return; }
      YT.res = j.results || []; YT.resFilter = j.filter || YT.filter; YT.resQ = q;
      if (j.error) BP_MSG = j.error;
      bpRender();
    }).catch(function () { YT.searching = false; BP_MSG = 'Search failed'; bpRender(); });
  }
  function ytImg(src, cls) {
    if (src) return '<img class="' + (cls || '') + '" src="' + esc(src) + '" alt="" loading="lazy" onerror="this.outerHTML=\'<div class=&quot;ytph ' + (cls || '') + '&quot;>♪</div>\'">';
    return '<div class="ytph ' + (cls || '') + '">♪</div>';
  }
  function ytTrackImg(t) { return t && (t.id || t.videoId) ? '/api/player/art?v=' + encodeURIComponent(t.id || t.videoId) : (t && t.thumb) || ''; }
  function ytBtn(attr, label, main, dis) { return '<button type="button" class="bpbtn small' + (main ? ' main' : '') + '" ' + attr + (dis ? ' disabled' : '') + '>' + label + '</button>'; }
  function ytBanner(what) {
    if (ytSignedIn()) return '';
    var err = BP && BP.yt_auth_error;
    return '<div class="bpnote ytbanner"><b>YouTube Music account linking pending</b><div>' + esc(what) + ' will appear here once your YouTube Music account is linked. Search (songs, playlists, albums), pasting a playlist link, and Radio already work.</div>' +
      (err ? '<div style="margin-top:4px">' + esc(err) + '</div>' : '') + '</div>';
  }
  function ytSongRow(t, i, listName, owner, opts) {
    opts = opts || {};
    var b = BP || {};
    var cur = b.engine === 'yt' && b.queue && b.queue_index >= 0 && b.queue[b.queue_index] && (b.queue[b.queue_index].id === t.id || b.queue[b.queue_index].orig_id === t.id);
    var sub = [t.artist || '', t.duration || ''].filter(Boolean).join(' · ');
    var tap = owner && opts.tapPlay !== false ? ' data-yttap="' + listName + ':' + i + '"' : '';
    var h = '<div class="bprow ytrow' + (cur ? ' cur' : '') + '"><div class="ytart"' + tap + '>' + ytImg(opts.art || ytTrackImg(t)) + '</div>' +
      '<div class="bprtxt"' + tap + '><div class="bprtitle">' + (cur ? '▶ ' : '') + esc(t.title) + '</div><div class="bprsub">' + esc(sub) + (t.unavailable ? ' · not available here' : '') + '</div></div>';
    if (owner) {
      h += '<div class="bprbtns ytbtns">' + ytBtn('data-ytplay="' + listName + ':' + i + '"', '▶ Play', true) +
        ytBtn('data-ytqueue="' + listName + ':' + i + '"', '+ Queue') + ytBtn('data-ytradio="' + listName + ':' + i + '"', '◉ Radio') + '</div>';
    }
    return h + '</div>';
  }
  function ytCollCard(p, i, listName, owner) {
    var sub = [p.artist || '', p.count || ''].filter(Boolean).join(' · ');
    var h = '<div class="ytcard"><div class="ytcardmain" data-ytopen="' + listName + ':' + i + '">' + ytImg(p.thumb, 'ytcardimg') +
      '<div class="bprtxt"><div class="bprtitle">' + esc(p.title) + '</div><div class="bprsub">' + esc(sub || (p.type === 'album' ? 'Album' : 'Playlist')) + '</div></div></div>';
    h += '<div class="bprbtns ytbtns">' + ytBtn('data-ytopen="' + listName + ':' + i + '"', 'Open') +
      (owner ? ytBtn('data-ytplplay="' + listName + ':' + i + '"', '▶ Play', true) + ytBtn('data-ytplshuf="' + listName + ':' + i + '"', '⤨ Shuffle') : '') + '</div></div>';
    return h;
  }
  function ytTopActions(owner, listName, n) {
    if (!owner || !n) return '';
    return '<div class="yttop">' + ytBtn('data-ytall="' + listName + '"', '▶ Play All', true) + ytBtn('data-ytshuf="' + listName + '"', '⤨ Shuffle') + '</div>';
  }
  function ytPlaylistDetailHtml(owner) {
    var p = YT.pl, h = '<div class="ytplhead"><button type="button" class="bpbtn small ytback" data-ytback>‹ Back</button></div>';
    if (p.loading) return h + '<div class="ytload">Opening playlist…</div>';
    var tr = p.tracks || [];
    h += '<div class="ytplinfo">' + ytImg(p.thumb, 'ytplimg') + '<div class="bprtxt"><div class="ytpltitle">' + esc(p.title || 'Playlist') + '</div>' +
      '<div class="bprsub">' + esc([p.author || '', tr.length ? tr.length + (tr.length === 1 ? ' song' : ' songs') : ''].filter(Boolean).join(' · ')) + '</div></div></div>';
    if (p.error) h += '<div class="bpmsg">' + esc(p.error) + '</div>';
    if (p.note) h += '<div class="bpnote">' + esc(p.note) + '</div>';
    h += ytTopActions(owner, 'pl', tr.length);
    if (p.region_blocked) h += '<div class="ytnote">' + (p.region_blocked === tr.length ? 'These songs' : p.region_blocked + ' of these songs') + ' are blocked on YouTube Music in the Bahamas; when played, the boat finds a playable YouTube version of the same song.</div>';
    h += '<div class="ytlist">';
    tr.forEach(function (t, i) { h += ytSongRow(t, i, 'pl', owner); });
    h += '</div>';
    if (!tr.length && !p.error && !p.note) h += '<div class="bprsub" style="font-size:17px">This playlist is empty</div>';
    return h;
  }
  function bpYtHtml(owner) {
    var b = BP || {}, h = '';
    var q = b.queue || [];
    var views = [['playlists', 'Playlists'], ['liked', 'Liked'], ['recent', 'Recent'], ['mixes', 'Mixes'], ['search', 'Search'], ['queue', 'Queue' + (q.length ? ' (' + q.length + ')' : '')]];
    h += '<div class="ytnav">' + views.map(function (v) { return '<button type="button" class="ytpill' + (YT.view === v[0] ? ' sel' : '') + '" data-ytview="' + v[0] + '">' + v[1] + '</button>'; }).join('') + '</div>';
    if (YT.busy) h += '<div class="ytload">' + esc(YT.busy) + '</div>';
    if (YT.pl && YT.view !== 'queue') return h + ytPlaylistDetailHtml(owner);
    var lib = YT.lib || {};
    if (YT.view === 'playlists') {
      ytLoadLib();
      if (!ytSignedIn()) {
        h += ytBanner('Your playlists');
        h += '<div class="yttop"><button type="button" class="bpbtn small main" data-ytview="search">Search playlists</button><button type="button" class="bpbtn small" data-ytview="mixes">Browse mixes</button></div>';
      } else {
        if (!YT.lib) h += '<div class="ytload">Loading your playlists…</div>';
        var pls = lib.playlists || [];
        if (lib.liked) pls = [{ type: 'playlist', id: 'LM', title: 'Liked Songs', artist: 'YouTube Music', count: lib.liked.count ? lib.liked.count + ' songs' : '', thumb: lib.liked.thumb }].concat(pls);
        if (YT.lib && !pls.length) h += '<div class="bprsub" style="font-size:17px">No playlists in your library</div>';
        h += '<div class="ytcards">';
        pls.forEach(function (p, i) { h += ytCollCard(p, i, 'lib', owner); });
        h += '</div>';
      }
    } else if (YT.view === 'liked') {
      ytLoadLib();
      if (!ytSignedIn()) h += ytBanner('Your Liked Songs');
      else if (YT.plLiked) { /* never */ }
      else {
        if (!YT.liked) {
          YT.liked = { loading: true };
          ytGet('/api/player/yt/playlist?id=LM').then(function (j) { YT.liked = j; bpRender(); }).catch(function () { YT.liked = { error: 'Could not load Liked Songs', tracks: [] }; bpRender(); });
        }
        var lt = (YT.liked && YT.liked.tracks) || [];
        if (YT.liked.loading) h += '<div class="ytload">Loading Liked Songs…</div>';
        if (YT.liked.error) h += '<div class="bpmsg">' + esc(YT.liked.error) + '</div>';
        h += ytTopActions(owner, 'liked', lt.length);
        lt.forEach(function (t, i) { h += ytSongRow(t, i, 'liked', owner); });
        if (YT.liked && !YT.liked.loading && !lt.length && !YT.liked.error) h += '<div class="bprsub" style="font-size:17px">No Liked Songs yet</div>';
      }
    } else if (YT.view === 'recent') {
      ytLoadLib();
      if (!ytSignedIn()) h += ytBanner('Your recently played songs');
      else {
        var ht = lib.history || [];
        if (!YT.lib) h += '<div class="ytload">Loading recently played…</div>';
        h += ytTopActions(owner, 'hist', ht.length);
        ht.forEach(function (t, i) { h += ytSongRow(t, i, 'hist', owner); });
        if (YT.lib && !ht.length) h += '<div class="bprsub" style="font-size:17px">Nothing played recently</div>';
      }
    } else if (YT.view === 'mixes') {
      ytLoadHome();
      var hm = YT.home;
      if (!hm) h += '<div class="ytload">Loading mixes…</div>';
      else {
        if (hm.error) h += '<div class="bpmsg">' + esc(hm.error) + '</div>';
        if (!hm.signed_in) h += '<div class="ytnote">Popular playlists and mixes. Your personal mixes appear once your YouTube Music account is linked.</div>';
        (hm.shelves || []).forEach(function (s, si) {
          h += '<div class="ytshelf"><div class="ytshelfh">' + esc(s.title) + '</div><div class="ytshelfrow">';
          (s.items || []).forEach(function (it, ii) {
            var key = 'shelf' + si + ':' + ii;
            var isSong = it.type === 'song';
            h += '<div class="ytmix">' + ytImg(isSong ? ytTrackImg(it) : it.thumb, 'ytmiximg') + '<div class="ytmixtitle">' + esc(it.title) + '</div>' +
              '<div class="ytmixsub">' + esc(it.artist || '') + '</div><div class="ytmixbtns">' +
              (isSong ? (owner ? ytBtn('data-ytplay="' + key + '"', '▶ Play', true) + ytBtn('data-ytradio="' + key + '"', '◉ Radio') : '')
                      : ytBtn('data-ytopen="' + key + '"', 'Open') + (owner ? ytBtn('data-ytplplay="' + key + '"', '▶ Play', true) : '')) +
              '</div></div>';
          });
          h += '</div></div>';
        });
      }
    } else if (YT.view === 'search') {
      h += '<form class="bpsearch" data-bpsearch><input class="bpinput" type="search" data-bpq placeholder="Search, or paste a playlist link" value="' + esc(BP_Q) + '" enterkeyhint="search" autocomplete="off" autocapitalize="off"><button type="submit" class="bpbtn main" style="min-width:84px">Go</button></form>';
      h += '<div class="ytfilters">' + [['songs', 'Songs'], ['playlists', 'Playlists'], ['albums', 'Albums']].map(function (f) { return '<button type="button" class="ytpill' + (YT.filter === f[0] ? ' sel' : '') + '" data-ytfilter="' + f[0] + '">' + f[1] + '</button>'; }).join('') + '</div>';
      if (YT.searching) h += '<div class="ytload">Searching…</div>';
      var res = YT.res || [];
      if (YT.res && !res.length && !YT.searching) h += '<div class="bprsub" style="font-size:17px;margin-top:8px">No results for “' + esc(YT.resQ) + '”</div>';
      if (YT.resFilter === 'playlists' || YT.resFilter === 'albums') {
        h += '<div class="ytcards">';
        res.forEach(function (p, i) { h += ytCollCard(p, i, 'res', owner); });
        h += '</div>';
      } else {
        res.forEach(function (t, i) { h += ytSongRow(t, i, 'res', owner); });
      }
    } else if (YT.view === 'queue') {
      h += '<div class="bpqh"><span>Queue' + (q.length ? ' (' + q.length + ')' : '') + '</span>' + (owner && q.length > 1 ? '<button type="button" class="bpbtn small" data-bp="yt/queue/clear">Clear</button>' : '') + '</div>';
      if (!q.length) h += '<div class="bprsub" style="font-size:17px">Queue is empty</div>';
      h += '<div class="bpq">';
      q.forEach(function (t, i) {
        var cur = b.engine === 'yt' && i === b.queue_index;
        h += '<div class="bprow ytrow' + (cur ? ' cur' : '') + '"><div class="ytart">' + ytImg(bpTrackArt(t)) + '</div><div class="bprtxt"><div class="bprtitle">' + (cur ? '▶ ' : '') + esc(t.title) + '</div><div class="bprsub">' + esc(t.artist || '') + (t.duration ? ' · ' + esc(t.duration) : '') + (cur ? ' · Now playing' : '') + '</div></div>' +
          (owner ? '<div class="bprbtns ytbtns qbtns">' + (!cur ? '<button type="button" class="bpbtn small" data-bpqplay="' + i + '">▶ Play</button>' : '') + '<button type="button" class="bpbtn small" data-bpqdel="' + i + '" aria-label="Remove from queue">✕ Remove</button></div>' : '') + '</div>';
      });
      h += '</div>';
    }
    return h;
  }
  function ytListOf(name) {
    if (name === 'pl') return (YT.pl && YT.pl.tracks) || [];
    if (name === 'liked') return (YT.liked && YT.liked.tracks) || [];
    if (name === 'hist') return (YT.lib && YT.lib.history) || [];
    if (name === 'res') return YT.res || [];
    if (name === 'lib') {
      var lib = YT.lib || {}, pls = (lib.playlists || []).slice();
      if (lib.liked) pls = [{ id: 'LM', title: 'Liked Songs' }].concat(pls);
      return pls;
    }
    var m = /^shelf(\d+)$/.exec(name);
    if (m && YT.home && YT.home.shelves) return (YT.home.shelves[Number(m[1])] || {}).items || [];
    return [];
  }
  function ytItem(ref) { var p = String(ref).split(':'); return ytListOf(p[0])[Number(p[1])]; }
  function ytPost(action, body, busyText) {
    YT.busy = busyText || ''; bpRender();
    return bpPost(action, body).then(function (j) { YT.busy = ''; bpRender(); return j; });
  }
  function ytPlayTracks(list, start, shuffle) {
    var tracks = list.map(function (t) { return { id: t.id || t.videoId, title: t.title, artist: t.artist, duration: t.duration }; }).filter(function (t) { return !!t.id; });
    if (!tracks.length) return;
    return ytPost('yt/play_list', { tracks: tracks, start_index: start || 0, shuffle: !!shuffle }, shuffle ? 'Starting shuffle…' : 'Starting…');
  }
  function ytPlayPlaylist(p, shuffle) {
    if (!p || !p.id) return;
    return ytPost('yt/play_list', { playlist_id: p.id, shuffle: !!shuffle, start_index: 0 }, shuffle ? 'Shuffling playlist…' : 'Starting playlist…');
  }
  function ytHandleClick(t, d) {
    if (d.ytview) { YT.view = d.ytview; YT.pl = null; YT.plStack = []; BP_MSG = ''; if (d.ytview === 'liked') YT.liked = null; if (d.ytview === 'recent' || d.ytview === 'playlists') ytLoadLib(true); bpRender(); return true; }
    if (d.ytfilter) { YT.filter = d.ytfilter; if ((BP_Q || '').trim() && YT.res !== null) ytSearch(); else bpRender(); return true; }
    if (t.hasAttribute('data-ytback')) { ytBack(); return true; }
    if (d.ytopen) { var p = ytItem(d.ytopen); if (p) ytOpenPlaylist(p.id || p.playlistId, p.type); return true; }
    if (!bpOwner()) return true;
    if (d.ytplay) { var x = ytItem(d.ytplay); if (x) bpPost('yt/play', { id: x.id || x.videoId, title: x.title, artist: x.artist, duration: x.duration }); return true; }
    if (d.yttap) {
      var ref = String(d.yttap).split(':'), ln = ref[0], idx = Number(ref[1]), list = ytListOf(ln);
      if (ln === 'pl') ytPlayTracks(list, idx, false);
      else if (list[idx]) bpPost('yt/play', { id: list[idx].id || list[idx].videoId, title: list[idx].title, artist: list[idx].artist, duration: list[idx].duration });
      return true;
    }
    if (d.ytqueue) { var xq = ytItem(d.ytqueue); if (xq) bpPost('yt/queue_add', { id: xq.id || xq.videoId, title: xq.title, artist: xq.artist, duration: xq.duration }).then(function (j) { if (j && j.ok) { BP_MSG = 'Added to queue'; bpRender(); } }); return true; }
    if (d.ytradio) { var xr = ytItem(d.ytradio); if (xr) ytPost('yt/radio', { video_id: xr.id || xr.videoId, title: xr.title, artist: xr.artist }, 'Starting radio…'); return true; }
    if (d.ytplplay) { ytPlayPlaylist(ytItem(d.ytplplay), false); return true; }
    if (d.ytplshuf) { ytPlayPlaylist(ytItem(d.ytplshuf), true); return true; }
    if (d.ytall) { ytPlayTracks(ytListOf(d.ytall), 0, false); return true; }
    if (d.ytshuf) { ytPlayTracks(ytListOf(d.ytshuf), 0, true); return true; }
    return false;
  }
  function bpRadioHtml(owner) {
    var b = BP || {}, list = b.radio || [], h = '<div class="bpstations">';
    list.forEach(function (s) {
      var sel = b.engine === 'radio' && b.station && b.station.id === s.id && b.state !== 'stopped';
      h += '<button type="button" class="bpstn' + (sel ? ' sel' : '') + '" data-bpradio="' + esc(s.id) + '"' + (owner ? '' : ' disabled') + '><b>' + (sel ? '▶ ' : '') + esc(s.name) + '</b><small>' + esc(s.sub || '') + '</small>' +
        (owner ? '<span class="bpdel" data-bpdel="' + esc(s.id) + '">Remove</span>' : '') + '</button>';
    });
    h += '</div>';
    if (owner) {
      if (!BP_ADD) h += '<div style="margin-top:10px"><button type="button" class="bpbtn small" data-bpadd>+ Add station</button></div>';
      else h += '<form class="bpadd" data-bpaddform><input class="bpinput" data-bpaddname placeholder="Station name" maxlength="60"><input class="bpinput" data-bpaddurl placeholder="Stream URL (https://…)" inputmode="url" autocapitalize="off"><div style="display:flex;gap:8px"><button type="submit" class="bpbtn main" style="flex:1">Save station</button><button type="button" class="bpbtn" data-bpaddcancel style="flex:1">Cancel</button></div></form>';
    }
    return h;
  }
  function bpPandoraHtml(owner) {
    var p = (BP && BP.pandora) || {}, h = '';
    if (!p.configured || p.us_ip === false) {
      h += '<div class="bpnote"><b>Pandora is not connected yet</b><ul>';
      (p.needs || []).forEach(function (n) { h += '<li>' + esc(n) + '</li>'; });
      h += '</ul><div style="margin-top:8px">Internet location check: ' + esc(p.geo_country === 'BS' ? 'Bahamas' : (p.geo_country || 'unknown')) + (p.geo_region ? ', ' + esc(p.geo_region) : '') + (p.us_ip === false ? ' (Pandora needs a US address)' : '') + '</div>' +
        '<div style="margin-top:6px">The Pandora controls are ready and will work as soon as the login is saved on the Pi and the connection shows a US address.</div></div>';
      return h;
    }
    if (p.login_error) h += '<div class="bpmsg">Pandora: ' + esc(p.login_error) + '</div>';
    var sts = p.stations || [];
    if (!sts.length) h += '<div style="margin-bottom:8px">' + (owner ? '<button type="button" class="bpbtn main" data-bp="pandora/start">Load my Pandora stations</button>' : '<div class="bprsub">No Pandora stations loaded</div>') + '</div>';
    h += '<div class="bpstations">';
    sts.forEach(function (s) {
      var sel = BP.engine === 'pandora' && p.station && p.station.name === s.name;
      h += '<button type="button" class="bpstn' + (sel ? ' sel' : '') + '" data-bppd="' + esc(s.id) + '"' + (owner ? '' : ' disabled') + '><b>' + esc(s.name) + '</b></button>';
    });
    h += '</div>';
    if (owner && BP.engine === 'pandora') h += '<div class="bppd"><button type="button" class="bpbtn" data-bp="pandora/love">👍 Thumb up</button><button type="button" class="bpbtn" data-bp="pandora/ban">👎 Thumb down</button><button type="button" class="bpbtn" data-bp="next">Skip ⏭</button></div>';
    return h;
  }
  function bpRender() {
    var el = $('boatplayer'); if (!el) return;
    if (currentPage() !== 'music' && !el.innerHTML) return;
    var a = document.activeElement;
    if (a && el.contains(a) && (a.tagName === 'INPUT')) return;  // don't clobber typing
    var owner = bpOwner(), b = BP || {};
    var st = b.engine ? bpStateText(b.state) : 'Stopped';
    var h = '<div class="card"><div class="bphead"><h2>Boat Player (Aux)</h2><span class="bpheadr"><span class="bpstate' + (b.state === 'playing' ? ' on' : '') + '">' + esc(st) + '</span>' +
      (owner && b.engine && b.state !== 'stopped' ? '<button type="button" class="bpbtn small bpstop" data-bp="stop">Stop</button>' : '') + '</span></div>';
    if (owner) h += '<label class="bpaux"><input type="checkbox" data-bpaux' + (b.auto_aux !== false ? ' checked' : '') + '> Auto-switch stereo to Aux when playing</label>';
    if (b.error) h += '<div class="bpmsg">' + esc(b.error) + '</div>';
    h += '<div class="bptabs">' + [['yt', 'YouTube Music'], ['radio', 'Internet Radio'], ['pandora', 'Pandora']].map(function (t) { return '<button type="button" class="bptab' + (BP_TAB === t[0] ? ' sel' : '') + '" data-bptab="' + t[0] + '">' + t[1] + '</button>'; }).join('') + '</div>';
    h += BP_TAB === 'yt' ? bpYtHtml(owner) : BP_TAB === 'radio' ? bpRadioHtml(owner) : bpPandoraHtml(owner);
    if (BP_MSG) h += '<div class="bpmsg">' + esc(BP_MSG) + '</div>';
    if (!owner) h += '<div class="bpguest">View only. Player controls are for owners.</div>';
    h += '</div>';
    el.innerHTML = h;
  }
  function bpSearch() {
    var q = (BP_Q || '').trim(); if (!q) return;
    BP_SEARCHING = true; bpRender();
    fetch('/api/player/yt/search?q=' + encodeURIComponent(q), { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { return r.json(); })
      .then(function (j) { BP_SEARCHING = false; BP_RES = j.results || []; if (j.error) BP_MSG = j.error; bpRender(); })
      .catch(function () { BP_SEARCHING = false; BP_MSG = 'Search failed'; bpRender(); });
  }
  (function () {
    var el = $('boatplayer'); if (!el) return;
    el.addEventListener('input', function (e) { if (e.target && e.target.hasAttribute('data-bpq')) BP_Q = e.target.value; });
    el.addEventListener('change', function (e) {
      if (e.target && e.target.hasAttribute('data-bpaux')) bpPost('settings', { auto_aux: !!e.target.checked });
    });
    el.addEventListener('submit', function (e) {
      var f = e.target;
      if (f.hasAttribute('data-bpsearch')) { e.preventDefault(); var i = f.querySelector('[data-bpq]'); BP_Q = i ? i.value : BP_Q; if (i) i.blur(); ytSearch(); }
      if (f.hasAttribute('data-bpaddform')) {
        e.preventDefault();
        var n = (f.querySelector('[data-bpaddname]') || {}).value || '', u = (f.querySelector('[data-bpaddurl]') || {}).value || '';
        bpPost('radio/add', { name: n.trim(), url: u.trim() }).then(function (j) { if (j && j.ok) BP_ADD = false; bpRender(); });
      }
    });
    el.addEventListener('click', function (e) {
      var t = e.target.closest ? e.target.closest('button, span[data-bpdel]') : null; if (!t) return;
      var d = t.dataset;
      if (d.bptab) { BP_TAB = d.bptab; BP_MSG = ''; bpRender(); return; }
      if (d.bpdel) { e.stopPropagation(); if (confirm('Remove this station?')) bpPost('radio/delete', { id: d.bpdel }); return; }
      if (!bpOwner()) return;
      if (d.bp) return bpPost(d.bp, {});
      if (ytHandleClick(t, d)) return;
      if (d.bpplay != null || d.bpqueue != null) {
        var r = BP_RES[Number(d.bpplay != null ? d.bpplay : d.bpqueue)]; if (!r) return;
        return bpPost(d.bpplay != null ? 'yt/play' : 'yt/queue', { id: r.id, title: r.title, artist: r.artist, duration: r.duration });
      }
      if (d.bpqplay != null) return bpPost('yt/queue/play', { index: Number(d.bpqplay) });
      if (d.bpqdel != null) return bpPost('yt/queue/remove', { index: Number(d.bpqdel) });
      if (d.bpradio) return bpPost('radio/play', { id: d.bpradio });
      if (d.bppd != null) return bpPost('pandora/station', { id: d.bppd });
      if (t.hasAttribute('data-bpadd')) { BP_ADD = true; bpRender(); return; }
      if (t.hasAttribute('data-bpaddcancel')) { BP_ADD = false; bpRender(); return; }
    });
    setInterval(function () { var pg = currentPage(); if (pg === 'music' || pg === 'home') bpFetch(); }, 3000);
    bpFetch();
  })();
//# sourceURL=/js/player.js
