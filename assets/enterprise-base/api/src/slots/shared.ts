import { Viewer } from './types';

export const REQUEST_COLUMNS = `
  r.id, r.org_id, r.number, r.title, r.description, r.requester_id,
  u.name AS requester_name, u.email AS requester_email,
  r.department_id, d.name AS department_name, r.vendor_id, v.name AS vendor_name,
  r.category, r.amount_cents, r.currency, to_char(r.needed_by, 'YYYY-MM-DD') AS needed_by,
  r.status, r.confidential, r.created_at, r.updated_at, r.submitted_at, r.decided_at`;

export const REQUEST_FROM = `
  FROM requests r
  JOIN users u ON u.id = r.requester_id
  JOIN departments d ON d.id = r.department_id
  LEFT JOIN vendors v ON v.id = r.vendor_id`;

const SEES_ALL = new Set(['owner', 'admin', 'approver', 'auditor']);
const SEES_CONFIDENTIAL = new Set(['owner', 'admin', 'auditor']);

/**
 * Visibility of one request to one viewer, as a SQL predicate on alias `r`.
 * Requesters see their own and their department's non-confidential requests; approvers see
 * every non-confidential request; owners, admins and auditors see everything.
 */
export function visibility(viewer: Viewer, params: unknown[]): string {
  if (SEES_CONFIDENTIAL.has(viewer.role)) return 'TRUE';
  params.push(viewer.userId);
  const self = `r.requester_id = $${params.length}`;
  if (SEES_ALL.has(viewer.role)) return `(NOT r.confidential OR ${self})`;
  if (viewer.departmentId) {
    params.push(viewer.departmentId);
    return `(${self} OR (r.department_id = $${params.length} AND NOT r.confidential))`;
  }
  return self;
}
