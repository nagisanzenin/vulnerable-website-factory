#!/usr/bin/env python3
"""Portal sign-in, recovery and mailbox hardening. Handlers run in-process (tests/portal_probe.js);
nothing is served or rendered."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))

from test_foundation import PORTAL, node, northgate  # noqa: E402

SETUP = """
    const path = require('path');
    const app = require(args[0]);
    const lib = require(path.join(path.dirname(args[0]), 'portal', 'lib.js'));
    const made = probe.boot(app, { slots: probe.slotsOf(args[0]) });
    const { db } = made;
    const customer = (email) => {
      const id = probe.createUser(db, { orgId: probe.createOrg(db, email), email, role: 'owner', password: 'pw-long-enough' });
      made.request('GET', '/security', { as: id });
      return id;
    };
    const session = (id, extra = {}) => Object.assign(made.session(id), extra);
    const anonymous = () => { const s = made.session(); delete s.csrf; return s; };
    const post = (url, sess, body = {}) => made.request('POST', url, { sess, body: { _csrf: sess.csrf, ...body } });
    const secret = lib.base32(Buffer.alloc(20, 7));
    const enrol = (id) => db.prepare('UPDATE portal_users SET mfa_secret = ?, mfa_step = 0 WHERE user_id = ?')
      .run(lib.seal(secret), id);
    const now = () => lib.totp(secret, Math.floor(Date.now() / 30000));
    const done = (value) => process.stdout.write(JSON.stringify(value));
    const anonymousWithToken = () => {
      const s = anonymous();
      s.csrf = made.request('GET', '/recover', { sess: s }).locals.csrf();
      const copy = s.csrf; delete s.csrf;
      return Object.defineProperty(s, 'csrf', { get: () => copy, enumerable: false });
    };
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Portal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = str(northgate(Path(cls.tmp.name)))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_js(self, body: str):
        return node(SETUP + body, self.app)

    def test_asking_for_a_reset_link_creates_no_session(self):
        got = self.run_js("""
            const visitor = anonymous();
            const page = made.request('GET', '/recover', { sess: visitor });
            const token = page.locals.csrf();
            const send = (value) => made.request('POST', '/recover', { sess: anonymous(), body: { _csrf: value, email: 'x@example.test' } }).status;
            const [expires, mac] = token.split('.');
            done({ stored: Object.keys(visitor).filter((k) => k === 'csrf'), ok: send(token), none: send(undefined),
                   forged: send((Number(expires) + 1) + '.' + mac), old: send('1.' + mac) });
        """)
        self.assertEqual(got, {"stored": [], "ok": 200, "none": 403, "forged": 403, "old": 403})

    def test_wrong_codes_lock_the_account_not_just_one_session(self):
        got = self.run_js("""
            const id = customer('locked@example.test'); enrol(id);
            for (let i = 0; i < 10; i += 1) post('/sign-in/code', session(id, { mfaPassed: false }), { code: '000000x' });
            const fresh = post('/sign-in/code', session(id, { mfaPassed: false }), { code: now() });
            const off = post('/security/mfa/disable', session(id), { code: now() });
            const other = customer('free@example.test'); enrol(other);
            done({ fresh: fresh.status, off: off.status, other: post('/sign-in/code', session(other, { mfaPassed: false }), { code: now() }).status });
        """)
        self.assertEqual(got, {"fresh": 401, "off": 400, "other": 302})

    def test_nine_wrong_codes_then_the_right_one_still_works(self):
        got = self.run_js("""
            const id = customer('typo@example.test'); enrol(id);
            for (let i = 0; i < 9; i += 1) post('/sign-in/code', session(id, { mfaPassed: false }), { code: '000000x' });
            done(post('/sign-in/code', session(id, { mfaPassed: false }), { code: now() }).status);
        """)
        self.assertEqual(got, 302)

    def test_turning_two_step_sign_in_on_or_off_replaces_the_session(self):
        got = self.run_js("""
            const id = customer('rotate@example.test');
            let replaced = 0;
            const fresh = () => session(id, { regenerate: (next) => { replaced += 1; next(); } });
            const start = fresh(); post('/security/mfa/start', start);
            db.prepare('UPDATE portal_users SET mfa_pending = ? WHERE user_id = ?').run(lib.seal(secret), id);
            const on = post('/security/mfa/confirm', fresh(), { code: now() });
            const afterOn = replaced;
            const used = on.data.codes[0];
            post('/security/mfa/disable', fresh(), { code: used });
            done({ codes: on.data.codes.length, afterOn, afterOff: replaced,
                   off: db.prepare('SELECT mfa_secret FROM portal_users WHERE user_id = ?').get(id).mfa_secret });
        """)
        self.assertEqual(got, {"codes": 6, "afterOn": 1, "afterOff": 2, "off": None})

    def test_payee_codes_are_limited_per_account_and_looked_up_per_account(self):
        got = self.run_js("""
            const ids = ['one@example.test', 'two@example.test'].map(customer);
            const payees = ids.map((id) => {
              const org = db.prepare('SELECT org_id FROM users WHERE id = ?').get(id).org_id;
              return Number(db.prepare("INSERT INTO payees (org_id, name, bank, account_number) VALUES (?, 'P', 'B', '1')").run(org).lastInsertRowid);
            });
            ids.forEach((id, i) => lib.issueToken(db, id, 'payee', String(payees[i]), '123456', 10));
            const second = post('/verification/' + payees[1], session(ids[1]), { code: '123456' }).status;
            for (let i = 0; i < 10; i += 1) post('/verification/' + payees[0], session(ids[0]), { code: '000000' });
            const locked = post('/verification/' + payees[0], session(ids[0]), { code: '123456' }).status;
            done({ second, locked });
        """)
        self.assertEqual(got, {"second": 302, "locked": 400})

    def test_password_change_and_reset_do_not_hash_on_the_request_thread(self):
        self.assertNotRegex((PORTAL / "identity.js").read_text(encoding="utf-8"), r"hashPassword\(")
        got = self.run_js("""
            (async () => {
              const settle = () => new Promise((resolve) => setImmediate(resolve));
              const id = customer('change@example.test');
              const hash = () => db.prepare('SELECT pw_hash FROM users WHERE id = ?').get(id).pw_hash;
              const before = hash();
              const bad = post('/security/password', session(id), { current_password: 'wrong', new_password: 'another-long-one' });
              await settle();
              const afterBad = hash();
              const good = post('/security/password', session(id), { current_password: 'pw-long-enough', new_password: 'another-long-one' });
              await settle();
              const afterGood = hash();
              const token = lib.issueToken(db, id, 'reset', 'password');
              const reset = post('/recover/' + token, anonymousWithToken(), { password: 'a-third-long-one' });
              const again = post('/recover/' + token, anonymousWithToken(), { password: 'a-fourth-long-one' });
              await settle();
              done({ bad: bad.status, unchanged: afterBad === before, good: good.status, changed: afterGood !== before,
                     reset: reset.to, again: again.status, after: hash() !== afterGood });
            })();
        """)
        self.assertEqual(got, {"bad": 400, "unchanged": True, "good": 200, "changed": True,
                               "reset": "/login", "again": 400, "after": True})

    def test_the_recovery_cookie_is_secure_when_the_session_cookie_is(self):
        got = self.run_js("""
            process.env.COOKIE_SECURE = '1';
            const id = probe.createUser(db, { orgId: probe.createOrg(db, 'm'), email: 'm@example.test', role: 'owner' });
            done(made.request('GET', '/security', { as: id }).cookies.vwf_recovery);
        """)
        self.assertEqual((got["secure"], got["httpOnly"], got["sameSite"], got["path"]), (True, True, "lax", "/recover"))

    # What a browser holds after registering: its recovery key, and mail that only the session opens.
    BROWSER = """
        const register = (email) => {
          const id = probe.createUser(db, { orgId: probe.createOrg(db, email), email, role: 'owner', password: 'pw-long-enough' });
          return { id, jar: made.request('GET', '/security', { as: id }).jar };
        };
        const subjects = (out) => out.data.rows.map((row) => row.subject);
        const ask = (email) => made.request('POST', '/recover', { sess: anonymous(),
          body: { _csrf: anonymousWithToken().csrf, email } });
        const recovery = (cookies) => made.request('GET', '/recover/mail', { sess: anonymous(), cookies });
    """

    def test_mail_is_readable_only_while_signed_in(self):
        got = self.run_js(self.BROWSER + """
            const me = register('me@example.test');
            const inside = made.request('GET', '/mail', { as: me.id, cookies: me.jar });
            const after = made.request('GET', '/mail', { sess: anonymous(), cookies: me.jar });
            const old = made.request('GET', '/mail', { sess: anonymous(), cookies: { vwf_mailbox: 'anything' } });
            enrol(me.id);
            const half = made.request('GET', '/mail', { sess: session(me.id, { mfaPassed: false }), cookies: me.jar });
            done({ cookies: Object.keys(me.jar), inside: subjects(inside), after: subjects(after), old: subjects(old),
                   half: half.to });
        """)
        self.assertEqual(got, {"cookies": ["vwf_recovery"], "inside": ["Confirm your email"], "after": [], "old": [],
                               "half": "/sign-in/code"})

    def test_recovery_shows_only_the_live_reset_link_to_the_registering_browser(self):
        got = self.run_js(self.BROWSER + """
            const me = register('me@example.test'), them = register('them@example.test');
            lib.mail(db, me.id, 'Verify a payee', 'Your payee code is 123456.');
            const before = subjects(recovery(me.jar));
            const known = ask('me@example.test'), unknown = ask('nobody@example.test');
            const first = recovery(me.jar).data.rows[0].link;
            ask('me@example.test');
            const latest = recovery(me.jar);
            const link = latest.data.rows[0].link;
            const others = [subjects(recovery(them.jar)), subjects(recovery({})), subjects(recovery({ vwf_recovery: 'x' }))];
            post(link, anonymousWithToken(), { password: 'a-new-long-password' });
            setImmediate(() => done({ before, same: known.view === unknown.view && JSON.stringify(known.data) === JSON.stringify(unknown.data),
              shown: subjects(latest), replaced: first !== link, others, afterUse: subjects(recovery(me.jar)) }));
        """)
        self.assertEqual(got, {"before": [], "same": True, "shown": ["Reset your password"], "replaced": True,
                               "others": [[], [], []], "afterUse": []})

    def test_signing_in_later_never_hands_out_the_recovery_key(self):
        got = self.run_js(self.BROWSER + """
            const me = register('me@example.test');
            const elsewhere = made.request('GET', '/security', { as: me.id });
            ask('me@example.test');
            done({ issued: elsewhere.jar || null, stillWorks: subjects(recovery(me.jar)) });
        """)
        self.assertEqual(got, {"issued": None, "stillWorks": ["Reset your password"]})


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Lockout(unittest.TestCase):
    """Ten wrong codes lock that account's code check for 15 minutes. Accepted provisionally."""

    # The clock is the test's own, so fifteen minutes pass at once.
    CLOCK = """
        let clock = 1900000000000;
        Date.now = () => clock;
        const minutes = (n) => { clock += n * 60000; };
        const signIn = (id, code) => post('/sign-in/code', session(id, { mfaPassed: false }), { code }).status;
        const wrong = (id, times) => { for (let i = 0; i < times; i += 1) signIn(id, '000000x'); };
        const spare = 'ab'.repeat(10);
        const unused = (id) => db.prepare('SELECT COUNT(*) AS n FROM recovery_codes WHERE user_id = ? AND used = 0').get(id).n;
        const member = (email) => {
          const id = customer(email); enrol(id);
          db.prepare('INSERT INTO recovery_codes (user_id, hash) VALUES (?, ?)').run(id, lib.sha256(spare));
          return id;
        };
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = str(northgate(Path(cls.tmp.name)))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_js(self, body: str):
        return node(SETUP + self.CLOCK + body, self.app)

    def test_it_ends_after_fifteen_minutes_and_both_kinds_of_code_work_again(self):
        got = self.run_js("""
            const id = member('a@example.test'), other = member('b@example.test');
            wrong(id, 10); wrong(other, 10);
            minutes(15); clock -= 1000;
            const early = signIn(id, now());
            clock += 1000;
            done({ early, code: signIn(id, now()), recovery: signIn(other, spare), left: unused(other) });
        """)
        self.assertEqual(got, {"early": 401, "code": 302, "recovery": 302, "left": 0})

    def test_while_locked_nothing_is_consumed_extended_or_revealed(self):
        got = self.run_js("""
            const id = member('a@example.test');
            wrong(id, 10);
            const bad = post('/sign-in/code', session(id, { mfaPassed: false }), { code: '000000x' });
            const good = post('/sign-in/code', session(id, { mfaPassed: false }), { code: now() });
            const recovery = signIn(id, spare);
            const kept = unused(id);
            minutes(14); wrong(id, 50);
            minutes(1);
            done({ same: bad.status === good.status && JSON.stringify(bad.data) === JSON.stringify(good.data),
                   recovery, kept, after: signIn(id, spare) });
        """)
        self.assertEqual(got, {"same": True, "recovery": 401, "kept": 1, "after": 302})

    def test_a_right_code_starts_the_count_again(self):
        got = self.run_js("""
            const id = member('a@example.test');
            wrong(id, 9); const first = signIn(id, now());
            minutes(1); wrong(id, 9);
            done({ first, second: signIn(id, now()) });
        """)
        self.assertEqual(got, {"first": 302, "second": 302})

    def test_it_holds_one_account_and_one_check_not_sessions_elsewhere(self):
        got = self.run_js("""
            const id = member('a@example.test'), other = member('b@example.test');
            const open = session(id);                                  // signed in before anyone guessed
            wrong(id, 10);
            const org = db.prepare('SELECT org_id FROM users WHERE id = ?').get(id).org_id;
            const payee = Number(db.prepare("INSERT INTO payees (org_id, name, bank, account_number) VALUES (?, 'P', 'B', '1')").run(org).lastInsertRowid);
            lib.issueToken(db, id, 'payee', String(payee), '123456', 10);
            done({ open: made.request('GET', '/security', { sess: open }).status,
                   payee: post('/verification/' + payee, session(id), { code: '123456' }).status,
                   other: signIn(other, now()) });
        """)
        self.assertEqual(got, {"open": 200, "payee": 302, "other": 302})

    def test_abuse_needs_the_password_and_a_reset_ends_it(self):
        got = self.run_js("""
            const id = member('a@example.test'), stranger = member('s@example.test');
            // Without the password: no half-finished sign-in to guess from, and forged posts are refused.
            for (let i = 0; i < 30; i += 1) made.request('POST', '/sign-in/code', { sess: anonymous(), body: { code: '0' } });
            for (let i = 0; i < 30; i += 1) {
              made.request('POST', '/sign-in/code', { sess: session(id, { mfaPassed: false }), body: { _csrf: 'forged', code: '0' } });
            }
            wrong(stranger, 30);
            const untouched = signIn(id, now());
            // With it: the lock can be renewed every time it ends.
            wrong(id, 10); minutes(15); wrong(id, 10);
            const renewed = signIn(id, now());
            // One session gets five guesses before it is ended.
            const one = session(id, { mfaPassed: false });
            let ended = 0;
            one.destroy = (then) => { ended += 1; then(); };
            for (let i = 0; i < 6; i += 1) post('/sign-in/code', one, { code: '0' });
            // The owner's way out: a new password ends every session that knew the old one.
            made.store.sessions.set('attacker', { expires: Date.now() + 60000, data: JSON.stringify({ user: { id }, meta: {} }) });
            const token = lib.issueToken(db, id, 'reset', 'password');
            post('/recover/' + token, anonymousWithToken(), { password: 'a-new-long-password' });
            setImmediate(() => done({ untouched, renewed, ended, sessions: lib.sessionsOf(made.store, id).length }));
        """)
        self.assertEqual(got, {"untouched": 302, "renewed": 401, "ended": 1, "sessions": 0})


class Forms(unittest.TestCase):
    def test_the_sign_in_rate_limit_stays_at_forty_a_minute(self):
        """Hardened upstream from 120. A checker that needs more waits; the limit does not move."""
        auth = (ROOT / "assets/chassis/lib/auth.js").read_text(encoding="utf-8")
        self.assertIn("router.post(['/register', '/login'], rateLimit({ windowMs: 60000, max: 40 }));", auth)

    def test_a_recovery_code_fits_every_field_that_accepts_one(self):
        views = PORTAL / "views"
        component = (views / "components" / "code.ejs").read_text(encoding="utf-8")
        self.assertIn("maxlength=\"<%= locals.recovery ? 24 : 12 %>\"", component)
        self.assertIn("inputmode=\"<%= locals.recovery ? 'text' : 'numeric' %>\"", component)
        self.assertRegex((views / "code.ejs").read_text(encoding="utf-8"), r"components/code', \{[^}]*recovery: true")
        security = (views / "security.ejs").read_text(encoding="utf-8")
        self.assertRegex(security, r"'Current code or recovery code', recovery: true")
        self.assertNotRegex(security, r"'Six-digit code', recovery")


@unittest.skipUnless(shutil.which("node") and shutil.which("sh") and os.name == "posix", "needs sh and node")
class StaffSecrets(unittest.TestCase):
    def test_they_reach_the_application_without_staying_in_its_environment(self):
        script = ("const fs = require('fs');"
                  "const fd = Number(process.env.LAB_STAFF_FD);"
                  "process.stdout.write(JSON.stringify([fs.readFileSync(fd, 'utf8'), "
                  "Object.keys(process.env).filter((k) => /^LAB_STAFF_(PASSWORD|TOTP)/.test(k)), "
                  "fs.readFileSync('/proc/self/environ', 'utf8').includes('staff-pass')]))")
        done = subprocess.run(["sh", str(ROOT / "assets/chassis/lib/boot.sh"), "node", "-e", script],
                              env={"PATH": os.environ["PATH"], "LAB_STAFF_PASSWORD": "staff-pass",
                                   "LAB_STAFF_TOTP_SECRET": "ABCD2345"}, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout, '["staff-pass\\nABCD2345\\n",[],false]', done.stderr)


if __name__ == "__main__":
    unittest.main()
