'use strict';

// User administration and the audit log.
const lib = require('./lib');

module.exports = function admin({ route, db, ctx, view, policy }) {
  const usersSql = `SELECT u.id, u.name, u.email, u.role, p.status, CASE WHEN p.mfa_secret IS NULL THEN 0 ELSE 1 END AS mfa,
      o.name AS organisation
    FROM users u JOIN portal_users p ON p.user_id = u.id JOIN orgs o ON o.id = u.org_id WHERE o.internal = 0`;
  const userOf = (raw) => {
    const id = lib.positive(raw);
    return id && db.prepare('SELECT * FROM (' + usersSql + ') WHERE id = ?').get(id);
  };

  route('get', '/admin/users', 'users.manage', (req, res) => {
    const list = lib.listing(db, req, {
      sql: usersSql, search: ['name', 'email', 'organisation', 'role'],
      sorts: { email: 'email', role: 'role', status: 'status', organisation: 'organisation' },
    });
    return view(res, 'users', { list, me: req.session.user.id, staffRoles: policy.staffRoles() });
  });

  const manage = (action) => (req, res) => {
    const found = userOf(req.params.id);
    if (!found || found.id === req.session.user.id) return ctx.notFound(res, 'User not found');
    if (action === 'suspend' || action === 'reactivate') {
      db.prepare('UPDATE portal_users SET status = ? WHERE user_id = ?')
        .run(action === 'suspend' ? 'suspended' : 'active', found.id);
      if (action === 'suspend') lib.dropSessions(req.sessionStore, found.id);
    } else if (action === 'role') {
      // Only staff accounts change role; a customer can never be made staff here.
      if (!policy.isStaff(found.role) || !policy.isStaff(req.body.role)) return ctx.notFound(res, 'User not found');
      db.prepare('UPDATE users SET role = ? WHERE id = ?').run(req.body.role, found.id);
    } else {
      if (!policy.isCustomer(found.role)) return ctx.notFound(res, 'Staff keep two-step sign-in');
      db.prepare('UPDATE portal_users SET mfa_secret = NULL, mfa_pending = NULL, mfa_step = 0 WHERE user_id = ?').run(found.id);
      lib.dropSessions(req.sessionStore, found.id);
    }
    lib.audit(db, req.session.user, action + ' user', found.email);
    return res.redirect('/admin/users');
  };
  for (const action of ['suspend', 'reactivate', 'role', 'reset-mfa']) {
    route('post', '/admin/users/:id/' + action, 'users.manage', lib.csrf, manage(action));
  }

  route('get', '/admin/audit', 'audit.read', (req, res) => {
    const list = lib.listing(db, req, {
      sql: 'SELECT id, at, actor, role, action, target FROM audit', search: ['actor', 'action', 'target'],
      sorts: { when: 'id', actor: 'actor', action: 'action' }, size: 20,
    });
    return view(res, 'audit', { list });
  });
};
