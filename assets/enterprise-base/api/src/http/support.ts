import { Request } from 'express';
import { z } from 'zod';
import { Queryable } from '../db/pool';
import { OrgPrincipal } from '../security/context';
import { Viewer } from '../slots/types';
import { parse } from './errors';

export interface AuditEntry {
  orgId: string | null;
  actorId: string | null;
  action: string;
  targetType?: string;
  targetId?: string | number;
  metadata?: Record<string, unknown>;
}

export async function audit(db: Queryable, req: Request, entry: AuditEntry): Promise<void> {
  const metadata = { ...(entry.metadata ?? {}) };
  if (req.principal?.kind === 'api_key') metadata.via = `api_key:${req.principal.apiKeyId}`;
  await db.query(
    `INSERT INTO audit_events (org_id, actor_id, action, target_type, target_id, ip, metadata)
     VALUES ($1, $2, $3, $4, $5, $6, $7)`,
    [entry.orgId, entry.actorId, entry.action, entry.targetType ?? '', String(entry.targetId ?? ''), req.ip ?? '', metadata],
  );
}

export async function notify(
  db: Queryable,
  orgId: string,
  userIds: string[],
  note: { title: string; body?: string; link?: string },
): Promise<void> {
  for (const userId of new Set(userIds)) {
    await db.query('INSERT INTO notifications (org_id, user_id, title, body, link) VALUES ($1, $2, $3, $4, $5)', [
      orgId,
      userId,
      note.title,
      note.body ?? '',
      note.link ?? '',
    ]);
  }
}

const Page = z.object({
  page: z.coerce.number().int().min(1).max(10_000).default(1),
  pageSize: z.coerce.number().int().min(1).max(100).default(25),
});

export function pageOf(query: unknown): { page: number; pageSize: number; limit: number; offset: number } {
  const { page, pageSize } = parse(Page, query);
  return { page, pageSize, limit: pageSize, offset: (page - 1) * pageSize };
}

export const Id = z.string().regex(/^\d{1,18}$/, 'Invalid id');

export function viewerOf(principal: OrgPrincipal): Viewer {
  const { membership } = principal;
  return { userId: principal.user.id, role: membership.role, departmentId: membership.department_id };
}

export function money(cents: string | number | bigint | null): number | null {
  return cents === null ? null : Number(cents);
}
