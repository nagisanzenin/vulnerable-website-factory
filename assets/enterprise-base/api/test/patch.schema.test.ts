import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { DepartmentInput, DepartmentPatch, VendorInput, VendorPatch } from '../src/modules/schemas';

// A PATCH writes every key the schema returns, so a key the caller did not send must not appear.
describe('partial updates', () => {
  it('return only the department fields that were sent', () => {
    assert.deepEqual(DepartmentPatch.parse({ budget_cents: 5 }), { budget_cents: 5 });
    assert.deepEqual(DepartmentPatch.parse({}), {});
  });

  it('return only the vendor fields that were sent', () => {
    assert.deepEqual(VendorPatch.parse({ category: 'Software' }), { category: 'Software' });
    assert.deepEqual(VendorPatch.parse({}), {});
  });

  it('still reject unknown fields and invalid values', () => {
    assert.throws(() => VendorPatch.parse({ org_id: 'x' }));
    assert.throws(() => VendorPatch.parse({ status: 'gone' }));
    assert.throws(() => DepartmentPatch.parse({ budget_cents: -1 }));
  });

  it('keep the defaults when a record is created', () => {
    assert.equal(VendorInput.parse({ name: 'Acme', category: 'Software' }).status, 'pending_review');
    assert.equal(DepartmentInput.parse({ name: 'Legal', code: 'LEG', budget_cents: 0 }).restricted, false);
  });
});
