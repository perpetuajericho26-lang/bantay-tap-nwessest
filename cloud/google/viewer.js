(function () {
  var me = null, tab = 'today', cache = {}, secId = '';
  function $(id) { return document.getElementById(id); }
  function esc(v) { return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function niceTime(t) { if (!t) { return ''; } var p = t.split(':'), h = Number(p[0]); return ((h % 12) || 12) + ':' + p[1] + (h < 12 ? ' AM' : ' PM'); }
  function niceDate(d) { return d ? new Date(d + 'T00:00:00').toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' }) : ''; }
  function monthName(m) { return new Date(m + '-01T00:00:00').toLocaleDateString([], { month: 'long', year: 'numeric' }); }
  function tile(n, label, kind) { return '<div class="tile ' + (kind || '') + '"><b>' + n + '</b><span>' + esc(label) + '</span></div>'; }
  var TOKEN = '';
  try { TOKEN = localStorage.getItem('bto_token') || ''; } catch (e) {}
  function keep(t) { TOKEN = t; try { if (t) { localStorage.setItem('bto_token', t); } else { localStorage.removeItem('bto_token'); } } catch (e) {} }
  function call(fn) {
    var args = Array.prototype.slice.call(arguments, 1);
    return new Promise(function (resolve, reject) {
      google.script.run.withSuccessHandler(resolve).withFailureHandler(function (e) {
        var msg = String((e && e.message) || e || 'Something went wrong.').replace(/^(Exception|Error):\s*/, '');
        var err = new Error(msg);
        if (/SIGNIN:/.test(msg)) { err.status = 401; err.message = msg.replace(/^.*SIGNIN:\s*/, ''); keep(''); }
        reject(err);
      })[fn].apply(null, args);
    });
  }
  $('logo1').src = LOGO; $('logo2').src = LOGO; $('lSchool').textContent = SCHOOL;

  function showLogin() { $('app').hidden = true; $('login').hidden = false; $('p').value = ''; $('u').focus(); }
  $('loginForm').addEventListener('submit', async function (e) {
    e.preventDefault(); $('lErr').textContent = '';
    try {
      var btn = this.querySelector('button'); btn.disabled = true; btn.textContent = 'Signing in...';
      try { var r = await call('apiLogin', $('u').value, $('p').value); keep(r.token); } finally { btn.disabled = false; btn.textContent = 'Sign in'; }
      start();
    } catch (err) { $('lErr').textContent = err.message; }
  });
  $('out').addEventListener('click', function () { keep(''); me = null; cache = {}; showLogin(); });

  function freshness() {
    if (!me.updated) { return '<b>No data yet.</b> The school computer has not sent its first update.'; }
    var then = new Date(me.updated.replace(' ', 'T') + ':00'), mins = Math.round((Date.now() - then.getTime()) / 60000);
    var ago = mins < 2 ? 'just now' : mins < 60 ? mins + ' minutes ago' : mins < 1440 ? Math.round(mins / 60) + ' hours ago' : Math.round(mins / 1440) + ' days ago';
    var stale = mins > 30;
    $('fresh').className = 'note' + (stale ? ' warn' : '');
    return 'Last updated from the school computer: <b>' + esc(niceDate(me.updated.slice(0, 10)) + ' ' + niceTime(me.updated.slice(11, 16))) + '</b> (' + ago + ').' +
      (stale ? ' The school computer may be off or offline, so newer scans are not shown yet.' : '') +
      (me.live_url ? ' <a target="_blank" rel="noopener" href="' + esc(me.live_url) + '/app">Open the live version</a>' : '');
  }

  async function start() {
    if (!TOKEN) { showLogin(); return; }
    try { me = await call('apiMe', TOKEN); } catch (e) { if (e.status === 401) { showLogin(); return; } throw e; }
    $('login').hidden = true; $('app').hidden = false;
    $('school').textContent = me.school || SCHOOL; $('lSchool').textContent = me.school || SCHOOL;
    $('who').textContent = me.name + ' · ' + (me.role === 'admin' ? 'Admin' : 'Teacher') + ' · read-only';
    $('fresh').innerHTML = freshness();
    $('sec').innerHTML = me.sections.map(function (s) { return '<option value="' + s.id + '">' + esc(s.grade + ' ' + s.name) + (s.adviser ? ' · ' + esc(s.adviser) : '') + '</option>'; }).join('') ||
      '<option value="">No sections assigned</option>';
    if (secId && me.sections.some(function (s) { return String(s.id) === secId; })) { $('sec').value = secId; }
    secId = $('sec').value;
    render();
  }
  $('sec').addEventListener('change', function () { secId = this.value; render(); });
  document.querySelector('.onl-tabs').addEventListener('click', function (e) {
    var b = e.target.closest('[data-tab]'); if (!b) { return; }
    tab = b.getAttribute('data-tab');
    document.querySelectorAll('.onl-tabs button').forEach(function (x) { x.setAttribute('aria-selected', String(x === b)); });
    render();
  });

  async function section(id) {
    if (!cache[id]) { cache[id] = JSON.parse(await call('apiSection', TOKEN, Number(id))); }
    return cache[id];
  }

  async function render() {
    var v = $('view');
    if (!secId) { v.innerHTML = '<div class="card muted">No sections are assigned to your account. Ask the school\'s Bantay Tap admin.</div>'; return; }
    v.innerHTML = '<div class="card muted">Loading...</div>';
    try {
      if (tab === 'sf2') { return renderSF2(); }
      var d = await section(secId);
      if (tab === 'today') { renderToday(d); } else { renderWarning(d); }
    } catch (e) {
      if (e.status === 401) { showLogin(); $('lErr').textContent = e.message; return; }
      v.innerHTML = '<div class="card err">' + esc(e.message) + '</div>';
    }
  }

  function renderToday(d) {
    var s = d.day, v = $('view');
    if (!s) { v.innerHTML = '<div class="card muted">No list for this section yet.</div>'; return; }
    var c = s.counts, label = { present: 'Present', late: 'Late', absent: 'Absent', excused: 'Excused', waiting: 'Not yet in' };
    v.innerHTML = '<h2>' + esc(niceDate(d.today)) + '</h2>' +
      '<div class="tiles">' + tile(c.present + c.late, 'Present', 'ok') + tile(c.late, 'Late', 'warn') + tile(c.absent, 'Absent', 'bad') + tile(c.excused, 'Excused') + tile(c.inside, 'Inside', 'info') + (c.waiting ? tile(c.waiting, 'Not yet in') : '') + '</div>' +
      '<div class="card flush tablewrap"><table><thead><tr><th>Student</th><th>Status</th><th>In</th><th>Out</th><th>Note</th></tr></thead><tbody>' +
      s.students.map(function (st) {
        var note = [];
        if (st.out_method === 'early') { note.push('Early exit: ' + st.out_reason); }
        if (st.out_method === 'pickup') { note.push('Picked up by ' + st.picked_up_by); }
        if (st.at_lunch) { note.push('Out for lunch'); }
        if (st.lunch_late) { note.push('Late from lunch'); }
        if (st.excuse_note) { note.push(st.excuse_note); }
        return '<tr><td><button type="button" class="ghost small" style="padding:0;min-height:0;font-weight:600" data-hist="' + st.id + '">' + esc(st.name) + '</button><br><span class="faint">' + esc(st.student_no) + '</span></td>' +
          '<td><span class="pill ' + st.status + '">' + label[st.status] + '</span></td><td class="nowrap">' + esc(niceTime(st.time_in)) + '</td><td class="nowrap">' + esc(niceTime(st.time_out)) + '</td><td>' + esc(note.join('. ')) + '</td></tr>';
      }).join('') + '</tbody></table></div>';
  }

  function renderWarning(d) {
    var r = d.risk || [];
    $('view').innerHTML = '<div class="note">Students who may be at risk of dropping out, based on the last ' + d.risk_days + ' school days.</div>' +
      '<div class="card flush tablewrap"><table><thead><tr><th>Level</th><th>Student</th><th>Why</th><th>Last seen</th><th>Parent</th></tr></thead><tbody>' +
      (r.map(function (s) {
        return '<tr><td><span class="pill ' + s.level + '">' + (s.level === 'high' ? 'High' : 'Watch') + '</span></td><td><button type="button" class="ghost small" style="padding:0;min-height:0;font-weight:600" data-hist="' + s.id + '">' + esc(s.name) + '</button></td>' +
          '<td>' + esc(s.reasons.join('; ')) + '</td><td class="nowrap">' + esc(s.last_seen ? niceDate(s.last_seen) : 'Not in the period') + '</td><td>' + esc(s.parent_name) + (s.parent_phone ? '<br><a href="tel:' + esc(s.parent_phone) + '">' + esc(s.parent_phone) + '</a>' : '') + '</td></tr>';
      }).join('') || '<tr><td colspan="5" class="empty">No students at risk in this section.</td></tr>') + '</tbody></table></div>';
  }

  function renderSF2() {
    var months = (me.sf2 && me.sf2[secId]) || [];
    $('view').innerHTML = '<div class="card stack"><h2>School Form 2 (SF2)</h2><p class="muted">The official DepEd form for this section, as last sent from the school computer.</p>' +
      (months.length ? '<div class="stack s8">' + months.map(function (m) {
        return '<div class="between"><span>' + esc(monthName(m)) + '</span><button type="button" class="primary small" data-sf2="' + m + '">Download Excel</button></div>';
      }).join('') + '</div>' : '<p class="muted">No SF2 has been sent yet. It is sent from the school computer every 30 minutes.</p>') + '</div>';
  }

  async function downloadSF2(b) {
    var m = b.getAttribute('data-sf2'), label = b.textContent;
    b.disabled = true; b.textContent = 'Preparing...';
    try {
      var f = await call('apiSf2', TOKEN, Number(secId), m);
      var raw = atob(f.data), bytes = new Uint8Array(raw.length);
      for (var i = 0; i < raw.length; i++) { bytes[i] = raw.charCodeAt(i); }
      var url = URL.createObjectURL(new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
      var a = document.createElement('a');
      a.href = url; a.download = f.name; a.className = 'btnlink'; a.textContent = 'Save ' + f.name;
      b.replaceWith(a);
      a.click();
    } catch (err) {
      b.disabled = false; b.textContent = label;
      if (err.status === 401) { showLogin(); $('lErr').textContent = err.message; return; }
      alert(err.message);
    }
  }

  $('view').addEventListener('click', async function (e) {
    var s2 = e.target.closest('[data-sf2]'); if (s2) { downloadSF2(s2); return; }
    var b = e.target.closest('[data-hist]'); if (!b) { return; }
    var d = await section(secId), id = Number(b.getAttribute('data-hist'));
    var st = d.history.students.filter(function (x) { return x.id === id; })[0];
    if (!st) { return; }
    var label = { P: 'Present', L: 'Late', A: 'Absent', E: 'Excused' }, cls = { P: 'present', L: 'late', A: 'absent', E: 'excused' };
    var rows = [], t = { P: 0, L: 0, A: 0, E: 0 };
    for (var i = d.history.dates.length - 1; i >= 0; i--) {
      var m = st.marks.charAt(i);
      if (!label[m]) { continue; }
      t[m]++;
      rows.push('<tr><td class="nowrap">' + esc(niceDate(d.history.dates[i])) + '</td><td><span class="pill ' + cls[m] + '">' + label[m] + '</span></td></tr>');
    }
    $('dTitle').textContent = st.name;
    $('dBody').innerHTML = '<p class="muted">' + esc(st.no) + (st.phone ? ' · Parent: ' + esc(st.parent) + ' <a href="tel:' + esc(st.phone) + '">' + esc(st.phone) + '</a>' : '') + '</p>' +
      '<div class="tiles">' + tile(t.P + t.L, 'Present', 'ok') + tile(t.L, 'Late', 'warn') + tile(t.A, 'Absent', 'bad') + tile(t.E, 'Excused') + '</div>' +
      '<div class="tablewrap"><table><tbody>' + (rows.join('') || '<tr><td class="empty">No school days yet.</td></tr>') + '</tbody></table></div>';
    $('overlay').hidden = false;
  });
  $('dClose').addEventListener('click', function () { $('overlay').hidden = true; });

  start().catch(function (e) { showLogin(); $('lErr').textContent = e.message; });
})();
