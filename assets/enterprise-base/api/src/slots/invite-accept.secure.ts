import { one } from '../db/pool';
import { badRequest, conflict } from '../http/errors';
import { sha256 } from '../security/crypto';
import { Role } from '../security/rbac';
import { InviteAccept } from './types';

const inviteAccept: InviteAccept = async (db, { token, user }) => {
  const invite = await one<{ id: string; org_id: string; email: string; role: Role; department_id: string | null }>(
    db,
    `UPDATE invites SET accepted_at = now()
      WHERE token_hash = $1 AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now()
        AND lower(email) = lower($2)
      RETURNING id, org_id, email, role, department_id`,
    [sha256(token), user.email],
  );
  if (!invite) throw badRequest('This invitation is invalid, expired, or meant for a different email address.');
  const existing = await one(db, 'SELECT 1 FROM memberships WHERE org_id = $1 AND user_id = $2', [invite.org_id, user.id]);
  if (existing) throw conflict('You are already a member of this workspace.');
  await db.query(
    `INSERT INTO memberships (org_id, user_id, role, department_id, approval_limit_cents)
     VALUES ($1, $2, $3, $4, $5)`,
    [invite.org_id, user.id, invite.role, invite.department_id, invite.role === 'approver' ? 1_000_000 : 0],
  );
  return { orgId: invite.org_id, role: invite.role };
};

export default inviteAccept;
