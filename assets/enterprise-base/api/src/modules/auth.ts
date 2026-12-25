import crypto from 'crypto';
import { Router } from 'express';
import { z } from 'zod';
import { Deps } from '../deps';
import { many, one, tx } from '../db/pool';
import { badRequest, conflict, forbidden, HttpError, parse, route } from '../http/errors';
import { audit } from '../http/support';
import { endSession, loadMembership, requireSession, requireUser, startSession } from '../security/context';
import { hashPassword, randomToken, sha256, verifyPassword } from '../security/crypto';
import { rateLimit } from '../security/limits';
import { ROLE_LABELS } from '../security/rbac';

const Email = z.string().trim().toLowerCase().email('Enter a valid email address').max(254);
const Password = z
  .string()
  .min(12, 'Use at least 12 characters')
  .max(200, 'Use at most 200 characters');
const Name = z.string().trim().min(2, 'Enter your full name').max(80);

const slug = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 40) || 'workspace';

export function authRoutes({ db, config, slots }: Deps): Router {
  const router = Router();
  const authLimit = rateLimit('auth', 30, 60_000);

  router.get(
    '/session',
    route(async (req, res) => {
      const p = req.principal;
      if (!p || p.kind !== 'session') {
        res.json({ user: null, product: config.productName, allowSignup: config.allowSignup });
        return;
      }
      const orgs = await many<{ id: string; name: string; slug: string; role: string }>(
        db,
        `SELECT o.id, o.name, o.slug, m.role FROM memberships m JOIN orgs o ON o.id = m.org_id
          WHERE m.user_id = $1 AND m.status = 'active' ORDER BY o.name`,
        [p.user.id],
      );
      const unread = p.org
        ? await one<{ n: string }>(
            db,
            'SELECT count(*) AS n FROM notifications WHERE user_id = $1 AND org_id = $2 AND read_at IS NULL',
            [p.user.id, p.org.id],
          )
        : null;
      res.json({
        product: config.productName,
        allowSignup: config.allowSignup,
        csrf: p.csrf,
        user: p.user,
        org: p.org && {
          id: p.org.id,
          name: p.org.name,
          slug: p.org.slug,
          plan: p.org.plan,
          currency: p.org.currency,
          dual_approval_cents: Number(p.org.dual_approval_cents),
        },
        membership: p.membership && {
          id: p.membership.id,
          role: p.membership.role,
          role_label: ROLE_LABELS[p.membership.role],
          department_id: p.membership.department_id,
          approval_limit_cents: Number(p.membership.approval_limit_cents),
        },
        permissions: [...p.permissions],
        orgs,
        unreadNotifications: Number(unread?.n ?? 0),
      });
    }),
  );

  router.post(
    '/auth/login',
    authLimit,
    route(async (req, res) => {
      const body = parse(z.object({ email: z.string().trim().toLowerCase().max(254), password: z.string().max(200) }), req.body);
      const user = await one<{ id: string; password_hash: string; locked: boolean }>(
        db,
        'SELECT id, password_hash, locked FROM users WHERE email = $1',
        [body.email],
      );
      const ok = await verifyPassword(body.password, user?.password_hash ?? null);
      if (!user || !ok || user.locked) {
        await audit(db, req, { orgId: null, actorId: user?.id ?? null, action: 'auth.login_failed', metadata: { email: body.email } });
        throw new HttpError(401, 'invalid_credentials', 'That email and password combination is not correct.');
      }
      const org = await one<{ org_id: string }>(
        db,
        "SELECT org_id FROM memberships WHERE user_id = $1 AND status = 'active' ORDER BY created_at LIMIT 1",
        [user.id],
      );
      await startSession(db, config, req, res, user.id, org?.org_id ?? null);
      await db.query('UPDATE users SET last_login_at = now() WHERE id = $1', [user.id]);
      await audit(db, req, { orgId: org?.org_id ?? null, actorId: user.id, action: 'auth.login' });
      res.json({ ok: true });
    }),
  );

  router.post(
    '/auth/logout',
    route(async (req, res) => {
      await endSession(db, config, req, res);
      res.json({ ok: true });
    }),
  );

  router.post(
    '/auth/signup',
    authLimit,
    route(async (req, res) => {
      if (!config.allowSignup) throw new HttpError(403, 'signup_closed', 'New workspaces are created by invitation only.');
      const body = parse(
        z.object({ name: Name, email: Email, password: Password, company: z.string().trim().min(2, 'Enter your company name').max(80) }),
        req.body,
      );
      const passwordHash = await hashPassword(body.password);
      const created = await tx(db, async (client) => {
        const user = await one<{ id: string }>(
          client,
          'INSERT INTO users (email, name, password_hash) VALUES ($1, $2, $3) ON CONFLICT (email) DO NOTHING RETURNING id',
          [body.email, body.name, passwordHash],
        );
        if (!user) return null;
        const base = slug(body.company);
        const org = await one<{ id: string }>(
          client,
          `INSERT INTO orgs (slug, name, domain, plan) VALUES ($1, $2, $3, 'trial') RETURNING id`,
          [`${base}-${crypto.randomBytes(6).toString('hex')}`, body.company, body.email.split('@')[1]],
        );
        const dept = await one<{ id: string }>(
          client,
          "INSERT INTO departments (org_id, name, code, budget_cents) VALUES ($1, 'General', 'GEN', 5000000) RETURNING id",
          [org!.id],
        );
        await client.query(
          "INSERT INTO memberships (org_id, user_id, role, department_id, approval_limit_cents) VALUES ($1, $2, 'owner', $3, 0)",
          [org!.id, user.id, dept!.id],
        );
        return { userId: user.id, orgId: org!.id };
      });
      if (!created) throw badRequest('We could not create a workspace with those details. Try another email, or sign in.');
      await startSession(db, config, req, res, created.userId, created.orgId);
      await audit(db, req, { orgId: created.orgId, actorId: created.userId, action: 'org.created' });
      res.status(201).json({ ok: true });
    }),
  );

  router.post(
    '/auth/forgot',
    authLimit,
    route(async (req, res) => {
      const body = parse(z.object({ email: Email }), req.body);
      const user = await one<{ id: string; name: string }>(db, 'SELECT id, name FROM users WHERE email = $1 AND locked = false', [body.email]);
      if (user) {
        const token = randomToken();
        await db.query(
          "INSERT INTO password_resets (user_id, token_hash, expires_at) VALUES ($1, $2, now() + interval '30 minutes')",
          [user.id, sha256(token)],
        );
        await db.query('INSERT INTO outbox_emails (to_email, subject, body) VALUES ($1, $2, $3)', [
          body.email,
          `Reset your ${config.productName} password`,
          `Hi ${user.name},\n\nUse this link within 30 minutes to choose a new password:\n/reset-password?token=${token}\n\nIf you did not ask for this, ignore this email.`,
        ]);
        await audit(db, req, { orgId: null, actorId: user.id, action: 'auth.reset_requested' });
      }
      res.status(202).json({ ok: true });
    }),
  );

  router.post(
    '/auth/reset',
    authLimit,
    route(async (req, res) => {
      const body = parse(z.object({ token: z.string().min(10).max(200), password: Password }), req.body);
      const passwordHash = await hashPassword(body.password);
      const result = await tx(db, (client) => slots['password.reset'](client, { token: body.token, passwordHash }));
      if (!result) throw badRequest('This reset link is invalid or has expired. Request a new one.');
      await audit(db, req, { orgId: null, actorId: result.userId, action: 'auth.password_reset' });
      res.json({ ok: true });
    }),
  );

  router.get(
    '/invites/preview',
    authLimit,
    route(async (req, res) => {
      const { token } = parse(z.object({ token: z.string().min(10).max(200) }), req.query);
      const invite = await one<{ org_name: string; email: string; role: keyof typeof ROLE_LABELS; inviter: string }>(
        db,
        `SELECT o.name AS org_name, i.email, i.role, u.name AS inviter
           FROM invites i JOIN orgs o ON o.id = i.org_id JOIN users u ON u.id = i.invited_by
          WHERE i.token_hash = $1 AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()`,
        [sha256(token)],
      );
      if (!invite) throw badRequest('This invitation is invalid or has expired.');
      const account = await one(db, 'SELECT 1 FROM users WHERE email = lower($1)', [invite.email]);
      res.json({ ...invite, role_label: ROLE_LABELS[invite.role], hasAccount: Boolean(account) });
    }),
  );

  router.post(
    '/invites/accept',
    authLimit,
    route(async (req, res) => {
      if (req.principal?.kind === 'api_key') throw forbidden('This action needs a signed-in user, not an API key.');
      const body = parse(
        z.object({ token: z.string().min(10).max(200), name: Name.optional(), password: Password.optional() }),
        req.body,
      );
      const sessionUser = req.principal?.kind === 'session' ? req.principal.user : null;
      let passwordHash: string | null = null;
      if (!sessionUser) {
        if (!body.name || !body.password) throw badRequest('Enter your name and a password to create your account.');
        passwordHash = await hashPassword(body.password);
      }
      const { user, accepted } = await tx(db, async (client) => {
        let user: { id: string; email: string } | null = sessionUser;
        if (!user) {
          const invite = await one<{ email: string }>(
            client,
            'SELECT email FROM invites WHERE token_hash = $1 AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now() FOR UPDATE',
            [sha256(body.token)],
          );
          if (!invite) throw badRequest('This invitation is invalid or has expired.');
          const created = await one<{ id: string; email: string; name: string }>(
            client,
            'INSERT INTO users (email, name, password_hash) VALUES (lower($1), $2, $3) ON CONFLICT (email) DO NOTHING RETURNING id, email, name',
            [invite.email, body.name!, passwordHash!],
          );
          if (!created) throw conflict('An account with this email exists. Sign in, then open the invitation again.');
          user = created;
        }
        const accepted = await slots['invite.accept'](client, { token: body.token, user: { id: user.id, email: user.email } });
        return { user, accepted };
      });
      await startSession(db, config, req, res, user.id, accepted.orgId);
      await audit(db, req, { orgId: accepted.orgId, actorId: user.id, action: 'member.joined', metadata: { role: accepted.role } });
      res.json({ ok: true });
    }),
  );

  router.post(
    '/session/org',
    route(async (req, res) => {
      const p = requireSession(req);
      const { orgId } = parse(z.object({ orgId: z.string().regex(/^\d{1,18}$/) }), req.body);
      const scoped = await loadMembership(db, p.user.id, orgId);
      if (!scoped) throw new HttpError(404, 'not_found', 'Workspace not found.');
      await db.query('UPDATE sessions SET org_id = $1 WHERE id_hash = $2', [orgId, p.sessionHash]);
      res.json({ ok: true });
    }),
  );

  router.get(
    '/session/whoami',
    route(async (req, res) => {
      const p = requireUser(req);
      res.json({ user: p.user, org: p.org?.slug ?? null, via: p.kind });
    }),
  );

  return router;
}
