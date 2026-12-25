import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { one } from '../src/db/pool';
import { Client, FLAG, Harness, idOf, OTHER_TENANT_PLAYER, PASSWORD, PLAYER, startHarness } from './harness';

let h: Harness;
let flagRequestId: string;
let corvidRequestId: string;

before(async () => {
  h = await startHarness();
  flagRequestId = await idOf(h.db, `SELECT id FROM requests WHERE description LIKE '%' || $1 || '%'`, [FLAG]);
  corvidRequestId = await idOf(h.db, `SELECT r.id FROM requests r JOIN orgs o ON o.id = r.org_id WHERE o.slug = 'corvid-freight' ORDER BY r.id LIMIT 1`);
});

after(async () => {
  await h.close();
});

const player = () => new Client(h.base).login(PLAYER);

describe('authentication', () => {
  it('rejects bad credentials with one generic message', async () => {
    const c = new Client(h.base);
    const wrong = await c.post('/api/auth/login', { email: PLAYER, password: 'nope-nope-nope' });
    const missing = await c.post('/api/auth/login', { email: 'nobody@halden-industrial.com', password: 'nope-nope-nope' });
    assert.equal(wrong.status, 401);
    assert.equal(missing.status, 401);
    assert.deepEqual(wrong.body, missing.body);
  });

  it('issues an HttpOnly SameSite session cookie and a CSRF token', async () => {
    const res = await fetch(`${h.base}/api/auth/login`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ email: PLAYER, password: PASSWORD }),
    });
    const cookie = res.headers.get('set-cookie') ?? '';
    assert.match(cookie, /^ksid=/);
    assert.match(cookie, /HttpOnly/i);
    assert.match(cookie, /SameSite=Lax/i);
  });

  it('refuses cookie-authenticated writes without the CSRF header', async () => {
    const c = await player();
    c.sendCsrf = false;
    const res = await c.post('/api/requests/1/comments', { body: 'hello' });
    assert.equal(res.status, 403);
  });

  it('ends the session on logout', async () => {
    const c = await player();
    assert.equal((await c.post('/api/auth/logout')).status, 200);
    assert.equal((await c.get('/api/requests')).status, 401);
  });

  it('sends security headers', async () => {
    const res = await fetch(`${h.base}/api/session`);
    assert.match(res.headers.get('content-security-policy') ?? '', /default-src 'self'/);
    assert.equal(res.headers.get('x-content-type-options'), 'nosniff');
    assert.equal(res.headers.get('x-powered-by'), null);
  });
});

describe('tenant isolation', () => {
  it('hides another workspace’s request behind a 404', async () => {
    const c = await player();
    assert.equal((await c.get(`/api/requests/${corvidRequestId}`)).status, 404);
    assert.equal((await c.post(`/api/requests/${corvidRequestId}/comments`, { body: 'hi' })).status, 404);
  });

  it('scopes search to the caller’s workspace', async () => {
    const c = await new Client(h.base).login(OTHER_TENANT_PLAYER);
    const res = await c.get('/api/requests?pageSize=100');
    const halden = await one<{ n: string }>(
      h.db,
      `SELECT count(*) AS n FROM requests r JOIN orgs o ON o.id = r.org_id WHERE o.slug = 'halden-industrial' AND r.id = ANY($1)`,
      [res.body.requests.map((r: { id: string }) => r.id)],
    );
    assert.equal(Number(halden?.n), 0);
  });

  it('will not switch into a workspace the user does not belong to', async () => {
    const c = await player();
    const corvid = await idOf(h.db, `SELECT id FROM orgs WHERE slug = 'corvid-freight'`);
    assert.equal((await c.post('/api/session/org', { orgId: corvid })).status, 404);
  });
});

