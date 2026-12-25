import { NextFunction, Request, Response } from 'express';
import { Pool } from 'pg';
import { Config } from '../config';
import { one } from '../db/pool';
import { forbidden, HttpError } from '../http/errors';
import { randomToken, safeEqual, sha256 } from './crypto';
import { API_KEY_PERMISSIONS, Permission, Role, ROLE_PERMISSIONS } from './rbac';

export const SESSION_COOKIE = 'ksid';
const TOUCH_INTERVAL_MS = 60_000;

export interface UserRow {
  id: string;
  email: string;
  name: string;
  title: string;
  is_staff: boolean;
}

export interface OrgRow {
  id: string;
  slug: string;
  name: string;
  domain: string;
  plan: string;
  currency: string;
  dual_approval_cents: string;
}

export interface MembershipRow {
  id: string;
  role: Role;
  department_id: string | null;
  approval_limit_cents: string;
}

export interface Principal {
  kind: 'session' | 'api_key';
  user: UserRow;
  org: OrgRow | null;
  membership: MembershipRow | null;
  permissions: Set<Permission>;
  sessionHash?: string;
  csrf?: string;
  apiKeyId?: string;
  apiKeyScope?: 'read' | 'write';
}

declare module 'express-serve-static-core' {
  interface Request {
    principal?: Principal;
  }
}

export function readCookie(req: Request, name: string): string | null {
  const header = req.headers.cookie;
  if (!header) return null;
  for (const part of header.split(';')) {
    const index = part.indexOf('=');
    if (index < 0) continue;
    if (part.slice(0, index).trim() === name) {
      try {
        return decodeURIComponent(part.slice(index + 1).trim());
      } catch {
        return null;
      }
    }
  }
  return null;
}

function cookieAttributes(config: Config, maxAgeSeconds: number): string {
  const attrs = [`Path=/`, `HttpOnly`, `SameSite=Lax`, `Max-Age=${maxAgeSeconds}`];
  if (config.cookieSecure) attrs.push('Secure');
  return attrs.join('; ');
}

export async function loadMembership(
  db: Pool,
  userId: string,
  orgId: string,
): Promise<{ org: OrgRow; membership: MembershipRow } | null> {
  const row = await one<OrgRow & { m_id: string; role: Role; department_id: string | null; approval_limit_cents: string }>(
    db,
    `SELECT o.id, o.slug, o.name, o.domain, o.plan, o.currency, o.dual_approval_cents,
            m.id AS m_id, m.role, m.department_id, m.approval_limit_cents
       FROM memberships m JOIN orgs o ON o.id = m.org_id
      WHERE m.user_id = $1 AND m.org_id = $2 AND m.status = 'active'`,
    [userId, orgId],
  );
  if (!row) return null;
  const { m_id, role, department_id, approval_limit_cents, ...org } = row;
  return { org, membership: { id: m_id, role, department_id, approval_limit_cents } };
}

export async function startSession(
  db: Pool,
  config: Config,
  req: Request,
  res: Response,
  userId: string,
  orgId: string | null,
): Promise<void> {
  const previous = readCookie(req, SESSION_COOKIE);
  if (previous) await db.query('DELETE FROM sessions WHERE id_hash = $1', [sha256(previous)]);
  const token = randomToken();
  const ttlSeconds = config.sessionTtlHours * 3600;
  await db.query(
    `INSERT INTO sessions (id_hash, user_id, org_id, csrf, ip, user_agent, expires_at)
     VALUES ($1, $2, $3, $4, $5, $6, now() + make_interval(secs => $7))`,
    [sha256(token), userId, orgId, randomToken(24), req.ip ?? '', String(req.headers['user-agent'] ?? '').slice(0, 300), ttlSeconds],
  );
  res.setHeader('Set-Cookie', `${SESSION_COOKIE}=${token}; ${cookieAttributes(config, ttlSeconds)}`);
}

export async function endSession(db: Pool, config: Config, req: Request, res: Response): Promise<void> {
  const token = readCookie(req, SESSION_COOKIE);
  if (token) await db.query('DELETE FROM sessions WHERE id_hash = $1', [sha256(token)]);
  res.setHeader('Set-Cookie', `${SESSION_COOKIE}=; ${cookieAttributes(config, 0)}`);
}

function permissionsFor(membership: MembershipRow | null): Set<Permission> {
  return new Set(membership ? ROLE_PERMISSIONS[membership.role] : []);
}

