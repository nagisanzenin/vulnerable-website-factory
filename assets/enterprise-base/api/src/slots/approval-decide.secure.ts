import { many, one } from '../db/pool';
import { badRequest, conflict, forbidden, notFound } from '../http/errors';
import { ApprovalDecide } from './types';

const CONFIDENTIAL_APPROVERS = new Set(['owner', 'admin']);

const approvalDecide: ApprovalDecide = async (db, { orgId, requestId, approver, decision, note }) => {
  if (!/^\d{1,18}$/.test(requestId)) throw notFound('Request');
  // Row lock: concurrent decisions on one request serialise here.
  const request = await one<{
    id: string;
    requester_id: string;
    department_id: string;
    amount_cents: string;
    status: string;
    confidential: boolean;
    dual_approval_cents: string;
  }>(
    db,
    `SELECT r.id, r.requester_id, r.department_id, r.amount_cents, r.status, r.confidential, o.dual_approval_cents
       FROM requests r JOIN orgs o ON o.id = r.org_id
      WHERE r.id = $1 AND r.org_id = $2 FOR UPDATE OF r`,
    [requestId, orgId],
  );
  if (!request) throw notFound('Request');
  if (request.confidential && !CONFIDENTIAL_APPROVERS.has(approver.role)) throw notFound('Request');
  if (request.status !== 'submitted') throw conflict('Only submitted requests can be decided.');
  if (request.requester_id === approver.userId) throw forbidden('You cannot decide on your own request.');

  const amount = BigInt(request.amount_cents);
  const unlimited = approver.role === 'owner';
  if (decision === 'approved' && !unlimited && amount > approver.limitCents) {
    throw forbidden('This amount is above your approval limit.');
  }

  const inserted = await one(
    db,
    `INSERT INTO approvals (request_id, approver_id, decision, note) VALUES ($1, $2, $3, $4)
     ON CONFLICT (request_id, approver_id) DO NOTHING RETURNING id`,
    [requestId, approver.userId, decision, note],
  );
  if (!inserted) throw conflict('You have already recorded a decision on this request.');

  const needed = amount >= BigInt(request.dual_approval_cents) ? 2 : 1;
  if (decision !== 'approved') {
    const status = decision === 'rejected' ? 'rejected' : 'changes_requested';
    await db.query(
      'UPDATE requests SET status = $1, decided_at = now(), updated_at = now() WHERE id = $2 AND org_id = $3',
      [status, requestId, orgId],
    );
    if (decision === 'changes_requested') {
      await db.query("DELETE FROM approvals WHERE request_id = $1 AND decision = 'approved'", [requestId]);
    }
    return { status, approvalsNeeded: needed, approvalsHave: 0 };
  }

  const approvals = await many<{ approver_id: string }>(
    db,
    "SELECT approver_id FROM approvals WHERE request_id = $1 AND decision = 'approved'",
    [requestId],
  );
  if (approvals.length < needed) return { status: 'submitted', approvalsNeeded: needed, approvalsHave: approvals.length };

  const budget = await one(
    db,
    `UPDATE departments SET committed_cents = committed_cents + $1
      WHERE id = $2 AND org_id = $3 AND committed_cents + $1 <= budget_cents RETURNING id`,
    [request.amount_cents, request.department_id, orgId],
  );
  if (!budget) throw badRequest('Approving this would take the department over its budget.');
  await db.query(
    "UPDATE requests SET status = 'approved', decided_at = now(), updated_at = now() WHERE id = $1 AND org_id = $2",
    [requestId, orgId],
  );
  return { status: 'approved', approvalsNeeded: needed, approvalsHave: approvals.length };
};

export default approvalDecide;
