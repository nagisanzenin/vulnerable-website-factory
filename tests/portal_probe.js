'use strict';

// In-process harness for the portal and the foundation it is built on: the real application schema
// and real handlers over an in-memory node:sqlite database, driven through a minimal router.
// No server, port, container or slot selection beyond what the caller did. It does not render
// templates and it does not stand in for scripts/check_portal.py against a running lab.
const crypto = require('crypto');
const Module = require('module');
const nodePath = require('path');
const { DatabaseSync } = require('node:sqlite');

// Inside the image, application code loads shared chassis files from /chassis; use the repository's.
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  const local = request.replace(/^\/chassis\//, nodePath.join(__dirname, '..', 'assets', 'chassis') + '/');
  return resolve.call(this, local, ...rest);
};

// The two tables the chassis creates (assets/chassis/lib/db.js).
const CHASSIS_SCHEMA = `
  CREATE TABLE orgs (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, internal INTEGER NOT NULL DEFAULT 0);
  CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL REFERENCES orgs(id),
    email TEXT NOT NULL UNIQUE, name TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'member',
    pw_hash TEXT NOT NULL, pw_salt TEXT NOT NULL);
`;

const hashPassword = (password, salt = 'aa') => ({
  pw_hash: crypto.createHash('sha256').update(salt + password).digest('hex'), pw_salt: salt,
});
const createOrg = (db, name, { internal = false } = {}) =>
  Number(db.prepare('INSERT INTO orgs (name, internal) VALUES (?, ?)').run(name, internal ? 1 : 0).lastInsertRowid);
const createUser = (db, { orgId, email, name = '', role = 'member', password = 'x' }) => {
  const { pw_hash, pw_salt } = hashPassword(password);
  return Number(db.prepare('INSERT INTO users (org_id, email, name, role, pw_hash, pw_salt) VALUES (?, ?, ?, ?, ?, ?)')
    .run(orgId, email.toLowerCase(), name, role, pw_hash, pw_salt).lastInsertRowid);
};

const pattern = (url) => new RegExp('^' + url.replace(/:[A-Za-z]+/g, '([^/]+)') + '$');
const paramsOf = (url, path) => {
  const names = (url.match(/:[A-Za-z]+/g) || []).map((n) => n.slice(1));
  const found = pattern(url).exec(path);
  return found && Object.fromEntries(names.map((name, i) => [name, found[i + 1]]));
};

// The secure slot modules of a generated lab, keyed the way the chassis keys them.
function slotsOf(appFile) {
  const dir = nodePath.join(nodePath.dirname(appFile), 'slots');
  const files = require('fs').existsSync(dir) ? require('fs').readdirSync(dir).filter((f) => /^[a-z0-9-]+\.js$/.test(f)) : [];
  return Object.fromEntries(files.map((f) => [
    f.slice(0, -3).replace(/-([a-z0-9])/g, (m, c) => c.toUpperCase()), require(nodePath.join(dir, f)),
  ]));
}

