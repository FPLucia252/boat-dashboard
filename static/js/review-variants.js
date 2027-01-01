/* Boat dashboard app - js/review-variants.js: non-live review variants, only with ?rv=<group>-<letter>. Split from static/index.html (Dec 22, 2026). */
(function () {
  var q = new URLSearchParams(location.search), RV = q.get('rv');
  if (!RV) return;
  var g = RV.split('-')[0], v = (RV.split('-')[1] || 'A').toUpperCase();
  var css = {
    anchormap: {
      A: ':root:not(.night){--av-water:#eef3f4}',
      B: '',
      C: 'svg.avmap polygon{fill:#c4a05a !important;opacity:.45 !important}svg.avmap circle[stroke-dasharray]{stroke:#c4a05a !important;fill:#c4a05a !important}svg.avmap line[stroke-width="1.3"]{stroke:#b5532f !important}',
      D: '.avmap{background:#fbfaf7 !important;border:1px solid #e4dfd6;border-radius:12px}svg.avmap{background:#fbfaf7 !important}svg.avmap > rect{fill:#fbfaf7 !important}',
      E: '.avmap{background:#0b1c2b !important;border-radius:12px}svg.avmap{background:#0b1c2b !important}svg.avmap > rect{fill:#0b1c2b !important}svg.avmap text{fill:#c9d6df !important}svg.avmap .avais{fill:#8fa0ad !important}'
    },
    alarm: {
      B: '.albanner{border-radius:12px;padding:14px}.albanner b{font-size:22px}.albtn.silence{flex:1 1 100%;order:-1;font-size:20px;padding:16px 0;border-width:2.5px}',
      C: '.albanner{flex-direction:column;align-items:flex-start;gap:2px;border-left:6px solid var(--cc-teal,#2a7a8a);background:#fff}.albanner b{font-size:26px}.albtn.silence{border-radius:999px}',
      D: '.albanner{background:var(--cc-navy,#1b4a62) !important;color:#fff !important;border-radius:12px}.albanner b,.albanner .alsub{color:#fff !important}.albanner .aldot{background:#fff}.albtn.silence{background:#b5532f !important;color:#fff !important;border-color:#b5532f !important}',
      E: '.albanner{border:1px solid var(--cc-grid,#e4dfd6);background:#fbfaf7}.alctl{display:grid;grid-template-columns:1fr 1fr}.albtn.silence{grid-column:1 / -1;font-size:18px;padding:14px 0}'
    },
    power: {
      B: '.pwprojbox{display:grid;grid-template-columns:1fr 1fr;gap:8px}',
      C: '.pwfoot{background:#fbfaf7;border:1px solid #e4dfd6;border-radius:10px;padding:10px 12px;font-size:13px;color:#2c3338}',
      D: '.pwfoot{border-left:4px solid #c4a05a;padding-left:10px}',
      E: '.pwchart{filter:saturate(.9)}'
    },
    water: {
      B: '#waterp .kv{display:inline-flex;width:48%;flex-direction:column;border-bottom:0;padding:6px 0}#waterp .kv .v{font-size:18px;font-weight:900;color:var(--cc-navy,#1b4a62)}',
      C: '#waterp .card:nth-of-type(2) .val{font-size:40px}#waterp .card:nth-of-type(2) .val.md{font-size:24px;line-height:1.2;overflow-wrap:anywhere}',
      D: '#waterp .kv{border-bottom:1px dashed #e4dfd6}',
      E: '#waterp .card{border-top:4px solid #2a7a8a}'
    },
    home: {
      B: '#home>.card:nth-child(3),#home>.card:nth-child(4){}',
      C: '#home .card{border-radius:18px}',
      D: '',
      E: '#home .card{padding-top:10px}'
    }
  };
  var s = document.getElementById('rvstyle');
  if (s && s.tagName === 'LINK') { var rvn = document.createElement('style'); rvn.id = 'rvstyle-variant'; s.parentNode.insertBefore(rvn, s.nextSibling); s = rvn; }  // late CSS is now an external file
  s.textContent = (css[g] && css[g][v]) || '';
  function dom() {
    try {
      if (g === 'anchormap') {
        var svg = document.querySelector('svg.avmap');
        if (svg && v === 'C') { svg.querySelectorAll('polygon').forEach(function (e) { e.setAttribute('data-rvo', e.getAttribute('opacity')); e.setAttribute('fill', '#c4a05a'); e.setAttribute('stroke', '#c4a05a'); e.setAttribute('opacity', '0.35'); }); }
        if (svg && v === 'D') { svg.querySelectorAll('.avais, [stroke="var(--av-ais)"], [fill="var(--av-ais)"]').forEach(function (e) { e.style.display = 'none'; }); }
      }
      if (g === 'power') {
        var foot = document.querySelector('.pwfoot');
        if (foot && v === 'B' && !document.querySelector('.pwprojbox')) {
          var box = document.createElement('div'); box.className = 'pwprojbox';
          var t = foot.textContent + ' ' + (document.querySelector('.pwnote') ? document.querySelector('.pwnote').textContent : '');
          var m = t.match(/Next (?:scheme )?charge: ([^,]+)/), p = t.match(/projected (?:about )?(\d+%) SOC/);
          box.innerHTML = '<div><div class="lab">Next charge</div><div class="val md">' + (m ? m[1].replace(' at sunset', '') : '--') + '</div><div class="note">at sunset</div></div>' +
            '<div><div class="lab">Projected SOC then</div><div class="val md">' + (p ? p[1] : '--') + '</div><div class="note">charge to 95.5%</div></div>';
          foot.parentNode.insertBefore(box, foot);
        }
        if (foot && v === 'E') { foot.style.fontWeight = '700'; foot.style.color = '#1b4a62'; }
      }
      if (g === 'home') {
        var home = document.getElementById('home');
        if (home && home.children.length > 4) {
          var cards = Array.prototype.slice.call(home.children);
          if (v === 'B') { home.insertBefore(cards[3], cards[1]); }
          if (v === 'D') { var an = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /^\s*ANCHOR/i.test(h.textContent); })[0]; var td = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /TIDE/i.test(h.textContent); })[0]; if (an && td) home.insertBefore(td, an.nextSibling); } if (v === 'E') { var an2 = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /^\s*ANCHOR/i.test(h.textContent); })[0]; var bt = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /HOUSE BATTERY/i.test(h.textContent); })[0]; var fr2 = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /FRIDGE/i.test(h.textContent); })[0]; var wa2 = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /^\s*WATER/i.test(h.textContent); })[0]; var en2 = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /BAROMETER/i.test(h.textContent); })[0]; if (an2 && bt && fr2 && wa2 && en2) { [bt, fr2, wa2, en2, an2].forEach(function (c) { home.appendChild(c); }); var td2 = Array.prototype.filter.call(home.children, function (c) { var h = c.querySelector('h2'); return h && /TIDE/i.test(h.textContent); })[0]; if (td2) home.appendChild(td2); } }
        }
      }
      if (g === 'water') {
        var rc = document.querySelector('#waterp .card .kv');
        if (rc && v === 'C' && !document.querySelector('.wmbig')) {
          var card2 = rc.closest('.card');
          var b = document.createElement('div'); b.className = 'wmbig';
          b.style.cssText = 'text-align:center;padding:6px 0 10px';
          b.innerHTML = '<div class="lab">Watermaker</div><div class="val" style="font-size:30px">' + (document.querySelector('#waterp .pill') ? document.querySelector('#waterp .pill').textContent : 'Idle') + '</div>';
          card2.insertBefore(b, card2.children[1]);
        }
      }
      if (g === 'alarm' && v === 'C') {
        var bn = document.querySelector('.albanner');
        if (bn && !bn.querySelector('.albig2')) { var sp = document.createElement('span'); sp.className = 'albig2'; }
      }
    } catch (e) {}
  }
  var mo = new MutationObserver(function () { clearTimeout(window.__rvt); window.__rvt = setTimeout(dom, 150); });
  document.addEventListener('DOMContentLoaded', function () { mo.observe(document.body, { childList: true, subtree: true }); setTimeout(dom, 2500); });
})();