async function fromSession(db: Pool, token: string): Promise<Principal | null> {
  const hash = sha256(token);
  const row = await one<UserRow & { org_id: string | null; csrf: string; last_seen_at: Date }>(
    db,
    `SELECT u.id, u.email, u.name, u.title, u.is_staff, s.org_id, s.csrf, s.last_seen_at
       FROM sessions s JOIN users u ON u.id = s.user_id
      WHERE s.id_hash = $1 AND s.expires_at > now() AND u.locked = false`,
    [hash],
  );
  if (!row) return null;
  if (Date.now() - new Date(row.last_seen_at).getTime() > TOUCH_INTERVAL_MS) {
    await db.query('UPDATE sessions SET last_seen_at = now() WHERE id_hash = $1', [hash]);
  }
  const { org_id, csrf, last_seen_at: _seen, ...user } = row;
  const scoped = org_id ? await loadMembership(db, user.id, org_id) : null;
  return {
    kind: 'session',
    user,
    org: scoped?.org ?? null,
    membership: scoped?.membership ?? null,
    permissions: permissionsFor(scoped?.membership ?? null),
    sessionHash: hash,
    csrf,
  };
}

async function fromApiKey(db: Pool, key: string): Promise<Principal | null> {
  const row = await one<{ key_id: string; scope: 'read' | 'write'; org_id: string; created_by: string }>(
    db,
    `SELECT k.id AS key_id, k.scope, k.org_id, k.created_by
       FROM api_keys k WHERE k.key_hash = $1 AND k.revoked_at IS NULL`,
    [sha256(key)],
  );
  if (!row) return null;
  const creator = await one<UserRow>(
    db,
    'SELECT id, email, name, title, is_staff FROM users WHERE id = $1 AND locked = false',
    [row.created_by],
  );
  const scoped = creator ? await loadMembership(db, creator.id, row.org_id) : null;
  if (!creator || !scoped) return null;
  await db.query('UPDATE api_keys SET last_used_at = now() WHERE id = $1', [row.key_id]);
  const allowed = new Set(API_KEY_PERMISSIONS[row.scope]);
  const granted = [...permissionsFor(scoped.membership)].filter((p) => allowed.has(p));
  return {
    kind: 'api_key',
    user: creator,
    org: scoped.org,
    membership: scoped.membership,
    permissions: new Set(granted),
    apiKeyId: row.key_id,
    apiKeyScope: row.scope,
  };
}

const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export function authenticate(db: Pool) {
  return async (req: Request, _res: Response, next: NextFunction): Promise<void> => {
    try {
      const auth = req.headers.authorization;
      if (auth?.startsWith('Bearer ')) {
        const principal = await fromApiKey(db, auth.slice(7).trim());
        if (!principal) throw new HttpError(401, 'unauthenticated', 'That API key is not valid.');
        if (principal.kind === 'api_key' && principal.apiKeyScope === 'read' && UNSAFE.has(req.method)) {
          throw forbidden('This API key is read-only.');
        }
        req.principal = principal;
        return next();
      }
      const token = readCookie(req, SESSION_COOKIE);
      const principal = token ? await fromSession(db, token) : null;
      if (principal && UNSAFE.has(req.method)) {
        const sent = req.headers['x-csrf-token'];
        if (typeof sent !== 'string' || !safeEqual(sent, principal.csrf ?? '')) {
          throw new HttpError(403, 'csrf', 'Your session token is missing or stale. Reload the page and try again.');
        }
      }
      req.principal = principal ?? undefined;
      next();
    } catch (error) {
      next(error);
    }
  };
}

export function requireUser(req: Request): Principal {
  if (!req.principal) throw new HttpError(401, 'unauthenticated', 'Sign in to continue.');
  return req.principal;
}

export interface OrgPrincipal extends Principal {
  org: OrgRow;
  membership: MembershipRow;
}

export function requireOrg(req: Request): OrgPrincipal {
  const principal = requireUser(req);
  if (!principal.org || !principal.membership) {
    throw new HttpError(409, 'no_workspace', 'Choose a workspace to continue.');
  }
  return principal as OrgPrincipal;
}

export function requirePermission(req: Request, permission: Permission): OrgPrincipal {
  const principal = requireOrg(req);
  if (!principal.permissions.has(permission)) throw forbidden();
  return principal;
}

export function requireStaff(req: Request): Principal {
  const principal = requireUser(req);
  if (principal.kind !== 'session' || !principal.user.is_staff) throw forbidden();
  return principal;
}

export function requireSession(req: Request): Principal {
  const principal = requireUser(req);
  if (principal.kind !== 'session') throw forbidden('This action needs a signed-in user, not an API key.');
  return principal;
}
