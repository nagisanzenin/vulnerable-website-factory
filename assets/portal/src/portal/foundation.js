'use strict';

// Wraps a generated application with accounts, roles, support, administration and an audit log. The
// application's own routes and views are unchanged. What differs between industries is passed in:
//   { organisation, roles, permissions?, staffAccounts, nav?, schema?, seed?, onCustomer?,
//     supportNotice?, emailReason?, routes? }
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const schema = require('./schema');
const lib = require('./lib');
const { createPolicy } = require('./roles');
const identity = require('./identity');
const support = require('./support');
const admin = require('./admin');

const VIEWS = path.join(__dirname, 'views');

// Navigation for a configuration that does not lay out its own: only pages the role may open.
function defaultNav(policy, role, app) {
  if (policy.isCustomer(role)) {
    const own = (app.nav || []).map((item) => [item.href, item.label]);
    const workspace = ['Workspace', [['/support', 'Support'], ['/onboarding', 'Getting started']]];
    return own.length ? [['Application', own], workspace] : [workspace];
  }
  const groups = [];
  const administration = [['users.manage', '/admin/users', 'Users'], ['audit.read', '/admin/audit', 'Audit log']]
    .filter(([permission]) => policy.can(role, permission)).map(([, href, label]) => [href, label]);
  if (administration.length) groups.push(['Administration', administration]);
  if (policy.can(role, 'support.read')) groups.push(['Operations', [['/staff/support', 'Support cases']]]);
  return groups;
}

