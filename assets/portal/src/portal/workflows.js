'use strict';

// Banking customer workflows: large-transfer approval, payee verification and account freezes.
const crypto = require('crypto');
const lib = require('./lib');

const APPROVAL_CENTS = 1000000; // $10,000 and above needs an operations officer

module.exports = function workflows({ router, route, db, ctx, view }) {
  const org = (req) => req.session.user.orgId;
  const frozen = (orgId) => db.prepare('SELECT reason FROM frozen WHERE org_id = ?').get(orgId);
  const refuse = (res, title) => res.status(409).render('error', { title, code: 409 });
  const limited = ctx.rateLimit({ windowMs: 60000, max: 30 });

  // These sit in front of the application's own payment routes and pass through when allowed.
  router.post(['/transfers', '/transfers/:id/confirm', '/facilities/:id/draw'], ctx.requireAuth, (req, res, next) => {
    if (frozen(org(req))) return refuse(res, 'Payments are frozen on this workspace. Open a support case.');
    return next();
  });

  router.post('/transfers/:id/confirm', ctx.requireAuth, (req, res, next) => {
    const id = lib.positive(req.params.id);
    const transfer = id && db.prepare("SELECT * FROM transfers WHERE id = ? AND org_id = ? AND status = 'pending'")
      .get(id, org(req));
    if (!transfer || transfer.amount_cents < APPROVAL_CENTS) return next();
    const state = db.prepare('SELECT verified FROM portal_users WHERE user_id = ?').get(req.session.user.id);
    if (!state.verified) return refuse(res, 'Confirm your email before sending a large transfer. See Getting started.');
    if (!db.prepare('SELECT 1 FROM verified_payees WHERE payee_id = ?').get(transfer.payee_id)) {
      return refuse(res, 'Verify this payee before sending a large transfer. See Payee verification.');
    }
    db.prepare("UPDATE transfers SET status = 'awaiting approval' WHERE id = ? AND org_id = ?").run(id, org(req));
    lib.audit(db, req.session.user, 'requested approval', 'transfer ' + id);
    return res.redirect('/transfers');
  });

  const payeeOf = (req) => {
    const id = lib.positive(req.params.id);
    return id && db.prepare('SELECT * FROM payees WHERE id = ? AND org_id = ?').get(id, org(req));
  };

  route('get', '/verification', 'customer.self', (req, res) => {
    const list = lib.listing(db, req, {
      sql: `SELECT p.id, p.name, p.bank, CASE WHEN v.payee_id IS NULL THEN 0 ELSE 1 END AS verified
            FROM payees p LEFT JOIN verified_payees v ON v.payee_id = p.id WHERE p.org_id = ?`,
      params: [org(req)], search: ['name'], sorts: { name: 'name', verified: 'verified' },
    });
    return view(res, 'verification', { list });
  });

  route('post', '/verification/:id/code', 'customer.self', limited, lib.csrf, (req, res) => {
    const payee = payeeOf(req);
    if (!payee) return ctx.notFound(res, 'Payee not found');
    const code = String(crypto.randomInt(0, 1000000)).padStart(6, '0');
    lib.issueToken(db, req.session.user.id, 'payee', String(payee.id), code, 10);
    lib.mail(db, req.session.user.id, 'Verify ' + payee.name, 'Your payee code is ' + code + '. It lasts 10 minutes.');
    req.session.tries = 0;
    return res.redirect('/verification/' + payee.id);
  });

  route('get', '/verification/:id', 'customer.self', (req, res) => {
    const payee = payeeOf(req);
    if (!payee) return ctx.notFound(res, 'Payee not found');
    return view(res, 'verify-payee', { payee, error: null });
  });

  route('post', '/verification/:id', 'customer.self', limited, lib.csrf, (req, res) => {
    const payee = payeeOf(req);
    if (!payee) return ctx.notFound(res, 'Payee not found');
    req.session.tries = (req.session.tries || 0) + 1;
    const found = req.session.tries <= 5 && lib.guarded(db, 'payee:' + req.session.user.id, () => lib.findToken(
      db, 'payee', String(req.body.code || '').trim(), req.session.user.id, String(payee.id)));
    if (!found) {
      return view(res.status(400), 'verify-payee', { payee, error: 'That code did not match. Request a new one if needed.' });
    }
    lib.useToken(db, found.id);
    db.prepare('INSERT OR IGNORE INTO verified_payees (payee_id) VALUES (?)').run(payee.id);
    lib.audit(db, req.session.user, 'verified payee', payee.name);
    return res.redirect('/verification');
  });
};

module.exports.APPROVAL_CENTS = APPROVAL_CENTS;
