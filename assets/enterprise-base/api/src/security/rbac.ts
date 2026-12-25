export const ROLES = ['owner', 'admin', 'approver', 'requester', 'auditor'] as const;
export type Role = (typeof ROLES)[number];

export const PERMISSIONS = [
  'requests.create',
  'requests.view_all',
  'requests.approve',
  'vendors.view',
  'vendors.manage',
  'members.view',
  'members.manage',
  'departments.manage',
  'budgets.view',
  'settings.manage',
  'apikeys.manage',
  'audit.view',
] as const;
export type Permission = (typeof PERMISSIONS)[number];

const ALL: Permission[] = [...PERMISSIONS];

export const ROLE_PERMISSIONS: Record<Role, readonly Permission[]> = {
  owner: ALL,
  admin: ALL,
  approver: ['requests.create', 'requests.view_all', 'requests.approve', 'vendors.view', 'members.view', 'budgets.view'],
  requester: ['requests.create', 'vendors.view', 'members.view'],
  auditor: ['requests.view_all', 'vendors.view', 'members.view', 'budgets.view', 'audit.view'],
};

export const API_KEY_PERMISSIONS: Record<'read' | 'write', readonly Permission[]> = {
  read: ['requests.view_all', 'vendors.view', 'budgets.view'],
  write: ['requests.view_all', 'vendors.view', 'budgets.view', 'requests.create'],
};

export const ROLE_LABELS: Record<Role, string> = {
  owner: 'Owner',
  admin: 'Administrator',
  approver: 'Approver',
  requester: 'Requester',
  auditor: 'Auditor',
};

/** Roles a member with `actor` may grant or manage. Only owners manage owners and admins. */
export function manageableRoles(actor: Role): Role[] {
  if (actor === 'owner') return ['owner', 'admin', 'approver', 'requester', 'auditor'];
  if (actor === 'admin') return ['approver', 'requester', 'auditor'];
  return [];
}
