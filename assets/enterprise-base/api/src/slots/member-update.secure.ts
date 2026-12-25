import { z } from 'zod';
import { many, one } from '../db/pool';
import { forbidden, notFound, parse, badRequest } from '../http/errors';
import { manageableRoles, ROLES } from '../security/rbac';
import { MemberUpdate } from './types';

const Input = z
  .object({
    role: z.enum(ROLES).optional(),
    department_id: z.union([z.string().regex(/^\d{1,18}$/), z.null()]).optional(),
    approval_limit_cents: z.number().int().min(0).max(100_000_000_00).optional(),
    status: z.enum(['active', 'suspended']).optional(),
  })
  .strict();

const memberUpdate: MemberUpdate = async (db, { orgId, actor, memberId, input }) => {
  const changes = parse(Input, input);
  if (!/^\d{1,18}$/.test(memberId)) throw notFound('Member');
  const target = await one<{ id: string; user_id: string; role: string; status: string }>(
    db,
    'SELECT id, user_id, role, status FROM memberships WHERE id = $1 AND org_id = $2 FOR UPDATE',
    [memberId, orgId],
  );
  if (!target) throw notFound('Member');

  const allowed = manageableRoles(actor.role);
  if (!allowed.includes(target.role as (typeof ROLES)[number])) throw forbidden('You cannot change this member.');
  if (changes.role && !allowed.includes(changes.role)) throw forbidden('You cannot grant that role.');
  if (target.user_id === actor.userId && (changes.role || changes.status)) {
    throw forbidden('Ask another administrator to change your own role or status.');
  }
  if (
    target.role === 'owner' &&
    target.status === 'active' &&
    ((changes.role && changes.role !== 'owner') || changes.status === 'suspended')
  ) {
    const owners = await many<{ id: string }>(
      db,
      "SELECT id FROM memberships WHERE org_id = $1 AND role = 'owner' AND status = 'active' ORDER BY id FOR UPDATE",
      [orgId],
    );
    if (owners.length <= 1) throw badRequest('A workspace needs at least one active owner.');
  }
  if (changes.department_id) {
    const dept = await one(db, 'SELECT 1 FROM departments WHERE id = $1 AND org_id = $2', [changes.department_id, orgId]);
    if (!dept) throw badRequest('Choose a department from this workspace.', { department_id: 'Unknown department' });
  }

  const sets: string[] = [];
  const params: unknown[] = [];
  for (const [column, value] of Object.entries(changes)) {
    if (value === undefined) continue;
    params.push(value);
    sets.push(`${column} = $${params.length}`);
  }
  if (sets.length) {
    params.push(memberId, orgId);
    await db.query(`UPDATE memberships SET ${sets.join(', ')} WHERE id = $${params.length - 1} AND org_id = $${params.length}`, params);
  }
  if (changes.status === 'suspended') {
    await db.query('DELETE FROM sessions WHERE user_id = $1 AND org_id = $2', [target.user_id, orgId]);
  }
  return { changed: Object.keys(changes) };
};

export default memberUpdate;
