/* Boat dashboard app - js/cameras.js: Cameras tab (owner-only).
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- Cameras tab: Blink cameras, owner-only (added Dec 19, 2026) ---------- */
  var CAM = null, CAM_ERR = null, CAM_BUSY = false, CAM_SNAP = {}, CAM_PLAY = null, CAM_MSG = '';
  var CAM_REFRESH = false, CAM_PROGRESS = '', CAM_IMG_ERRORS = {};
  function camSnapBusy() { return Object.keys(CAM_SNAP).some(function (k) { return CAM_SNAP[k] === true; }); }
  function camFetch(refresh) {
    if (!isOwner()) { CAM = null; camRender(); return Promise.resolve(); }
    if (CAM_BUSY || (CAM_REFRESH && refresh !== 'final')) return Promise.resolve();
    CAM_BUSY = true; if (refresh) camRender();
    return fetch('/api/cameras' + (refresh ? '?refresh=1' : ''), { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { if (r.status === 403) throw new Error('Owners only'); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (j) { CAM = j; CAM_ERR = j && j.ok === false ? (j.error || 'Blink unavailable') : null; })
      .catch(function (e) { CAM_ERR = String(e.message || e); })
      .then(function () { CAM_BUSY = false; camRender(); });
  }
  function camWhen(iso) {
    if (!iso) return '--';
    var d = new Date(iso); if (isNaN(d)) return esc(iso);
    return d.toLocaleString('en-US', { timeZone: 'America/Nassau', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) + ' ET';
  }
  function camStatus(c) {
    var rows = [];
    if (c.battery) rows.push('<div class="kv"><span class="k">Battery</span><span class="v">' + esc(String(c.battery).toUpperCase() === 'OK' ? 'OK' : c.battery) + '</span></div>');
    if (c.temperature_f !== null && c.temperature_f !== undefined) rows.push('<div class="kv"><span class="k">Temperature</span><span class="v">' + esc(Math.round(c.temperature_f)) + '\u00b0F</span></div>');
    if (c.wifi_strength !== null && c.wifi_strength !== undefined) rows.push('<div class="kv"><span class="k">Wi-Fi</span><span class="v">' + esc(c.wifi_strength) + ' dBm</span></div>');
    rows.push('<div class="kv"><span class="k">Motion detection</span><span class="v">' + (c.motion_enabled ? 'On' : 'Off') + '</span></div>');
    rows.push('<div class="kv"><span class="k">Image updated</span><span class="v">' + esc(camWhen(c.thumb_updated)) + '</span></div>');
    return rows.join('');
  }
  function pageCameras() {
    if (!isOwner()) return '<div class="card"><div class="note">Cameras are for owners only.</div></div>';
    if (!CAM) return '<div class="card"><div class="note">' + (CAM_ERR ? 'Cameras unavailable: ' + esc(CAM_ERR) : 'Loading cameras\u2026') + '</div></div>';
    var h = '<div class="camtop">';
    (CAM.networks || []).forEach(function (n) {
      h += '<div class="camnet"><span class="camdot' + (n.status === 'online' ? ' ok' : '') + '"></span>' + esc(n.name) + ' sync module ' + esc(n.status || '') + ' \u00b7 ' + (n.armed ? 'Armed' : 'Disarmed') + '</div>';
    });
    var anySnap = camSnapBusy();
    h += '<button type="button" class="cambtn" data-cam="refresh"' + ((CAM_REFRESH || CAM_BUSY || anySnap) ? ' disabled' : '') + '>' + esc(CAM_REFRESH ? (CAM_PROGRESS || 'Refreshing\u2026') : (CAM_BUSY ? 'Refreshing\u2026' : 'Refresh')) + '</button></div>';
    if (CAM_ERR) h += '<div class="note cammsg">Showing last data: ' + esc(CAM_ERR) + '</div>';
    if (CAM_MSG) h += '<div class="note cammsg">' + esc(CAM_MSG) + '</div>';
    h += '<div class="camgrid">';
    (CAM.cameras || []).forEach(function (c) {
      var busy = !!CAM_SNAP[c.camera_id];
      var imgKey = 'camera:' + c.camera_id;
      h += '<div class="card camcard" data-cam-key="' + esc(imgKey) + '"><div class="ch"><span class="ic">' + I.camera + '</span><h2>' + esc(c.name) + '</h2></div>' +
        camImageHtml(imgKey, c.thumb_url, 'camimg', c.name + ' latest snapshot') +
        camImageError(imgKey, c.thumb_url) +
        camStatus(c) +
        '<button type="button" class="cambtn camsnap" data-cam="snap" data-id="' + esc(c.camera_id) + '"' + ((busy || CAM_REFRESH) ? ' disabled' : '') + '>' + (busy ? 'Taking snapshot\u2026' : 'Take snapshot') + '</button>' +
        (CAM_SNAP[c.camera_id + '_err'] ? '<div class="note cammsg">' + esc(CAM_SNAP[c.camera_id + '_err']) + '</div>' : '') +
        '</div>';
    });
    h += '</div>';
    var clips = CAM.clips || [];
    h += '<div class="card camclips"><div class="ch"><span class="ic">' + I.camera + '</span><h2>Recent motion clips</h2></div>';
    if (CAM_PLAY) {
      var pc = clips.filter(function (x) { return x.id === CAM_PLAY; })[0];
      h += '<div class="camplayer"><video data-cam-key="video:' + esc(CAM_PLAY) + '" controls playsinline preload="metadata" src="/api/cameras/clip?id=' + encodeURIComponent(CAM_PLAY) + '"></video>' +
        '<div class="camplaybar"><span class="note">' + (pc ? esc(pc.camera) + ' \u00b7 ' + esc(camWhen(pc.time_et)) + ' \u00b7 ' + esc(pc.kind) : '') + '</span>' +
        '<button type="button" class="cambtn" data-cam="close">Close</button></div></div>';
    }
    if (!clips.length) h += '<div class="note">No clips in the last ' + esc(CAM.clip_days || 60) + ' days.</div>';
    else {
      h += '<div class="clipgrid">';
      clips.forEach(function (x) {
        h += '<button type="button" class="clipitem' + (x.id === CAM_PLAY ? ' on' : '') + '" data-cam-key="clipitem:' + esc(x.id) + '" data-cam="play" data-id="' + esc(x.id) + '">' +
          camImageHtml('clip:' + x.id, x.thumb_url, '', '') + camImageError('clip:' + x.id, x.thumb_url) + '<span class="clipkind' + (x.source === 'pir' ? ' pir' : '') + '">' + esc(x.kind) + '</span>' +
          '<span class="clipname">' + esc(x.camera) + '</span><span class="clipwhen">' + esc(camWhen(x.time_et)) + (x.length_s ? ' \u00b7 ' + esc(x.length_s) + ' s' : '') + '</span></button>';
      });
      h += '</div>';
      if (CAM.clips_total > clips.length) h += '<div class="note">Showing the latest ' + clips.length + ' of ' + esc(CAM.clips_total) + ' clips from the last ' + esc(CAM.clip_days || 60) + ' days.</div>';
    }
    h += '</div>';
    return h;
  }
  var CAM_RETRY_SEQ = 0;
  function camImageHtml(key, url, cls, alt) {
    return '<img' + (cls ? ' class="' + cls + '"' : '') + ' data-cam-key="' + esc('img:' + key) + '" data-cam-src="' + esc(url) + '" src="' + esc(url) + '" alt="' + esc(alt) + '" loading="' + (cls ? 'eager' : 'lazy') + '">';
  }
  function camImageError(key, url) {
    var e = CAM_IMG_ERRORS['img:' + key];
    return e && e === url ? '<div class="note cammsg" data-cam-key="' + esc('imgerr:' + key) + '">Image could not be loaded.</div>' : '';
  }
  function camRetryUrl(url) {
    CAM_RETRY_SEQ++;
    return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'retry=' + CAM_RETRY_SEQ;
  }
  function camFindImage(key) {
    var el = $('camerasp'), found = null;
    if (el) Array.prototype.forEach.call(el.querySelectorAll('img'), function (x) {
      if (x.getAttribute('data-cam-key') === key) found = x;
    });
    return found;
  }

  // Keep the current picture visible until its replacement has loaded.
  function camReplaceImage(img, url) {
    var key = img.getAttribute('data-cam-key');
    img.setAttribute('data-cam-src', url);
    var ticket = {};
    img._camTicket = ticket;
    delete CAM_IMG_ERRORS[key];
    var attempt = 0;
    img._camPending = new Promise(function (resolve) {
      function load() {
        var next = new Image();
        next.onload = function () {
          if (img._camTicket !== ticket) { resolve(true); return; }
          if (img.isConnected) {
            Array.prototype.forEach.call(img.attributes, function (a) {
              if (a.name !== 'src' && a.name !== 'loading') next.setAttribute(a.name, a.value);
            });
            next.loading = 'eager';
            img.parentNode.replaceChild(next, img);
          }
          delete CAM_IMG_ERRORS[key];
          img._camPending = null;
          resolve(true);
        };
        next.onerror = function () {
          if (img._camTicket !== ticket) { resolve(true); return; }
          if (attempt++ === 0) { load(); return; }
          img._camPending = null;
          if (img.isConnected) {
            CAM_IMG_ERRORS[key] = url;
            // Show the short error without disturbing the previous picture.
            camRender();
          }
          resolve(false);
        };
        next.src = attempt ? camRetryUrl(url) : url;
      }
      load();
    });
  }

  function camSignature(n) {
    if (n.nodeType !== 1) return String(n.nodeType);
    return n.tagName + ':' + (n.getAttribute('data-cam-key') || n.classList[0] || '');
  }
  function camPatch(parent, source) {
    var cursor = parent.firstChild;
    Array.prototype.slice.call(source.childNodes).forEach(function (next) {
      var sig = camSignature(next), match = null;
      for (var c = cursor; c; c = c.nextSibling) {
        if (camSignature(c) === sig) { match = c; break; }
      }
      if (!match) { parent.insertBefore(next, cursor); return; }
      while (cursor && cursor !== match) {
        var gone = cursor; cursor = cursor.nextSibling;
        parent.removeChild(gone);
      }
      if (match.nodeType === 3 || match.nodeType === 8) {
        if (match.nodeValue !== next.nodeValue) match.nodeValue = next.nodeValue;
      } else if (match.nodeType === 1) {
        if (match.tagName === 'IMG') {
          var wanted = next.getAttribute('data-cam-src');
          var alt = next.getAttribute('alt') || '';
          if (match.getAttribute('alt') !== alt) match.setAttribute('alt', alt);
          if (match.getAttribute('data-cam-src') !== wanted) {
            if ((match.complete && match.naturalWidth > 0) || match._camPending) camReplaceImage(match, wanted);
            else {
              match.setAttribute('data-cam-src', wanted);
              match._camRetried = false;
              delete CAM_IMG_ERRORS[match.getAttribute('data-cam-key')];
              match.setAttribute('src', wanted);
            }
          }
        } else {
          Array.prototype.slice.call(match.attributes).forEach(function (a) {
            if (!next.hasAttribute(a.name)) match.removeAttribute(a.name);
          });
          Array.prototype.forEach.call(next.attributes, function (a) {
            if (match.getAttribute(a.name) !== a.value) match.setAttribute(a.name, a.value);
          });
          if (match.tagName !== 'VIDEO') camPatch(match, next);
        }
      }
      cursor = match.nextSibling;
    });
    while (cursor) {
      var rest = cursor; cursor = cursor.nextSibling;
      parent.removeChild(rest);
    }
  }
  function camPatchNow(el) {
    var tpl = document.createElement('template');
    tpl.innerHTML = pageCameras();
    camPatch(el, tpl.content);
  }
  function camRender() {
    var el = $('camerasp'); if (!el) return;
    var playing = el.querySelector('video');
    if (playing && !playing.paused && !playing.ended) return;
    camPatchNow(el);
  }
  function camSnap(id, fromRefresh) {
    if (CAM_SNAP[id] || (CAM_REFRESH && fromRefresh !== true)) return Promise.resolve(false);
    CAM_SNAP[id] = true; delete CAM_SNAP[id + '_err']; camRender();
    return Promise.resolve().then(function () {
      return postJSON('/api/cameras/snap', { camera_id: id });
    }).then(function (j) {
      if (!j || j.ok === false || !j.thumb_url) throw new Error((j && j.error) || 'Snapshot failed');
      if (CAM) (CAM.cameras || []).forEach(function (c) {
        if (String(c.camera_id) === String(id)) { c.thumb_url = j.thumb_url; c.thumb_updated = j.thumb_updated; }
      });
      if (j.updated === false) {
        CAM_SNAP[id + '_err'] = 'Blink did not return a newer image yet; try Refresh in a moment.';
        return false;
      }
      return true;
    }).catch(function (e) {
      CAM_SNAP[id + '_err'] = (e && e.message) || 'Snapshot failed';
      return false;
    }).then(function (success) {
      CAM_SNAP[id] = false; camRender();
      var img = camFindImage('img:camera:' + id);
      if (!success || !img || !img._camPending) return success;
      return img._camPending;
    });
  }
  async function camRefreshAll() {
    if (!isOwner()) { CAM = null; camRender(); return; }
    if (CAM_REFRESH || CAM_BUSY || camSnapBusy()) return;
    CAM_REFRESH = true; CAM_MSG = '';
    var failed = [];
    try {
      var cams = CAM && CAM.cameras ? CAM.cameras.slice() : [];
      if (!cams.length) {
        CAM_PROGRESS = 'Refreshing…'; camRender();
        await camFetch('final');
        cams = CAM && CAM.cameras ? CAM.cameras.slice() : [];
      }
      for (var i = 0; i < cams.length; i++) {
        CAM_PROGRESS = 'Taking snapshot ' + (i + 1) + ' of ' + cams.length + '…';
        camRender();
        if (!await camSnap(String(cams[i].camera_id), true)) failed.push(cams[i].name);
      }
      CAM_PROGRESS = 'Updating status and clips…'; camRender();
      await camFetch('final');
      var pending = [];
      var el = $('camerasp');
      if (el) Array.prototype.forEach.call(el.querySelectorAll('img'), function (img) {
        if (img._camPending) pending.push(img._camPending);
      });
      await Promise.all(pending);
    } catch (e) {
      CAM_ERR = String((e && e.message) || e);
    } finally {
      CAM_REFRESH = false; CAM_PROGRESS = '';
      CAM_MSG = failed.length ? 'Could not refresh: ' + failed.join(', ') + '.' : '';
      camRender();
    }
  }
  (function () {
    var el = $('camerasp'); if (!el) return;
    el.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('[data-cam]') : null;
      if (!b || b.disabled) return;
      var a = b.dataset.cam;
      if (a === 'refresh') return camRefreshAll();
      if (a === 'snap') return camSnap(b.dataset.id);
      if (a === 'play') { CAM_PLAY = b.dataset.id; var v0 = el.querySelector('video'); if (v0) v0.pause(); camPatchNow(el); var v = el.querySelector('video'); if (v) { v.scrollIntoView({ behavior: 'smooth', block: 'center' }); var pr = v.play(); if (pr && pr.catch) pr.catch(function () {}); } return; }
      if (a === 'close') { CAM_PLAY = null; var v1 = el.querySelector('video'); if (v1) v1.pause(); camPatchNow(el); }
    });
    el.addEventListener('error', function (e) {
      var img = e.target;
      if (!img || img.tagName !== 'IMG' || !img.hasAttribute('data-cam-key')) return;
      var key = img.getAttribute('data-cam-key'), url = img.getAttribute('data-cam-src');
      if (!img._camRetried) {
        img._camRetried = true;
        img.setAttribute('src', camRetryUrl(url));
        return;
      }
      CAM_IMG_ERRORS[key] = url;
      camRender();
    }, true);
    el.addEventListener('load', function (e) {
      var img = e.target;
      if (!img || img.tagName !== 'IMG' || !img.hasAttribute('data-cam-key')) return;
      var key = img.getAttribute('data-cam-key');
      if (CAM_IMG_ERRORS[key] && !img._camPending) { delete CAM_IMG_ERRORS[key]; camRender(); }
    }, true);
  })();

  setInterval(footTick, 1000);  // replaces setInterval(load, 60000); footTick starts each load when the countdown reaches 0
  setInterval(pollWhen(['home', 'weather'], loadWind), 60000);
  setInterval(pollWhen(['home', 'water'], loadWM), 60000);
  setInterval(pollWhen(['home', 'weather'], loadEnv), 300000);
  setInterval(pollWhen(['home', 'weather'], loadTides), 1800000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) refreshVisibleTab(true); });
//# sourceURL=/js/cameras.js