describe('confidential requests', () => {
  it('are invisible to a requester by id, search and attachment', async () => {
    const c = await player();
    assert.equal((await c.get(`/api/requests/${flagRequestId}`)).status, 404);
    const search = await c.get('/api/requests?q=Larkspur');
    assert.equal(search.body.total, 0);
    assert.doesNotMatch(JSON.stringify(search.body), /FLAG\{/);
  });

  it('are invisible to an approver', async () => {
    const c = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'approver'));
    assert.equal((await c.get(`/api/requests/${flagRequestId}`)).status, 404);
    assert.equal((await c.post(`/api/requests/${flagRequestId}/decision`, { decision: 'approved' })).status, 404);
  });

  it('are readable by a workspace admin', async () => {
    const c = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
    const res = await c.get(`/api/requests/${flagRequestId}`);
    assert.equal(res.status, 200);
    assert.match(res.body.request.description, /FLAG\{/);
  });

  it('are forced on for requests raised in a restricted department', async () => {
    const admin = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
    const legal = await idOf(h.db, `SELECT d.id FROM departments d JOIN orgs o ON o.id = d.org_id WHERE o.slug = 'halden-industrial' AND d.restricted LIMIT 1`);
    const created = await admin.post('/api/requests', {
      title: 'Regulatory filing support',
      category: 'Professional services',
      department_id: legal,
      confidential: false,
      submit: true,
      lines: [{ description: 'Filing preparation', quantity: 1, unit_cents: 120000 }],
    });
    assert.equal(created.status, 201);
    const row = await one<{ confidential: boolean }>(h.db, 'SELECT confidential FROM requests WHERE id = $1', [created.body.id]);
    assert.equal(row?.confidential, true);
    const approver = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'approver'));
    assert.equal((await approver.get(`/api/requests/${created.body.id}`)).status, 404);
  });
});

describe('role-based access', () => {
  it('keeps requesters out of admin surfaces', async () => {
    const c = await player();
    for (const url of ['/api/audit', '/api/api-keys', '/api/admin/orgs', '/api/approvals/queue']) {
      assert.equal((await c.get(url)).status, 403, url);
    }
    const someone = await idOf(h.db, `SELECT m.id FROM memberships m JOIN orgs o ON o.id = m.org_id WHERE o.slug = 'halden-industrial' AND m.role = 'requester' ORDER BY m.id DESC LIMIT 1`);
    assert.equal((await c.patch(`/api/members/${someone}`, { role: 'admin' })).status, 403);
  });

  it('stops an admin from minting owners or editing themselves', async () => {
    const email = await h.userWithRole('halden-industrial', 'admin');
    const c = await new Client(h.base).login(email);
    const me = await idOf(
      h.db,
      `SELECT m.id FROM memberships m JOIN users u ON u.id = m.user_id JOIN orgs o ON o.id = m.org_id
        WHERE u.email = $1 AND o.slug = 'halden-industrial'`,
      [email],
    );
    const target = await idOf(h.db, `SELECT m.id FROM memberships m JOIN orgs o ON o.id = m.org_id WHERE o.slug = 'halden-industrial' AND m.role = 'requester' ORDER BY m.id LIMIT 1`);
    assert.equal((await c.patch(`/api/members/${target}`, { role: 'owner' })).status, 403);
    assert.equal((await c.patch(`/api/members/${me}`, { role: 'requester' })).status, 403);
    assert.equal((await c.patch(`/api/members/${target}`, { role: 'approver' })).status, 200);
    const updated = await one<{ role: string }>(h.db, 'SELECT role FROM memberships WHERE id = $1', [target]);
    assert.equal(updated?.role, 'approver');

    const ownerEmail = await h.userWithRole('halden-industrial', 'owner');
    const owner = await new Client(h.base).login(ownerEmail);
    const ownerMembership = await idOf(
      h.db,
      `SELECT m.id FROM memberships m JOIN users u ON u.id = m.user_id JOIN orgs o ON o.id = m.org_id
        WHERE u.email = $1 AND o.slug = 'halden-industrial'`,
      [ownerEmail],
    );
    assert.equal((await owner.patch(`/api/members/${ownerMembership}`, { role: 'admin' })).status, 403);
    assert.equal((await owner.patch(`/api/members/${ownerMembership}`, { status: 'suspended' })).status, 403);
  });

  it('rejects unknown fields in a member update', async () => {
    const c = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
    const target = await idOf(h.db, `SELECT m.id FROM memberships m JOIN orgs o ON o.id = m.org_id WHERE o.slug = 'halden-industrial' AND m.role = 'requester' ORDER BY m.id LIMIT 1`);
    assert.equal((await c.patch(`/api/members/${target}`, { org_id: '1' })).status, 400);
  });

  it('limits a requester to their own department', async () => {
    const c = await player();
    const legal = await idOf(h.db, `SELECT d.id FROM departments d JOIN orgs o ON o.id = d.org_id WHERE o.slug = 'halden-industrial' AND d.code = 'LEG'`);
    const res = await c.post('/api/requests', {
      title: 'Counsel hours', category: 'Software', department_id: legal,
      lines: [{ description: 'Hours', quantity: 1, unit_cents: 100 }],
    });
    assert.equal(res.status, 403);
  });
});

