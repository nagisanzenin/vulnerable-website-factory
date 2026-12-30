import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { one } from '../src/db/pool';
import { Client, Harness, startHarness } from './harness';

describe('PATCH leaves unsent fields alone', () => {
  let h: Harness;
  let admin: Client;

  before(async () => {
    h = await startHarness();
    admin = await new Client(h.base).login(await h.userWithRole('halden-industrial', 'admin'));
  });
  after(async () => {
    await h.close();
  });

  const HALDEN = `JOIN orgs o ON o.id = t.org_id WHERE o.slug = 'halden-industrial'`;

  it('keeps a department restricted when only the budget changes', async () => {
    const dept = await one<{ id: string }>(h.db, `SELECT t.id FROM departments t ${HALDEN} AND t.restricted LIMIT 1`);
    const res = await admin.patch(`/api/departments/${dept!.id}`, { budget_cents: 12345 });
    assert.equal(res.status, 200);
    const row = await one<{ restricted: boolean; budget_cents: string }>(h.db, 'SELECT restricted, budget_cents FROM departments WHERE id = $1', [dept!.id]);
    assert.equal(row!.restricted, true);
    assert.equal(Number(row!.budget_cents), 12345);
  });

  it('keeps a vendor blocked, and its other details, when only the category changes', async () => {
    const vendor = await one<{ id: string }>(h.db, `SELECT t.id FROM vendors t ${HALDEN} LIMIT 1`);
    await h.db.query(
      `UPDATE vendors SET status = 'blocked', risk_tier = 'high', contact_name = 'Kept', contact_email = 'kept@example.com',
              payment_terms = 'Net 60', tax_id_last4 = '4321' WHERE id = $1`,
      [vendor!.id],
    );
    const res = await admin.patch(`/api/vendors/${vendor!.id}`, { category: 'Software' });
    assert.equal(res.status, 200);
    const row = await one(h.db, 'SELECT category, status, risk_tier, contact_name, contact_email, payment_terms, tax_id_last4 FROM vendors WHERE id = $1', [vendor!.id]);
    assert.deepEqual(row, {
      category: 'Software', status: 'blocked', risk_tier: 'high', contact_name: 'Kept',
      contact_email: 'kept@example.com', payment_terms: 'Net 60', tax_id_last4: '4321',
    });
  });
});