// `app` is any module with the lab contract { schema, seed, routes, home }.
function boot(app, { slots = {} } = {}) {
  const db = new DatabaseSync(':memory:');
  db.exec(CHASSIS_SCHEMA);
  if (app.schema) db.exec(app.schema);
  const stack = [];
  const register = (method) => (url, ...handlers) => {
    for (const one of [].concat(url)) stack.push({ method, url: one, handlers });
  };
  const router = {
    use: (handler) => stack.push({ method: 'use', handlers: [handler] }),
    get: register('get'), post: register('post'),
  };
  const pass = () => (req, res, next) => next();
  const tools = {
    db, createOrg, createUser, hashPassword, hashPasswordAsync: async (...given) => hashPassword(...given), flag: 'FLAG{probe-placeholder-not-real}', slots,
    money: (cents) => '$' + (cents / 100).toFixed(2),
    requireAuth: (req, res, next) => (req.session.user ? next() : res.redirect('/login')),
    rateLimit: pass,
    limits: { MAX_ROWS_PER_ORG: 50, rateLimit: pass },
    notFound: (res, title) => res.status(404).render('error', { title, code: 404 }),
  };
  if (app.seed) app.seed(tools);
  app.routes(router, tools);
  const store = { sessions: new Map() };

  const session = (userId) => {
    const user = userId && db.prepare(
      'SELECT u.id, u.org_id AS orgId, u.email, u.name, u.role, o.name AS company FROM users u JOIN orgs o ON o.id = u.org_id WHERE u.id = ?'
    ).get(userId);
    const made = {
      user: user ? { ...user } : undefined, mfaPassed: true, csrf: 'probe-token',
      destroy: (done) => { delete made.user; if (done) done(); },
      regenerate: (done) => done(),
    };
    return made;
  };

  const request = (method, path, { as, body = {}, sess, query = {}, cookies = {} } = {}) => {
    const req = {
      method, path, query, body, session: sess || session(as), sessionID: 'probe-session',
      sessionStore: store, get: () => 'probe',
      headers: { cookie: Object.entries(cookies).map(([name, value]) => name + '=' + value).join('; ') },
    };
    const out = { status: 200 };
    const finishers = [];
    const res = {
      locals: {},
      status(code) { out.status = code; return res; },
      render(view, data) { out.view = String(view).replace(/^.*views\//, ''); out.data = data; return res; },
      redirect(to) { out.status = 302; out.to = to; return res; },
      cookie(name, value, options) {
        (out.cookies = out.cookies || {})[name] = options;
        (out.jar = out.jar || {})[name] = value;
        return res;
      },
      on(event, done) { if (event === 'finish') finishers.push(done); },
      send() { return res; },
    };
    const queue = [];
    for (const entry of stack) {
      if (entry.method === 'use') { queue.push({ handler: entry.handlers[0] }); continue; }
      const params = entry.method === method.toLowerCase() && paramsOf(entry.url, path);
      if (params) for (const handler of entry.handlers) queue.push({ handler, params });
    }
    let matched = false;
    const next = () => {
      const step = queue.shift();
      if (!step) return;
      if (step.params) { req.params = step.params; matched = true; }
      step.handler(req, res, next);
    };
    next();
    finishers.forEach((done) => done());
    out.matched = matched;
    out.locals = res.locals;
    return out;
  };

  const userId = (where, ...args) => {
    const row = db.prepare('SELECT id FROM users WHERE ' + where + ' ORDER BY id LIMIT 1').get(...args);
    return row && Number(row.id);
  };
  return { db, stack, request, session, userId, tools, store };
}

const describe = (out) => {
  if (out.status === 302) return '302 ' + out.to;
  if (!out.matched && out.status === 200) return 'unmatched';
  return out.status + (out.view ? ' ' + out.view : '');
};

// What each kind of visitor gets for every registered path: the observable authorization surface.
function matrix(app, roles, options) {
  const probe = boot(app, options);
  const orgId = createOrg(probe.db, 'Probe Stranger');
  createUser(probe.db, { orgId, email: 'stranger@probe.example', role: 'member' });
  const ids = { anonymous: undefined };
  for (const role of [...roles, 'member']) ids[role] = probe.userId('role = ?', role);
  const paths = new Map();
  for (const entry of probe.stack) {
    if (entry.url) paths.set(entry.method + ' ' + entry.url, [entry.method, entry.url.replace(/:[A-Za-z]+/g, '1')]);
  }
  for (const extra of ['/', '/dashboard', '/overview', '/accounts', '/transfers', '/payees', '/statements']) {
    paths.set('get ' + extra, ['get', extra]);
  }
  const access = {};
  for (const key of [...paths.keys()].sort()) {
    const [method, path] = paths.get(key);
    access[key] = {};
    for (const [role, id] of Object.entries(ids)) {
      access[key][role] = describe(probe.request(method.toUpperCase(), path, { as: id }));
    }
  }
  const nav = {};
  for (const role of roles) nav[role] = probe.request('GET', '/security', { as: ids[role] }).locals.portal.nav;
  const staff = probe.db.prepare(
    "SELECT o.name AS org, u.email, u.name, u.role FROM users u JOIN orgs o ON o.id = u.org_id WHERE u.email LIKE '%@northgate.example' ORDER BY u.id"
  ).all().map((row) => ({ ...row }));
  const schema = probe.db.prepare("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name")
    .all().map((row) => row.type + ' ' + row.name + ' ' + row.sql.replace(/\s+/g, ' '));
  return { access, nav, staff, schema };
}

module.exports = { boot, matrix, slotsOf, describe, createOrg, createUser };

if (require.main === module) {
  const appFile = nodePath.resolve(process.argv[2]);
  const made = matrix(require(appFile), ['owner', 'officer', 'admin'], { slots: slotsOf(appFile) });
  process.stdout.write(JSON.stringify(made, null, 1) + '\n');
}
