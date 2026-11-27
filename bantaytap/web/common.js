// Shared helpers for the gate screen, the dashboard, the stations and the card printer.
// Bantay Tap by Kleis Technology.
function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
  });
}

async function api(method, path, data) {
  var options = { method: method, headers: {}, credentials: 'same-origin' };
  if (data !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(data);
  }
  var response;
  try {
    response = await fetch(path, options);
  } catch (e) {
    var down = new Error('Cannot reach the Bantay Tap program. Check that it is running.');
    down.offline = true;
    throw down;
  }
  var body = {};
  try { body = await response.json(); } catch (e) { body = {}; }
  if (!response.ok) {
    var error = new Error(body.error || ('Request failed (' + response.status + ')'));
    error.status = response.status;
    throw error;
  }
  return body;
}

function $(id) { return document.getElementById(id); }

function niceTime(hhmm) {
  if (!hhmm) { return ''; }
  var parts = hhmm.split(':');
  var h = Number(parts[0]);
  return ((h % 12) || 12) + ':' + parts[1] + (h < 12 ? ' AM' : ' PM');
}

function niceDate(iso) {
  if (!iso) { return ''; }
  var d = new Date(iso + 'T00:00:00');
  return d.toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' });
}

function localISO(d) {
  d = d || new Date();
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}

// ---------------------------------------------------------------------------
// Scanner capture.
// USB and Bluetooth barcode scanners and RFID readers act as keyboards: they type the code
// very fast and usually press Enter (some press Tab, some nothing). This catches that typing
// wherever the focus is. A code ends at Enter or Tab, or, for scanners that send no end key,
// after a short pause when the characters came in at scanner speed.
//   opts.enabled()  -> false to ignore keys (for example while a dialog is open)
//   opts.minLength  -> shortest code accepted (default 3)
// ---------------------------------------------------------------------------
function ScanCapture(onCode, opts) {
  opts = opts || {};
  var buf = '', times = [], timer = 0, target = null;
  var MIN = opts.minLength || 3, GAP = 50, IDLE = 120;

  function fast() {
    if (times.length < 2) { return false; }
    var total = times[times.length - 1] - times[0];
    return total / (times.length - 1) < GAP;
  }
  function editable(el) {
    return el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable) && !el.hasAttribute('data-scan');
  }
  function finish(force) {
    clearTimeout(timer);
    var code = buf, wasFast = fast(), el = target;
    buf = ''; times = []; target = null;
    if (code.length < MIN) { return false; }
    if (editable(el)) {
      // typed into a form field: only take it if a scanner typed it, and remove it from the field
      if (!wasFast) { return false; }
      if (typeof el.value === 'string' && el.value.slice(-code.length) === code) {
        el.value = el.value.slice(0, -code.length);
      }
    } else if (!wasFast && !force) {
      return false;
    }
    onCode(code);
    return true;
  }
  document.addEventListener('keydown', function (e) {
    if (opts.enabled && !opts.enabled()) { buf = ''; times = []; return; }
    var now = Date.now();
    if (times.length && now - times[times.length - 1] > 1000) { buf = ''; times = []; }
    if (e.key === 'Enter' || e.key === 'Tab' || e.key === 'NumpadEnter') {
      if (!buf) { return; }
      var el = target;
      var took = finish(!editable(el));
      if (took || !editable(el)) { e.preventDefault(); }
      return;
    }
    if (e.key && e.key.length === 1 && !e.ctrlKey && !e.altKey && !e.metaKey) {
      if (!buf) { target = e.target; }
      buf += e.key;
      times.push(now);
      if (!editable(e.target)) { e.preventDefault(); }
      clearTimeout(timer);
      timer = setTimeout(function () { if (buf.length >= MIN && fast()) { finish(false); } }, IDLE);
    }
  }, true);
}

// ---------------------------------------------------------------------------
// Code 128 (set B) barcode as an SVG string, for printed ID and pickup cards.
// ---------------------------------------------------------------------------
var CODE128 = '212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 114311 411113 411311 113141 114131 311141 411131 211412 211214 211232 2331112'.split(' ');

