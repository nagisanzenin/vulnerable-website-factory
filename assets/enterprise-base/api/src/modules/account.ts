import { Router } from 'express';
import { z } from 'zod';
import { Deps } from '../deps';
import { many, one, tx } from '../db/pool';
import { badRequest, parse, route } from '../http/errors';
import { audit } from '../http/support';
import { requireSession } from '../security/context';
import { hashPassword, verifyPassword } from '../security/crypto';
import { rateLimit } from '../security/limits';

export function accountRoutes({ db }: Deps): Router {
  const router = Router();

  router.patch(
    '/account',
    route(async (req, res) => {
      const p = requireSession(req);
      const body = parse(
        z.object({ name: z.string().trim().min(2).max(80).optional(), title: z.string().trim().max(80).optional() }).strict(),
        req.body,
      );
      await db.query('UPDATE users SET name = coalesce($1, name), title = coalesce($2, title) WHERE id = $3', [
        body.name ?? null,
        body.title ?? null,
        p.user.id,
      ]);
      res.json({ ok: true });
    }),
  );

  router.post(
    '/account/password',
    rateLimit('password', 10, 60_000),
    route(async (req, res) => {
      const p = requireSession(req);
      const body = parse(z.object({ current: z.string().max(200), next: z.string().min(12, 'Use at least 12 characters').max(200) }), req.body);
      const row = await one<{ password_hash: string }>(db, 'SELECT password_hash FROM users WHERE id = $1', [p.user.id]);
      if (!(await verifyPassword(body.current, row?.password_hash ?? null))) {
        throw badRequest('Your current password is not correct.', { current: 'Incorrect password' });
      }
      const nextHash = await hashPassword(body.next);
      await tx(db, async (client) => {
        await client.query('UPDATE users SET password_hash = $1 WHERE id = $2', [nextHash, p.user.id]);
        await client.query('DELETE FROM sessions WHERE user_id = $1 AND id_hash <> $2', [p.user.id, p.sessionHash]);
        await client.query('UPDATE password_resets SET used_at = now() WHERE user_id = $1 AND used_at IS NULL', [p.user.id]);
      });
      await audit(db, req, { orgId: p.org?.id ?? null, actorId: p.user.id, action: 'auth.password_changed' });
      res.json({ ok: true });
    }),
  );

  router.get(
    '/account/sessions',
    route(async (req, res) => {
      const p = requireSession(req);
      const rows = await many<{ id_hash: string; ip: string; user_agent: string; created_at: Date; last_seen_at: Date }>(
        db,
        'SELECT id_hash, ip, user_agent, created_at, last_seen_at FROM sessions WHERE user_id = $1 AND expires_at > now() ORDER BY last_seen_at DESC',
        [p.user.id],
      );
      res.json({
        sessions: rows.map((s) => ({
          id: s.id_hash.slice(0, 12),
          ip: s.ip,
          user_agent: s.user_agent,
          created_at: s.created_at,
          last_seen_at: s.last_seen_at,
          current: s.id_hash === p.sessionHash,
        })),
      });
    }),
  );

  router.delete(
    '/account/sessions/others',
    route(async (req, res) => {
      const p = requireSession(req);
      const result = await db.query('DELETE FROM sessions WHERE user_id = $1 AND id_hash <> $2', [p.user.id, p.sessionHash]);
      res.json({ ended: result.rowCount });
    }),
  );

  return router;
}