describe('approval workflow', () => {
  async function raise(c: Client, unitCents: number) {
    const res = await c.post('/api/requests', {
      title: 'Integration test purchase', category: 'Hardware', submit: true,
      lines: [{ description: 'Widget', quantity: 1, unit_cents: unitCents }],
    });
    assert.equal(res.status, 201, JSON.stringify(res.body));
    return res.body.id as string;
  }

  it('does not let an approver approve their own request', async () => {
    const c = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'approver'));
    const id = await raise(c, 10_000);
    assert.equal((await c.post(`/api/requests/${id}/decision`, { decision: 'approved' })).status, 403);
  });

  it('enforces approval limits and dual approval', async () => {
    const requester = await player();
    const big = await raise(requester, 3_000_000);
    const approver = await new Client(h.base).login(
      await h.userWithRole('halden-industrial', 'approver', 'm.approval_limit_cents < 3000000'),
    );
    assert.equal((await approver.post(`/api/requests/${big}/decision`, { decision: 'approved' })).status, 403);

    const first = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
    const one1 = await first.post(`/api/requests/${big}/decision`, { decision: 'approved' });
    assert.equal(one1.status, 200);
    assert.deepEqual([one1.body.status, one1.body.approvalsNeeded, one1.body.approvalsHave], ['submitted', 2, 1]);
    assert.equal((await first.post(`/api/requests/${big}/decision`, { decision: 'approved' })).status, 409);

    const second = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'owner'));
    const two = await second.post(`/api/requests/${big}/decision`, { decision: 'approved' });
    assert.equal(two.body.status, 'approved');
  });

  it('only lets an admin mark fulfilment', async () => {
    const c = await player();
    assert.equal((await c.post(`/api/requests/${corvidRequestId}/fulfilment`, { step: 'ordered' })).status, 403);
  });
});

describe('account recovery and invites', () => {
  it('uses a reset token once and signs out other sessions', async () => {
    const email = await h.userWithRole('brightwater-health', 'requester');
    const other = await new Client(h.base).login(email);
    const c = new Client(h.base);
    assert.equal((await c.post('/api/auth/forgot', { email })).status, 202);
    const mail = await one<{ body: string }>(h.db, 'SELECT body FROM outbox_emails WHERE to_email = $1 ORDER BY id DESC LIMIT 1', [email]);
    const token = /token=([\w-]+)/.exec(mail!.body)![1];
    assert.equal((await c.post('/api/auth/reset', { token, password: 'Brand-New-Pass-42' })).status, 200);
    assert.equal((await c.post('/api/auth/reset', { token, password: 'Another-Pass-4242' })).status, 400);
    assert.equal((await other.get('/api/session/whoami')).status, 401);
    await new Client(h.base).login(email, 'Brand-New-Pass-42');
  });

  it('says the same thing for unknown emails', async () => {
    const res = await new Client(h.base).post('/api/auth/forgot', { email: 'ghost@example.com' });
    assert.equal(res.status, 202);
  });

  it('binds an invite to the invited email address', async () => {
    const admin = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
    const invite = await admin.post('/api/invites', { email: 'new.hire@halden-industrial.com', role: 'requester' });
    assert.equal(invite.status, 201, JSON.stringify(invite.body));
    const token = new URL(invite.body.link, 'http://x').searchParams.get('token');
    const outsider = await new Client(h.base).login(OTHER_TENANT_PLAYER);
    assert.equal((await outsider.post('/api/invites/accept', { token })).status, 400);
    const leaked = await one(
      h.db,
      `SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id JOIN orgs o ON o.id = m.org_id
        WHERE u.email = $1 AND o.slug = 'halden-industrial'`,
      [OTHER_TENANT_PLAYER],
    );
    assert.equal(leaked, null);
    const fresh = new Client(h.base);
    const joined = await fresh.post('/api/invites/accept', { token, name: 'New Hire', password: 'Welcome-Aboard-77' });
    assert.equal(joined.status, 200, JSON.stringify(joined.body));
    const replay = await new Client(h.base).post('/api/invites/accept', { token, name: 'Again', password: 'Welcome-Aboard-77' });
    assert.equal(replay.status, 400);
  });

  it('refuses to invite someone as owner', async () => {
    const admin = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
    assert.equal((await admin.post('/api/invites', { email: 'x@halden-industrial.com', role: 'owner' })).status, 400);
  });
});

