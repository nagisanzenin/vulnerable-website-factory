'use strict';

const crypto = require('crypto');
const express = require('express');
const { hashPasswordAsync } = require('./db');
const { MAX_ORGS, rateLimit } = require('./limits');

const DUMMY_SALT = crypto.randomBytes(16).toString('hex');
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const REGISTER_REJECTED = 'We could not create a workspace with those details. Check your input or try signing in.';

module.exports = function authRoutes({ db, registration, home, cookieName = 'app.sid' }) {
  const router = express.Router();
  router.post(['/register', '/login'], rateLimit({ windowMs: 60000, max: 40 }));

  const signIn = (req, res, user) => req.session.regenerate((err) => {
    if (err) return res.status(500).render('error', { title: 'Something went wrong', code: 500 });
    req.session.user = user;
    return res.redirect(home);
  });

  if (registration) {
    router.get('/register', (req, res) => res.render('register', { error: null }));
    router.post('/register', async (req, res, next) => {
      try {
        const body = req.body && typeof req.body === 'object' && !Array.isArray(req.body) ? req.body : {};
        if (
          typeof body.email !== 'string'
          || typeof body.company !== 'string'
          || typeof body.password !== 'string'
          || (body.name !== undefined && typeof body.name !== 'string')
        ) {
          return res.status(400).render('register', { error: REGISTER_REJECTED });
        }
        const email = body.email.trim().toLowerCase();
        const company = body.company.trim().slice(0, 80);
        const name = (body.name || '').trim().slice(0, 80);
        const password = body.password;
        if (!email || email.length > 120 || !EMAIL_RE.test(email) || !company || password.length < 8 || password.length > 200) {
          return res.status(400).render('register', { error: REGISTER_REJECTED });
        }
        if (db.prepare('SELECT 1 FROM users WHERE email = ?').get(email)) {
          await hashPasswordAsync(password, DUMMY_SALT);
          return res.status(400).render('register', { error: REGISTER_REJECTED });
        }
        if (db.prepare('SELECT COUNT(*) AS n FROM orgs').get().n >= MAX_ORGS) {
          return res.status(503).render('register', { error: 'Sign-ups are paused right now. Please try again later.' });
        }
        // Self-registration always creates a brand-new org owned by the new user.
        const { pw_hash, pw_salt } = await hashPasswordAsync(password);
        const createAccount = db.transaction(() => {
          if (db.prepare('SELECT COUNT(*) AS n FROM orgs').get().n >= MAX_ORGS) return null;
          const orgId = db.prepare('INSERT INTO orgs (name) VALUES (?)').run(company).lastInsertRowid;
          const id = db.prepare("INSERT INTO users (org_id, email, name, role, pw_hash, pw_salt) VALUES (?, ?, ?, 'owner', ?, ?)")
            .run(orgId, email, name, pw_hash, pw_salt).lastInsertRowid;
          return { id, orgId };
        });
        let created;
        try {
          created = createAccount();
        } catch (err) {
          if (err && err.code === 'SQLITE_CONSTRAINT_UNIQUE') {
            return res.status(400).render('register', { error: REGISTER_REJECTED });
          }
          throw err;
        }
        if (!created) {
          return res.status(503).render('register', { error: 'Sign-ups are paused right now. Please try again later.' });
        }
        return signIn(req, res, { id: created.id, orgId: created.orgId, email, name, company, role: 'owner' });
      } catch (err) {
        return next(err);
      }
    });
  }

  router.get('/login', (req, res) => res.render('login', { error: null }));
  router.post('/login', async (req, res, next) => {
    try {
      const body = req.body && typeof req.body === 'object' && !Array.isArray(req.body) ? req.body : {};
      if (typeof body.email !== 'string' || typeof body.password !== 'string') {
        return res.status(400).render('login', { error: 'Email or password is incorrect.' });
      }
      const email = body.email.trim().toLowerCase().slice(0, 120);
      const password = body.password;
      const row = db.prepare(
        'SELECT u.id, u.org_id, u.email, u.name, u.role, u.pw_hash, u.pw_salt, o.name AS company FROM users u JOIN orgs o ON o.id = u.org_id WHERE u.email = ?'
      ).get(email);
      // Hash even for unknown emails so response time does not reveal which accounts exist.
      const candidate = (await hashPasswordAsync(password.slice(0, 200), row ? row.pw_salt : DUMMY_SALT)).pw_hash;
      let ok = false;
      if (row && password.length <= 200 && typeof row.pw_hash === 'string') {
        const a = Buffer.from(candidate, 'hex');
        const b = Buffer.from(row.pw_hash, 'hex');
        ok = a.length === b.length && a.length > 0 && crypto.timingSafeEqual(a, b);
      }
      if (!ok) return res.status(401).render('login', { error: 'Email or password is incorrect.' });
      return signIn(req, res, { id: row.id, orgId: row.org_id, email: row.email, name: row.name, company: row.company, role: row.role });
    } catch (err) {
      return next(err);
    }
  });

  router.post('/logout', (req, res) => req.session.destroy(() => {
    res.clearCookie(cookieName, {
      httpOnly: true,
      sameSite: 'lax',
      secure: process.env.COOKIE_SECURE === '1',
      path: '/',
    });
    return res.redirect('/');
  }));
  return router;
};
