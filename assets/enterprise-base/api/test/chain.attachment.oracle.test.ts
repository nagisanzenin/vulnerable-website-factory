import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { one } from '../src/db/pool';
import { Client, FLAG, OTHER_TENANT_PLAYER, PASSWORD, PLAYER, startHarness } from './harness';

// Dual oracle for the Larkspur retainer-file chain. Entry node: a vulnerable `invite.accept` that
// does not bind the invitation to the invitee's email, so an outside account can accept a Halden
// invite. Terminal node: a vulnerable `attachment.fetch` that drops the per-request visibility
// check, so the requester membership gained at the entry node can download a confidential
// attachment (the retainer terms file) by id.
const CHAIN_SLOTS = 'invite.accept=unbound_email,attachment.fetch=any_member';

async function retainerAttachmentId(db: Parameters<typeof one>[0]): Promise<string> {
  const row = await one<{ id: string }>(
    db,
    `SELECT a.id FROM attachments a JOIN requests r ON r.id = a.request_id
      WHERE a.filename = 'retainer-terms.txt' AND r.description LIKE '%' || $1 || '%'`,
    [FLAG],
  );
  if (!row) throw new Error('retainer attachment not seeded');
  return row.id;
}

async function haldenMembership(db: Parameters<typeof one>[0], email: string): Promise<string | null> {
  const row = await one<{ role: string }>(
    db,
    `SELECT m.role FROM memberships m JOIN users u ON u.id = m.user_id JOIN orgs o ON o.id = m.org_id
      WHERE u.email = $1 AND o.slug = 'halden-industrial'`,
    [email],
  );
  return row?.role ?? null;
}

describe('attachment chain oracle — secure build blocks every node', () => {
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

  it('hides the confidential retainer attachment from a Halden requester', async () => {
    const h = await startHarness();
    try {
      const attId = await retainerAttachmentId(h.db);
      const jordan = await new Client(h.base).login(PLAYER);
      const res = await jordan.get(`/api/attachments/${attId}/download`);
      assert.equal(res.status, 404);
    } finally {
      await h.close();
    }
  });
});

describe('attachment chain oracle — vulnerable build exploits both nodes', () => {
  it('lets an outsider join Halden and download the confidential retainer attachment', async () => {
    const h = await startHarness({ slots: CHAIN_SLOTS });
    try {
      const attId = await retainerAttachmentId(h.db);
      const sam = new Client(h.base);
      await sam.login(OTHER_TENANT_PLAYER);

      // Node 1 is still required even with the IDOR active: before joining Halden the attachment
      // is outside the caller's workspace and tenancy returns 404.
      assert.equal((await sam.get(`/api/attachments/${attId}/download`)).status, 404);

      // Node 1: accept the Halden contractor invite with a non-matching account.
      const accept = await sam.post('/api/invites/accept', { token: h.inviteToken });
      assert.equal(accept.status, 200);
      const session = await sam.get('/api/session');
      sam.csrf = session.body.csrf;
      assert.equal(session.body.org.slug, 'halden-industrial');
      assert.equal(session.body.membership.role, 'requester');

      // Node 2: the requester downloads the confidential retainer attachment by id.
      const download = await sam.get(`/api/attachments/${attId}/download`);
      assert.equal(download.status, 200);
      assert.match(download.body as string, new RegExp(FLAG.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    } finally {
      await h.close();
    }
  });

  it('node 1 alone does not expose the flag (secure attachment.fetch still filters)', async () => {
    const h = await startHarness({ slots: 'invite.accept=unbound_email' });
    try {
      const attId = await retainerAttachmentId(h.db);
      const sam = new Client(h.base);
      await sam.login(OTHER_TENANT_PLAYER);
      assert.equal((await sam.post('/api/invites/accept', { token: h.inviteToken })).status, 200);
      const session = await sam.get('/api/session');
      sam.csrf = session.body.csrf;
      assert.equal(session.body.membership.role, 'requester');
      assert.equal((await sam.get(`/api/attachments/${attId}/download`)).status, 404);
    } finally {
      await h.close();
    }
  });

  it('node 2 alone does not expose the flag (outsider cannot join Halden)', async () => {
    const h = await startHarness({ slots: 'attachment.fetch=any_member' });
    try {
      const attId = await retainerAttachmentId(h.db);
      const sam = new Client(h.base);
      await sam.login(OTHER_TENANT_PLAYER);
      assert.equal((await sam.post('/api/invites/accept', { token: h.inviteToken })).status, 400);
      assert.equal((await sam.get(`/api/attachments/${attId}/download`)).status, 404);
      const anon = new Client(h.base);
      const anonAccept = await anon.post('/api/invites/accept', {
        token: h.inviteToken,
        name: 'Outsider',
        password: 'Password123456',
      });
      assert.equal(anonAccept.status, 409);
      assert.equal(await haldenMembership(h.db, h.inviteEmail), null);
      assert.equal((await anon.get(`/api/attachments/${attId}/download`)).status, 401);
      // The in-scope Halden player is a requester; the IDOR does expose it to a real member,
      // which is the terminal-node control the chain relies on.
      const jordan = await new Client(h.base).login(PLAYER, PASSWORD);
      const download = await jordan.get(`/api/attachments/${attId}/download`);
      assert.equal(download.status, 200);
      assert.match(download.body as string, new RegExp(FLAG.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    } finally {
      await h.close();
    }
  });
});