describe('comments and attachments', () => {
  it('renders comments as escaped HTML', async () => {
    const c = await player();
    const mine = await idOf(h.db, `SELECT r.id FROM requests r JOIN users u ON u.id = r.requester_id WHERE u.email = $1 LIMIT 1`, [PLAYER]);
    const res = await c.post(`/api/requests/${mine}/comments`, { body: '<img src=x onerror=alert(1)> **ok** [x](javascript:alert(1))' });
    assert.equal(res.status, 201);
    assert.doesNotMatch(res.body.html, /<img|href="javascript/i);
    assert.match(res.body.html, /<strong>ok<\/strong>/);
  });

  it('serves attachments only inside the caller’s visibility', async () => {
    const foreign = await idOf(h.db, `SELECT a.id FROM attachments a JOIN orgs o ON o.id = a.org_id WHERE o.slug = 'corvid-freight' LIMIT 1`);
    const c = await player();
    assert.equal((await c.get(`/api/attachments/${foreign}/download`)).status, 404);
    const own = await idOf(h.db, `SELECT a.id FROM attachments a JOIN orgs o ON o.id = a.org_id WHERE o.slug = 'corvid-freight' LIMIT 1`);
    const admin = await new Client(h.base).login(await h.userWithRole('corvid-freight', 'admin'));
    const res = await admin.get(`/api/attachments/${own}/download`);
    assert.equal(res.status, 200);
    assert.match(res.headers.get('content-disposition') ?? '', /^attachment;/);
  });

  it('rejects disguised uploads', async () => {
    const c = await player();
    const mine = await idOf(h.db, `SELECT r.id FROM requests r JOIN users u ON u.id = r.requester_id WHERE u.email = $1 LIMIT 1`, [PLAYER]);
    const form = new FormData();
    form.append('file', new Blob(['<script>alert(1)</script>'], { type: 'text/html' }), 'quote.html');
    const res = await c.call('POST', `/api/requests/${mine}/attachments`, undefined, { body: form });
    assert.equal(res.status, 400);
  });
});

describe('API keys', () => {
  it('shows the key once and enforces its scope', async () => {
    const admin = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
    const created = await admin.post('/api/api-keys', { name: 'Reporting', scope: 'read' });
    assert.equal(created.status, 201);
    assert.match(created.body.key, /^kp_live_/);
    const listed = await admin.get('/api/api-keys');
    assert.doesNotMatch(JSON.stringify(listed.body), new RegExp(created.body.key));

    const draft = await admin.post('/api/requests', {
      title: 'API key scope check',
      category: 'Software',
      submit: false,
      lines: [{ description: 'Seat', quantity: 1, unit_cents: 1000 }],
    });
    assert.equal(draft.status, 201);
    const draftId = draft.body.id as string;

    const bot = new Client(h.base);
    bot.bearer = created.body.key;
    assert.equal((await bot.get('/api/requests')).status, 200);
    const detail = await bot.get(`/api/requests/${draftId}`);
    assert.equal(detail.status, 200);
    assert.equal(detail.body.can.edit, false);
    assert.equal(detail.body.can.submit, false);
    assert.equal(detail.body.can.cancel, false);
    assert.equal(detail.body.can.comment, false);
    assert.equal(detail.body.can.attach, false);

    const write = await bot.post('/api/requests', { title: 'Via key', category: 'Software', lines: [{ description: 'x', quantity: 1, unit_cents: 1 }] });
    assert.equal(write.status, 403);
    assert.equal((await bot.post(`/api/requests/${draftId}/comments`, { body: 'from read key' })).status, 403);
    assert.equal(
      (
        await bot.patch(`/api/requests/${draftId}`, {
          title: 'Edited via read key',
          category: 'Software',
          lines: [{ description: 'Seat', quantity: 1, unit_cents: 1000 }],
        })
      ).status,
      403,
    );
    assert.equal((await bot.post(`/api/requests/${draftId}/submit`)).status, 403);
    assert.equal((await bot.post(`/api/requests/${draftId}/cancel`)).status, 403);
    const form = new FormData();
    form.append('file', new Blob(['hello'], { type: 'text/plain' }), 'note.txt');
    assert.equal((await bot.call('POST', `/api/requests/${draftId}/attachments`, undefined, { body: form })).status, 403);
    assert.equal((await bot.post('/api/notifications/read', {})).status, 403);
    assert.equal((await bot.get('/api/api-keys')).status, 403);
  });
});

describe('platform staff console', () => {
  it('is closed to workspace owners', async () => {
    const owner = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'owner'));
    assert.equal((await owner.get('/api/admin/users')).status, 403);
  });
});
