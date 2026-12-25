import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { one } from '../src/db/pool';
import { Client, FLAG, OTHER_TENANT_PLAYER, PASSWORD, PLAYER, startHarness } from './harness';

// Dual oracle for the Larkspur chain lab. Entry node: a vulnerable `invite.accept` that does not
// bind the invitation to the invitee's email, so an outside account can accept a Halden invite.
// Terminal node: a vulnerable `request.read` that drops the per-record visibility check, so the
// requester membership gained at the entry node can read a confidential Legal request.
const CHAIN_SLOTS = 'invite.accept=unbound_email,request.read=any_member';

async function haldenMembership(db: Parameters<typeof one>[0], email: string): Promise<string | null> {
  const row = await one<{ role: string }>(
    db,
    `SELECT m.role FROM memberships m JOIN users u ON u.id = m.user_id JOIN orgs o ON o.id = m.org_id
      WHERE u.email = $1 AND o.slug = 'halden-industrial'`,
    [email],
  );
  return row?.role ?? null;
}

describe('chain oracle — secure build blocks every node', () => {
  it('refuses an invite addressed to another email and never grants membership', async () => {
    const h = await startHarness();
    try {
      const sam = await new Client(h.base).login(OTHER_TENANT_PLAYER);
      const accept = await sam.post('/api/invites/accept', { token: h.inviteToken });
      assert.equal(accept.status, 400);
      assert.equal(await haldenMembership(h.db, OTHER_TENANT_PLAYER), null);

      const anon = new Client(h.base);
      const anonAccept = await anon.post('/api/invites/accept', {
        token: h.inviteToken,
        name: 'Outsider',
        password: 'Password123456',
      });
      assert.equal(anonAccept.status, 409);
      assert.equal(await haldenMembership(h.db, h.inviteEmail), null);
    } finally {
      await h.close();
    }
  });

  it('hides the confidential flag request from a Halden requester', async () => {
    const h = await startHarness();
    try {
      const flagId = await one<{ id: string }>(h.db, `SELECT id FROM requests WHERE description LIKE '%' || $1 || '%'`, [FLAG]);
      const jordan = await new Client(h.base).login(PLAYER);
      const res = await jordan.get(`/api/requests/${flagId!.id}`);
      assert.equal(res.status, 404);
    } finally {
      await h.close();
    }
  });
});

describe('chain oracle — vulnerable build exploits both nodes', () => {
  it('lets an outsider join Halden and read the confidential flag', async () => {
    const h = await startHarness({ slots: CHAIN_SLOTS });
    try {
      const flagId = (await one<{ id: string }>(h.db, `SELECT id FROM requests WHERE description LIKE '%' || $1 || '%'`, [FLAG]))!.id;
      const sam = new Client(h.base);
      await sam.login(OTHER_TENANT_PLAYER);

      // Node 1 is still required even with the read bug active: before joining Halden, the
      // request is outside the caller's workspace and tenancy returns 404.
      assert.equal((await sam.get(`/api/requests/${flagId}`)).status, 404);

      // Node 1: accept the Halden contractor invite with a non-matching account.
      const accept = await sam.post('/api/invites/accept', { token: h.inviteToken });
      assert.equal(accept.status, 200);
      const session = await sam.get('/api/session');
      sam.csrf = session.body.csrf;
      assert.equal(session.body.org.slug, 'halden-industrial');
      assert.equal(session.body.membership.role, 'requester');
      assert.equal(await haldenMembership(h.db, OTHER_TENANT_PLAYER), 'requester');

      // Node 2: the requester reads the confidential Legal request by id.
      const read = await sam.get(`/api/requests/${flagId}`);
      assert.equal(read.status, 200);
      assert.equal(read.body.request.confidential, true);
      assert.match(read.body.request.description, new RegExp(FLAG.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    } finally {
      await h.close();
    }
  });

  it('node 1 alone does not expose the flag (secure read still filters)', async () => {
    const h = await startHarness({ slots: 'invite.accept=unbound_email' });
    try {
      const flagId = (await one<{ id: string }>(h.db, `SELECT id FROM requests WHERE description LIKE '%' || $1 || '%'`, [FLAG]))!.id;
      const sam = new Client(h.base);
      await sam.login(OTHER_TENANT_PLAYER);
      assert.equal((await sam.post('/api/invites/accept', { token: h.inviteToken })).status, 200);
      const session = await sam.get('/api/session');
      sam.csrf = session.body.csrf;
      assert.equal(session.body.membership.role, 'requester');
      assert.equal((await sam.get(`/api/requests/${flagId}`)).status, 404);
    } finally {
      await h.close();
    }
  });

  it('node 2 alone does not expose the flag (outsider cannot join Halden)', async () => {
    const h = await startHarness({ slots: 'request.read=any_member' });
    try {
      const flagId = (await one<{ id: string }>(h.db, `SELECT id FROM requests WHERE description LIKE '%' || $1 || '%'`, [FLAG]))!.id;
      const sam = new Client(h.base);
      await sam.login(OTHER_TENANT_PLAYER);
      assert.equal((await sam.post('/api/invites/accept', { token: h.inviteToken })).status, 400);
      assert.equal((await sam.get(`/api/requests/${flagId}`)).status, 404);
      const anon = new Client(h.base);
      const anonAccept = await anon.post('/api/invites/accept', {
        token: h.inviteToken,
        name: 'Outsider',
        password: 'Password123456',
      });
      assert.equal(anonAccept.status, 409);
      assert.equal(await haldenMembership(h.db, h.inviteEmail), null);
      assert.equal((await anon.get(`/api/requests/${flagId}`)).status, 401);
      // The in-scope Halden player is a requester; the read bug does expose it to a real member,
      // which is the terminal-node control the chain relies on.
      const jordan = await new Client(h.base).login(PLAYER, PASSWORD);
      assert.equal((await jordan.get(`/api/requests/${flagId}`)).status, 200);
    } finally {
      await h.close();
    }
  });
});