function barcodeSVG(text, height) {
  height = height || 50;
  var codes = [104], sum = 104;
  for (var i = 0; i < text.length; i++) {
    var v = text.charCodeAt(i) - 32;
    if (v < 0 || v > 94) { v = 0; }
    codes.push(v); sum += v * (i + 1);
  }
  codes.push(sum % 103); codes.push(106);
  var x = 10, bars = '';
  codes.forEach(function (c) {
    var p = CODE128[c];
    for (var j = 0; j < p.length; j++) {
      var w = Number(p[j]);
      if (j % 2 === 0) { bars += '<rect x="' + x + '" y="0" width="' + w + '" height="' + height + '"/>'; }
      x += w;
    }
  });
  x += 10;
  return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + x + ' ' + height + '" preserveAspectRatio="none" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/><g fill="#000">' + bars + '</g></svg>';
}

// ---------------------------------------------------------------------------
// Small line icons (24px grid, stroke = currentColor)
// ---------------------------------------------------------------------------
var ICONS = {
  bell: '<path d="M18 8a6 6 0 10-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 01-3.4 0"/>',
  today: '<path d="M8 2v4M16 2v4M3 10h18"/><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M8 15l2.5 2.5L16 12"/>',
  warning: '<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"/>',
  reports: '<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
  students: '<path d="M22 10L12 5 2 10l10 5 10-5z"/><path d="M6 12v5c3 2 9 2 12 0v-5"/>',
  guardians: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="11" r="2"/><path d="M5.5 16c.8-1.6 2-2.3 3.5-2.3s2.7.7 3.5 2.3M15 10h3M15 13h3"/>',
  staff: '<circle cx="9" cy="7" r="4"/><path d="M2 21v-1a6 6 0 0112 0v1M16 3.1a4 4 0 010 7.8M22 21v-1a6 6 0 00-4-5.6"/>',
  stations: '<path d="M4 19.5A2.5 2.5 0 016.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z"/>',
  sections: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  yearend: '<path d="M5 12h14M13 6l6 6-6 6"/><path d="M3 4v16"/>',
  messages: '<path d="M21 15a2 2 0 01-2 2H7l-4 4V5a2 2 0 012-2h14a2 2 0 012 2z"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z"/>',
  log: '<path d="M12 8v4l3 3"/><circle cx="12" cy="12" r="9"/>',
  scan: '<path d="M3 7V5a2 2 0 012-2h2M17 3h2a2 2 0 012 2v2M21 17v2a2 2 0 01-2 2h-2M7 21H5a2 2 0 01-2-2v-2"/><path d="M7 8v8M10 8v8M13 8v8M17 8v8"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  gate: '<path d="M3 21V8l9-5 9 5v13"/><path d="M9 21v-6h6v6"/>',
  logout: '<path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4M16 17l5-5-5-5M21 12H9"/>'
};
function icon(name) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || '') + '</svg>';
}

// ---------------------------------------------------------------------------
// Sounds for scan results
// ---------------------------------------------------------------------------
var _audio = null;
function beep(kind) {
  try {
    _audio = _audio || new (window.AudioContext || window.webkitAudioContext)();
    if (_audio.state === 'suspended') { _audio.resume(); }
    var tones = kind === 'ok' ? [[880, 0, 0.11], [1320, 0.12, 0.16]]
      : kind === 'info' ? [[660, 0, 0.1], [990, 0.11, 0.12]]
      : [[220, 0, 0.45]];
    tones.forEach(function (t) {
      var osc = _audio.createOscillator(), gain = _audio.createGain();
      osc.type = kind === 'bad' ? 'square' : 'sine';
      osc.frequency.value = t[0];
      gain.gain.value = kind === 'bad' ? 0.22 : 0.33;
      osc.connect(gain); gain.connect(_audio.destination);
      osc.start(_audio.currentTime + t[1]);
      osc.stop(_audio.currentTime + t[1] + t[2]);
    });
  } catch (e) {}
}
