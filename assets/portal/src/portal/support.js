'use strict';

// Support cases: a customer sees only their own organisation's; staff see customer cases.
const lib = require('./lib');

// Customer organisations only. Staff queries never include an internal organisation.
const CUSTOMERS = 'SELECT id, name FROM orgs WHERE internal = 0 AND id IN (SELECT org_id FROM users WHERE role = \'owner\')';
const text = (value, max) => String(value || '').trim().slice(0, max);

module.exports = function support({ route, db, ctx, view, policy, notice }) {
  const org = (req) => req.session.user.orgId;
  const limited = ctx.rateLimit({ windowMs: 60000, max: 30 });
  const say = (req, caseId, body, staff) => db.prepare(
    'INSERT INTO messages (case_id, author, staff, body, at) VALUES (?, ?, ?, ?, ?)'
  ).run(caseId, req.session.user.name || req.session.user.email, staff ? 1 : 0, body, lib.stamp());
  const thread = (id) => db.prepare('SELECT author, staff, body, at FROM messages WHERE case_id = ? ORDER BY id LIMIT 100').all(id);

  route('get', '/support', 'customer.self', (req, res) => {
    const list = lib.listing(db, req, {
      sql: 'SELECT id, subject, status, opened_at FROM cases WHERE org_id = ?', params: [org(req)],
      search: ['subject', 'status'], sorts: { opened: 'opened_at', subject: 'subject', status: 'status' },
    });
    return view(res, 'support', { list, error: null, notice: notice ? notice(db, org(req)) : '' });
  });

  route('post', '/support', 'customer.self', limited, lib.csrf, (req, res) => {
    const subject = text(req.body.subject, 80);
    const body = text(req.body.body, 1000);
    const count = db.prepare('SELECT COUNT(*) AS n FROM cases WHERE org_id = ?').get(org(req)).n;
    if (!subject || !body || count >= ctx.limits.MAX_ROWS_PER_ORG) return res.redirect('/support');
    const id = db.prepare("INSERT INTO cases (org_id, subject, status, opened_at) VALUES (?, ?, 'open', ?)")
      .run(org(req), subject, lib.stamp()).lastInsertRowid;
    say(req, id, body, false);
    return res.redirect('/support/' + id);
  });

  const ownCase = (req) => {
    const id = lib.positive(req.params.id);
    return id && db.prepare('SELECT * FROM cases WHERE id = ? AND org_id = ?').get(id, org(req));
  };

  route('get', '/support/:id', 'customer.self', (req, res) => {
    const found = ownCase(req);
    if (!found) return ctx.notFound(res, 'Case not found');
    return view(res, 'case', {
      item: found, thread: thread(found.id), base: '/support/' + found.id, back: '/support', canWrite: found.status === 'open',
    });
  });

  route('post', '/support/:id/reply', 'customer.self', limited, lib.csrf, (req, res) => {
    const found = ownCase(req);
    const body = text(req.body.body, 1000);
    if (!found || found.status !== 'open') return ctx.notFound(res, 'Case not found');
    if (body) say(req, found.id, body, false);
    return res.redirect('/support/' + found.id);
  });

  route('post', '/support/:id/close', 'customer.self', lib.csrf, (req, res) => {
    const found = ownCase(req);
    if (!found || found.status !== 'open') return ctx.notFound(res, 'Case not found');
    db.prepare("UPDATE cases SET status = 'closed' WHERE id = ?").run(found.id);
    return res.redirect('/support/' + found.id);
  });

  const casesSql = `SELECT c.id, c.subject, c.status, c.opened_at, o.name AS customer
    FROM cases c JOIN (${CUSTOMERS}) o ON o.id = c.org_id`;
  const anyCase = (raw) => {
    const id = lib.positive(raw);
    return id && db.prepare('SELECT * FROM (' + casesSql + ') WHERE id = ?').get(id);
  };

  route('get', '/staff/support', 'support.read', (req, res) => {
    const list = lib.listing(db, req, {
      sql: casesSql, search: ['subject', 'customer', 'status'],
      sorts: { opened: 'opened_at', customer: 'customer', status: 'status' },
    });
    return view(res, 'staff-support', { list });
  });

  route('get', '/staff/support/:id', 'support.read', (req, res) => {
    const found = anyCase(req.params.id);
    if (!found) return ctx.notFound(res, 'Case not found');
    return view(res, 'case', {
      item: found, thread: thread(found.id), base: '/staff/support/' + found.id, back: '/staff/support',
      canWrite: found.status === 'open' && policy.can(req.session.user.role, 'support.reply'),
    });
  });

  route('post', '/staff/support/:id/reply', 'support.reply', lib.csrf, (req, res) => {
    const found = anyCase(req.params.id);
    const body = text(req.body.body, 1000);
    if (!found || found.status !== 'open') return ctx.notFound(res, 'Case not found');
    if (body) say(req, found.id, body, true);
    return res.redirect('/staff/support/' + found.id);
  });

  route('post', '/staff/support/:id/close', 'support.reply', lib.csrf, (req, res) => {
    const found = anyCase(req.params.id);
    if (!found || found.status !== 'open') return ctx.notFound(res, 'Case not found');
    db.prepare("UPDATE cases SET status = 'closed' WHERE id = ?").run(found.id);
    lib.audit(db, req.session.user, 'closed case', 'case ' + found.id);
    return res.redirect('/staff/support/' + found.id);
  });
};

module.exports.CUSTOMERS = CUSTOMERS;
module.exports.text = text;
