import { FormEvent, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api, ApiError, query } from '../api';
import { centsFromInput, date, inputFromCents, money, moneyCompact, relative } from '../format';
import { useSession } from '../session';
import {
  Alert, Badge, Dialog, Empty, ErrorAlert, Field, fieldError, Icon, Loading, PageHeader, Pagination, useLoad, useSubmit, useToast,
} from '../ui';
import { Option } from './Requests';

interface Member {
  id: string;
  user_id: string;
  name: string;
  email: string;
  title: string;
  role: string;
  role_label: string;
  status: string;
  department_id: string | null;
  department_name: string | null;
  approval_limit_cents: number;
  last_login_at: string | null;
  can_manage: boolean;
}

interface Department extends Option {
  code: string;
  restricted: boolean;
  members: number;
  budget_cents?: number;
  committed_cents?: number;
}

const ROLE_LABELS: Record<string, string> = { owner: 'Owner', admin: 'Administrator', approver: 'Approver', requester: 'Requester', auditor: 'Auditor' };

export function Team() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') === 'invites' && can('members.manage') ? 'invites' : 'members';
  return (
    <>
      <PageHeader title="Team" subtitle="People in this workspace, their roles and approval limits." />
      <div className="stack stack--lg">
        {can('members.manage') ? (
          <nav className="tabs" aria-label="Team sections">
            <a
              className="tabs__link"
              href="/team"
              aria-current={tab === 'members' ? 'page' : undefined}
              onClick={(e) => {
                e.preventDefault();
                setParams({});
              }}
            >
              Members
            </a>
            <a
              className="tabs__link"
              href="/team?tab=invites"
              aria-current={tab === 'invites' ? 'page' : undefined}
              onClick={(e) => {
                e.preventDefault();
                setParams({ tab: 'invites' });
              }}
            >
              Invitations
            </a>
          </nav>
        ) : null}
        {tab === 'members' ? <Members /> : <Invites />}
      </div>
    </>
  );
}

