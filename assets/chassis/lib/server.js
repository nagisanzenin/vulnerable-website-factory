'use strict';

// Usage: node lib/server.js /lab/src/app.js
// The app module supplies brand, schema, seed, routes and views; this runtime owns the flag,
// sessions, sign-up/sign-in, security headers, static assets, health check and error pages.
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const express = require('express');
const session = require('express-session');
const { openDatabase, hashPassword, createOrg, createUser } = require('./db');
const { BoundedStore } = require('./session-store');
const limits = require('./limits');
const { loadSlots } = require('./slots');

const CHASSIS = path.resolve(__dirname, '..');
const KIT = path.join(CHASSIS, 'kit');
const KIT_THEMES_DIR = path.join(KIT, 'themes');
const THEMES_DIR = fs.existsSync(KIT_THEMES_DIR)
  ? KIT_THEMES_DIR
  : path.join(CHASSIS, '..', 'design-kit', 'css', 'themes');
const THEMES = new Set(fs.readdirSync(THEMES_DIR).map((f) => f.replace(/\.css$/, '')));
const FLAG_SHAPE = /^FLAG\{[A-Za-z0-9_-]{24,}\}$/;
const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

function money(cents, currency = 'USD') {
  return (cents / 100).toLocaleString('en-US', { style: 'currency', currency });
}

function requireAuth(req, res, next) {
  if (!req.session.user) {
    if (req.get('HX-Request') === 'true') {
      res.setHeader('HX-Redirect', '/login');
      return res.status(204).end();
    }
    return res.redirect('/login');
  }
  return next();
}

