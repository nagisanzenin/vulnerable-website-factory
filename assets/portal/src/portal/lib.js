'use strict';

// Shared helpers for the portal: tokens, one-time codes, request checks, listings, audit and mail.
const crypto = require('crypto');

const sha256 = (text) => crypto.createHash('sha256').update(String(text)).digest('hex');
const token = (bytes = 24) => crypto.randomBytes(bytes).toString('base64url');
const stamp = (when = new Date()) => when.toISOString().slice(0, 16).replace('T', ' ');
const positive = (raw) => (/^[1-9][0-9]{0,9}$/.test(String(raw)) ? Number(raw) : null);

function cookie(req, name) {
  const found = String(req.headers.cookie || '').match(new RegExp('(?:^|;\\s*)' + name + '=([^;]+)'));
  return found ? found[1] : '';
}

const BASE32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

function base32(buffer) {
  let bits = '';
  for (const byte of buffer) bits += byte.toString(2).padStart(8, '0');
  return (bits.match(/.{5}/g) || []).map((chunk) => BASE32[parseInt(chunk, 2)]).join('');
}

function unbase32(text) {
  let bits = '';
  for (const char of text) bits += BASE32.indexOf(char).toString(2).padStart(5, '0');
  return Buffer.from((bits.match(/.{8}/g) || []).map((chunk) => parseInt(chunk, 2)));
}

function totp(secret, counter) {
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(BigInt(counter));
  const digest = crypto.createHmac('sha1', unbase32(secret)).update(message).digest();
  const offset = digest[digest.length - 1] & 15;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1000000).padStart(6, '0');
}

// Authenticator keys are stored encrypted under a key that lives only in this process.
const SEAL = crypto.randomBytes(32);
function seal(text) {
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv('aes-256-gcm', SEAL, iv);
  const body = Buffer.concat([cipher.update(text, 'utf8'), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), body]).toString('base64');
}
function open(sealed) {
  const raw = Buffer.from(sealed, 'base64');
  const decipher = crypto.createDecipheriv('aes-256-gcm', SEAL, raw.subarray(0, 12));
  decipher.setAuthTag(raw.subarray(12, 28));
  return Buffer.concat([decipher.update(raw.subarray(28)), decipher.final()]).toString('utf8');
}

// Returns the accepted time step, or null. Only the current 30 seconds count, and only once.
function matchTotp(secret, code, lastUsed, now = Date.now()) {
  const current = Math.floor(now / 30000);
  for (const step of [current]) {
    if (step > lastUsed && totp(secret, step) === String(code).replace(/\s/g, '')) return step;
  }
  return null;
}

// Signed-out visitors get a signed, expiring token instead of a session, so loading a form stores nothing.
// Requests from other sites are refused by the chassis whether or not anyone is signed in.
const FORM_MS = 30 * 60000;
const signed = (expires) => expires + '.' + crypto.createHmac('sha256', SEAL).update('form:' + expires).digest('base64url');
function fresh(given) {
  const expires = Number(String(given).split('.')[0]);
  const wanted = Buffer.from(signed(expires));
  const got = Buffer.from(String(given));
  return expires > Date.now() && got.length === wanted.length && crypto.timingSafeEqual(got, wanted);
}

function csrfToken(req) {
  if (!req.session.user) return signed(Date.now() + FORM_MS);
  if (!req.session.csrf) req.session.csrf = token(18);
  return req.session.csrf;
}

// Guards every portal form. Forms of the underlying application are unchanged.
function csrf(req, res, next) {
  const given = req.body && req.body._csrf;
  if (req.session.user ? Boolean(req.session.csrf) && given === req.session.csrf : fresh(given)) return next();
  return res.status(403).render('error', { title: 'This form has expired. Go back and try again.', code: 403 });
}

