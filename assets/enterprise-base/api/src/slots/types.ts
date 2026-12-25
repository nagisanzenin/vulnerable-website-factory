import { PoolClient } from 'pg';
import { Queryable } from '../db/pool';
import { Role } from '../security/rbac';

/**
 * Slot contracts. Every variant of a slot (`<file>.secure.ts`, `<file>.<variant>.ts`) exports a
 * default function with exactly this signature; the route code is identical across variants.
 */

export interface Viewer {
  userId: string;
  role: Role;
  departmentId: string | null;
}

export interface RequestRow {
  id: string;
  org_id: string;
  number: string;
  title: string;
  description: string;
  requester_id: string;
  requester_name: string;
  requester_email: string;
  department_id: string;
  department_name: string;
  vendor_id: string | null;
  vendor_name: string | null;
  category: string;
  amount_cents: string;
  currency: string;
  needed_by: string | null;
  status: string;
  confidential: boolean;
  created_at: Date;
  updated_at: Date;
  submitted_at: Date | null;
  decided_at: Date | null;
}

export type RequestRead = (db: Queryable, args: { orgId: string; viewer: Viewer; requestId: string }) => Promise<RequestRow | null>;

export interface RequestSearchArgs {
  orgId: string;
  viewer: Viewer;
  q?: string;
  status?: string;
  departmentId?: string;
  vendorId?: string;
  mine?: boolean;
  sort?: string;
  dir?: string;
  limit: number;
  offset: number;
}
export type RequestSearch = (db: Queryable, args: RequestSearchArgs) => Promise<{ rows: RequestRow[]; total: number }>;

export interface MemberUpdateArgs {
  orgId: string;
  actor: { userId: string; role: Role };
  memberId: string;
  input: unknown;
}
export type MemberUpdate = (db: PoolClient, args: MemberUpdateArgs) => Promise<{ changed: string[] }>;

export interface InviteAcceptArgs {
  token: string;
  user: { id: string; email: string };
}
export type InviteAccept = (db: PoolClient, args: InviteAcceptArgs) => Promise<{ orgId: string; role: Role }>;

export interface ApprovalDecideArgs {
  orgId: string;
  requestId: string;
  approver: { userId: string; role: Role; limitCents: bigint; departmentId: string | null };
  decision: 'approved' | 'rejected' | 'changes_requested';
  note: string;
}
export type ApprovalDecide = (
  db: PoolClient,
  args: ApprovalDecideArgs,
) => Promise<{ status: string; approvalsNeeded: number; approvalsHave: number }>;

export interface AttachmentRow {
  id: string;
  request_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  storage_key: string;
}
export type AttachmentFetch = (
  db: Queryable,
  args: { orgId: string; viewer: Viewer; attachmentId: string; uploadDir: string },
) => Promise<{ row: AttachmentRow; path: string } | null>;

export type PasswordReset = (db: PoolClient, args: { token: string; passwordHash: string }) => Promise<{ userId: string } | null>;

export type CommentRender = (body: string) => string;

export interface SlotMap {
  'request.read': RequestRead;
  'request.search': RequestSearch;
  'member.update': MemberUpdate;
  'invite.accept': InviteAccept;
  'approval.decide': ApprovalDecide;
  'attachment.fetch': AttachmentFetch;
  'password.reset': PasswordReset;
  'comment.render': CommentRender;
}
