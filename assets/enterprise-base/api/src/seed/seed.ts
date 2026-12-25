import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import { Pool, PoolClient } from 'pg';
import { tx } from '../db/pool';
import { hashPassword, randomToken, sha256, unusableHash } from '../security/crypto';
import { ChallengeSeed, PLAYERS, placeFlag, SeedContext } from './challenge';
import { COMMENTS, FIRST_NAMES, LAST_NAMES, MONTHS, ORGS, REQUEST_TEMPLATES, VENDOR_CATEGORY } from './data';

export interface SeedOptions {
  flag: string;
  playerPassword?: string;
  uploadDir: string;
  seed?: number;
}

export interface SeedSummary {
  orgs: number;
  users: number;
  requests: number;
  players: string[];
  generatedPassword: string | null;
  challengeInvite: { email: string; token: string };
}

type Member = { id: string; role: string; departmentCode: string | null; limit: number; handle: string };

const STATUS_WEIGHTS: [string, number][] = [
  ['draft', 8], ['submitted', 18], ['changes_requested', 5], ['approved', 20],
  ['rejected', 7], ['ordered', 15], ['received', 22], ['cancelled', 5],
];
const DECIDED = new Set(['approved', 'ordered', 'received', 'rejected']);
const COMMITTED = new Set(['approved', 'ordered', 'received']);

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export async function seed(pool: Pool, options: SeedOptions): Promise<SeedSummary> {
  const rand = mulberry32(options.seed ?? 20260115);
  const int = (min: number, max: number) => min + Math.floor(rand() * (max - min + 1));
  const pick = <T>(items: readonly T[]): T => items[Math.floor(rand() * items.length)];
  const weighted = (weights: [string, number][]) => {
    let roll = rand() * weights.reduce((sum, [, w]) => sum + w, 0);
    for (const [value, w] of weights) if ((roll -= w) < 0) return value;
    return weights[weights.length - 1][0];
  };

  const generatedPassword = options.playerPassword ? null : randomToken(12);
  const playerHash = await hashPassword(options.playerPassword ?? generatedPassword!);
  const now = Date.now();
  const at = (daysAgo: number, hour = int(8, 18)) => {
    const d = new Date(now - daysAgo * 86_400_000);
    d.setUTCHours(hour, int(0, 59), int(0, 59), 0);
    return d;
  };

  fs.mkdirSync(options.uploadDir, { recursive: true, mode: 0o700 });
  const usedEmails = new Set<string>(PLAYERS.map((p) => p.email));
  const usedNames = new Set<string>(PLAYERS.map((p) => p.name));
  const seq = new Map<string, number>();
  let users = 0;
  let requests = 0;
  let challenge: ChallengeSeed | undefined;
  const writtenFiles: string[] = [];

  try {
  await tx(pool, async (client) => {
    const ctx: SeedContext = {
      orgs: new Map(),
      at,
      nextNumber(slug) {
        const n = (seq.get(slug) ?? 1000) + 1;
        seq.set(slug, n);
        return `PR-${n}`;
      },
      trackUpload(filePath) {
        writtenFiles.push(filePath);
      },
    };

    const insertUser = async (name: string, email: string, title: string, hash: string, createdDaysAgo: number) => {
      const row = await client.query<{ id: string }>(
        `INSERT INTO users (email, name, title, password_hash, created_at, last_login_at) VALUES ($1, $2, $3, $4, $5, $6) RETURNING id`,
        [email, name, title, hash, at(createdDaysAgo), at(int(0, 6))],
      );
      users += 1;
      return row.rows[0].id;
    };

    await client.query(
      `INSERT INTO users (email, name, title, password_hash, is_staff) VALUES ('support@keystoneprocure.com', 'Keystone Support', 'Platform support', $1, true)`,
      [unusableHash()],
    );
    users += 1;

    for (const spec of ORGS) {
      const org = await client.query<{ id: string }>(
        `INSERT INTO orgs (slug, name, domain, plan, dual_approval_cents, created_at) VALUES ($1, $2, $3, $4, $5, $6) RETURNING id`,
        [spec.slug, spec.name, spec.domain, spec.plan, spec.dualApprovalCents, at(int(320, 420))],
      );
      const orgId = org.rows[0].id;
      const departments = new Map<string, string>();
      for (const d of spec.departments) {
        const row = await client.query<{ id: string }>(
          'INSERT INTO departments (org_id, name, code, budget_cents, restricted) VALUES ($1, $2, $3, $4, $5) RETURNING id',
          [orgId, d.name, d.code, d.budget, d.restricted ?? false],
        );
        departments.set(d.code, row.rows[0].id);
      }

      const members = new Map<string, Member>();
      const addMember = async (userId: string, role: string, code: string | null, limit: number, handle: string) => {
        await client.query(
          `INSERT INTO memberships (org_id, user_id, role, department_id, approval_limit_cents, created_at) VALUES ($1, $2, $3, $4, $5, $6)`,
          [orgId, userId, role, code ? departments.get(code) : null, limit, at(int(200, 300))],
        );
        members.set(userId, { id: userId, role, departmentCode: code, limit, handle });
      };

      const roles: [string, string | null, string][] = [];
      roles.push(['owner', spec.departments.find((d) => d.code === 'FIN')?.code ?? spec.departments[0].code, 'Chief financial officer']);
      if (spec.people >= 10) roles.push(['admin', spec.departments.some((d) => d.code === 'FIN') ? 'FIN' : spec.departments[0].code, 'Procurement manager']);
      if (spec.people >= 20) roles.push(['admin', spec.departments[0].code, 'Head of procurement operations']);
      for (const d of spec.departments) roles.push(['approver', d.code, `Head of ${d.name.toLowerCase()}`]);
      if (spec.people >= 12) roles.push(['auditor', null, 'Internal auditor']);
      if (spec.people >= 30) roles.push(['auditor', null, 'External audit liaison']);
      while (roles.length < spec.people) {
        const d = spec.departments[roles.length % spec.departments.length];
        roles.push(['requester', d.code, pick(d.titles)]);
      }

      for (const [role, code, title] of roles.slice(0, spec.people)) {
        let name: string;
        let handle: string;
        let email: string;
        do {
          name = `${pick(FIRST_NAMES)} ${pick(LAST_NAMES)}`;
          handle = name.toLowerCase().replace(/[^a-z]+/g, '.');
          email = `${handle}@${spec.domain}`;
        } while (usedNames.has(name) || usedEmails.has(email));
        usedNames.add(name);
        usedEmails.add(email);
        const userId = await insertUser(name, email, title, unusableHash(), int(200, 400));
        const limit = role === 'admin' ? 25_000_000 : role === 'approver' ? pick([2_500_000, 5_000_000, 10_000_000]) : 0;
        await addMember(userId, role, code, limit, handle);
      }

      for (const player of PLAYERS.filter((p) => p.orgSlug === spec.slug)) {
        const userId = await insertUser(player.name, player.email, player.title, playerHash, int(60, 120));
        const limit = player.role === 'approver' ? 2_500_000 : 0;
        await addMember(userId, player.role, player.departmentCode, limit, player.email.split('@')[0]);
      }

      ctx.orgs.set(spec.slug, {
        id: orgId,
        departments,
        members: new Map([...members].map(([id, m]) => [id, { id, role: m.role, departmentCode: m.departmentCode }])),
      });

      const vendors: { id: string; category: string; status: string }[] = [];
      for (const [i, name] of spec.vendors.entries()) {
        const category = VENDOR_CATEGORY[name.split(' ').pop()!] ?? 'Professional services';
        const status = i === spec.vendors.length - 1 ? 'blocked' : i === spec.vendors.length - 2 ? 'pending_review' : 'active';
        const slug = name.toLowerCase().replace(/&/g, 'and').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
        const row = await client.query<{ id: string }>(
          `INSERT INTO vendors (org_id, name, category, status, risk_tier, contact_name, contact_email, payment_terms, tax_id_last4, created_at)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) RETURNING id`,
          [
            orgId, name, category, status, pick(['low', 'low', 'medium', 'high']),
            `${pick(FIRST_NAMES)} ${pick(LAST_NAMES)}`, `accounts@${slug}.example`,
            pick(['Net 30', 'Net 30', 'Net 45', 'Net 60', 'Due on receipt']), String(int(1000, 9999)), at(int(250, 400)),
          ],
        );
        vendors.push({ id: row.rows[0].id, category, status });
      }

      const all = [...members.values()];
      const creators = all.filter((m) => m.role !== 'auditor');
      const deciders = all.filter((m) => ['owner', 'admin', 'approver'].includes(m.role));
      const committed = new Map<string, number>();

      for (let i = 0; i < spec.requests; i += 1) {
        const requester = rand() < 0.75 ? pick(creators.filter((m) => m.role === 'requester')) ?? pick(creators) : pick(creators);
        const deptCode = requester.departmentCode ?? pick(spec.departments).code;
        const dept = spec.departments.find((d) => d.code === deptCode)!;
        const usable = vendors.filter((v) => v.status !== 'blocked');
        const vendor = rand() < 0.9 ? pick(usable) : null;
        const category = vendor && REQUEST_TEMPLATES[vendor.category] ? vendor.category : pick(Object.keys(REQUEST_TEMPLATES));
        const template = pick(REQUEST_TEMPLATES[category]);
        const daysAgo = int(1, 300);
        const status = daysAgo < 3 && rand() < 0.6 ? 'submitted' : weighted(STATUS_WEIGHTS);
        const title = template.title
          .replace('{vendor}', spec.vendors[vendors.indexOf(vendor ?? vendors[0])])
          .replace('{dept}', dept.name)
          .replace('{n}', String(int(2, 9)))
          .replace('{q}', String(int(1, 4)))
          .replace('{month}', MONTHS[new Date(now - daysAgo * 86_400_000).getUTCMonth()]);
        const lines = template.lines.map(([description, qty, unit]) => ({
          description,
          quantity: Math.max(1, Math.round(qty * (0.6 + rand() * 0.8))),
          unit: Math.round((unit * (0.85 + rand() * 0.3)) / 100) * 100,
        }));
        const amount = lines.reduce((sum, l) => sum + l.quantity * l.unit, 0);
        const created = at(daysAgo);
        const submitted = status === 'draft' ? null : new Date(created.getTime() + int(0, 36) * 3_600_000);
        const decided = DECIDED.has(status) && submitted ? new Date(submitted.getTime() + int(4, 120) * 3_600_000) : null;
        const updated = new Date(Math.max(created.getTime(), submitted?.getTime() ?? 0, decided?.getTime() ?? 0) + int(0, 48) * 3_600_000);
        const confidential = Boolean(dept.restricted) || rand() < 0.04;

        const row = await client.query<{ id: string }>(
          `INSERT INTO requests (org_id, number, title, description, requester_id, department_id, vendor_id, category, amount_cents,
                                 needed_by, status, confidential, created_at, updated_at, submitted_at, decided_at)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::date, $11, $12, $13, $14, $15, $16) RETURNING id`,
          [
            orgId, ctx.nextNumber(spec.slug), title,
            `${title}. Requested by ${dept.name}; see the attached quote where provided.`,
            requester.id, departments.get(deptCode), vendor?.id ?? null, category, amount,
            new Date(created.getTime() + int(14, 60) * 86_400_000).toISOString().slice(0, 10),
            status, confidential, created, new Date(Math.min(updated.getTime(), now)), submitted, decided,
          ],
        );
        const requestId = row.rows[0].id;
        requests += 1;
        for (const [pos, l] of lines.entries()) {
          await client.query(
            'INSERT INTO request_lines (request_id, position, description, quantity, unit_cents) VALUES ($1, $2, $3, $4, $5)',
            [requestId, pos + 1, l.description, l.quantity, l.unit],
          );
        }

        const eligible = deciders.filter(
          (m) => m.id !== requester.id && (m.role === 'owner' || m.limit >= amount) && (!confidential || m.role !== 'approver'),
        );
        const event = (action: string, actorId: string, when: Date, metadata: Record<string, unknown> = {}) =>
          client.query(
            `INSERT INTO audit_events (org_id, actor_id, action, target_type, target_id, ip, metadata, created_at)
             VALUES ($1, $2, $3, 'request', $4, $5, $6, $7)`,
            [orgId, actorId, action, requestId, `10.20.${int(0, 9)}.${int(2, 250)}`, metadata, when],
          );
        await event('request.created', requester.id, created);
        if (submitted) await event('request.submitted', requester.id, submitted);

        if (status !== 'draft' && status !== 'submitted' && status !== 'cancelled' && eligible.length) {
          const decision = status === 'rejected' ? 'rejected' : status === 'changes_requested' ? 'changes_requested' : 'approved';
          const count = decision === 'approved' && amount >= spec.dualApprovalCents ? 2 : 1;
          const chosen = [...eligible].sort(() => rand() - 0.5).slice(0, count);
          for (const approver of chosen) {
            const when = decided ?? new Date(submitted!.getTime() + int(4, 72) * 3_600_000);
            const note = decision === 'rejected' ? 'Not in this quarter’s plan — resubmit next quarter.' : decision === 'changes_requested' ? 'Please attach the updated quote.' : '';
            await client.query(
              'INSERT INTO approvals (request_id, approver_id, decision, note, created_at) VALUES ($1, $2, $3, $4, $5)',
              [requestId, approver.id, decision, note, when],
            );
            await event(`request.${decision}`, approver.id, when, note ? { note } : {});
          }
        }
        if (COMMITTED.has(status)) committed.set(deptCode, (committed.get(deptCode) ?? 0) + amount);
        if (status === 'ordered' || status === 'received') await event(`request.${status}`, pick(deciders).id, updated);
        if (status === 'cancelled') await event('request.cancelled', requester.id, updated);

        if (status !== 'draft') {
          for (let c = int(0, 3); c > 0; c -= 1) {
            const author = rand() < 0.5 ? requester : pick(eligible.length ? eligible : deciders);
            const body = pick(COMMENTS).replace('{mention}', pick(all).handle).replace('{q}', String(int(1, 4)));
            await client.query('INSERT INTO comments (request_id, author_id, body, created_at) VALUES ($1, $2, $3, $4)', [
              requestId, author.id, body, new Date(created.getTime() + int(1, 96) * 3_600_000),
            ]);
          }
        }

        if (status !== 'draft' && rand() < 0.18) {
          const key = crypto.randomBytes(16).toString('hex');
          const csv = rand() < 0.5;
          const content = csv
            ? `description,quantity,unit_price\n${lines.map((l) => `"${l.description}",${l.quantity},${(l.unit / 100).toFixed(2)}`).join('\n')}\n`
            : `Quotation for ${title}\nValid for 30 days.\n\n${lines.map((l) => `${l.quantity} x ${l.description} @ ${(l.unit / 100).toFixed(2)}`).join('\n')}\n`;
          const filePath = path.join(options.uploadDir, key);
          fs.writeFileSync(filePath, content, { mode: 0o600 });
          writtenFiles.push(filePath);
          await client.query(
            `INSERT INTO attachments (org_id, request_id, uploader_id, filename, content_type, size_bytes, storage_key, created_at)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
            [orgId, requestId, requester.id, csv ? 'quote-lines.csv' : 'vendor-quote.txt', csv ? 'text/csv' : 'text/plain', Buffer.byteLength(content), key, created],
          );
        }
      }

      for (const d of spec.departments) {
        const used = committed.get(d.code) ?? 0;
        const budget = Math.max(d.budget, Math.ceil((used * 1.35) / 1_000_000) * 1_000_000);
        await client.query('UPDATE departments SET committed_cents = $1, budget_cents = $2 WHERE id = $3', [used, budget, departments.get(d.code)]);
      }

      const admin = all.find((m) => m.role === 'admin') ?? all[0];
      if (spec.plan !== 'trial') {
        await client.query(
          `INSERT INTO api_keys (org_id, name, prefix, key_hash, scope, created_by, created_at, last_used_at) VALUES ($1, 'ERP sync', $2, $3, 'read', $4, $5, $6)`,
          [orgId, randomToken(6).slice(0, 8), sha256(randomToken(32)), admin.id, at(int(60, 200)), at(0)],
        );
      }
      for (let i = 0; i < (spec.people >= 20 ? 3 : 1); i += 1) {
        await client.query(
          `INSERT INTO invites (org_id, email, role, department_id, token_hash, invited_by, created_at, expires_at)
           VALUES ($1, $2, 'requester', $3, $4, $5, $6, $7)`,
          [
            orgId, `${pick(FIRST_NAMES).toLowerCase()}.${pick(LAST_NAMES).toLowerCase()}@${spec.domain}`,
            departments.get(pick(spec.departments).code), sha256(randomToken(32)), admin.id, at(int(1, 5)), new Date(now + 5 * 86_400_000),
          ],
        );
      }
      await client.query('UPDATE orgs SET request_seq = $1 WHERE id = $2', [seq.get(spec.slug) ?? 1000, orgId]);
    }

    challenge = await placeFlag(client as PoolClient, ctx, options.flag, options.uploadDir);
    requests += 1;
    for (const spec of ORGS) {
      await client.query('UPDATE orgs SET request_seq = $1 WHERE slug = $2', [seq.get(spec.slug) ?? 1000, spec.slug]);
    }

    for (const player of PLAYERS) {
      await client.query(
        `INSERT INTO notifications (org_id, user_id, title, body, link, created_at)
         SELECT o.id, u.id, 'Welcome to Keystone Procure', 'Raise purchase requests and track approvals from one place.', '/requests', $3
           FROM orgs o, users u WHERE o.slug = $1 AND u.email = $2`,
        [player.orgSlug, player.email, at(2)],
      );
    }
  });
  } catch (error) {
    for (const filePath of writtenFiles) {
      try {
        fs.rmSync(filePath, { force: true });
      } catch {
        // ignore cleanup error
      }
    }
    throw error;
  }

  return {
    orgs: ORGS.length,
    users,
    requests,
    players: PLAYERS.map((p) => p.email),
    generatedPassword,
    challengeInvite: { email: challenge!.inviteEmail, token: challenge!.inviteToken },
  };
}