function sameOriginHost(urlValue, expectedHost) {
  if (!expectedHost) return false;
  let parsed;
  try {
    parsed = new URL(urlValue);
  } catch (_) {
    return false;
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
  return parsed.host.toLowerCase() === expectedHost.toLowerCase();
}

function takeFlag() {
  // The flag exists only in the runtime environment: never in the image, source, or logs.
  // Without LAB_FLAG a random one is minted, so there is never a guessable default.
  const rawFd = process.env.LAB_FLAG_FD;
  const envFlag = process.env.LAB_FLAG;
  delete process.env.LAB_FLAG_FD;
  delete process.env.LAB_FLAG;

  let flag;
  if (rawFd !== undefined && rawFd !== '') {
    const fd = Number.parseInt(rawFd, 10);
    if (!/^[1-9]\d*$/.test(rawFd) || !Number.isSafeInteger(fd) || fd < 3) {
      console.error('LAB_FLAG_FD must be an integer >= 3; refusing to start.');
      process.exit(1);
    }
    try {
      flag = fs.readFileSync(fd, 'utf8');
    } finally {
      try { fs.closeSync(fd); } catch (_) { /* ignore */ }
    }
  } else {
    flag = envFlag;
  }

  if (!flag) {
    flag = `FLAG{${crypto.randomBytes(24).toString('base64url')}}`;
    console.warn('LAB_FLAG not set; minted a random flag for this run.');
  } else if (!FLAG_SHAPE.test(flag)) {
    console.error('LAB_FLAG must match FLAG{[A-Za-z0-9_-]{24,}}; refusing to start.');
    process.exit(1);
  }
  console.log(`flag sha256 prefix: ${crypto.createHash('sha256').update(flag).digest('hex').slice(0, 12)}`);
  return flag;
}

function createApp(lab, labDir) {
  const brand = {
    product: 'Workspace', tagline: '', theme: 'saas', footer: '', ...lab.brand,
  };
  if (!THEMES.has(brand.theme)) throw new Error(`unknown theme ${JSON.stringify(brand.theme)} (have: ${[...THEMES].join(', ')})`);
  brand.mark = brand.mark || brand.product.charAt(0).toUpperCase();
  brand.year = new Date().getFullYear();
  const nav = Array.isArray(lab.nav) ? lab.nav : [];
  const home = lab.home || '/dashboard';
  const registration = lab.registration !== false;
  const cookieName = lab.cookieName || 'app.sid';
  const csrfExempt = new Set(
    Array.isArray(lab.csrfExemptPaths) || lab.csrfExemptPaths instanceof Set ? lab.csrfExemptPaths : [],
  );
  const publicDir = path.join(labDir, '..', 'public');
  const hasLabStyles = fs.existsSync(path.join(publicDir, 'styles.css'));

  const db = openDatabase(lab.schema);
  let flag = takeFlag();
  if (typeof lab.seed === 'function') lab.seed({ db, flag, createOrg, createUser, hashPassword });
  flag = null;

  const slots = loadSlots(path.join(labDir, 'slots'));
  const app = express();
  app.disable('x-powered-by');
  if (process.env.TRUST_PROXY === '1') app.set('trust proxy', 'loopback, uniquelocal');
  app.set('view engine', 'ejs');
  app.set('views', [path.join(labDir, 'views'), path.join(CHASSIS, 'views')]);
  app.locals.brand = brand;
  app.locals.nav = nav;
  app.locals.home = home;
  app.locals.registration = registration;
  app.locals.hasLabStyles = hasLabStyles;
  app.locals.money = money;

  app.use((req, res, next) => {
    res.setHeader('Content-Security-Policy',
      "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'");
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'same-origin');
    res.locals.user = null;
    next();
  });
  if (fs.existsSync(publicDir)) app.use(express.static(publicDir, { index: false }));
  app.use('/kit', express.static(KIT, { index: false }));
  if (!fs.existsSync(KIT_THEMES_DIR)) {
    const designKitCss = path.join(CHASSIS, '..', 'design-kit', 'css');
    if (fs.existsSync(designKitCss)) app.use('/kit', express.static(designKitCss, { index: false }));
  }
  const faviconPath = fs.existsSync(path.join(KIT, 'favicon.svg'))
    ? path.join(KIT, 'favicon.svg')
    : path.join(CHASSIS, '..', 'design-kit', 'icons', 'favicon.svg');
  app.get('/favicon.svg', (req, res) => res.sendFile(faviconPath));
  app.get('/vendor/htmx.min.js', (req, res) => res.sendFile(require.resolve('htmx.org/dist/htmx.min.js')));

  app.use((req, res, next) => {
    res.setHeader('Cache-Control', 'private, no-store');
    next();
  });
  app.use(express.urlencoded({ extended: false, limit: '16kb' }));
  app.use(express.json({ limit: '16kb' }));
  app.use(session({
    name: cookieName,
    secret: crypto.randomBytes(32).toString('hex'),
    resave: false,
    saveUninitialized: false,
    store: new BoundedStore(),
    cookie: { httpOnly: true, sameSite: 'lax', secure: process.env.COOKIE_SECURE === '1', maxAge: 8 * 60 * 60 * 1000 },
  }));
  app.use((req, res, next) => {
    res.locals.user = req.session.user || null;
    next();
  });
  app.use((req, res, next) => {
    if (!UNSAFE_METHODS.has(req.method) || csrfExempt.has(req.path)) return next();
    const fetchSite = req.get('sec-fetch-site');
    if (fetchSite !== undefined) {
      const normalized = fetchSite.trim().toLowerCase();
      if (normalized !== 'same-origin' && normalized !== 'none') {
        return res.status(403).render('error', { title: 'Request not accepted', code: 403 });
      }
    }
    const host = req.get('host');
    const origin = req.get('origin');
    if (origin !== undefined) {
      if (!sameOriginHost(origin, host)) {
        return res.status(403).render('error', { title: 'Request not accepted', code: 403 });
      }
      return next();
    }
    const referer = req.get('referer');
    if (referer !== undefined && !sameOriginHost(referer, host)) {
      return res.status(403).render('error', { title: 'Request not accepted', code: 403 });
    }
    return next();
  });

  app.get('/healthz', (req, res) => res.type('text').send('ok'));
  app.use(require('./auth')({ db, registration, home, cookieName }));

  const router = express.Router();
  const notFound = (res, title = 'Page not found') => res.status(404).render('error', { title, code: 404 });
  if (typeof lab.routes === 'function') {
    lab.routes(router, { db, slots, requireAuth, rateLimit: limits.rateLimit, limits, money, notFound, createOrg, createUser });
  }
  if (!router.stack.some((layer) => layer.route && layer.route.path === '/')) {
    router.get('/', (req, res) => res.render('landing'));
  }
  app.use(router);

  app.use((req, res) => notFound(res));
  // Generic error page: never echo the stack, the error message, or any environment value.
  app.use((err, req, res, next) => {
    if (res.headersSent) return next(err);
    let status = 500;
    if (err && err.name === 'MulterError') {
      status = err.code === 'LIMIT_FILE_SIZE' ? 413 : 400;
    } else {
      const rawStatus = err && (err.status || err.statusCode);
      if (Number.isInteger(rawStatus) && rawStatus >= 400 && rawStatus < 500) {
        status = rawStatus;
      }
    }
    if (status === 500) console.error('request failed:', err && err.name);
    const title = status === 413 ? 'That request was too large' : status === 500 ? 'Something went wrong' : 'Request not accepted';
    return res.status(status).render('error', { title, code: status });
  });
  return { app, db };
}

if (require.main === module) {
  const appFile = path.resolve(process.argv[2] || process.env.LAB_APP || '/lab/src/app.js');
  const lab = require(appFile);
  const { app } = createApp(lab, path.dirname(appFile));
  const port = Number(process.env.APP_PORT || 3000);
  app.listen(port, '0.0.0.0', () => console.log(`${(lab.brand && lab.brand.product) || 'app'} listening on :${port}`));
}

module.exports = { createApp, money, requireAuth };
