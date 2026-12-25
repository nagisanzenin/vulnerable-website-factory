import { Router } from 'express';
import { z } from 'zod';
import { Deps } from '../deps';
import { many, one } from '../db/pool';
import { notFound, parse, route } from '../http/errors';
import { audit, Id, money, pageOf, viewerOf } from '../http/support';
import { requireOrg, requirePermission, requireSession, requireStaff } from '../security/context';
import { randomToken, sha256 } from '../security/crypto';
import { visibility } from '../slots/shared';

export function workspaceRoutes({ db, slots }: Deps): Router {
  const router = Router();

  // API keys ---------------------------------------------------------------------------------

  router.get(
    '/api-keys',
    route(async (req, res) => {
      const p = requirePermission(req, 'apikeys.manage');
      const keys = await many(
        db,
        `SELECT k.id, k.name, k.prefix, k.scope, k.created_at, k.last_used_at, k.revoked_at, u.name AS created_by_name
           FROM api_keys k JOIN users u ON u.id = k.created_by WHERE k.org_id = $1 ORDER BY k.created_at DESC`,
        [p.org.id],
      );
      res.json({ keys });
    }),
  );

  router.post(
    '/api-keys',
    route(async (req, res) => {
      requireSession(req);
      const p = requirePermission(req, 'apikeys.manage');
      const body = parse(z.object({ name: z.string().trim().min(2).max(60), scope: z.enum(['read', 'write']) }), req.body);
      const prefix = randomToken(6).replace(/[^a-zA-Z0-9]/g, 'x').slice(0, 8);
      const key = `kp_live_${prefix}_${randomToken(24)}`;
      const row = await one<{ id: string }>(
        db,
        'INSERT INTO api_keys (org_id, name, prefix, key_hash, scope, created_by) VALUES ($1, $2, $3, $4, $5, $6) RETURNING id',
        [p.org.id, body.name, prefix, sha256(key), body.scope, p.user.id],
      );
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'api_key.created', targetType: 'api_key', targetId: row!.id, metadata: { scope: body.scope } });
      res.status(201).json({ id: row!.id, key });
    }),
  );

  router.delete(
    '/api-keys/:id',
    route(async (req, res) => {
      requireSession(req);
      const p = requirePermission(req, 'apikeys.manage');
      const id = parse(Id, req.params.id);
      const row = await one(db, 'UPDATE api_keys SET revoked_at = now() WHERE id = $1 AND org_id = $2 AND revoked_at IS NULL RETURNING id', [id, p.org.id]);
      if (!row) throw notFound('API key');
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'api_key.revoked', targetType: 'api_key', targetId: id });
      res.json({ ok: true });
    }),
  );

  // Audit log --------------------------------------------------------------------------------

  router.get(
    '/audit',
    route(async (req, res) => {
      const p = requirePermission(req, 'audit.view');
      const { action, actor } = parse(z.object({ action: z.string().max(60).optional(), actor: Id.optional() }), req.query);
      const { page, pageSize, limit, offset } = pageOf(req.query);
      const params: unknown[] = [p.org.id];
      const where = ['e.org_id = $1'];
      if (action) {
        params.push(`${action.replace(/[\\%_]/g, (c) => `\\${c}`)}%`);
        where.push(`e.action LIKE $${params.length}`);
      }
      if (actor) {
        params.push(actor);
        where.push(`e.actor_id = $${params.length}`);
      }
      const clause = where.join(' AND ');
      const total = await one<{ n: string }>(db, `SELECT count(*) AS n FROM audit_events e WHERE ${clause}`, params);
      params.push(limit, offset);
      const events = await many(
        db,
        `SELECT e.id, e.action, e.target_type, e.target_id, e.ip, e.metadata, e.created_at, u.name AS actor_name, u.email AS actor_email
           FROM audit_events e LEFT JOIN users u ON u.id = e.actor_id
          WHERE ${clause} ORDER BY e.created_at DESC, e.id DESC LIMIT $${params.length - 1} OFFSET $${params.length}`,
        params,
      );
      res.json({ page, pageSize, total: Number(total?.n ?? 0), events });
    }),
  );

  // Notifications ----------------------------------------------------------------------------

  router.get(
    '/notifications',
    route(async (req, res) => {
      const p = requireOrg(req);
      const rows = await many(
        db,
        `SELECT id, title, body, link, created_at, read_at FROM notifications
          WHERE user_id = $1 AND org_id = $2 ORDER BY created_at DESC LIMIT 50`,
        [p.user.id, p.org.id],
      );
      res.json({ notifications: rows });
    }),
  );

  router.post(
    '/notifications/read',
    route(async (req, res) => {
      const p = requireOrg(req);
      const { id } = parse(z.object({ id: Id.optional() }), req.body);
      await db.query(
        `UPDATE notifications SET read_at = now()
          WHERE user_id = $1 AND org_id = $2 AND read_at IS NULL AND ($3::bigint IS NULL OR id = $3)`,
        [p.user.id, p.org.id, id ?? null],
      );
      res.json({ ok: true });
    }),
  );

  // Dashboard --------------------------------------------------------------------------------

  router.get(
    '/dashboard',
    route(async (req, res) => {
      const p = requireOrg(req);
      const viewer = viewerOf(p);
      const search = (status: string | undefined, limit: number, mine = false) =>
        slots['request.search'](db, { orgId: p.org.id, viewer, status, mine, sort: 'updated', dir: 'desc', limit, offset: 0 });
      const [recent, open, mineOpen] = await Promise.all([search(undefined, 6), search('submitted', 1), search('submitted', 1, true)]);
      const spendParams: unknown[] = [p.org.id];
      const spendVisible = visibility(viewer, spendParams);
      const spend = await one<{ approved: string; count: string }>(
        db,
        `SELECT coalesce(sum(r.amount_cents), 0) AS approved, count(*) AS count FROM requests r
          WHERE r.org_id = $1 AND r.status IN ('approved', 'ordered', 'received')
            AND r.decided_at >= date_trunc('month', now()) AND ${spendVisible}`,
        spendParams,
      );
      let awaitingMe = 0;
      if (p.permissions.has('requests.approve')) {
        const row = await one<{ n: string }>(
          db,
          `SELECT count(*) AS n FROM requests r
            WHERE r.org_id = $1 AND r.status = 'submitted' AND r.requester_id <> $2
              AND ($3 OR NOT r.confidential)
              AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.request_id = r.id AND a.approver_id = $2 AND a.decision = 'approved')`,
          [p.org.id, p.user.id, ['owner', 'admin'].includes(p.membership.role)],
        );
        awaitingMe = Number(row?.n ?? 0);
      }
      const budgets = p.permissions.has('budgets.view')
        ? (
            await many<{ id: string; name: string; code: string; budget_cents: string; committed_cents: string }>(
              db,
              'SELECT id, name, code, budget_cents, committed_cents FROM departments WHERE org_id = $1 ORDER BY committed_cents DESC LIMIT 6',
              [p.org.id],
            )
          ).map((d) => ({ ...d, budget_cents: money(d.budget_cents), committed_cents: money(d.committed_cents) }))
        : null;
      res.json({
        stats: {
          openRequests: open.total,
          myOpenRequests: mineOpen.total,
          awaitingMe,
          approvedThisMonthCents: money(spend?.approved ?? 0),
          approvedThisMonthCount: Number(spend?.count ?? 0),
        },
        recent: recent.rows.map((r) => ({
          id: r.id, number: r.number, title: r.title, status: r.status, amount_cents: money(r.amount_cents),
          requester_name: r.requester_name, vendor_name: r.vendor_name, updated_at: r.updated_at,
        })),
        budgets,
      });
    }),
  );

  // Platform staff console ---------------------------------------------------------------------

  router.get(
    '/admin/orgs',
    route(async (req, res) => {
      requireStaff(req);
      const orgs = await many(
        db,
        `SELECT o.id, o.name, o.slug, o.plan, o.created_at,
                (SELECT count(*) FROM memberships m WHERE m.org_id = o.id) AS members,
                (SELECT count(*) FROM requests r WHERE r.org_id = o.id) AS requests
           FROM orgs o ORDER BY o.name`,
      );
      res.json({ orgs });
    }),
  );

  router.get(
    '/admin/users',
    route(async (req, res) => {
      requireStaff(req);
      const { q } = parse(z.object({ q: z.string().trim().max(80).optional() }), req.query);
      const { page, pageSize, limit, offset } = pageOf(req.query);
      const params: unknown[] = [];
      let where = 'TRUE';
      if (q) {
        params.push(`%${q.replace(/[\\%_]/g, (c) => `\\${c}`)}%`);
        where = `(u.name ILIKE $1 OR u.email ILIKE $1)`;
      }
      const total = await one<{ n: string }>(db, `SELECT count(*) AS n FROM users u WHERE ${where}`, params);
      params.push(limit, offset);
      const users = await many(
        db,
        `SELECT u.id, u.name, u.email, u.is_staff, u.locked, u.last_login_at, u.created_at,
                (SELECT string_agg(o.name, ', ' ORDER BY o.name) FROM memberships m JOIN orgs o ON o.id = m.org_id WHERE m.user_id = u.id) AS orgs
           FROM users u WHERE ${where} ORDER BY u.name LIMIT $${params.length - 1} OFFSET $${params.length}`,
        params,
      );
      res.json({ page, pageSize, total: Number(total?.n ?? 0), users });
    }),
  );

  router.post(
    '/admin/users/:id/lock',
    route(async (req, res) => {
      const p = requireStaff(req);
      const id = parse(Id, req.params.id);
      const { locked } = parse(z.object({ locked: z.boolean() }), req.body);
      const row = await one(db, 'UPDATE users SET locked = $1 WHERE id = $2 AND is_staff = false RETURNING id', [locked, id]);
      if (!row) throw notFound('User');
      if (locked) await db.query('DELETE FROM sessions WHERE user_id = $1', [id]);
      await audit(db, req, { orgId: null, actorId: p.user.id, action: locked ? 'staff.user_locked' : 'staff.user_unlocked', targetType: 'user', targetId: id });
      res.json({ ok: true });
    }),
  );

  return router;
}
