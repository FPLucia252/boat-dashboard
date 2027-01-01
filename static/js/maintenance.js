/* Boat dashboard app - js/maintenance.js: owner-only Maintenance tab. */
'use strict';
  var MT = null, MT_ERR = null, MT_VIEW = 'due', MT_ID = null, MT_GEAR = 'eq-port-engine', MT_HIST = 'all', MT_ALL = false, MT_HIST_ALL = false, MT_GEAR_Q = '';

  function mtOwner() {
    try { return typeof isOwner === 'function' && isOwner(); } catch (e) { return false; }
  }
  function mtHash() {
    var h = (location.hash || '').replace(/^#\/?/, '').split('?')[0];
    var p = h.split('/');
    if (p[0] !== 'maintenance') return;
    MT_VIEW = p[1] || 'due';
    MT_ID = p[2] || null;
    if (MT_VIEW === 'gear' && MT_ID) MT_GEAR = MT_ID;
  }
  function mtGo(view, id) {
    location.hash = '#/maintenance' + (view && view !== 'due' ? '/' + view : '') + (id ? '/' + id : '');
  }
  function mtNum(v, d) {
    return (v !== null && v !== undefined && !isNaN(v)) ? Number(v).toFixed(d == null ? 1 : d) : '--';
  }
  function mtDate(v) {
    if (!v) return '';
    var s = String(v);
    var m = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return s;
    var months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return months[Number(m[2]) - 1] + ' ' + Number(m[3]) + ', ' + m[1];
  }
  function mtFriendly(v) {
    var s = String(v || '').trim();
    var map = {
      '(stbd) inboard': 'Starboard engine', '(starboard) inboard': 'Starboard engine',
      '(port) inboard': 'Port engine', '(center) generator': 'Generator',
      '(port) transmission': 'Port saildrive', '(stbd) transmission': 'Starboard saildrive',
      '(starboard) transmission': 'Starboard saildrive'
    };
    return map[s.toLowerCase()] || s;
  }
  function mtSystem(v) {
    var s = String(v || 'Other').trim();
    return s ? (s.charAt(0).toUpperCase() + s.slice(1)) : 'Other';
  }
  function mtLoad() {
    if (!mtOwner()) { MT = null; mtRender(); return Promise.resolve(); }
    mtHash();
    return fetch('/api/maintenance', { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error(r.status === 403 ? 'owners only' : ('HTTP ' + r.status)); return r.json(); })
      .then(function (j) { MT = j; MT_ERR = null; mtRender(); })
      .catch(function (e) { MT_ERR = String(e.message || e); mtRender(); });
  }
  function mtHost() { return document.getElementById('maintenancep'); }
  function mtRender() {
    var host = mtHost();
    if (!host) return;
    mtHash();
    if (!mtOwner()) {
      host.innerHTML = '<div class="card"><div class="note">Maintenance is for owners only.</div></div>';
      return;
    }
    if (MT_ERR) {
      host.innerHTML = '<div class="card"><div class="note">' + esc(MT_ERR) + '</div></div>';
      return;
    }
    if (!MT) {
      host.innerHTML = '<div class="card"><div class="note">Loading maintenance…</div></div>';
      return;
    }
    var html = '';
    if (MT_VIEW === 'job') html = mtJobHtml(MT_ID);
    else if (MT_VIEW === 'schedule') html = mtScheduleHtml(MT_ID);
    else if (MT_VIEW === 'gear' && MT_ID) html = mtEquipHtml(MT_ID);
    else if (MT_VIEW === 'issue') html = mtIssueFormHtml();
    else if (MT_VIEW === 'log') html = mtLogFormHtml();
    else if (MT_VIEW === 'card') html = mtCardFormHtml(MT_ID);
    else {
      html = mtSegHtml();
      if (MT_VIEW === 'issues') html += mtIssuesHtml();
      else if (MT_VIEW === 'history') html += mtHistoryHtml();
      else if (MT_VIEW === 'gear') html += mtGearHtml();
      else if (MT_VIEW === 'spares') html += mtSparesHtml();
      else html += mtDueHtml();
    }
    host.innerHTML = html;
    mtBind();
  }
  function mtSegHtml() {
    var tabs = [['due', 'Due'], ['issues', 'Issues'], ['history', 'History'], ['gear', 'Gear'], ['spares', 'Spares']];
    return '<div class="mtseg">' + tabs.map(function (t) {
      return '<button type="button" data-mtview="' + t[0] + '" class="' + (MT_VIEW === t[0] || (t[0] === 'due' && MT_VIEW === 'due') ? 'on' : '') + '">' + t[1] + '</button>';
    }).join('') + '</div>';
  }
  function mtHoursCard() {
    var h = (MT && MT.hours) || {};
    var genNote = h.generator_basis ? ('Last panel reading, ' + h.generator_basis) : '';
    return '<div class="card">' +
      '<div class="kv"><span class="k">Port engine</span><span class="v">' + mtNum(h.port) + ' h</span></div>' +
      '<div class="kv"><span class="k">Starboard engine</span><span class="v">' + mtNum(h.starboard) + ' h</span></div>' +
      '<div class="kv"><span class="k">Generator hours</span><span class="v">' + mtNum(h.generator) + ' h</span></div>' +
      (genNote ? '<div class="note">' + esc(genNote) + '</div>' : '') +
      '</div>';
  }
  function mtStatusBits(iv) {
    var left = '', right = '';
    if (iv.hours_left !== null && iv.hours_left !== undefined) {
      left = (iv.hours_left <= 0 ? ('OVERDUE by ' + Math.abs(iv.hours_left).toFixed(1) + ' h') : (Number(iv.hours_left).toFixed(1) + ' h left'));
    } else if (iv.calendar_due_label) {
      left = iv.calendar_due_label;
    } else if (iv.interval_text) {
      left = iv.interval_text;
    }
    if (iv.predicted_due_label && iv.hours_left !== null && iv.hours_left !== undefined) right = 'Expected ' + iv.predicted_due_label;
    else if (iv.days_left !== null && iv.days_left !== undefined && iv.basis === 'calendar') {
      right = iv.days_left < 0 ? (Math.abs(iv.days_left) + ' days overdue') : ('In ' + iv.days_left + ' days');
    }
    return { left: left, right: right };
  }
  function mtDueHtml() {
    var due = (MT.due && MT.due.intervals) || [];
    var upcoming = due.filter(function (iv) { return iv.computed; });
    upcoming.sort(function (a, b) {
      var as = a.overdue ? 0 : (a.soon ? 1 : 2), bs = b.overdue ? 0 : (b.soon ? 1 : 2);
      if (as !== bs) return as - bs;
      var ah = a.hours_left == null ? 9999 : a.hours_left, bh = b.hours_left == null ? 9999 : b.hours_left;
      if (ah !== bh) return ah - bh;
      return (a.days_left == null ? 9999 : a.days_left) - (b.days_left == null ? 9999 : b.days_left);
    });
    if (!MT_ALL) upcoming = upcoming.filter(function (iv) { return iv.overdue || iv.soon || (iv.hours_left !== null && iv.hours_left !== undefined); });
    var rows = upcoming.map(function (iv) {
      var bits = mtStatusBits(iv);
      var side = iv.hour_meter === 'port' ? 'Port engine' : (iv.hour_meter === 'starboard' || iv.hour_meter === 'stbd' ? 'Starboard engine' : (iv.hour_meter === 'generator' ? 'Generator' : (iv.system_label || mtSystem(iv.system))));
      var pill = iv.overdue ? '<span class="pill bad">Overdue</span>' : (iv.soon ? '<span class="pill warn">Soon</span>' : '');
      return '<div class="mtrow"><div><h3>' + esc(iv.item) + ' ' + pill + '</h3>' +
        (side ? '<div class="mtmeta">' + esc(side) + '</div>' : '') +
        '<div class="mtmeta' + (iv.overdue ? ' mtover' : (iv.soon ? ' mtsoon' : '')) + '">' + esc(bits.left) + '</div>' +
        (bits.right ? '<div class="mtmeta">' + esc(bits.right) + '</div>' : '') +
        '</div><button type="button" class="mtbtn" data-mtjob="' + esc(iv.id) + '">Done</button></div>';
    }).join('');
    var other = due.filter(function (iv) { return !iv.computed; }).map(function (iv) {
      return '<div class="mtrow"><div><h3>' + esc(iv.item) + '</h3><div class="mtmeta">' + esc(iv.system_label || mtSystem(iv.system)) + (iv.interval_text ? ' · ' + iv.interval_text : '') + '</div></div>' +
        '<button type="button" class="mtbtn ghost" data-mtjob="' + esc(iv.id) + '">Open</button></div>';
    }).join('');
    var issues = ((MT.issues || []).filter(function (i) { return !i.fixed; })).slice(0, 3).map(mtIssueRow).join('');
    var exp = (MT.expiry || []).map(function (e) {
      return '<div class="kv"><span class="k">' + esc(e.item) + '</span><span class="v">' + esc(e.expiry_label || mtDate(e.expiry)) + '</span></div>';
    }).join('');
    var haul = (MT.haul_out || []).map(function (it) {
      return '<label class="mtcheck"><input type="checkbox" data-mthaul="' + esc(it.id) + '"' + (it.done ? ' checked' : '') + '> ' + esc(it.title) + '</label>';
    }).join('');
    var soon = ((MT.due && MT.due.due_soon) || []).map(function (iv) { return iv.item; }).join(', ');
    var html = mtHoursCard();
    html += card('Upcoming service', I.hist, (rows || '<div class="mtempty">No scheduled intervals imported yet.</div>') +
      '<button type="button" class="mtbtn ghost wide" id="mtallsvc" style="margin-top:10px">' + (MT_ALL ? 'Show upcoming only' : 'All scheduled service') + '</button>' +
      '<button type="button" class="mtbtn ghost wide" data-mtschedule="new" style="margin-top:8px">Add schedule</button>');
    if (other) html += card('Other scheduled work', I.wrench, other);
    html += card('Open issues', I.warn, (issues || '<div class="mtempty">No open issues.</div>') +
      '<div class="mtpair" style="margin-top:10px"><button type="button" class="mtbtn ghost" data-mtview="issue">Add issue</button>' +
      '<button type="button" class="mtbtn ghost" data-mtview="issues">Fixed issues</button></div>');
    html += card('Expiring items', I.hist, (exp || '<div class="mtempty">No expiry dates recorded.</div>') +
      '<button type="button" class="mtbtn ghost wide" id="mtexpadd" style="margin-top:10px">Add expiry</button>');
    html += card('Next haul-out', I.anchor, (haul || '<div class="mtempty">No haul-out items.</div>') +
      '<button type="button" class="mtbtn wide" id="mthaulshare" style="margin-top:10px">Share list with yard</button>' +
      '<button type="button" class="mtbtn ghost wide" id="mthaulpdf" style="margin-top:8px">Haul-out PDF</button>' +
      '<button type="button" class="mtbtn ghost wide" id="mthauladd" style="margin-top:8px">Add haul-out item</button>');
    html += '<div class="card"><div class="ch"><span class="ic">' + I.reports + '</span><h2>Also in your boat report</h2></div>' +
      '<div class="note">' + (soon ? esc(soon) : 'Nothing due soon.') + '</div></div>';
    if (MT.empty) html += '<div class="card"><div class="note">Import the YachtWave seed on the Pi with python3 maintenance_cli.py import --file seed.json.</div></div>';
    return html;
  }
  function mtIssueRow(it) {
    var photos = (it.photos || []).length;
    return '<div class="mtrow"><div><h3>' + esc(it.title) + '</h3>' +
      (it.notes ? '<div class="mtmeta">' + esc(it.notes) + '</div>' : '') +
      (photos ? '<div class="mtmeta">' + photos + ' photo' + (photos === 1 ? '' : 's') + '</div>' : '') +
      '</div><button type="button" class="mtbtn" data-mtfix="' + esc(it.id) + '">Fixed</button></div>';
  }
  function mtIssuesHtml() {
    var open = (MT.issues || []).filter(function (i) { return !i.fixed; });
    var fixed = (MT.issues || []).filter(function (i) { return i.fixed; });
    return card('Open issues', I.warn, (open.map(mtIssueRow).join('') || '<div class="mtempty">No open issues.</div>') +
      '<button type="button" class="mtbtn wide" data-mtview="issue" style="margin-top:10px">Add issue</button>') +
      card('Fixed issues', I.hist, fixed.map(function (it) {
        return '<div class="mtrow"><div><h3>' + esc(it.title) + '</h3><div class="mtmeta">' + esc(it.fixed_date_label || mtDate(it.fixed_date)) + '</div></div></div>';
      }).join('') || '<div class="mtempty">No fixed issues yet.</div>');
  }
  function mtHistoryHtml() {
    var logs = MT.logs || [];
    if (MT_HIST === 'engines') logs = logs.filter(function (l) { return /engine|transmission|saildrive/i.test((l.type || '') + (l.system || '') + (l.title || '')); });
    if (MT_HIST === 'generator') logs = logs.filter(function (l) { return /generator/i.test((l.type || '') + (l.system || '') + (l.title || '')); });
    var filt = '<div class="mtseg three"><button type="button" data-mthist="all" class="' + (MT_HIST === 'all' ? 'on' : '') + '">All</button>' +
      '<button type="button" data-mthist="engines" class="' + (MT_HIST === 'engines' ? 'on' : '') + '">Engines</button>' +
      '<button type="button" data-mthist="generator" class="' + (MT_HIST === 'generator' ? 'on' : '') + '">Generator</button></div>';
    var shown = MT_HIST_ALL ? logs : logs.slice(0, 12);
    var rows = shown.map(function (l) {
      var meta = [];
      if (l.equipment_label_friendly || l.equipment_label) meta.push(l.equipment_label_friendly || mtFriendly(l.equipment_label));
      if (l.hours !== null && l.hours !== undefined) meta.push(mtNum(l.hours) + ' h');
      var note = l.notes ? String(l.notes) : '';
      if (note.length > 140) note = note.slice(0, 137) + '…';
      return '<div class="mtrow"><div><div class="mtmeta">' + esc(l.date_label || mtDate(l.date)) + '</div><h3>' + esc(l.title || '') + '</h3>' +
        (meta.length ? '<div class="mtmeta">' + esc(meta.join(' · ')) + '</div>' : '') +
        (note ? '<div class="mtmeta">' + esc(note) + '</div>' : '') +
        (l.cost !== null && l.cost !== undefined ? '<div class="mtmeta">$' + Number(l.cost).toFixed(0) + '</div>' : '') +
        ((l.invoices || []).length ? '<div class="mtmeta">Invoice attached</div>' : '') +
        '</div></div>';
    }).join('');
    if (!MT_HIST_ALL && logs.length > 12) rows += '<button type="button" class="mtbtn ghost wide" id="mtallhist" style="margin-top:10px">All history</button>';
    var costs = MT.costs || {};
    var years = costs.years || [];
    var table = '';
    if (years.length) {
      table = '<table class="mtcost"><tr><th>System</th>' + years.map(function (y) { return '<th>' + esc(y) + '</th>'; }).join('') + '</tr>' +
        (costs.rows || []).map(function (r) {
          return '<tr><td>' + esc(r.system) + '</td>' + years.map(function (y) {
            var v = r.years && r.years[y];
            return '<td>' + (v ? ('$' + Number(v).toFixed(0)) : '—') + '</td>';
          }).join('') + '</tr>';
        }).join('') +
        '<tr><td><b>Total</b></td>' + years.map(function (y) { return '<td><b>$' + Number((costs.totals || {})[y] || 0).toFixed(0) + '</b></td>'; }).join('') + '</tr></table>';
    } else table = '<div class="mtempty">No job costs recorded yet.</div>';
    return card('Log a job', I.hist, '<button type="button" class="mtbtn wide" data-mtview="log">Add history entry</button>') +
      card('Costs by system', I.reports, table) +
      card('Service history', I.hist, filt + (rows || '<div class="mtempty">No history yet.</div>') +
        '<div class="note">' + (MT.log_count || 0) + ' entries</div>') +
      '<button type="button" class="mtbtn wide" id="mthistpdf">Export service history as PDF</button>' +
      '<button type="button" class="mtbtn ghost wide" id="mtexportjson" style="margin-top:8px">Full data export</button>';
  }
  function mtGearHtml() {
    var q = String(MT_GEAR_Q || '').trim().toLowerCase();
    var groups = {};
    (MT.equipment || []).forEach(function (eq) {
      var blob = [eq.item, eq.model, eq.location, eq.serial, eq.system].join(' ').toLowerCase();
      if (q && blob.indexOf(q) < 0) return;
      var sys = eq.system_label || mtSystem(eq.system);
      (groups[sys] = groups[sys] || []).push(eq);
    });
    var html = '<div class="card"><label class="mtlab">Search gear</label><input id="mtgearq" value="' + esc(MT_GEAR_Q) + '" placeholder="Name, model, location or serial"></div>';
    var keys = Object.keys(groups).sort();
    if (!keys.length) return html + '<div class="card"><div class="mtempty">No matching equipment.</div></div>';
    return html + keys.map(function (sys) {
      var body = '<div class="mtgear">' + groups[sys].map(function (eq) {
        return '<button type="button" data-mtgear="' + esc(eq.id) + '"><b>' + esc(eq.item) + '</b><div class="mtmeta">' + esc(eq.model || '') + '</div></button>';
      }).join('') + '</div>';
      return card(sys, I.engine, body);
    }).join('');
  }
  function mtEquipHtml(id) {
    var eq = (MT.equipment || []).filter(function (e) { return e.id === id; })[0];
    if (!eq) return '<button type="button" class="mtback" data-mtview="gear">‹ Gear</button><div class="card"><div class="note">No such equipment.</div></div>';
    var hours = MT.hours || {};
    var meter = eq.hour_meter === 'stbd' ? 'starboard' : eq.hour_meter;
    var hrs = meter ? hours[meter] : null;
    var next = ((MT.due && MT.due.intervals) || []).filter(function (iv) {
      return (iv.equipment_ids || []).indexOf(eq.id) >= 0 && iv.hours_left !== null && iv.hours_left !== undefined;
    })[0];
    var parts = (MT.spares || []).filter(function (s) { return (s.equipment_ids || []).indexOf(eq.id) >= 0; });
    var hist = (MT.logs || []).filter(function (l) { return (l.equipment_ids || []).indexOf(eq.id) >= 0; }).slice(0, 8);
    var related = (MT.equipment || []).filter(function (e) {
      return e.id !== eq.id && e.hour_meter && e.hour_meter === eq.hour_meter && /saildrive/i.test(e.item || '');
    })[0];
    var html = '<button type="button" class="mtback" data-mtview="gear">‹ Gear</button>';
    html += card(eq.item, I.engine,
      '<div class="kv"><span class="k">Model</span><span class="v">' + esc(eq.model || '—') + '</span></div>' +
      '<div class="kv"><span class="k">Serial number</span><span class="v">' + esc(eq.serial || 'Not recorded') + '</span></div>' +
      '<div class="kv"><span class="k">Location</span><span class="v">' + esc(eq.location || '—') + '</span></div>' +
      (hrs !== null && hrs !== undefined ? '<div class="kv"><span class="k">' + (meter === 'generator' ? 'Generator hours' : 'Engine hours') + '</span><span class="v">' + mtNum(hrs) + ' h</span></div>' : '') +
      (next ? '<div class="kv"><span class="k">Next oil change</span><span class="v">' + mtNum(next.hours_left) + ' h left</span></div>' : '') +
      (eq.manual ? '<div class="kv"><span class="k">Manual</span><span class="v"><a href="' + esc(eq.manual) + '">' + esc(eq.manual) + '</a></span></div>' : '<div class="note">No manual linked yet.</div>') +
      '<button type="button" class="mtbtn ghost wide" id="mtserial" style="margin-top:8px">Edit serial number</button>' +
      '<button type="button" class="mtbtn ghost wide" id="mtmanual" style="margin-top:8px">Add manual link</button>');
    html += card('Parts', I.drop, parts.map(function (p) {
      return '<div class="mtpart"><div class="mtpartname">' + esc(p.item) + '</div><div class="mtpartno">' + esc([p.manufacturer, p.part_number].filter(Boolean).join(' ') || '—') + '</div></div>';
    }).join('') || '<div class="mtempty">No linked spare part numbers.</div>');
    html += card('Service history', I.hist, hist.map(function (l) {
      return '<div class="mtrow"><div><div class="mtmeta">' + esc(l.date_label || mtDate(l.date)) + (l.hours != null ? ' · ' + mtNum(l.hours) + ' h' : '') + '</div><h3>' + esc(l.title || '') + '</h3>' +
        (l.notes ? '<div class="mtmeta">' + esc(l.notes) + '</div>' : '') + '</div></div>';
    }).join('') || '<div class="mtempty">No history for this equipment.</div>');
    if (related) {
      html += '<button type="button" class="mtbtn ghost wide" data-mtgear="' + esc(related.id) + '">' + esc(related.item) + '</button>';
    }
    return html;
  }
  function mtSparesHtml() {
    var shop = MT.shopping || [];
    var shopHtml = shop.map(function (r) {
      var buy = r.unknown ? 'Count unknown' : ('Buy ' + r.buy);
      return '<div class="mtrow"><div><h3>' + esc(r.item) + '</h3><div class="mtmeta">' + esc(r.part_number || '') + '</div>' +
        '<div class="mtmeta">' + (r.quantity === null || r.quantity === undefined ? 'Quantity unknown' : (r.quantity + ' recorded')) +
        (r.as_of_label || r.as_of || r.recorded ? ' · counted ' + esc(r.as_of_label || mtDate(r.as_of || r.recorded)) : '') + '</div></div>' +
        '<div class="mtbuy">' + esc(String(buy)) + '</div></div>';
    }).join('') || '<div class="mtempty">Nothing to buy from recorded targets and upcoming jobs.</div>';
    var counted = (MT.spares || []).map(function (s) { return s.as_of; }).filter(Boolean).sort().slice(-1)[0];
    var countedLabel = mtDate(counted);
    var groups = {};
    (MT.spares || []).forEach(function (s) {
      var g = s.category_label || mtSystem(s.category || 'Other');
      (groups[g] = groups[g] || []).push(s);
    });
    var aboard = Object.keys(groups).sort().map(function (g) {
      return '<div class="mtmeta" style="margin-top:8px;font-weight:750;text-transform:uppercase;letter-spacing:.6px">' + esc(g) + '</div>' +
        groups[g].map(function (s) {
          var qty = s.quantity === null || s.quantity === undefined ? 'unknown' : s.quantity;
          return '<div class="kv"><span class="k">' + esc(s.item) + '<div class="mtmeta">' + esc([s.manufacturer, s.part_number].filter(Boolean).join(' ')) +
            (s.location ? ' · ' + s.location : '') +
            (s.as_of_label || s.as_of ? ' · counted ' + esc(s.as_of_label || mtDate(s.as_of)) : '') +
            (s.note || s.notes ? '<div class="mtmeta">' + esc(s.note || s.notes) + '</div>' : '') +
            (s.target_qty != null ? '<div class="mtmeta">Target ' + esc(String(s.target_qty)) + '</div>' : '') +
            '</div></span><span class="v">' + esc(String(qty)) + '</span></div>';
        }).join('');
    }).join('');
    var upcoming = ((MT.due && MT.due.due_soon) || []).map(function (iv) {
      return '<div class="kv"><span class="k">' + esc(iv.item) + '</span><span class="v">' + esc(iv.interval_text || '') + '</span></div>';
    }).join('') || '<div class="mtempty">No upcoming jobs.</div>';
    return card('Shopping list', I.drop, shopHtml +
      '<div class="mtpair" style="margin-top:10px"><button type="button" class="mtbtn ghost" id="mtcount">Update counts</button>' +
      '<button type="button" class="mtbtn" id="mtshareshop">Share list</button></div>' +
      '<button type="button" class="mtbtn ghost wide" id="mtaddspare" style="margin-top:8px">Add item</button>') +
      card('Spares aboard', I.engine, (countedLabel ? '<div class="note">Last counted ' + esc(countedLabel) + '</div>' : '') + aboard) +
      card('Upcoming service parts', I.hist, upcoming);
  }
  function mtJobHtml(id) {
    var iv = ((MT.due && MT.due.intervals) || []).filter(function (x) { return x.id === id; })[0];
    if (!iv) return '<button type="button" class="mtback" data-mtview="due">‹ Due</button><div class="card"><div class="note">No such job.</div></div>';
    var cardj = (MT.job_cards || {})[id] || {};
    var pair = iv.pair_group;
    var mates = pair ? ((MT.due && MT.due.intervals) || []).filter(function (x) { return x.pair_group === pair; }) : [iv];
    var hours = MT.hours || {};
    var html = '<button type="button" class="mtback" data-mtview="due">‹ Due</button>';
    html += '<div class="card"><h3 style="margin:0 0 6px;font-size:22px">' + esc(iv.item) + '</h3>' +
      '<div class="note">' + esc(iv.interval_text || '') + '</div>' +
      '<div class="note">' + esc(mates.map(function (m) { return m.hour_meter === 'port' ? 'Port engine' : (m.hour_meter === 'starboard' ? 'Starboard engine' : (m.item || '')); }).join(' and ')) + '</div></div>';
    html += card('Job card', I.hist,
      ((cardj.steps || []).length ? '<div class="mtmeta">Steps</div><ol>' + cardj.steps.map(function (s) { return '<li>' + esc(s) + '</li>'; }).join('') + '</ol>' : '<div class="mtempty">No steps recorded yet.</div>') +
      ((cardj.tools || []).length ? '<div class="mtmeta">Tools</div><div>' + esc((cardj.tools || []).join(', ')) + '</div>' : '') +
      (cardj.lessons ? '<div class="mtmeta">Lessons learned</div><div>' + esc(cardj.lessons) + '</div>' : '') +
      ((cardj.parts || []).length ? '<div class="mtmeta">Parts</div><div>' + esc((cardj.parts || []).map(function (p) { var sp = mtSpareById(p.spare_id); return ((sp && sp.item) || p.item || p.spare_id || p) + (p.qty ? ' × ' + p.qty : ''); }).join(', ')) + '</div>' : '') +
      '<button type="button" class="mtbtn ghost wide" data-mtcard="' + esc(id) + '" style="margin-top:8px">Edit job card</button>' +
      '<button type="button" class="mtbtn ghost wide" data-mtschedule="' + esc(id) + '" style="margin-top:8px">Edit schedule</button>');
    var sideChecks = mates.map(function (m) {
      var key = m.hour_meter === 'stbd' ? 'starboard' : m.hour_meter;
      var label = key === 'port' ? 'Port engine' : (key === 'starboard' ? 'Starboard engine' : (key === 'generator' ? 'Generator' : m.item));
      return '<label class="mtcheck"><input type="checkbox" class="mtside" data-side="' + esc(key || m.id) + '" data-ivid="' + esc(m.id) + '" checked> ' + esc(label) + '</label>';
    }).join('');
    var hourFields = mates.map(function (m) {
      var key = m.hour_meter === 'stbd' ? 'starboard' : m.hour_meter;
      if (!key) return '';
      var label = key === 'port' ? 'Port engine' : (key === 'starboard' ? 'Starboard engine' : 'Generator hours');
      var val = hours[key];
      return '<label class="mtlab">' + esc(label) + '</label><input class="mthours" data-meter="' + esc(key) + '" inputmode="decimal" value="' + (val != null ? esc(mtNum(val)) : '') + '">';
    }).join('');
    var nextBits = mates.map(function (m) {
      var ih = m.interval_hours_effective;
      var key = m.hour_meter === 'stbd' ? 'starboard' : m.hour_meter;
      var cur = hours[key];
      if (ih == null || cur == null) return '';
      return '<div class="kv"><span class="k">' + esc(m.item) + '</span><span class="v">' + mtNum(Number(cur) + Number(ih)) + ' h</span></div>';
    }).join('');
    html += card('Mark as done', I.hist,
      sideChecks +
      '<label class="mtlab">Date</label><input id="mtdate" type="date" value="' + esc((MT.due && MT.due.today) || '') + '"><div class="mtdatehint">' + esc(mtDate((MT.due && MT.due.today) || '')) + '</div>' +
      hourFields +
      '<label class="mtlab">Notes</label><textarea id="mtnote"></textarea>' +
      '<label class="mtlab">Cost</label><input id="mtcost" inputmode="decimal" placeholder="Optional">' +
      mtPartsPickerHtml(id) +
      '<div class="mtpair" style="margin-top:10px"><button type="button" class="mtbtn ghost" id="mtphoto">Add photo</button>' +
      '<button type="button" class="mtbtn ghost" id="mtinvoice">Attach invoice</button></div>' +
      '<input id="mtphotofile" type="file" accept="image/*,application/pdf" hidden>' +
      (nextBits ? '<div class="mtmeta" style="margin-top:10px">Next interval after saving</div>' + nextBits : '') +
      '<button type="button" class="mtbtn wide" id="mtsavejob" style="margin-top:12px">Save</button>');
    return html;
  }
  function mtIssueFormHtml() {
    return '<button type="button" class="mtback" data-mtview="issues">‹ Issues</button>' +
      card('Add issue', I.warn,
        '<label class="mtlab">Title</label><input id="mtititle">' +
        '<label class="mtlab">Notes</label><textarea id="mtinote"></textarea>' +
        '<button type="button" class="mtbtn ghost wide" id="mtiphoto" style="margin-top:8px">Add photo</button>' +
        '<input id="mtphotofile" type="file" accept="image/*" hidden>' +
        '<button type="button" class="mtbtn wide" id="mtisave" style="margin-top:10px">Save issue</button>');
  }
  function mtLogFormHtml() {
    return '<button type="button" class="mtback" data-mtview="history">‹ History</button>' +
      card('Log a job', I.hist,
        '<label class="mtlab">Title</label><input id="mtltitle">' +
        '<label class="mtlab">Date</label><input id="mtdate" type="date" value="' + esc((MT.due && MT.due.today) || '') + '"><div class="mtdatehint">' + esc(mtDate((MT.due && MT.due.today) || '')) + '</div>' +
        '<label class="mtcheck"><input type="checkbox" id="mtlboth"> Apply to both engines</label>' +
        '<label class="mtlab">Port engine hours</label><input id="mtlhport" inputmode="decimal" value="' + esc(String((MT.hours || {}).port || '')) + '">' +
        '<label class="mtlab">Starboard engine hours</label><input id="mtlhstbd" inputmode="decimal" value="' + esc(String((MT.hours || {}).starboard || '')) + '">' +
        '<label class="mtlab">Notes</label><textarea id="mtlnote"></textarea>' +
        '<label class="mtlab">Cost</label><input id="mtlcost" inputmode="decimal">' +
        '<div class="mtpair" style="margin-top:8px"><button type="button" class="mtbtn ghost" id="mtphoto">Add photo</button>' +
        '<button type="button" class="mtbtn ghost" id="mtinvoice">Attach invoice</button></div>' +
        '<input id="mtphotofile" type="file" accept="image/*,application/pdf" hidden>' +
        '<button type="button" class="mtbtn wide" id="mtlsave" style="margin-top:10px">Save</button>');
  }
  function mtSpareById(id) {
    return (MT.spares || []).concat(MT.inventory || []).filter(function (s) { return s.id === id; })[0];
  }
  function mtStockText(sp, qty) {
    if (!sp || sp.quantity === null || sp.quantity === undefined) return 'Stock unknown';
    var after = Math.max(0, Number(sp.quantity) - Number(qty || 0));
    return 'In stock: ' + sp.quantity + ' → ' + after;
  }
  function mtPartsPickerHtml(id) {
    var iv = ((MT.due && MT.due.intervals) || []).filter(function (x) { return x.id === id; })[0];
    var ids = [id];
    if (iv && iv.pair_group) {
      ids = ((MT.due && MT.due.intervals) || []).filter(function (x) { return x.pair_group === iv.pair_group; }).map(function (x) { return x.id; });
    }
    var linked = mtSumLinkedParts(ids);
    var html = '<div class="mtlab">Parts used</div><div id="mtpartslist">';
    html += linked.map(function (p) {
      var sp = mtSpareById(p.spare_id) || p;
      return '<div class="mtpartrow"><label class="mtcheck"><input type="checkbox" class="mtpartck" data-spare="' + esc(p.spare_id || '') + '" data-linked="1" checked> ' +
        esc(p.item || p.spare_id || '') + '</label>' +
        '<input class="mtpartqty" data-spare="' + esc(p.spare_id || '') + '" data-linked="1" inputmode="decimal" value="' + esc(String(p.qty || 1)) + '">' +
        '<div class="mtmeta mtstock" data-spare="' + esc(p.spare_id || '') + '">' + esc(mtStockText(sp, p.qty || 1)) + '</div></div>';
    }).join('') || '<div class="mtempty">No linked parts yet. Search to add a spare.</div>';
    html += '</div><label class="mtlab">Add another spare</label><input id="mtpartq" placeholder="Name or part number"><div id="mtpartHits"></div>';
    return html;
  }
  function mtScheduleHtml(id) {
    var iv = id && id !== 'new' ? ((MT.due && MT.due.intervals) || []).filter(function (x) { return x.id === id; })[0] : null;
    var cardj = (iv && (MT.job_cards || {})[iv.id]) || {};
    var eqOpts = (MT.equipment || []).map(function (eq) {
      var on = iv && (iv.equipment_ids || []).indexOf(eq.id) >= 0;
      return '<label class="mtcheck"><input type="checkbox" class="mtscheq" value="' + esc(eq.id) + '"' + (on ? ' checked' : '') + '> ' + esc(eq.item) + '</label>';
    }).join('');
    var parts = iv ? ((MT.linked_parts || {})[iv.id] || []) : [];
    return '<button type="button" class="mtback" data-mtview="due">‹ Due</button>' +
      card(iv ? 'Edit schedule' : 'Add schedule', I.wrench,
        '<label class="mtlab">Name</label><input id="mschname" value="' + esc(iv ? iv.item : '') + '">' +
        '<label class="mtlab">Meter</label><select id="mschmeter"><option value="">None</option>' +
        '<option value="port"' + (iv && iv.hour_meter === 'port' ? ' selected' : '') + '>Port engine</option>' +
        '<option value="starboard"' + (iv && (iv.hour_meter === 'starboard' || iv.hour_meter === 'stbd') ? ' selected' : '') + '>Starboard engine</option>' +
        '<option value="generator"' + (iv && iv.hour_meter === 'generator' ? ' selected' : '') + '>Generator</option></select>' +
        '<label class="mtlab">Interval hours</label><input id="mschhours" inputmode="decimal" value="' + esc(iv && iv.interval_hours != null ? String(iv.interval_hours) : '') + '">' +
        '<label class="mtlab">Interval months</label><input id="mschmonths" inputmode="numeric" value="' + esc(iv && iv.interval_months != null ? String(iv.interval_months) : '') + '">' +
        '<label class="mtlab">Last done date</label><input id="mschdate" type="date" value="' + esc(iv && iv.last_date ? iv.last_date : '') + '"><div class="mtdatehint">' + esc(iv && iv.last_date ? mtDate(iv.last_date) : '') + '</div>' +
        '<label class="mtlab">Last done hours</label><input id="mschlasth" inputmode="decimal" value="' + esc(iv && iv.last_hours != null ? String(iv.last_hours) : '') + '">' +
        '<label class="mtlab">One-off due date</label><input id="mschdue" type="date" value="' + esc(iv && iv.due_date ? iv.due_date : '') + '"><div class="mtdatehint">' + esc(iv && iv.due_date ? mtDate(iv.due_date) : '') + '</div>' +
        '<label class="mtlab">Equipment</label><input id="mscheqq" placeholder="Search equipment">' + eqOpts +
        '<div class="mtlab">Linked parts</div><div id="mschparts">' + parts.map(function (p) {
          return '<div class="mtpartrow"><span>' + esc(p.item || p.spare_id) + '</span><input class="mschpartqty" data-spare="' + esc(p.spare_id || '') + '" value="' + esc(String(p.qty || 1)) + '"></div>';
        }).join('') + '</div>' +
        '<label class="mtlab">Add linked spare</label><input id="mschpartq" placeholder="Name or part number"><div id="mschpartHits"></div>' +
        '<button type="button" class="mtbtn wide" id="mschsave" data-id="' + esc(iv ? iv.id : '') + '" style="margin-top:12px">Save schedule</button>');
  }
  function mtCardFormHtml(id) {
    var cardj = (MT.job_cards || {})[id] || {};
    return '<button type="button" class="mtback" data-mtjob="' + esc(id) + '">‹ Job</button>' +
      card('Edit job card', I.hist,
        '<label class="mtlab">Steps, one per line</label><textarea id="mtsteps">' + esc((cardj.steps || []).join('\n')) + '</textarea>' +
        '<label class="mtlab">Tools, one per line</label><textarea id="mttools">' + esc((cardj.tools || []).join('\n')) + '</textarea>' +
        '<label class="mtlab">Lessons learned</label><textarea id="mtlessons">' + esc(cardj.lessons || '') + '</textarea>' +
        '<label class="mtlab">Parts, spare-id:qty one per line</label><textarea id="mtcardparts">' + esc((cardj.parts || []).map(function (p) { return (p.spare_id || '') + (p.qty != null ? ':' + p.qty : ''); }).join('\n')) + '</textarea>' +
        '<button type="button" class="mtbtn wide" id="mtcardsave" data-id="' + esc(id) + '" style="margin-top:10px">Save job card</button>');
  }
  function mtBind() {
    var host = mtHost();
    if (!host) return;
    host.onclick = function (ev) {
      var t = ev.target.closest('[data-mtview],[data-mtjob],[data-mtgear],[data-mtfix],[data-mthist],[data-mtcard],[data-mtschedule],[data-mtaddpart],[data-mschaddpart],#mtsavejob,#mtisave,#mtlsave,#mtcardsave,#mschsave,#mthistpdf,#mtexportjson,#mthaulshare,#mthaulpdf,#mthauladd,#mtshareshop,#mtphoto,#mtinvoice,#mtiphoto,#mtaddspare,#mtcount,#mtexpadd,#mtmanual,#mtserial,#mtallsvc,#mtallhist');
      if (!t) return;
      if (t.dataset.mtview) { mtGo(t.dataset.mtview); return; }
      if (t.dataset.mtjob) { mtGo('job', t.dataset.mtjob); return; }
      if (t.dataset.mtgear) { mtGo('gear', t.dataset.mtgear); return; }
      if (t.dataset.mtcard) { mtGo('card', t.dataset.mtcard); return; }
      if (t.dataset.mtschedule) { mtGo('schedule', t.dataset.mtschedule); return; }
      if (t.dataset.mtaddpart) { mtAddPickedPart(t.dataset.mtaddpart); return; }
      if (t.dataset.mschaddpart) { mtAddSchedulePart(t.dataset.mschaddpart); return; }
      if (t.dataset.mthist) { MT_HIST = t.dataset.mthist; mtRender(); return; }
      if (t.dataset.mtfix) { postJSON('/api/maintenance/issue/fix', { id: t.dataset.mtfix }).then(mtLoad).catch(function (e) { alert(e.message); }); return; }
      if (t.id === 'mtallsvc') { MT_ALL = !MT_ALL; mtRender(); return; }
      if (t.id === 'mtallhist') { MT_HIST_ALL = true; mtRender(); return; }
      if (t.id === 'mtsavejob') mtSaveJob();
      if (t.id === 'mtisave') mtSaveIssue();
      if (t.id === 'mtlsave') mtSaveLog();
      if (t.id === 'mtcardsave') mtSaveCard(t.dataset.id);
      if (t.id === 'mschsave') mtSaveSchedule(t.dataset.id);
      if (t.id === 'mthistpdf') mtDownload('/api/maintenance/history.pdf', 'service-history.pdf');
      if (t.id === 'mtexportjson') mtDownload('/api/maintenance/export', 'maintenance-export.json');
      if (t.id === 'mthaulpdf') mtDownload('/api/maintenance/haul-out.pdf', 'haul-out.pdf');
      if (t.id === 'mthaulshare') mtShareHaul();
      if (t.id === 'mtshareshop') mtShareShop();
      if (t.id === 'mtphoto' || t.id === 'mtinvoice' || t.id === 'mtiphoto') {
        var inp = document.getElementById('mtphotofile');
        if (inp) { inp.dataset.kind = t.id === 'mtinvoice' ? 'invoice' : 'photo'; inp.click(); }
      }
      if (t.id === 'mtaddspare') mtAddSpare();
      if (t.id === 'mtcount') mtUpdateCount();
      if (t.id === 'mtexpadd') mtAddExpiry();
      if (t.id === 'mtmanual') mtAddManual();
      if (t.id === 'mtserial') mtEditSerial();
      if (t.id === 'mthauladd') mtAddHaul();
    };
    var gq = document.getElementById('mtgearq');
    if (gq) gq.oninput = function () { MT_GEAR_Q = gq.value; var pos = gq.selectionStart; mtRender(); var again = document.getElementById('mtgearq'); if (again) { again.focus(); try { again.setSelectionRange(pos, pos); } catch (e) {} } };
    var pq = document.getElementById('mtpartq');
    if (pq) pq.oninput = function () { mtFillPartHits(pq.value, 'mtpartHits', 'mtaddpart'); };
    var eqq = document.getElementById('mscheqq');
    if (eqq) eqq.oninput = function () {
      var q = eqq.value.trim().toLowerCase();
      Array.prototype.forEach.call(document.querySelectorAll('.mtscheq'), function (c) {
        var row = c.parentNode;
        var on = c.checked || !q || row.textContent.toLowerCase().indexOf(q) >= 0;
        row.style.display = on ? '' : 'none';
      });
    };
    var sq = document.getElementById('mschpartq');
    if (sq) sq.oninput = function () { mtFillPartHits(sq.value, 'mschpartHits', 'mschaddpart'); };
    Array.prototype.forEach.call(document.querySelectorAll('.mtpartqty, .mtpartck'), function (el) {
      el.onchange = el.oninput = mtRefreshStock;
    });
    Array.prototype.forEach.call(document.querySelectorAll('.mtside'), function (el) {
      el.onchange = mtApplySideParts;
    });
    host.onchange = function (ev) {
      var t = ev.target;
      if (t && t.dataset && t.dataset.mthaul) {
        postJSON('/api/maintenance/haul-out', { id: t.dataset.mthaul, done: t.checked, title: t.parentNode.textContent.trim() }).then(mtLoad);
      }
      if (t && t.id === 'mtphotofile' && t.files && t.files[0]) mtUpload(t.files[0], t.dataset.kind || 'photo');
    };
  }
  function mtParseParts(s) {
    return String(s || '').split(',').map(function (p) { return p.trim(); }).filter(Boolean).map(function (p) {
      var b = p.split(':');
      return { spare_id: b[0], qty: b[1] || 1 };
    });
  }
  function mtSaveJob() {
    var sides = [];
    Array.prototype.forEach.call(document.querySelectorAll('.mtside'), function (c) { if (c.checked) sides.push(c.dataset.side); });
    var hours = {};
    Array.prototype.forEach.call(document.querySelectorAll('.mthours'), function (inp) { if (inp.value) hours[inp.dataset.meter] = Number(inp.value); });
    var id = MT_ID;
    postJSON('/api/maintenance/complete', {
      id: id, date: (document.getElementById('mtdate') || {}).value, sides: sides, hours_by_meter: hours,
      notes: (document.getElementById('mtnote') || {}).value, cost: (document.getElementById('mtcost') || {}).value,
      parts: mtSelectedParts(),
      photos: window.MT_PHOTOS || [], invoices: window.MT_INVOICES || []
    }).then(function () { window.MT_PHOTOS = []; window.MT_INVOICES = []; mtGo('due'); return mtLoad(); })
      .catch(function (e) { alert(e.message); });
  }
  function mtSaveIssue() {
    postJSON('/api/maintenance/issue', {
      title: (document.getElementById('mtititle') || {}).value,
      notes: (document.getElementById('mtinote') || {}).value,
      photos: window.MT_PHOTOS || []
    }).then(function () { window.MT_PHOTOS = []; mtGo('issues'); return mtLoad(); }).catch(function (e) { alert(e.message); });
  }
  function mtSaveLog() {
    var both = document.getElementById('mtlboth') && document.getElementById('mtlboth').checked;
    var body = {
      title: (document.getElementById('mtltitle') || {}).value,
      date: (document.getElementById('mtdate') || {}).value,
      notes: (document.getElementById('mtlnote') || {}).value,
      cost: (document.getElementById('mtlcost') || {}).value,
      invoices: window.MT_INVOICES || [],
      photos: window.MT_PHOTOS || []
    };
    if (both) body.hours_by_meter = { port: (document.getElementById('mtlhport') || {}).value, starboard: (document.getElementById('mtlhstbd') || {}).value };
    else { body.hours = (document.getElementById('mtlhport') || {}).value; body.hour_meter = 'port'; }
    postJSON('/api/maintenance/log', body).then(function () { mtGo('history'); return mtLoad(); }).catch(function (e) { alert(e.message); });
  }
  function mtSelectedParts() {
    var out = [];
    Array.prototype.forEach.call(document.querySelectorAll('.mtpartck'), function (ck) {
      if (!ck.checked || !ck.dataset.spare) return;
      var qtyEl = document.querySelector('.mtpartqty[data-spare="' + ck.dataset.spare + '"]');
      out.push({ spare_id: ck.dataset.spare, qty: qtyEl && qtyEl.value ? qtyEl.value : 1 });
    });
    return out;
  }
  function mtSelectedJobIds() {
    var ids = [];
    Array.prototype.forEach.call(document.querySelectorAll('.mtside'), function (c) {
      if (c.checked && c.dataset.ivid) ids.push(c.dataset.ivid);
    });
    if (!ids.length && MT_ID) ids = [MT_ID];
    return ids;
  }
  function mtSumLinkedParts(ids) {
    var totals = {}, order = [];
    (ids || []).forEach(function (jid) {
      ((MT.linked_parts || {})[jid] || []).forEach(function (p) {
        var key = p.spare_id || p.item;
        if (!key) return;
        if (!totals[key]) {
          totals[key] = { spare_id: p.spare_id, item: p.item, qty: 0 };
          order.push(key);
        }
        totals[key].qty += Number(p.qty || 0);
      });
    });
    return order.map(function (key) { return totals[key]; });
  }
  function mtApplySideParts() {
    var linked = mtSumLinkedParts(mtSelectedJobIds());
    var byId = {};
    linked.forEach(function (p) { if (p.spare_id) byId[p.spare_id] = p; });
    Array.prototype.forEach.call(document.querySelectorAll('.mtpartqty[data-linked="1"]'), function (inp) {
      var part = byId[inp.dataset.spare];
      var row = inp.parentNode;
      if (!part) {
        if (row) row.style.display = 'none';
        var ck = document.querySelector('.mtpartck[data-spare="' + inp.dataset.spare + '"]');
        if (ck) ck.checked = false;
        return;
      }
      if (row) row.style.display = '';
      inp.value = String(part.qty);
      var ck2 = document.querySelector('.mtpartck[data-spare="' + inp.dataset.spare + '"]');
      if (ck2) ck2.checked = true;
    });
    mtRefreshStock();
  }
  function mtRefreshStock() {
    Array.prototype.forEach.call(document.querySelectorAll('.mtstock'), function (el) {
      var sp = mtSpareById(el.dataset.spare);
      var qtyEl = document.querySelector('.mtpartqty[data-spare="' + el.dataset.spare + '"]');
      el.textContent = mtStockText(sp, qtyEl && qtyEl.value ? qtyEl.value : 1);
    });
  }
  function mtFillPartHits(q, hostId, attr) {
    var host = document.getElementById(hostId);
    if (!host) return;
    q = String(q || '').trim().toLowerCase();
    if (!q) { host.innerHTML = ''; return; }
    var hits = (MT.spares || []).concat(MT.inventory || []).filter(function (s) {
      return String(s.item || '').toLowerCase().indexOf(q) >= 0 || String(s.part_number || '').toLowerCase().indexOf(q) >= 0;
    }).slice(0, 8);
    host.innerHTML = hits.map(function (s) {
      return '<button type="button" class="mtbtn ghost wide" data-' + attr + '="' + esc(s.id) + '" style="margin-top:6px">' +
        esc(s.item) + (s.part_number ? ' · ' + esc(s.part_number) : '') +
        ' · ' + (s.quantity === null || s.quantity === undefined ? 'stock unknown' : ('stock ' + s.quantity)) + '</button>';
    }).join('') || '<div class="mtempty">No matching spare.</div>';
  }
  function mtAddPickedPart(id) {
    var list = document.getElementById('mtpartslist');
    if (!list || document.querySelector('.mtpartck[data-spare="' + id + '"]')) return;
    var sp = mtSpareById(id);
    if (!sp) return;
    var empty = list.querySelector('.mtempty');
    if (empty) empty.remove();
    list.insertAdjacentHTML('beforeend', '<div class="mtpartrow"><label class="mtcheck"><input type="checkbox" class="mtpartck" data-spare="' + esc(id) + '" checked> ' +
      esc(sp.item) + '</label><input class="mtpartqty" data-spare="' + esc(id) + '" inputmode="decimal" value="1">' +
      '<div class="mtmeta mtstock" data-spare="' + esc(id) + '">' + esc(mtStockText(sp, 1)) + '</div></div>');
    mtBind();
  }
  function mtAddSchedulePart(id) {
    var list = document.getElementById('mschparts');
    if (!list || document.querySelector('.mschpartqty[data-spare="' + id + '"]')) return;
    var sp = mtSpareById(id);
    if (!sp) return;
    list.insertAdjacentHTML('beforeend', '<div class="mtpartrow"><span>' + esc(sp.item) + '</span><input class="mschpartqty" data-spare="' + esc(id) + '" value="1"></div>');
  }
  function mtSaveSchedule(id) {
    var eqs = [];
    Array.prototype.forEach.call(document.querySelectorAll('.mtscheq'), function (c) { if (c.checked) eqs.push(c.value); });
    var parts = [];
    Array.prototype.forEach.call(document.querySelectorAll('.mschpartqty'), function (inp) {
      if (inp.dataset.spare) parts.push({ spare_id: inp.dataset.spare, qty: inp.value || 1 });
    });
    var hours = (document.getElementById('mschhours') || {}).value;
    var months = (document.getElementById('mschmonths') || {}).value;
    var due = (document.getElementById('mschdue') || {}).value;
    var body = {
      id: id || undefined,
      item: (document.getElementById('mschname') || {}).value,
      hour_meter: (document.getElementById('mschmeter') || {}).value || null,
      interval_hours: hours === '' ? null : hours,
      interval_months: months === '' ? null : months,
      last_date: (document.getElementById('mschdate') || {}).value || null,
      last_hours: (document.getElementById('mschlasth') || {}).value || null,
      due_date: due || null,
      equipment_ids: eqs,
      parts: parts,
      basis: due && !hours && !months ? 'once' : (hours && months ? 'whichever_first' : (hours ? 'hours' : 'calendar'))
    };
    postJSON('/api/maintenance/interval', body).then(function (j) {
      if (parts.length && j.interval && j.interval.id) {
        return postJSON('/api/maintenance/job-card', { id: j.interval.id, parts: parts, steps: ((MT.job_cards || {})[j.interval.id] || {}).steps || [], tools: ((MT.job_cards || {})[j.interval.id] || {}).tools || [], lessons: ((MT.job_cards || {})[j.interval.id] || {}).lessons || '' });
      }
    }).then(function () { mtGo('due'); return mtLoad(); }).catch(function (e) { alert(e.message); });
  }
  function mtSaveCard(id) {
    var steps = String((document.getElementById('mtsteps') || {}).value || '').split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
    var tools = String((document.getElementById('mttools') || {}).value || '').split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
    var parts = String((document.getElementById('mtcardparts') || {}).value || '').split('\n').map(function (s) { return s.trim(); }).filter(Boolean).map(function (p) {
      var b = p.split(':'); return { spare_id: b[0], qty: b[1] || 1 };
    });
    postJSON('/api/maintenance/job-card', { id: id, steps: steps, tools: tools, lessons: (document.getElementById('mtlessons') || {}).value, parts: parts })
      .then(function () { mtGo('job', id); return mtLoad(); }).catch(function (e) { alert(e.message); });
  }
  function mtUpload(file, kind) {
    var go = function (blob, name) {
      var reader = new FileReader();
      reader.onload = function () {
        postJSON('/api/maintenance/upload', { filename: name, data: String(reader.result || ''), kind: kind })
          .then(function (j) {
            if (kind === 'invoice') { window.MT_INVOICES = (window.MT_INVOICES || []).concat([j.file.id]); }
            else { window.MT_PHOTOS = (window.MT_PHOTOS || []).concat([j.file.id]); }
            alert('Attached ' + name);
          }).catch(function (e) { alert(e.message); });
      };
      reader.readAsDataURL(blob);
    };
    if (file.type && file.type.indexOf('image/') === 0 && window.HTMLCanvasElement) {
      var img = new Image();
      img.onload = function () {
        var max = 1280, w = img.width, h = img.height;
        if (w > max || h > max) { var s = Math.min(max / w, max / h); w = Math.round(w * s); h = Math.round(h * s); }
        var c = document.createElement('canvas'); c.width = w; c.height = h;
        c.getContext('2d').drawImage(img, 0, 0, w, h);
        c.toBlob(function (b) { go(b || file, (file.name || 'photo').replace(/\.\w+$/, '.jpg')); }, 'image/jpeg', 0.72);
      };
      img.src = URL.createObjectURL(file);
    } else go(file, file.name || 'upload.pdf');
  }
  function mtDownload(url, name) {
    fetch(url, { credentials: 'same-origin' }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.blob(); })
      .then(function (b) {
        var a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = name; a.click();
      }).catch(function (e) { alert(e.message); });
  }
  function mtShareHaul() {
    fetch('/api/maintenance/haul-out.txt', { credentials: 'same-origin' }).then(function (r) { return r.text(); }).then(function (t) {
      if (navigator.share) return navigator.share({ title: 'Boat dashboard haul-out', text: t });
      return navigator.clipboard.writeText(t).then(function () { alert('Haul-out list copied.'); });
    }).catch(function (e) { alert(e.message); });
  }
  function mtShareShop() {
    var lines = (MT.shopping || []).map(function (r) {
      return r.item + (r.part_number ? ' (' + r.part_number + ')' : '') + ': ' + (r.unknown ? 'count unknown' : ('buy ' + r.buy));
    });
    var t = 'Boat dashboard shopping list\n' + (lines.join('\n') || 'Nothing to buy.');
    if (navigator.share) navigator.share({ title: 'Boat dashboard shopping list', text: t });
    else navigator.clipboard.writeText(t).then(function () { alert('Shopping list copied.'); });
  }
  function mtAddSpare() {
    var item = prompt('Spare name');
    if (!item) return;
    var pn = prompt('Part number (optional)') || '';
    var qty = prompt('Quantity on hand (leave blank if unknown)');
    postJSON('/api/maintenance/spare', { item: item, part_number: pn, quantity: qty === '' ? null : qty, kind: 'spare' }).then(mtLoad).catch(function (e) { alert(e.message); });
  }
  function mtUpdateCount() {
    var q = prompt('Spare name or part number');
    if (!q) return;
    var hits = (MT.spares || []).concat(MT.inventory || []).filter(function (s) {
      return String(s.item || '').toLowerCase().indexOf(q.toLowerCase()) >= 0 || String(s.part_number || '').toLowerCase().indexOf(q.toLowerCase()) >= 0 || s.id === q;
    });
    if (!hits.length) { alert('No matching spare.'); return; }
    var pick = hits[0];
    if (hits.length > 1) {
      var names = hits.slice(0, 8).map(function (s, i) { return (i + 1) + '. ' + s.item + (s.part_number ? ' (' + s.part_number + ')' : ''); }).join('\n');
      var n = prompt('Several matches. Enter a number:\n' + names);
      pick = hits[Number(n) - 1] || hits[0];
    }
    var qty = prompt('Quantity on hand for ' + pick.item + ' (blank if unknown)');
    postJSON('/api/maintenance/spare', { id: pick.id, quantity: qty === '' ? null : qty, kind: pick.kind || 'spare' }).then(mtLoad).catch(function (e) { alert(e.message); });
  }
  function mtEditSerial() {
    var serial = prompt('Serial number');
    if (serial == null) return;
    postJSON('/api/maintenance/equipment', { id: MT_ID || MT_GEAR, serial: serial }).then(mtLoad).catch(function (e) { alert(e.message); });
  }
  function mtAddHaul() {
    var title = prompt('Haul-out item');
    if (!title) return;
    postJSON('/api/maintenance/haul-out', { title: title }).then(mtLoad).catch(function (e) { alert(e.message); });
  }
  function mtAddExpiry() {
    var item = prompt('Item (flares, extinguishers, EPIRB battery, medication…)');
    if (!item) return;
    var exp = prompt('Expiry date, for example Oct 30, 2026 or 2026-10-30');
    if (exp && !/^\d{4}-\d{2}-\d{2}$/.test(exp)) {
      var parsed = Date.parse(exp);
      if (!isNaN(parsed)) {
        var d = new Date(parsed);
        exp = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
      }
    }
    postJSON('/api/maintenance/expiry', { item: item, expiry: exp }).then(mtLoad).catch(function (e) { alert(e.message); });
  }
  function mtAddManual() {
    var link = prompt('Manual link or file path');
    if (!link) return;
    postJSON('/api/maintenance/equipment', { id: MT_ID || MT_GEAR, manual: link }).then(mtLoad).catch(function (e) { alert(e.message); });
  }
  window.mtLoad = mtLoad;
  window.mtRender = mtRender;
//# sourceURL=/js/maintenance.js
