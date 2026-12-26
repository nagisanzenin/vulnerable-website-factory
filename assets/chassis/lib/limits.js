'use strict';

// Shared-instance guards: one player must not be able to fill memory or lock others out.
const MAX_ORGS = 5000;
const MAX_ROWS_PER_ORG = 200;
const MAX_TRACKED_KEYS = 10000;

function rateLimit({ windowMs, max }) {
  const hits = new Map();
  return (req, res, next) => {
    const now = Date.now();
    const key = req.ip;
    const entry = hits.get(key);
    if (!entry || now - entry.start > windowMs) {
      if (entry) hits.delete(key);
      if (hits.size >= MAX_TRACKED_KEYS) {
        for (const [k, v] of hits) {
          if (now - v.start > windowMs) hits.delete(k);
        }
        if (hits.size >= MAX_TRACKED_KEYS) {
          hits.delete(hits.keys().next().value);
        }
      }
      hits.set(key, { start: now, count: 1 });
      return next();
    }
    entry.count += 1;
    if (entry.count > max) {
      res.setHeader('Retry-After', Math.max(1, Math.ceil((entry.start + windowMs - now) / 1000)));
      return res.status(429).type('text').send('Too many requests. Try again shortly.');
    }
    return next();
  };
}

module.exports = { MAX_ORGS, MAX_ROWS_PER_ORG, rateLimit };
