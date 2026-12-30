'use strict';

// Tables of the shared foundation. An industry adds its own in its configuration.
module.exports = `
  CREATE TABLE portal_users (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    verified INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    mfa_secret TEXT,
    mfa_pending TEXT,
    mfa_step INTEGER NOT NULL DEFAULT 0,
    mailbox TEXT
  );
  CREATE TABLE recovery_codes (user_id INTEGER NOT NULL, hash TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0);
  CREATE TABLE tokens (user_id INTEGER NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, hash TEXT NOT NULL,
    expires INTEGER NOT NULL, used INTEGER NOT NULL);
  CREATE TABLE mail (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, subject TEXT NOT NULL,
    body TEXT NOT NULL, link TEXT NOT NULL, sent_at TEXT NOT NULL);
  CREATE TABLE logins (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, at TEXT NOT NULL,
    agent TEXT NOT NULL);
  CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL,
    role TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL);
  CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
  CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
  CREATE TABLE cases (id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL, subject TEXT NOT NULL,
    status TEXT NOT NULL, opened_at TEXT NOT NULL);
  CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL REFERENCES cases(id),
    author TEXT NOT NULL, staff INTEGER NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL);
`;
