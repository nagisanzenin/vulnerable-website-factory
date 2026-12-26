'use strict';

// {{product}} on the chassis runtime (/chassis/lib/server.js), which provides sign-up, sign-in,
// sessions, security headers, static assets, /healthz and error pages. This file supplies the
// product: brand, schema, seed data and routes. Views live in src/views; slots in src/slots.

const RESERVED_ID = 1000;

module.exports = {
  brand: {
    product: '{{product_js}}',
    tagline: '{{tagline_js}}',
    theme: '{{theme}}',
  },
  cookieName: '{{cookie}}',
  home: '/dashboard',
  nav: [{ href: '/dashboard', label: '{{plural_title}}' }],

  schema: `
    CREATE TABLE {{table}} (
      id           INTEGER PRIMARY KEY AUTOINCREMENT,
      org_id       INTEGER NOT NULL REFERENCES orgs(id),
      title        TEXT NOT NULL,
      amount_cents INTEGER NOT NULL DEFAULT 0,
      status       TEXT NOT NULL DEFAULT '{{first_status}}',
      notes        TEXT NOT NULL DEFAULT ''
    );
  `,

  // Runs once at boot to populate initial workspace records.
  seed({ db, flag, createOrg }) {
    const orgId = createOrg(db, '{{internal_org_js}}', { internal: true });
    const insert = db.prepare(`INSERT INTO {{table}} (id, org_id, title, amount_cents, status, notes) VALUES (?, ?, ?, ?, ?, ?)`);
    insert.run(990, orgId, '{{seed_a_title_js}}', {{seed_a_amount}}, '{{last_status}}', '{{seed_a_notes_js}}');
    insert.run(991, orgId, '{{seed_b_title_js}}', {{seed_b_amount}}, '{{last_status}}', '{{seed_b_notes_js}}');
    insert.run(RESERVED_ID, orgId, '{{sensitive_title_js}}', {{sensitive_amount}}, '{{held_status}}',
      '{{sensitive_notes_js}} ' + flag);
    // Customer ids continue after the internal reserved range.
    db.prepare(`UPDATE sqlite_sequence SET seq = 1041 WHERE name = '{{table}}'`).run();
  },

  routes(router, { db, slots, requireAuth, limits, money, notFound }) {
    const NEXT_STATUS = { '{{first_status}}': '{{mid_status}}', '{{mid_status}}': '{{last_status}}' };
    const parseId = (raw) => {
      if (typeof raw !== 'string' || !/^[1-9]\d*$/.test(raw)) return null;
      const id = Number(raw);
      return Number.isSafeInteger(id) ? id : null;
    };

    router.get('/', (req, res) => res.render('landing'));

    router.get('/dashboard', requireAuth, (req, res) => {
      const rows = db.prepare(`SELECT * FROM {{table}} WHERE org_id = ? ORDER BY id DESC`).all(req.session.user.orgId);
      const total = rows.reduce((sum, r) => sum + r.amount_cents, 0);
      res.render('dashboard', { rows, total: money(total) });
    });

    router.post('/{{route}}', requireAuth, (req, res) => {
      if (typeof req.body.title !== 'string' || (req.body.notes !== undefined && typeof req.body.notes !== 'string')) {
        return res.status(400).render('error', { title: 'Request not accepted', code: 400 });
      }
      const title = req.body.title.trim().slice(0, 80);
      const rawAmount = req.body.amount === undefined
        ? '0'
        : (typeof req.body.amount === 'string' || typeof req.body.amount === 'number' ? String(req.body.amount).trim() : '');
      const amount = rawAmount === '' ? NaN : Math.round(Number(rawAmount) * 100);
      const notes = (req.body.notes || '').trim().slice(0, 280);
      if (!title || !Number.isFinite(amount) || amount < 0 || amount > 100000000) {
        return res.status(400).render('error', { title: 'Request not accepted', code: 400 });
      }
      const count = db.prepare(`SELECT COUNT(*) AS n FROM {{table}} WHERE org_id = ?`).get(req.session.user.orgId).n;
      if (count >= limits.MAX_ROWS_PER_ORG) {
        return res.status(429).render('error', { title: 'Too many records', code: 429 });
      }
      db.prepare(`INSERT INTO {{table}} (org_id, title, amount_cents, notes) VALUES (?, ?, ?, ?)`)
        .run(req.session.user.orgId, title, amount, notes);
      return res.redirect('/dashboard');
    });

    router.post('/{{route}}/:id/status', requireAuth, (req, res) => {
      const id = parseId(req.params.id);
      const row = id && db.prepare(`SELECT * FROM {{table}} WHERE id = ? AND org_id = ?`).get(id, req.session.user.orgId);
      if (!row) return notFound(res, '{{noun_title}} not found');
      const next = NEXT_STATUS[row.status];
      if (next) db.prepare(`UPDATE {{table}} SET status = ? WHERE id = ? AND org_id = ?`).run(next, id, req.session.user.orgId);
      return res.redirect('/dashboard');
    });

    router.get('/{{route}}/:id', requireAuth, (req, res) => {
      const id = parseId(req.params.id);
      const row = id ? {{record_read}} : undefined;
      if (!row) return notFound(res, '{{noun_title}} not found');
      return res.render(req.get('HX-Request') ? 'record-panel' : 'record', { row });
    });
  },
};
