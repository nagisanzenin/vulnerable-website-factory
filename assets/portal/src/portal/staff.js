'use strict';

// Banking staff pages: the approval queue and customer accounts. Every query goes through CUSTOMERS,
// which never includes an internal organisation, and no staff page reads statements.
const lib = require('./lib');
const { CUSTOMERS, text } = require('./support');

module.exports = function staff({ route, db, ctx, view, barChart }) {
  const customer = (raw) => {
    const id = lib.positive(raw);
    return id && db.prepare('SELECT * FROM (' + CUSTOMERS + ') WHERE id = ?').get(id);
  };
  const queueSql = `SELECT t.id, t.org_id, t.amount_cents, t.created_at, o.name AS customer, p.name AS payee
    FROM transfers t JOIN (${CUSTOMERS}) o ON o.id = t.org_id JOIN payees p ON p.id = t.payee_id
    WHERE t.status = 'awaiting approval'`;
  const count = (sql) => db.prepare('SELECT COUNT(*) AS n FROM (' + sql + ')').get().n;

  route('get', '/staff', 'queue.read', (req, res) => {
    const list = lib.listing(db, req, {
      sql: queueSql, search: ['customer', 'payee'],
      sorts: { created: 'created_at', customer: 'customer', amount: 'amount_cents' },
    });
    const caseCounts = db.prepare(
      `SELECT c.status AS label, COUNT(*) AS value FROM cases c JOIN (${CUSTOMERS}) o ON o.id = c.org_id GROUP BY c.status`
    ).all();
    return view(res, 'staff-home', {
      list,
      stats: [
        ['Awaiting approval', count(queueSql)],
        ['Open support cases', count(`SELECT c.id FROM cases c JOIN (${CUSTOMERS}) o ON o.id = c.org_id WHERE c.status = 'open'`)],
        ['Customers', count(CUSTOMERS)],
        ['Frozen workspaces', count(`SELECT f.org_id FROM frozen f JOIN (${CUSTOMERS}) o ON o.id = f.org_id`)],
      ],
      chart: barChart('Support cases by status', 'Status', caseCounts, (value) => String(value)),
    });
  });

  const decide = (decision) => (req, res) => {
    const id = lib.positive(req.params.id);
    const transfer = id && db.prepare('SELECT * FROM (' + queueSql + ') WHERE id = ?').get(id);
    if (!transfer) return ctx.notFound(res, 'Transfer not found');
    const full = db.prepare('SELECT * FROM transfers WHERE id = ?').get(id);
    if (decision === 'reject') {
      db.prepare("UPDATE transfers SET status = 'rejected' WHERE id = ?").run(id);
    } else {
      const account = db.prepare('SELECT * FROM accounts WHERE id = ? AND org_id = ?').get(full.account_id, full.org_id);
      if (!account || account.balance_cents < full.amount_cents
          || db.prepare('SELECT 1 FROM frozen WHERE org_id = ?').get(full.org_id)) {
        return res.status(409).render('error', { title: 'This transfer cannot be approved now.', code: 409 });
      }
      db.prepare('UPDATE accounts SET balance_cents = balance_cents - ? WHERE id = ?').run(full.amount_cents, account.id);
      db.prepare('INSERT INTO ledger (org_id, account_id, booked_on, description, amount_cents) VALUES (?, ?, ?, ?, ?)')
        .run(full.org_id, account.id, lib.stamp().slice(0, 10), 'Transfer to ' + transfer.payee, -full.amount_cents);
      db.prepare("UPDATE transfers SET status = 'settled' WHERE id = ?").run(id);
    }
    db.prepare('INSERT INTO activity (org_id, happened_at, actor, summary, unread) VALUES (?, ?, ?, ?, 1)').run(
      full.org_id, lib.stamp(), 'Operations', (decision === 'reject' ? 'Rejected' : 'Approved') + ' a transfer to ' + transfer.payee);
    lib.audit(db, req.session.user, decision + 'd transfer', 'transfer ' + id + ' · ' + transfer.customer);
    return res.redirect('/staff');
  };
  route('post', '/staff/transfers/:id/approve', 'transfers.decide', lib.csrf, decide('approve'));
  route('post', '/staff/transfers/:id/reject', 'transfers.decide', lib.csrf, decide('reject'));

  route('get', '/staff/customers', 'customers.read', (req, res) => {
    const list = lib.listing(db, req, {
      sql: `SELECT o.id, o.name, COALESCE(SUM(a.balance_cents), 0) AS balance, COUNT(a.id) AS accounts,
              EXISTS(SELECT 1 FROM frozen f WHERE f.org_id = o.id) AS frozen
            FROM (${CUSTOMERS}) o LEFT JOIN accounts a ON a.org_id = o.id GROUP BY o.id`,
      search: ['name'], sorts: { name: 'name', balance: 'balance', accounts: 'accounts' },
    });
    return view(res, 'customers', { list });
  });

  route('get', '/staff/customers/:id', 'customers.read', (req, res) => {
    const found = customer(req.params.id);
    if (!found) return ctx.notFound(res, 'Customer not found');
    return view(res, 'customer', {
      customer: found,
      frozen: db.prepare('SELECT reason, at FROM frozen WHERE org_id = ?').get(found.id),
      accounts: db.prepare('SELECT name, kind, balance_cents FROM accounts WHERE org_id = ? ORDER BY name').all(found.id),
      transfers: db.prepare(
        `SELECT t.created_at, t.status, t.amount_cents, p.name AS payee FROM transfers t
         JOIN payees p ON p.id = t.payee_id WHERE t.org_id = ? ORDER BY t.id DESC LIMIT 10`
      ).all(found.id),
      cases: db.prepare('SELECT id, subject, status FROM cases WHERE org_id = ? ORDER BY id DESC LIMIT 10').all(found.id),
    });
  });

  route('post', '/staff/customers/:id/freeze', 'customers.freeze', lib.csrf, (req, res) => {
    const found = customer(req.params.id);
    const reason = text(req.body.reason, 120);
    if (!found) return ctx.notFound(res, 'Customer not found');
    if (reason) {
      db.prepare('INSERT OR REPLACE INTO frozen (org_id, reason, at) VALUES (?, ?, ?)').run(found.id, reason, lib.stamp());
      lib.audit(db, req.session.user, 'froze payments', found.name);
    }
    return res.redirect('/staff/customers/' + found.id);
  });

  route('post', '/staff/customers/:id/release', 'customers.freeze', lib.csrf, (req, res) => {
    const found = customer(req.params.id);
    if (!found) return ctx.notFound(res, 'Customer not found');
    db.prepare('DELETE FROM frozen WHERE org_id = ?').run(found.id);
    lib.audit(db, req.session.user, 'released payments', found.name);
    return res.redirect('/staff/customers/' + found.id);
  });
};
