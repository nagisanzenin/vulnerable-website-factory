import fs from 'fs';
import os from 'os';
import path from 'path';
import { AddressInfo } from 'net';
import { Server } from 'http';
import { Pool } from 'pg';
import { createApp } from '../src/app';
import { Config } from '../src/config';
import { createPool, migrate, one } from '../src/db/pool';
import { hashPassword } from '../src/security/crypto';
import { seed } from '../src/seed/seed';
import { loadSlots } from '../src/slots';

export const FLAG = 'FLAG{integration_test_flag_0123456789abcdef}';
export const PASSWORD = 'Player-Pass-2026';
export const PLAYER = 'jordan.reyes@halden-industrial.com';
export const OTHER_TENANT_PLAYER = 'sam.ortega@corvidfreight.com';

export interface Harness {
  db: Pool;
  base: string;
  uploadDir: string;
  inviteToken: string;
  inviteEmail: string;
  close(): Promise<void>;
  /** Give a seeded user a known password and return their email. */
  userWithRole(orgSlug: string, role: string, extra?: string): Promise<string>;
}

export async function startHarness(env: { slots?: string } = {}): Promise<Harness> {
  const databaseUrl = process.env.TEST_DATABASE_URL;
  if (!databaseUrl) throw new Error('Set TEST_DATABASE_URL to a disposable Postgres database (it is wiped).');
  const db = createPool(databaseUrl);
  await db.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public;');
  await migrate(db);
  const uploadDir = fs.mkdtempSync(path.join(os.tmpdir(), 'keystone-uploads-'));
  const summary = await seed(db, { flag: FLAG, playerPassword: PASSWORD, uploadDir });

  const config: Config = {
    databaseUrl,
    port: 0,
    cookieSecure: false,
    trustProxy: false,
    allowSignup: true,
    sessionTtlHours: 12,
    uploadDir,
    maxUploadBytes: 1024 * 1024,
    webDir: path.join(uploadDir, 'no-web'),
    productName: 'Keystone Procure',
  };
  process.env.RATE_LIMIT_SCALE = '1000';
  const app = createApp({ db, config, slots: loadSlots(env.slots ?? '') });
  const server: Server = await new Promise((resolve) => {
    const s = app.listen(0, '127.0.0.1', () => resolve(s));
  });
  const { port } = server.address() as AddressInfo;
  const knownHash = await hashPassword(PASSWORD);

  return {
    db,
    base: `http://127.0.0.1:${port}`,
    uploadDir,
    inviteToken: summary.challengeInvite.token,
    inviteEmail: summary.challengeInvite.email,
    async close() {
      await new Promise((resolve) => server.close(resolve));
      await db.end();
      fs.rmSync(uploadDir, { recursive: true, force: true });
    },
    async userWithRole(orgSlug, role, extra = 'TRUE') {
      const row = await one<{ id: string; email: string }>(
        db,
        `SELECT u.id, u.email FROM users u JOIN memberships m ON m.user_id = u.id JOIN orgs o ON o.id = m.org_id
          WHERE o.slug = $1 AND m.role = $2 AND m.status = 'active' AND ${extra} ORDER BY u.id LIMIT 1`,
        [orgSlug, role],
      );
      if (!row) throw new Error(`no ${role} in ${orgSlug}`);
      await db.query('UPDATE users SET password_hash = $1 WHERE id = $2', [knownHash, row.id]);
      return row.email;
    },
  };
}

export interface Reply<T = any> {
  status: number;
  body: T;
  headers: Headers;
}

/** A browser-like client: keeps the session cookie and sends the CSRF header on writes. */
export class Client {
  cookie = '';
  csrf = '';
  bearer = '';
  sendCsrf = true;

  constructor(private readonly base: string) {}

  async call<T = any>(method: string, url: string, body?: unknown, init: RequestInit = {}): Promise<Reply<T>> {
    const headers = new Headers(init.headers);
    if (this.cookie) headers.set('cookie', this.cookie);
    if (this.bearer) headers.set('authorization', `Bearer ${this.bearer}`);
    if (this.sendCsrf && this.csrf && method !== 'GET') headers.set('x-csrf-token', this.csrf);
    let payload = init.body;
    if (body !== undefined) {
      headers.set('content-type', 'application/json');
      payload = JSON.stringify(body);
    }
    const res = await fetch(this.base + url, { ...init, method, headers, body: payload, redirect: 'manual' });
    const setCookie = res.headers.get('set-cookie');
    if (setCookie) {
      const pair = setCookie.split(';')[0];
      this.cookie = pair.endsWith('=') ? '' : pair;
    }
    const type = res.headers.get('content-type') ?? '';
    const parsed = type.includes('json') ? await res.json() : await res.text();
    return { status: res.status, body: parsed as T, headers: res.headers };
  }

  get<T = any>(url: string) {
    return this.call<T>('GET', url);
  }
  post<T = any>(url: string, body?: unknown) {
    return this.call<T>('POST', url, body ?? {});
  }
  patch<T = any>(url: string, body?: unknown) {
    return this.call<T>('PATCH', url, body ?? {});
  }
  delete<T = any>(url: string) {
    return this.call<T>('DELETE', url);
  }

  async login(email: string, password = PASSWORD): Promise<this> {
    const res = await this.post('/api/auth/login', { email, password });
    if (res.status !== 200) throw new Error(`login ${email} failed: ${res.status} ${JSON.stringify(res.body)}`);
    const session = await this.get('/api/session');
    this.csrf = session.body.csrf;
    return this;
  }
}

export async function idOf(db: Pool, sql: string, params: unknown[] = []): Promise<string> {
  const row = await one<{ id: string }>(db, sql, params);
  if (!row) throw new Error(`no row for: ${sql}`);
  return row.id;
}