// A searchable, sortable, paginated list. `sql` has no ORDER BY; `sorts` maps a key to a column.
function listing(db, req, { sql, params = [], search = [], sorts, size = 10 }) {
  const q = String(req.query.q || '').trim().slice(0, 60);
  const sort = Object.prototype.hasOwnProperty.call(sorts, req.query.sort) ? req.query.sort : Object.keys(sorts)[0];
  const dir = req.query.dir === 'desc' ? 'desc' : 'asc';
  const args = [...params];
  let where = '';
  if (q && search.length) {
    where = ' WHERE ' + search.map((column) => column + " LIKE ? ESCAPE '\\'").join(' OR ');
    search.forEach(() => args.push('%' + q.replace(/[\\%_]/g, '\\$&') + '%'));
  }
  const inner = 'SELECT * FROM (' + sql + ')' + where;
  const total = db.prepare('SELECT COUNT(*) AS n FROM (' + inner + ')').get(...args).n;
  const pages = Math.max(1, Math.ceil(total / size));
  const page = Math.min(pages, positive(req.query.page) || 1);
  const rows = db.prepare(inner + ' ORDER BY ' + sorts[sort] + ' ' + dir + ' LIMIT ? OFFSET ?')
    .all(...args, size, (page - 1) * size);
  return { rows, q, sort, dir, page, pages, total, path: req.path };
}

function audit(db, user, action, target) {
  db.prepare('INSERT INTO audit (at, actor, role, action, target) VALUES (?, ?, ?, ?, ?)')
    .run(stamp(), user.email, user.role, action, String(target).slice(0, 160));
}

// The simulated mail service: an in-app outbox. Nothing leaves the lab.
function mail(db, userId, subject, body, link = '') {
  db.prepare('INSERT INTO mail (user_id, subject, body, link, sent_at) VALUES (?, ?, ?, ?, ?)')
    .run(userId, subject, body, link, stamp());
}

function issueToken(db, userId, kind, ref, value = token(), minutes = 30) {
  db.prepare('UPDATE tokens SET used = 1 WHERE user_id = ? AND kind = ? AND ref = ?').run(userId, kind, ref);
  db.prepare('INSERT INTO tokens (user_id, kind, ref, hash, expires, used) VALUES (?, ?, ?, ?, ?, 0)')
    .run(userId, kind, ref, sha256(value), Date.now() + minutes * 60000);
  return value;
}

// A short code is only unique per account and purpose, so those callers pass both.
function findToken(db, kind, value, userId = null, ref = null) {
  return db.prepare(`SELECT rowid AS id, * FROM tokens WHERE kind = ? AND hash = ? AND used = 0 AND expires > ?
    AND (? IS NULL OR user_id = ?) AND (? IS NULL OR ref = ?)`)
    .get(kind, sha256(value), Date.now(), userId, userId, ref, ref);
}

// Ten wrong guesses in a row lock that account's check for 15 minutes, however many sessions made them.
const LOCK_AFTER = 10;
const LOCK_MS = 15 * 60000;
const wrong = new WeakMap(); // database -> key -> { count, until }
function guarded(db, key, check) {
  if (!wrong.has(db)) wrong.set(db, new Map());
  const seen = wrong.get(db).get(key) || { count: 0, until: 0 };
  if (seen.until > Date.now()) return false;
  const result = check();
  if (result) wrong.get(db).delete(key);
  else {
    seen.count += 1;
    if (seen.count >= LOCK_AFTER) Object.assign(seen, { count: 0, until: Date.now() + LOCK_MS });
    wrong.get(db).set(key, seen);
  }
  return result;
}

const useToken = (db, id) => db.prepare('UPDATE tokens SET used = 1 WHERE rowid = ?').run(id);

// Sessions live in the chassis' bounded in-memory store.
function sessionsOf(store, userId) {
  const out = [];
  for (const [sid, entry] of store.sessions) {
    const data = JSON.parse(entry.data);
    if (entry.expires > Date.now() && data.user && data.user.id === userId) {
      out.push({ sid, key: sha256(sid).slice(0, 16), meta: data.meta || {} });
    }
  }
  return out;
}

function dropSessions(store, userId, keep = '') {
  for (const session of sessionsOf(store, userId)) {
    if (session.sid !== keep) store.sessions.delete(session.sid);
  }
}

module.exports = {
  seal, open, sha256, token, stamp, positive, cookie, base32, totp, matchTotp, csrf, csrfToken, listing, audit, mail,
  issueToken, findToken, useToken, guarded, sessionsOf, dropSessions,
};
