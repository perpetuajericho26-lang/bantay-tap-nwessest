// Runs the Bantay Tap Google script (bantaytap/templates/google-script.js, with a key filled in)
// against small stand-ins for Google's services, for the tests in tests/test_upgrades.py.
//   node tests/gas_harness.js <script file>   with a JSON list of steps on stdin:
//   ["post", "<body>"]              -> what doPost answered (parsed JSON)
//   ["call", "apiMe", "$token", 3]  -> what the function returned, or {"error": "..."}
//   ["get"]                         -> {"title": ..., "size": ...} of the page
// "$token" is replaced by the token from the last successful apiLogin.
const fs = require('fs');
const crypto = require('crypto');

const props = new Map(), cache = new Map(), files = new Map();
let nextId = 1;
const toSigned = buf => Array.from(buf, b => (b > 127 ? b - 256 : b));
const toBuf = arr => Buffer.from(arr.map(b => b & 255));

function makeFile(name, text) {
  const f = { id: 'f' + nextId++, name, text, trashed: false,
    getId() { return this.id; }, isTrashed() { return this.trashed; }, setTrashed(t) { this.trashed = t; },
    setContent(t) { this.text = t; }, getBlob() { const self = this; return { getDataAsString() { return self.text; } }; } };
  files.set(f.id, f);
  return f;
}
global.PropertiesService = { getScriptProperties: () => ({
  getProperty: k => (props.has(k) ? props.get(k) : null), setProperty: (k, v) => props.set(k, String(v)),
  deleteProperty: k => props.delete(k), getKeys: () => Array.from(props.keys()) }) };
global.CacheService = { getScriptCache: () => ({
  get: k => (cache.has(k) ? cache.get(k) : null),
  put: (k, v) => { if (Buffer.byteLength(v) > 100 * 1024) { throw new Error('too big'); } cache.set(k, v); },
  putAll: items => { for (const k in items) { if (Buffer.byteLength(items[k]) > 100 * 1024) { throw new Error('too big'); } } for (const k in items) { cache.set(k, items[k]); } },
  getAll: keys => { const o = {}; keys.forEach(k => { if (cache.has(k)) { o[k] = cache.get(k); } }); return o; },
  remove: k => cache.delete(k) }) };
global.LockService = { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) };
global.MimeType = { PLAIN_TEXT: 'text/plain' };
global.DriveApp = {
  createFolder: name => { const id = 'd' + nextId++; const folder = { id, getId: () => id, isTrashed: () => false, createFile: (n, t) => makeFile(n, t) }; files.set(id, folder); return folder; },
  getFolderById: id => { if (!files.has(id)) { throw new Error('no folder'); } return files.get(id); },
  getFileById: id => { if (!files.has(id)) { throw new Error('no file'); } return files.get(id); } };
global.Utilities = {
  getUuid: () => crypto.randomUUID(),
  computeHmacSha256Signature: (text, key) => toSigned(crypto.createHmac('sha256', key).update(text).digest()),
  base64EncodeWebSafe: s => Buffer.from(s, 'utf8').toString('base64').replace(/\+/g, '-').replace(/\//g, '_'),
  base64DecodeWebSafe: s => toSigned(Buffer.from(s.replace(/-/g, '+').replace(/_/g, '/'), 'base64')),
  newBlob: bytes => ({ getDataAsString: () => toBuf(bytes).toString('utf8') }) };
global.ContentService = { MimeType: { JSON: 'json' }, createTextOutput: t => ({ content: t, setMimeType() { return this; } }) };
global.HtmlService = { createHtmlOutput: html => ({ html, title: '', setTitle(t) { this.title = t; return this; }, addMetaTag() { return this; } }) };

const src = fs.readFileSync(process.argv[2], 'utf8');
const api = new Function(src + '\nreturn { doGet, doPost, apiLogin, apiMe, apiSection, apiSf2 };')();
const steps = JSON.parse(fs.readFileSync(0, 'utf8'));
let token = '';
const out = steps.map(step => {
  try {
    if (step[0] === 'post') { return JSON.parse(api.doPost({ postData: { contents: step[1] } }).content); }
    if (step[0] === 'get') { const p = api.doGet(); return { title: p.title, size: p.html.length }; }
    const args = step.slice(2).map(a => (a === '$token' ? token : a));
    const r = api[step[1]].apply(null, args);
    if (step[1] === 'apiLogin') { token = r.token; }
    return r;
  } catch (e) {
    return { error: String(e.message || e) };
  }
});
process.stdout.write(JSON.stringify(out));
