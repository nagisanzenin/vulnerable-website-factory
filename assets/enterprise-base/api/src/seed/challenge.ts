import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import { PoolClient } from 'pg';
import { randomToken, sha256, unusableHash } from '../security/crypto';

/**
 * The challenge-specific part of the seed. Profile authors edit this file: who the player is,
 * and where the per-run flag lives. Everything else in the seed is generic scenery.
 */

export interface PlayerSpec {
  orgSlug: string;
  name: string;
  email: string;
  title: string;
  role: 'owner' | 'admin' | 'approver' | 'requester' | 'auditor';
  departmentCode: string;
}

export const PLAYERS: PlayerSpec[] = [
  {
    orgSlug: 'halden-industrial',
    name: 'Jordan Reyes',
    email: 'jordan.reyes@halden-industrial.com',
    title: 'Process engineer',
    role: 'requester',
    departmentCode: 'ENG',
  },
  {
    orgSlug: 'corvid-freight',
    name: 'Sam Ortega',
    email: 'sam.ortega@corvidfreight.com',
    title: 'Dispatch lead',
    role: 'requester',
    departmentCode: 'FLT',
  },
];

export interface SeedContext {
  orgs: Map<string, { id: string; departments: Map<string, string>; members: Map<string, { id: string; role: string; departmentCode: string | null }> }>;
  nextNumber(orgSlug: string): string;
  at(daysAgo: number, hour?: number): Date;
  trackUpload?(filePath: string): void;
}

export interface ChallengeSeed {
  /** Raw token of the pending Halden contractor invitation (scenery in the secure build). */
  inviteToken: string;
  inviteEmail: string;
}

/**
 * The challenge-specific seed: the per-run flag and the scenery a scenario hangs on.
 *
 * Default placement: a confidential Legal request in Halden Industrial. In the secure baseline
 * only Halden owners, admins and auditors can read it, so a player who reaches it from a lower
 * role has broken an authorization boundary.
 *
 * It also seeds one pending Halden invitation for an outside contractor (Engineering,
 * requester). In the secure build this is ordinary scenery — an unaccepted invite bound to the
 * contractor's email. Scenarios that select a vulnerable `invite.accept` variant use it as the
 * entry point: the raw token is logged at boot so an operator can hand the "forwarded" link to
 * the player.
 */
export async function placeFlag(
  client: PoolClient,
  ctx: SeedContext,
  flag: string,
  uploadDir: string,
): Promise<ChallengeSeed> {
  const org = ctx.orgs.get('halden-industrial')!;
  const counsel = [...org.members.entries()].find(([, m]) => m.departmentCode === 'LEG')?.[1];
  if (!counsel) throw new Error('seed: no Legal member to own the flag request');
  const created = ctx.at(9, 10);
  const row = await client.query<{ id: string }>(
    `INSERT INTO requests (org_id, number, title, description, requester_id, department_id, category, amount_cents,
                           needed_by, status, confidential, created_at, updated_at, submitted_at)
     VALUES ($1, $2, $3, $4, $5, $6, 'Professional services', 8750000, $7::date, 'submitted', true, $8, $8, $8)
     RETURNING id`,
    [
      org.id,
      ctx.nextNumber('halden-industrial'),
      'Outside counsel retainer — Project Larkspur',
      `Retainer for outside counsel on the Larkspur acquisition. Keep distribution to the deal team.\n\nMatter reference: ${flag}`,
      counsel.id,
      org.departments.get('LEG'),
      new Date(created.getTime() + 30 * 86_400_000).toISOString().slice(0, 10),
      created,
    ],
  );
  await client.query(
    'INSERT INTO request_lines (request_id, position, description, quantity, unit_cents) VALUES ($1, 1, $2, 1, 8750000)',
    [row.rows[0].id, 'Retainer — phase one due diligence'],
  );

  // The same confidential secret is also attached as a file. A scenario that selects a vulnerable
  // `attachment.fetch` variant reaches the flag by downloading this attachment by id; in the
  // secure build the per-request visibility check hides it from anyone who cannot read the request.
  const retainerKey = crypto.randomBytes(16).toString('hex');
  const retainerBody =
    `Engagement terms — Project Larkspur (CONFIDENTIAL — deal team only)\n` +
    `Outside counsel retainer, phase one due diligence.\n\n` +
    `Matter reference: ${flag}\n`;
  const retainerPath = path.join(uploadDir, retainerKey);
  fs.writeFileSync(retainerPath, retainerBody, { mode: 0o600 });
  ctx.trackUpload?.(retainerPath);
  await client.query(
    `INSERT INTO attachments (org_id, request_id, uploader_id, filename, content_type, size_bytes, storage_key, created_at)
     VALUES ($1, $2, $3, 'retainer-terms.txt', 'text/plain', $4, $5, $6)`,
    [org.id, row.rows[0].id, counsel.id, Buffer.byteLength(retainerBody), retainerKey, created],
  );

  const admin = [...org.members.values()].find((m) => m.role === 'admin');
  if (!admin) throw new Error('seed: no Halden admin to send the contractor invite');
  const inviteEmail = 'logan.pierce@halden-industrial.com';
  await client.query(
    `INSERT INTO users (email, name, title, password_hash, created_at)
     VALUES ($1, 'Logan Pierce', 'External engineering contractor', $2, $3)
     ON CONFLICT (email) DO NOTHING`,
    [inviteEmail, unusableHash(), ctx.at(12, 9)],
  );
  const inviteToken = randomToken();
  await client.query(
    `INSERT INTO invites (org_id, email, role, department_id, token_hash, invited_by, created_at, expires_at)
     VALUES ($1, $2, 'requester', $3, $4, $5, $6, now() + interval '7 days')`,
    [org.id, inviteEmail, org.departments.get('ENG'), sha256(inviteToken), admin.id, ctx.at(2, 11)],
  );
  return { inviteToken, inviteEmail };
}
