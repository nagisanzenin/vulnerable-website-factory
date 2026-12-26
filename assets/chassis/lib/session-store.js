'use strict';

const { Store } = require('express-session');

// Bounded in-memory store: expired sessions are dropped and the least-recently-used are evicted
// at the cap, so a shared instance cannot be exhausted by session churn.
class BoundedStore extends Store {
  constructor({ max = 20000, ttlMs = 8 * 60 * 60 * 1000 } = {}) {
    super();
    this.max = max;
    this.ttlMs = ttlMs;
    this.sessions = new Map();
  }

  _expiresAt(session, now) {
    const maxExpires = now + this.ttlMs;
    const cookie = session && session.cookie;
    if (cookie) {
      if (cookie.expires) {
        const ts = new Date(cookie.expires).getTime();
        if (Number.isFinite(ts)) return Math.min(ts, maxExpires);
      }
      if (typeof cookie.maxAge === 'number' && Number.isFinite(cookie.maxAge)) {
        return Math.min(now + cookie.maxAge, maxExpires);
      }
    }
    return maxExpires;
  }

  get(sid, cb) {
    const entry = this.sessions.get(sid);
    if (!entry || entry.expires <= Date.now()) {
      this.sessions.delete(sid);
      return cb(null, null);
    }
    this.sessions.delete(sid);
    this.sessions.set(sid, entry);
    return cb(null, JSON.parse(entry.data));
  }

  set(sid, session, cb) {
    const now = Date.now();
    this.sessions.delete(sid);
    if (this.sessions.size >= this.max) {
      for (const [k, v] of this.sessions) {
        if (v.expires <= now) this.sessions.delete(k);
      }
      if (this.sessions.size >= this.max) {
        this.sessions.delete(this.sessions.keys().next().value);
      }
    }
    this.sessions.set(sid, { data: JSON.stringify(session), expires: this._expiresAt(session, now) });
    cb && cb(null);
  }

  destroy(sid, cb) {
    this.sessions.delete(sid);
    cb && cb(null);
  }

  touch(sid, session, cb) {
    const entry = this.sessions.get(sid);
    if (entry) {
      const now = Date.now();
      entry.expires = this._expiresAt(session, now);
      this.sessions.delete(sid);
      this.sessions.set(sid, entry);
    }
    cb && cb(null);
  }
}

module.exports = { BoundedStore };