function foundation(pack) {
  const policy = createPolicy(pack.roles, pack.permissions);
  return function portal(app) {
    let db;
    let hashPassword;
    let hashPasswordAsync;
    const nav = new Map(pack.roles.map((role) => [role.name, (pack.nav && pack.nav[role.name]) || defaultNav(policy, role.name, app)]));
    const homeOf = (role) => (((nav.get(role) || [])[0] || [null, []])[1][0] || ['/staff'])[0];

    const seed = (tools) => {
      ({ db, hashPassword } = tools);
      // The lab's server passes only the blocking form, which is fine while seeding but not while serving.
      hashPasswordAsync = tools.hashPasswordAsync || require('/chassis/lib/db').hashPasswordAsync;
      if (app.seed) app.seed(tools);
      // boot.sh passes the staff secrets on a file descriptor, so they do not stay in the process environment.
      const fd = Number(process.env.LAB_STAFF_FD);
      delete process.env.LAB_STAFF_FD;
      let given = [process.env.LAB_STAFF_PASSWORD, process.env.LAB_STAFF_TOTP_SECRET];
      if (fd >= 3) {
        given = fs.readFileSync(fd, 'utf8').split('\n');
        fs.closeSync(fd);
      }
      // Staff sign-in works only when the operator supplies a password at start; otherwise it is random.
      const password = given[0] || undefined;
      delete process.env.LAB_STAFF_PASSWORD;
      // Staff always have a second factor; its key is supplied the same way, or is unknown.
      const totpKey = given[1] || lib.base32(crypto.randomBytes(20));
      delete process.env.LAB_STAFF_TOTP_SECRET;
      const orgId = tools.createOrg(db, pack.organisation);
      for (const { email, name, role } of pack.staffAccounts) {
        if (!policy.isStaff(role)) throw new Error('access policy: seeded account ' + email + ' needs a staff role');
        const id = tools.createUser(db, { orgId, email, name, role, password });
        db.prepare('INSERT INTO portal_users (user_id, verified, mfa_secret) VALUES (?, 1, ?)').run(id, lib.seal(totpKey));
      }
      if (pack.seed) pack.seed(tools);
    };

    const routes = (router, tools) => {
      const table = []; // every portal route with the roles allowed to use it
      const ctx = { ...tools, policy, home: app.home || '/dashboard' };
      const view = (res, name, data) => res.render(path.join(VIEWS, name), data);
      const shell = (path_, role) => ({
        nav: nav.get(role) || [], role, roleLabel: policy.label(role), path: path_,
        can: (permission) => policy.can(role, permission),
      });

      // Runs before every application and portal route.
      router.use((req, res, next) => {
        res.locals.csrf = () => lib.csrfToken(req);
        res.locals.portal = shell(req.path, '');
        const user = req.session.user;
        if (!user) return next();
        let state = db.prepare('SELECT u.role, p.* FROM users u LEFT JOIN portal_users p ON p.user_id = u.id WHERE u.id = ?')
          .get(user.id);
        if (state && state.user_id === null) { // a self-registered customer, seen for the first time
          // Outlives sign-out, so it opens nothing but this account's live reset link, and only under /recover.
          // Issued here alone: someone who later learns the password cannot obtain it by signing in.
          const key = lib.token();
          db.prepare('INSERT INTO portal_users (user_id, mailbox) VALUES (?, ?)').run(user.id, lib.sha256(key));
          res.cookie('vwf_recovery', key, {
            path: '/recover', httpOnly: true, sameSite: 'lax', secure: process.env.COOKIE_SECURE === '1',
            maxAge: 8 * 60 * 60 * 1000,
          });
          const value = lib.issueToken(db, user.id, 'verify', 'email');
          lib.mail(db, user.id, 'Confirm your email', 'Open this link to confirm your address.', '/verify/' + value);
          state = { ...state, user_id: user.id, status: 'active', mfa_secret: null };
        }
        if (!state || state.status !== 'active') return req.session.destroy(() => res.redirect('/login'));
        user.role = state.role;
        if (!req.session.meta) {
          const agent = String(req.get('user-agent') || 'unknown').slice(0, 80);
          req.session.meta = { since: lib.stamp(), agent };
          db.prepare('INSERT INTO logins (user_id, at, agent) VALUES (?, ?, ?)').run(user.id, lib.stamp(), agent);
        }
        const signingIn = state.mfa_secret && !req.session.mfaPassed;
        if (signingIn && req.path !== '/sign-in/code') return res.redirect('/sign-in/code');
        if (!signingIn) res.locals.portal = shell(req.path, state.role);
        if (!policy.isCustomer(state.role)) {
          if (req.method === 'GET' && ['/overview', '/dashboard', ctx.home].includes(req.path)) {
            return res.redirect(homeOf(state.role));
          }
          // Staff reach portal pages only: never the customer application or its challenge routes.
          const known = table.some((entry) => entry.method === req.method.toLowerCase() && entry.match.test(req.path));
          if (!known && req.path !== '/') return tools.notFound(res);
        } else if (req.method === 'GET' && pack.onCustomer) {
          res.on('finish', () => pack.onCustomer(db, user.orgId));
          pack.onCustomer(db, user.orgId);
        }
        return next();
      });

      const route = (method, url, permission, ...handlers) => {
        const roles = permission === 'public' ? permission : policy.rolesWith(permission);
        table.push({ method, url, permission, roles, match: new RegExp('^' + url.replace(/:[a-z]+/g, '[^/]+') + '$') });
        const guard = (req, res, next) => {
          if (roles === 'public') return next();
          if (!req.session.user) return res.redirect('/login');
          if (!roles.includes(req.session.user.role)) return tools.notFound(res);
          return next();
        };
        router[method](url, guard, ...handlers);
      };

      const shared = { router, route, db, ctx, view, policy };
      // Industry routes come first: some guard the application's own write paths.
      if (pack.routes) pack.routes(shared);
      support({ ...shared, notice: pack.supportNotice });
      identity({ ...shared, hashPasswordAsync, emailReason: pack.emailReason });
      admin(shared);
      app.routes(router, tools);
    };

    return { ...app, schema: (app.schema || '') + schema + (pack.schema || ''), seed, routes };
  };
}

// An industry described as data: the shared pages with no business logic of its own.
foundation.configured = (config) => foundation({
  organisation: config.organisation, roles: config.roles, staffAccounts: config.staff || [],
});

module.exports = foundation;
