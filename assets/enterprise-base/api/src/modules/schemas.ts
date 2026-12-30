import { z } from 'zod';

// Zod 4 applies a default even under partial(), and a PATCH writes every key it gets back. So the
// fields are declared without defaults: a patch is made from them, and only creation adds defaults.
const vendor = {
  name: z.string().trim().min(2).max(120),
  category: z.string().trim().min(2).max(60),
  status: z.enum(['active', 'pending_review', 'blocked']),
  risk_tier: z.enum(['low', 'medium', 'high']),
  contact_name: z.string().trim().max(80),
  contact_email: z.union([z.string().trim().toLowerCase().email().max(254), z.literal('')]),
  payment_terms: z.enum(['Net 15', 'Net 30', 'Net 45', 'Net 60', 'Due on receipt']),
  tax_id_last4: z.union([z.string().regex(/^\d{4}$/, 'Enter the last 4 digits'), z.literal('')]),
};
export const VendorInput = z.object({
  ...vendor,
  status: vendor.status.default('pending_review'),
  risk_tier: vendor.risk_tier.default('low'),
  contact_name: vendor.contact_name.default(''),
  contact_email: vendor.contact_email.default(''),
  payment_terms: vendor.payment_terms.default('Net 30'),
  tax_id_last4: vendor.tax_id_last4.default(''),
});
export const VendorPatch = z.object(vendor).partial().strict();

const department = {
  name: z.string().trim().min(2).max(60),
  code: z.string().trim().toUpperCase().regex(/^[A-Z0-9]{2,8}$/, 'Use 2-8 letters or digits'),
  budget_cents: z.number().int().min(0).max(100_000_000_00),
  restricted: z.boolean(),
};
export const DepartmentInput = z.object({ ...department, restricted: department.restricted.default(false) });
export const DepartmentPatch = z.object(department).partial().strict();
