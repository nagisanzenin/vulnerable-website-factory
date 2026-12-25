import { Router } from 'express';
import { z } from 'zod';
import { Deps } from '../deps';
import { many, one, tx } from '../db/pool';
import { badRequest, conflict, forbidden, notFound, parse, route } from '../http/errors';
import { audit, Id, money, pageOf } from '../http/support';
import { requireOrg, requirePermission } from '../security/context';
import { randomToken, sha256 } from '../security/crypto';
import { manageableRoles, ROLE_LABELS, Role } from '../security/rbac';

export function orgRoutes({ db, slots }: Deps): Router {
  const router = Router();

  router.get(
    '/org',
    route(async (req, res) => {
      const p = requireOrg(req);
      const counts = await one<{ members: string; departments: string; vendors: string }>(
        db,
        `SELECT (SELECT count(*) FROM memberships WHERE org_id = $1 AND status = 'active') AS members,
                (SELECT count(*) FROM departments WHERE org_id = $1) AS departments,
                (SELECT count(*) FROM vendors WHERE org_id = $1) AS vendors`,
        [p.org.id],
      );
      res.json({
        org: { ...p.org, dual_approval_cents: money(p.org.dual_approval_cents) },
        counts: { members: Number(counts?.members), departments: Number(counts?.departments), vendors: Number(counts?.vendors) },
      });
    }),
  );

  router.patch(
    '/org',
    route(async (req, res) => {
      const p = requirePermission(req, 'settings.manage');
      const body = parse(
        z
          .object({
            name: z.string().trim().min(2).max(80).optional(),
            dual_approval_cents: z.number().int().min(0).max(100_000_000_00).optional(),
          })
          .strict(),
        req.body,
      );
      await db.query(
        'UPDATE orgs SET name = coalesce($1, name), dual_approval_cents = coalesce($2, dual_approval_cents) WHERE id = $3',
        [body.name ?? null, body.dual_approval_cents ?? null, p.org.id],
      );
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'org.settings_updated', metadata: body });
      res.json({ ok: true });
    }),
  );

  router.get(
    '/departments',
    route(async (req, res) => {
      const p = requireOrg(req);
      const rows = await many<{ id: string; name: string; code: string; budget_cents: string; committed_cents: string; restricted: boolean; members: string }>(
        db,
        `SELECT d.id, d.name, d.code, d.budget_cents, d.committed_cents, d.restricted,
                (SELECT count(*) FROM memberships m WHERE m.department_id = d.id AND m.status = 'active') AS members
           FROM departments d WHERE d.org_id = $1 ORDER BY d.name`,
        [p.org.id],
      );
      const budgets = p.permissions.has('budgets.view');
      res.json({
        departments: rows.map((d) => ({
          id: d.id,
          name: d.name,
          code: d.code,
          restricted: d.restricted,
          members: Number(d.members),
          ...(budgets ? { budget_cents: money(d.budget_cents), committed_cents: money(d.committed_cents) } : {}),
        })),
      });
    }),
  );

  const DepartmentInput = z.object({
    name: z.string().trim().min(2).max(60),
    code: z.string().trim().toUpperCase().regex(/^[A-Z0-9]{2,8}$/, 'Use 2-8 letters or digits'),
    budget_cents: z.number().int().min(0).max(100_000_000_00),
    restricted: z.boolean().default(false),
  });

  router.post(
    '/departments',
    route(async (req, res) => {
      const p = requirePermission(req, 'departments.manage');
      const body = parse(DepartmentInput, req.body);
      const row = await one<{ id: string }>(
        db,
        `INSERT INTO departments (org_id, name, code, budget_cents, restricted) VALUES ($1, $2, $3, $4, $5)
         ON CONFLICT (org_id, code) DO NOTHING RETURNING id`,
        [p.org.id, body.name, body.code, body.budget_cents, body.restricted],
      );
      if (!row) throw conflict('A department with that code already exists.');
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'department.created', targetType: 'department', targetId: row.id });
      res.status(201).json({ id: row.id });
    }),
  );

  router.patch(
    '/departments/:id',
    route(async (req, res) => {
      const p = requirePermission(req, 'departments.manage');
      const id = parse(Id, req.params.id);
      const body = parse(DepartmentInput.partial().strict(), req.body);
      let row;
      try {
        row = await one(
          db,
          `UPDATE departments SET name = coalesce($1, name), code = coalesce($2, code),
                  budget_cents = coalesce($3, budget_cents), restricted = coalesce($4, restricted)
            WHERE id = $5 AND org_id = $6 RETURNING id`,
          [body.name ?? null, body.code ?? null, body.budget_cents ?? null, body.restricted ?? null, id, p.org.id],
        );
      } catch (error) {
        if ((error as { code?: string }).code === '23505') {
          throw conflict('A department with that code already exists.');
        }
        throw error;
      }
      if (!row) throw notFound('Department');
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'department.updated', targetType: 'department', targetId: id, metadata: body });
      res.json({ ok: true });
    }),
  );

  router.get(
    '/members',
    route(async (req, res) => {
      const p = requirePermission(req, 'members.view');
      const { q, role } = parse(z.object({ q: z.string().trim().max(80).optional(), role: z.string().max(20).optional() }), req.query);
      const { page, pageSize, limit, offset } = pageOf(req.query);
      const params: unknown[] = [p.org.id];
      const where = ['m.org_id = $1'];
      if (q) {
        params.push(`%${q.replace(/[\\%_]/g, (c) => `\\${c}`)}%`);
        where.push(`(u.name ILIKE $${params.length} OR u.email ILIKE $${params.length})`);
      }
      if (role) {
        params.push(role);
        where.push(`m.role = $${params.length}`);
      }
      const clause = where.join(' AND ');
      const total = await one<{ n: string }>(db, `SELECT count(*) AS n FROM memberships m JOIN users u ON u.id = m.user_id WHERE ${clause}`, params);
      params.push(limit, offset);
      const rows = await many<{
        id: string; user_id: string; name: string; email: string; title: string; role: Role; status: string;
        department_id: string | null; department_name: string | null; approval_limit_cents: string; last_login_at: Date | null; created_at: Date;
      }>(
        db,
        `SELECT m.id, m.user_id, u.name, u.email, u.title, m.role, m.status, m.department_id, d.name AS department_name,
                m.approval_limit_cents, u.last_login_at, m.created_at
           FROM memberships m JOIN users u ON u.id = m.user_id LEFT JOIN departments d ON d.id = m.department_id
          WHERE ${clause} ORDER BY u.name LIMIT $${params.length - 1} OFFSET $${params.length}`,
        params,
      );
      const canManage = p.permissions.has('members.manage');
      const manageable = manageableRoles(p.membership.role);
      res.json({
        page,
        pageSize,
        total: Number(total?.n ?? 0),
        manageableRoles: canManage ? manageable : [],
        members: rows.map((m) => ({
          ...m,
          role_label: ROLE_LABELS[m.role],
          approval_limit_cents: money(m.approval_limit_cents),
          can_manage: canManage && manageable.includes(m.role) && m.user_id !== p.user.id,
        })),
      });
    }),
  );

  router.patch(
    '/members/:id',
    route(async (req, res) => {
      const p = requirePermission(req, 'members.manage');
      if (p.kind !== 'session') throw forbidden();
      const result = await tx(db, (client) =>
        slots['member.update'](client, {
          orgId: p.org.id,
          actor: { userId: p.user.id, role: p.membership.role },
          memberId: req.params.id,
          input: req.body,
        }),
      );
      await audit(db, req, {
        orgId: p.org.id,
        actorId: p.user.id,
        action: 'member.updated',
        targetType: 'membership',
        targetId: req.params.id,
        metadata: { changed: result.changed },
      });
      res.json({ ok: true, changed: result.changed });
    }),
  );

  router.get(
    '/invites',
    route(async (req, res) => {
      const p = requirePermission(req, 'members.manage');
      const rows = await many(
        db,
        `SELECT i.id, i.email, i.role, i.created_at, i.expires_at, u.name AS invited_by, d.name AS department_name
           FROM invites i JOIN users u ON u.id = i.invited_by LEFT JOIN departments d ON d.id = i.department_id
          WHERE i.org_id = $1 AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()
          ORDER BY i.created_at DESC`,
        [p.org.id],
      );
      res.json({ invites: rows });
    }),
  );

  router.post(
    '/invites',
    route(async (req, res) => {
      const p = requirePermission(req, 'members.manage');
      if (p.kind !== 'session') throw forbidden();
      const body = parse(
        z.object({
          email: z.string().trim().toLowerCase().email('Enter a valid email address').max(254),
          role: z.enum(['admin', 'approver', 'requester', 'auditor']),
          department_id: Id.nullable().optional(),
        }),
        req.body,
      );
      if (!manageableRoles(p.membership.role).includes(body.role)) throw forbidden('You cannot invite someone with that role.');
      if (body.department_id) {
        const dept = await one(db, 'SELECT 1 FROM departments WHERE id = $1 AND org_id = $2', [body.department_id, p.org.id]);
        if (!dept) throw badRequest('Choose a department from this workspace.', { department_id: 'Unknown department' });
      }
      const member = await one(
        db,
        'SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.org_id = $1 AND u.email = $2',
        [p.org.id, body.email],
      );
      if (member) throw conflict('That person is already a member of this workspace.');
      const token = randomToken();
      const row = await one<{ id: string }>(
        db,
        `INSERT INTO invites (org_id, email, role, department_id, token_hash, invited_by, expires_at)
         VALUES ($1, $2, $3, $4, $5, $6, now() + interval '7 days') RETURNING id`,
        [p.org.id, body.email, body.role, body.department_id ?? null, sha256(token), p.user.id],
      );
      const link = `/invite?token=${token}`;
      await db.query('INSERT INTO outbox_emails (to_email, subject, body) VALUES ($1, $2, $3)', [
        body.email,
        `${p.user.name} invited you to ${p.org.name}`,
        `${p.user.name} invited you to join ${p.org.name} as ${ROLE_LABELS[body.role]}.\n\nAccept within 7 days:\n${link}`,
      ]);
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'invite.created', targetType: 'invite', targetId: row!.id, metadata: { email: body.email, role: body.role } });
      res.status(201).json({ id: row!.id, link });
    }),
  );

  router.delete(
    '/invites/:id',
    route(async (req, res) => {
      const p = requirePermission(req, 'members.manage');
      const id = parse(Id, req.params.id);
      const row = await one(
        db,
        'UPDATE invites SET revoked_at = now() WHERE id = $1 AND org_id = $2 AND accepted_at IS NULL AND revoked_at IS NULL RETURNING id',
        [id, p.org.id],
      );
      if (!row) throw notFound('Invitation');
      await audit(db, req, { orgId: p.org.id, actorId: p.user.id, action: 'invite.revoked', targetType: 'invite', targetId: id });
      res.json({ ok: true });
    }),
  );

  return router;
}
