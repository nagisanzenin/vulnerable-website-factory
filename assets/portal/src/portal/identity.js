'use strict';

// Recovery, email verification, password change, multi-factor sign-in, sessions and the mailbox.
const crypto = require('crypto');
const lib = require('./lib');

const SIGNED_IN = 'session.self';

module.exports = function identity({ route, db, ctx, hashPasswordAsync, view, policy, emailReason }) {
  const limited = ctx.rateLimit({ windowMs: 60000, max: 30 });
  const flags = (userId) => db.prepare('SELECT * FROM portal_users WHERE user_id = ?').get(userId);
  const matches = async (userId, password) => {
    const row = db.prepare('SELECT pw_hash, pw_salt FROM users WHERE id = ?').get(userId);
    const candidate = (await hashPasswordAsync(String(password || '').slice(0, 200), row.pw_salt)).pw_hash;
    return crypto.timingSafeEqual(Buffer.from(candidate, 'hex'), Buffer.from(row.pw_hash, 'hex'));
  };
  const setPassword = async (userId, password) => {
    const { pw_hash, pw_salt } = await hashPasswordAsync(password);
    db.prepare('UPDATE users SET pw_hash = ?, pw_salt = ? WHERE id = ?').run(pw_hash, pw_salt, userId);
  };
  // Express does not catch a rejected handler on its own.
  const waits = (handler) => (req, res, next) => { handler(req, res, next).catch(next); };
  const strong = (password) => password.length >= 8 && password.length <= 200;
  // A new session token whenever what proves who is signed in changes.
  const renew = (req, res, then) => {
    const { user, meta } = req.session;
    return req.session.regenerate((err) => {
      if (err) return res.status(500).render('error', { title: 'Something went wrong', code: 500 });
      Object.assign(req.session, { user, meta, mfaPassed: true });
      return then();
    });
  };

  route('get', '/recover', 'public', (req, res) => view(res, 'recover', { sent: false }));

  route('post', '/recover', 'public', limited, lib.csrf, (req, res) => {
    const email = String(req.body.email || '').trim().toLowerCase().slice(0, 120);
    const user = db.prepare('SELECT u.id FROM users u JOIN portal_users p ON p.user_id = u.id WHERE u.email = ? AND p.status = ?')
      .get(email, 'active');
    if (user) {
      const value = lib.issueToken(db, user.id, 'reset', 'password');
      lib.mail(db, user.id, 'Reset your password', 'This link works once, for 30 minutes.', '/recover/' + value);
    }
    return view(res, 'recover', { sent: true }); // the same answer whether or not the account exists
  });

  // The simulated mail a signed-out person can still reach: the reset link that works right now, nothing else.
  // Registered before /recover/:token, which would otherwise take "mail" for a token.
  route('get', '/recover/mail', 'public', (req, res) => {
    const key = lib.cookie(req, 'vwf_recovery');
    const owner = key && db.prepare('SELECT user_id FROM portal_users WHERE mailbox = ?').get(lib.sha256(key));
    const last = owner && db.prepare(
      "SELECT subject, body, link, sent_at FROM mail WHERE user_id = ? AND link LIKE '/recover/%' ORDER BY id DESC LIMIT 1"
    ).get(owner.user_id);
    const live = last && lib.findToken(db, 'reset', last.link.slice('/recover/'.length), owner.user_id);
    return view(res, 'mail', { rows: live ? [last] : [], signedIn: Boolean(req.session.user), recovery: true });
  });

  route('get', '/recover/:token', 'public', (req, res) => {
    const found = lib.findToken(db, 'reset', req.params.token);
    return view(res.status(found ? 200 : 400), 'reset', { valid: Boolean(found), token: req.params.token, error: null });
  });

  route('post', '/recover/:token', 'public', limited, lib.csrf, waits(async (req, res) => {
    const found = lib.findToken(db, 'reset', req.params.token);
    const password = String(req.body.password || '');
    if (!found) return view(res.status(400), 'reset', { valid: false, token: '', error: null });
    if (!strong(password)) {
      return view(res.status(400), 'reset', { valid: true, token: req.params.token, error: 'Use 8 to 200 characters.' });
    }
    lib.useToken(db, found.id); // before waiting, so the link cannot be used twice
    await setPassword(found.user_id, password);
    lib.dropSessions(req.sessionStore, found.user_id);
    return res.redirect('/login');
  }));

  route('get', '/mail', 'public', (req, res) => {
    // The session decides, so access ends at sign-out. The foundation has already held back a half-finished sign-in.
    const user = req.session.user;
    const rows = user && policy.isCustomer(user.role)
      ? db.prepare('SELECT subject, body, link, sent_at FROM mail WHERE user_id = ? ORDER BY id DESC LIMIT 20').all(user.id)
      : [];
    return view(res, 'mail', { rows, signedIn: Boolean(user), recovery: false });
  });

  route('get', '/verify/:token', 'public', (req, res) => {
    const found = lib.findToken(db, 'verify', req.params.token);
    if (found) {
      lib.useToken(db, found.id);
      db.prepare('UPDATE portal_users SET verified = 1 WHERE user_id = ?').run(found.user_id);
    }
    return view(res.status(found ? 200 : 400), 'verified', { ok: Boolean(found) });
  });

  route('post', '/onboarding/verify', 'customer.self', limited, lib.csrf, (req, res) => {
    const id = req.session.user.id;
    const value = lib.issueToken(db, id, 'verify', 'email');
    lib.mail(db, id, 'Confirm your email', 'Open this link to confirm your address.', '/verify/' + value);
    return res.redirect('/mail');
  });

  route('get', '/onboarding', 'customer.self', (req, res) => {
    const state = flags(req.session.user.id);
    return view(res, 'onboarding', {
      verified: Boolean(state.verified), mfa: Boolean(state.mfa_secret),
      emailReason: emailReason || 'Confirms that we can reach you.',
    });
  });

  const security = (req, res, extra = {}, status = 200) => {
    const state = flags(req.session.user.id);
    return view(res.status(status), 'security', {
      enabled: Boolean(state.mfa_secret), pending: state.mfa_pending && lib.open(state.mfa_pending), account: req.session.user.email,
      codes: null, error: null, saved: false, required: !policy.isCustomer(req.session.user.role), ...extra,
    });
  };

  route('get', '/security', SIGNED_IN, (req, res) => security(req, res));

  route('post', '/security/password', SIGNED_IN, limited, lib.csrf, waits(async (req, res) => {
    const next = String(req.body.new_password || '');
    if (!(await matches(req.session.user.id, req.body.current_password)) || !strong(next)) {
      return security(req, res, { error: 'Check your current password, and use 8 to 200 characters for the new one.' }, 400);
    }
    await setPassword(req.session.user.id, next);
    lib.dropSessions(req.sessionStore, req.session.user.id, req.sessionID);
    lib.audit(db, req.session.user, 'changed password', req.session.user.email);
    return security(req, res, { saved: true });
  }));

  route('post', '/security/mfa/start', SIGNED_IN, lib.csrf, (req, res) => {
    db.prepare('UPDATE portal_users SET mfa_pending = ? WHERE user_id = ? AND mfa_secret IS NULL')
      .run(lib.seal(lib.base32(crypto.randomBytes(20))), req.session.user.id);
    return res.redirect('/security');
  });

  route('post', '/security/mfa/confirm', SIGNED_IN, limited, lib.csrf, (req, res) => {
    const state = flags(req.session.user.id);
    const step = state.mfa_pending ? lib.matchTotp(lib.open(state.mfa_pending), req.body.code, 0) : null;
    if (step === null) return security(req, res, { error: 'That code did not match. Try the current one.' }, 400);
    const codes = Array.from({ length: 6 }, () => crypto.randomBytes(10).toString('hex'));
    db.prepare('UPDATE portal_users SET mfa_secret = mfa_pending, mfa_pending = NULL, mfa_step = ? WHERE user_id = ?')
      .run(step, req.session.user.id);
    db.prepare('DELETE FROM recovery_codes WHERE user_id = ?').run(req.session.user.id);
    // The codes are 80 random bits, so a fast hash is enough and checking them does not stall other requests.
    for (const code of codes) {
      db.prepare('INSERT INTO recovery_codes (user_id, hash) VALUES (?, ?)').run(req.session.user.id, lib.sha256(code));
    }
    lib.dropSessions(req.sessionStore, req.session.user.id, req.sessionID);
    lib.audit(db, req.session.user, 'enabled multi-factor sign-in', req.session.user.email);
    return renew(req, res, () => security(req, res, { codes }));
  });

  // Accepts a current authenticator code or an unused recovery code.
  const secondFactor = (userId, code) => lib.guarded(db, 'code:' + userId, () => {
    const state = flags(userId);
    const step = lib.matchTotp(lib.open(state.mfa_secret), code, state.mfa_step);
    if (step !== null) {
      db.prepare('UPDATE portal_users SET mfa_step = ? WHERE user_id = ?').run(step, userId);
      return true;
    }
    const given = String(code || '').trim();
    if (!/^[0-9a-f]{20}$/.test(given)) return false;
    return db.prepare('UPDATE recovery_codes SET used = 1 WHERE user_id = ? AND hash = ? AND used = 0')
      .run(userId, lib.sha256(given)).changes === 1;
  });

  route('post', '/security/mfa/disable', SIGNED_IN, limited, lib.csrf, (req, res) => {
    if (!policy.isCustomer(req.session.user.role)) return ctx.notFound(res, 'Staff keep two-step sign-in');
    const state = flags(req.session.user.id);
    if (!state.mfa_secret || !secondFactor(req.session.user.id, req.body.code)) {
      return security(req, res, { error: 'That code did not match.' }, 400);
    }
    db.prepare('UPDATE portal_users SET mfa_secret = NULL, mfa_step = 0 WHERE user_id = ?').run(req.session.user.id);
    lib.dropSessions(req.sessionStore, req.session.user.id, req.sessionID);
    lib.audit(db, req.session.user, 'disabled multi-factor sign-in', req.session.user.email);
    return renew(req, res, () => res.redirect('/security'));
  });

  route('get', '/sign-in/code', SIGNED_IN, (req, res) => view(res, 'code', { error: null }));

  route('post', '/sign-in/code', SIGNED_IN, limited, lib.csrf, (req, res) => {
    req.session.attempts = (req.session.attempts || 0) + 1;
    if (req.session.attempts > 5) return req.session.destroy(() => res.redirect('/login'));
    const state = flags(req.session.user.id);
    if (!state.mfa_secret || !secondFactor(req.session.user.id, req.body.code)) {
      return view(res.status(401), 'code', { error: 'That code did not match.' });
    }
    return renew(req, res, () => res.redirect(ctx.home));
  });

  const sessionsPage = (req, res, error = null, status = 200) => {
    const current = lib.sha256(req.sessionID).slice(0, 16);
    const sessions = lib.sessionsOf(req.sessionStore, req.session.user.id);
    const history = db.prepare('SELECT at, agent FROM logins WHERE user_id = ? ORDER BY id DESC LIMIT 10')
      .all(req.session.user.id);
    return view(res.status(status), 'sessions', { sessions, history, current, error });
  };
  route('get', '/security/sessions', SIGNED_IN, (req, res) => sessionsPage(req, res));

  route('post', '/security/sessions/:key/revoke', SIGNED_IN, limited, lib.csrf, waits(async (req, res) => {
    if (!(await matches(req.session.user.id, req.body.current_password))) {
      return sessionsPage(req, res, 'Enter your current password to end a session.', 403);
    }
    const found = lib.sessionsOf(req.sessionStore, req.session.user.id).find((s) => s.key === req.params.key);
    if (!found || found.sid === req.sessionID) return ctx.notFound(res, 'Session not found');
    req.sessionStore.sessions.delete(found.sid);
    return res.redirect('/security/sessions');
  }));
};
