'use strict';

const crypto = require('crypto');
const util = require('util');
const Database = require('better-sqlite3');

const scryptAsync = util.promisify(crypto.scrypt);

// In-memory only: a restart is a full reset (single-container app, no persistence).
function openDatabase(appSchema) {
  const db = new Database(':memory:');
  db.pragma('foreign_keys = ON');
  db.exec(`
    CREATE TABLE orgs (
      id       INTEGER PRIMARY KEY AUTOINCREMENT,
      name     TEXT NOT NULL,
      internal INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE users (
      id       INTEGER PRIMARY KEY AUTOINCREMENT,
      org_id   INTEGER NOT NULL REFERENCES orgs(id),
      email    TEXT NOT NULL UNIQUE,
      name     TEXT NOT NULL DEFAULT '',
      role     TEXT NOT NULL DEFAULT 'member',
      pw_hash  TEXT NOT NULL,
      pw_salt  TEXT NOT NULL
    );
  `);
  if (appSchema) db.exec(appSchema);
  return db;
}

function hashPassword(password, salt) {
  const useSalt = salt || crypto.randomBytes(16).toString('hex');
  const hash = crypto.scryptSync(password, useSalt, 32).toString('hex');
  return { pw_hash: hash, pw_salt: useSalt };
}

async function hashPasswordAsync(password, salt) {
  const useSalt = salt || crypto.randomBytes(16).toString('hex');
  const hash = (await scryptAsync(password, useSalt, 32)).toString('hex');
  return { pw_hash: hash, pw_salt: useSalt };
}

function createOrg(db, name, { internal = false } = {}) {
  return db.prepare('INSERT INTO orgs (name, internal) VALUES (?, ?)').run(name, internal ? 1 : 0).lastInsertRowid;
}

// Seeded accounts get a random password unless one is given, so no seeded login is guessable.
function createUser(db, { orgId, email, name = '', role = 'member', password }) {
  const { pw_hash, pw_salt } = hashPassword(password || crypto.randomBytes(18).toString('base64url'));
  return db.prepare('INSERT INTO users (org_id, email, name, role, pw_hash, pw_salt) VALUES (?, ?, ?, ?, ?, ?)')
    .run(orgId, email.toLowerCase(), name, role, pw_hash, pw_salt).lastInsertRowid;
}

module.exports = { openDatabase, hashPassword, hashPasswordAsync, createOrg, createUser };