function Members() {
  const [q, setQ] = useState('');
  const [filters, setFilters] = useState({ q: '', role: '', page: 1 });
  const [editing, setEditing] = useState<Member | null>(null);
  const { data, error, loading, reload } = useLoad(
    () => api.get<{ page: number; pageSize: number; total: number; manageableRoles: string[]; members: Member[] }>(`/members${query({ ...filters, pageSize: 25 })}`),
    [filters.q, filters.role, filters.page],
  );
  return (
    <section className="card" aria-labelledby="members-title">
      <h2 className="visually-hidden" id="members-title">
        Members
      </h2>
      <form
        className="toolbar"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          setFilters({ ...filters, q: q.trim(), page: 1 });
        }}
      >
        <div className="field field--search">
          <label className="field__label" htmlFor="member-q">
            Search
          </label>
          <input className="input" id="member-q" type="search" placeholder="Name or email" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="field">
          <label className="field__label" htmlFor="member-role">
            Role
          </label>
          <select className="select" id="member-role" value={filters.role} onChange={(e) => setFilters({ ...filters, role: e.target.value, page: 1 })}>
            <option value="">All roles</option>
            {Object.entries(ROLE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <button className="btn btn--secondary" type="submit">
          <Icon name="search" small />
          Search
        </button>
      </form>
      <ErrorAlert error={error} />
      {loading && !data ? (
        <Loading rows={8} />
      ) : !data ? null : data.members.length === 0 ? (
        <Empty icon="users" title="No one matches those filters" />
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Person</th>
                  <th scope="col">Role</th>
                  <th scope="col">Department</th>
                  <th scope="col" className="numeric">
                    Approval limit
                  </th>
                  <th scope="col">Last active</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.members.map((m) => (
                  <tr key={m.id}>
                    <td>
                      <span className="table__primary">{m.name}</span>
                      <span className="table__secondary">
                        {m.title ? `${m.title} · ` : ''}
                        {m.email}
                      </span>
                    </td>
                    <td>
                      <div className="cluster">
                        <Badge tone={m.role === 'owner' || m.role === 'admin' ? 'info' : 'neutral'}>{m.role_label}</Badge>
                        {m.status === 'suspended' ? <Badge tone="danger">Suspended</Badge> : null}
                      </div>
                    </td>
                    <td>{m.department_name ?? '—'}</td>
                    <td className="numeric">{m.role === 'owner' ? 'Unlimited' : m.approval_limit_cents ? money(m.approval_limit_cents) : '—'}</td>
                    <td>{relative(m.last_login_at)}</td>
                    <td>
                      {m.can_manage ? (
                        <button className="btn btn--ghost btn--sm" type="button" onClick={() => setEditing(m)}>
                          <Icon name="edit" small />
                          Manage
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={data.page} pageSize={data.pageSize} total={data.total} noun="people" onPage={(page) => setFilters({ ...filters, page })} />
        </>
      )}
      {editing && data ? <MemberDialog member={editing} roles={data.manageableRoles} onClose={() => setEditing(null)} onSaved={reload} /> : null}
    </section>
  );
}

function useDepartments() {
  return useLoad(() => api.get<{ departments: Department[] }>('/departments').then((r) => r.departments), []);
}

function MemberDialog({ member, roles, onClose, onSaved }: { member: Member; roles: string[]; onClose(): void; onSaved(): void }) {
  const toast = useToast();
  const departments = useDepartments();
  const [form, setForm] = useState({
    role: member.role,
    department_id: member.department_id ?? '',
    limit: inputFromCents(member.approval_limit_cents),
    status: member.status,
  });
  const { busy, error, run } = useSubmit(async () => {
    const approval_limit_cents = centsFromInput(form.limit);
    if (!Number.isFinite(approval_limit_cents)) {
      throw new ApiError(400, 'validation_error', 'Enter a valid approval limit.', {
        approval_limit_cents: 'Enter a valid non-negative dollar amount.',
      });
    }
    await api.patch(`/members/${encodeURIComponent(member.id)}`, {
      role: form.role,
      department_id: form.department_id || null,
      approval_limit_cents,
      status: form.status,
    });
    toast(`${member.name} updated`);
    onSaved();
    onClose();
  });
  return (
    <Dialog
      open
      title={`Manage ${member.name}`}
      onClose={onClose}
      onSubmit={run}
      actions={
        <button className="btn btn--primary" type="submit" aria-busy={busy}>
          Save changes
        </button>
      }
    >
      <ErrorAlert error={error} />
      <Field label="Role" error={fieldError(error, 'role')}>
        {(p) => (
          <select {...p} className="select" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            {roles.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABELS[r]}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label="Department" optional error={fieldError(error, 'department_id')}>
        {(p) => (
          <select {...p} className="select" value={form.department_id} onChange={(e) => setForm({ ...form, department_id: e.target.value })}>
            <option value="">No department</option>
            {(departments.data ?? []).map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label="Approval limit per request" hint="Applies to approvers and administrators." error={fieldError(error, 'approval_limit_cents')}>
        {(p) => (
          <div className="input-group">
            <span className="input-group__addon">$</span>
            <input {...p} className="input" inputMode="decimal" value={form.limit} onChange={(e) => setForm({ ...form, limit: e.target.value })} />
          </div>
        )}
      </Field>
      <label className="check">
        <input type="checkbox" checked={form.status === 'suspended'} onChange={(e) => setForm({ ...form, status: e.target.checked ? 'suspended' : 'active' })} />
        <span>Suspend access (signs them out everywhere)</span>
      </label>
    </Dialog>
  );
}

function Invites() {
  const { session } = useSession();
  const toast = useToast();
  const departments = useDepartments();
  const { data, error, loading, reload } = useLoad(
    () => api.get<{ invites: { id: string; email: string; role: string; created_at: string; expires_at: string; invited_by: string; department_name: string | null }[] }>('/invites'),
    [],
  );
  const [form, setForm] = useState({ email: '', role: 'requester', department_id: '' });
  const [link, setLink] = useState('');
  const revokingRef = useRef<Set<string>>(new Set());
  const [revoking, setRevoking] = useState<Record<string, boolean>>({});
  const [revokeError, setRevokeError] = useState<unknown>(null);
  const invite = useSubmit(async () => {
    const res = await api.post<{ link: string }>('/invites', { ...form, department_id: form.department_id || null });
    setLink(`${window.location.origin}${res.link}`);
    setForm({ ...form, email: '' });
    reload();
  });
  const revoke = async (id: string) => {
    if (revokingRef.current.has(id)) return;
    revokingRef.current.add(id);
    setRevoking((prev) => ({ ...prev, [id]: true }));
    setRevokeError(null);
    try {
      await api.delete(`/invites/${encodeURIComponent(id)}`);
      toast('Invitation revoked');
      reload();
    } catch (err) {
      setRevokeError(err);
    } finally {
      revokingRef.current.delete(id);
      setRevoking((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
    }
  };
  return (
    <div className="split">
      <section className="card" aria-labelledby="pending-title">
        <div className="card__header">
          <h2 id="pending-title">Pending invitations</h2>
        </div>
        <ErrorAlert error={error} />
        <ErrorAlert error={revokeError} />
        {loading && !data ? (
          <Loading />
        ) : !data ? null : data.invites.length === 0 ? (
          <Empty icon="send" title="No pending invitations" />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Invitee</th>
                  <th scope="col" className="text-right">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.invites.map((i) => (
                  <tr key={i.id}>
                    <td>
                      <span className="table__primary">{i.email}</span>
                      <span className="table__secondary">
                        {ROLE_LABELS[i.role]}
                        {i.department_name ? ` · ${i.department_name}` : ''} · invited by {i.invited_by} · expires {date(i.expires_at)}
                      </span>
                    </td>
                    <td className="text-right">
                      <button
                        className="btn btn--ghost btn--sm"
                        type="button"
                        disabled={Boolean(revoking[i.id])}
                        aria-busy={Boolean(revoking[i.id])}
                        onClick={() => void revoke(i.id)}
                      >
                        Revoke
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="card" aria-labelledby="invite-title">
        <div className="card__header">
          <h2 id="invite-title">Invite someone</h2>
        </div>
        <form className="card__body stack" onSubmit={invite.run} noValidate>
          {link ? (
            <Alert tone="success" title="Invitation sent">
              <p>We emailed the link below. It works once and expires in 7 days.</p>
              <code className="secret">{link}</code>
            </Alert>
          ) : null}
          {invite.error && !(invite.error instanceof ApiError && Object.keys(invite.error.fields).length) ? <ErrorAlert error={invite.error} /> : null}
          <Field label="Work email" error={fieldError(invite.error, 'email')}>
            {(p) => <input {...p} className="input" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />}
          </Field>
          <Field label="Role" error={fieldError(invite.error, 'role')}>
            {(p) => (
              <select {...p} className="select" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                <option value="requester">Requester</option>
                <option value="approver">Approver</option>
                <option value="auditor">Auditor</option>
                {session?.membership?.role === 'owner' ? <option value="admin">Administrator</option> : null}
              </select>
            )}
          </Field>
          <Field label="Department" optional error={fieldError(invite.error, 'department_id')}>
            {(p) => (
              <select {...p} className="select" value={form.department_id} onChange={(e) => setForm({ ...form, department_id: e.target.value })}>
                <option value="">No department</option>
                {(departments.data ?? []).map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <div className="cluster">
            <button className="btn btn--primary" type="submit" aria-busy={invite.busy}>
              <Icon name="send" small />
              Send invitation
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}

export function Departments() {
  const { can } = useSession();
  const { data, error, loading, reload } = useDepartments();
  const [editing, setEditing] = useState<Department | 'new' | null>(null);
  const budgets = can('budgets.view');
  return (
    <>
      <PageHeader
        title={budgets ? 'Budgets' : 'Departments'}
        subtitle={budgets ? 'Annual budgets and approved spend committed against them.' : 'Departments in this workspace.'}
      >
        {can('departments.manage') ? (
          <button className="btn btn--primary" type="button" onClick={() => setEditing('new')}>
            <Icon name="plus" small />
            Add department
          </button>
        ) : null}
      </PageHeader>
      <ErrorAlert error={error} />
      {loading && !data ? (
        <Loading rows={6} />
      ) : !data ? null : (
        <section className="card" aria-labelledby="dept-title">
          <h2 className="visually-hidden" id="dept-title">
            Departments
          </h2>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Department</th>
                  <th scope="col" className="numeric">
                    People
                  </th>
                  {budgets ? (
                    <>
                      <th scope="col">Committed</th>
                      <th scope="col" className="numeric">
                        Remaining
                      </th>
                    </>
                  ) : null}
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <span className="table__primary">{d.name}</span>
                      <span className="table__secondary">
                        {d.code}
                        {d.restricted ? ' · Restricted' : ''}
                      </span>
                    </td>
                    <td className="numeric">{d.members}</td>
                    {budgets ? (
                      <>
                        <td>
                          <div className="budget">
                            <span className="text-sm">
                              {moneyCompact(d.committed_cents)} of {moneyCompact(d.budget_cents)}
                            </span>
                            <progress className="progress" value={d.committed_cents ?? 0} max={Math.max(1, d.budget_cents ?? 0)} aria-label={`${d.name} budget used`} />
                          </div>
                        </td>
                        <td className="numeric">{money((d.budget_cents ?? 0) - (d.committed_cents ?? 0))}</td>
                      </>
                    ) : null}
                    <td className="text-right">
                      {can('departments.manage') ? (
                        <button className="btn btn--ghost btn--sm" type="button" onClick={() => setEditing(d)}>
                          <Icon name="edit" small />
                          Edit
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {editing ? <DepartmentDialog department={editing === 'new' ? null : editing} onClose={() => setEditing(null)} onSaved={reload} /> : null}
    </>
  );
}

function DepartmentDialog({ department, onClose, onSaved }: { department: Department | null; onClose(): void; onSaved(): void }) {
  const toast = useToast();
  const [form, setForm] = useState({
    name: department?.name ?? '',
    code: department?.code ?? '',
    budget: inputFromCents(department?.budget_cents ?? 0),
    restricted: department?.restricted ?? false,
  });
  const { busy, error, run } = useSubmit(async () => {
    const budget_cents = centsFromInput(form.budget);
    if (!Number.isFinite(budget_cents)) {
      throw new ApiError(400, 'validation_error', 'Enter a valid annual budget.', {
        budget_cents: 'Enter a valid non-negative dollar amount.',
      });
    }
    const body = { name: form.name, code: form.code, budget_cents, restricted: form.restricted };
    if (department) await api.patch(`/departments/${encodeURIComponent(department.id)}`, body);
    else await api.post('/departments', body);
    toast(department ? 'Department updated' : 'Department added');
    onSaved();
    onClose();
  });
  return (
    <Dialog
      open
      title={department ? `Edit ${department.name}` : 'Add a department'}
      onClose={onClose}
      onSubmit={run}
      actions={
        <button className="btn btn--primary" type="submit" aria-busy={busy}>
          Save
        </button>
      }
    >
      {error && !(error instanceof ApiError && Object.keys(error.fields).length) ? <ErrorAlert error={error} /> : null}
      <Field label="Name" error={fieldError(error, 'name')}>
        {(p) => <input {...p} className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />}
      </Field>
      <Field label="Code" hint="2–8 letters or digits, used on reports." error={fieldError(error, 'code')}>
        {(p) => <input {...p} className="input" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.toUpperCase() })} />}
      </Field>
      <Field label="Annual budget" error={fieldError(error, 'budget_cents')}>
        {(p) => (
          <div className="input-group">
            <span className="input-group__addon">$</span>
            <input {...p} className="input" inputMode="decimal" value={form.budget} onChange={(e) => setForm({ ...form, budget: e.target.value })} />
          </div>
        )}
      </Field>
      <label className="check">
        <input type="checkbox" checked={form.restricted} onChange={(e) => setForm({ ...form, restricted: e.target.checked })} />
        <span>Restricted — requests from this department are confidential by default</span>
      </label>
    </Dialog>
  );
}
