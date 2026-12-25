import { FormEvent, useEffect, useRef, useState } from 'react';
import { api, ApiError, query } from '../api';
import { actionLabel, centsFromInput, dateTime, inputFromCents, relative } from '../format';
import { useSession } from '../session';
import {
  Alert, Badge, Dialog, Empty, ErrorAlert, Field, fieldError, Icon, Loading, PageHeader, Pagination, useLoad, useSubmit, useToast,
} from '../ui';

export function Settings() {
  const { can } = useSession();
  const canSettings = can('settings.manage');
  const canKeys = can('apikeys.manage');
  return (
    <>
      <PageHeader title="Settings" subtitle="Workspace policy and integrations." />
      {!canSettings && !canKeys ? (
        <Alert tone="info" title="You do not have permission to manage workspace settings.">
          <p>Ask a workspace administrator if you need changes to policy or API keys.</p>
        </Alert>
      ) : (
        <div className="stack stack--lg">
          {canSettings ? <OrgSettings /> : null}
          {canKeys ? <ApiKeys /> : null}
        </div>
      )}
    </>
  );
}

function OrgSettings() {
  const toast = useToast();
  const { refresh } = useSession();
  const { data, error, loading } = useLoad(
    () => api.get<{ org: { name: string; slug: string; plan: string; domain: string; dual_approval_cents: number }; counts: { members: number; departments: number; vendors: number } }>('/org'),
    [],
  );
  const [form, setForm] = useState({ name: '', threshold: '' });
  useEffect(() => {
    if (data) setForm({ name: data.org.name, threshold: inputFromCents(data.org.dual_approval_cents) });
  }, [data]);
  const save = useSubmit(async () => {
    const dual_approval_cents = centsFromInput(form.threshold);
    if (!Number.isFinite(dual_approval_cents)) {
      throw new ApiError(400, 'validation_error', 'Enter a valid approval threshold.', {
        dual_approval_cents: 'Enter a valid non-negative dollar amount.',
      });
    }
    await api.patch('/org', { name: form.name, dual_approval_cents });
    await refresh();
    toast('Workspace settings saved');
  });
  if (error) return <ErrorAlert error={error} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;
  return (
    <form onSubmit={save.run} noValidate className="stack stack--lg">
      <section className="form-section" aria-labelledby="org-heading">
        <div className="form-section__intro">
          <h2 id="org-heading">Workspace</h2>
          <p>
            {data.org.plan} plan · {data.counts.members} members · {data.counts.departments} departments · {data.counts.vendors} vendors
          </p>
        </div>
        <div className="form-grid form-grid--2">
          <Field label="Company name" error={fieldError(save.error, 'name')}>
            {(p) => <input {...p} className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />}
          </Field>
          <Field label="Workspace address" hint="Contact support to change it.">
            {(p) => <input {...p} className="input" value={data.org.slug} readOnly />}
          </Field>
        </div>
      </section>
      <section className="form-section" aria-labelledby="policy-heading">
        <div className="form-section__intro">
          <h2 id="policy-heading">Approval policy</h2>
          <p>Requests at or above the threshold need two different approvers.</p>
        </div>
        <div className="form-grid form-grid--2">
          <Field label="Two-person approval threshold" error={fieldError(save.error, 'dual_approval_cents')}>
            {(p) => (
              <div className="input-group">
                <span className="input-group__addon">$</span>
                <input {...p} className="input" inputMode="decimal" value={form.threshold} onChange={(e) => setForm({ ...form, threshold: e.target.value })} />
              </div>
            )}
          </Field>
        </div>
      </section>
      <ErrorAlert error={save.error} />
      <div className="form-actions">
        <button className="btn btn--primary" type="submit" aria-busy={save.busy}>
          Save settings
        </button>
      </div>
    </form>
  );
}

interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  scope: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  created_by_name: string;
}

function ApiKeys() {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad(() => api.get<{ keys: ApiKey[] }>('/api-keys'), []);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: '', scope: 'read' });
  const [created, setCreated] = useState('');
  const revokingRef = useRef<Set<string>>(new Set());
  const [revoking, setRevoking] = useState<Record<string, boolean>>({});
  const [revokeError, setRevokeError] = useState<unknown>(null);
  const create = useSubmit(async () => {
    const res = await api.post<{ key: string }>('/api-keys', form);
    setCreated(res.key);
    setForm({ name: '', scope: 'read' });
    reload();
  });
  const openCreate = () => {
    setCreated('');
    setForm({ name: '', scope: 'read' });
    create.setError(null);
    setOpen(true);
  };
  const closeCreate = () => {
    setOpen(false);
    setCreated('');
    setForm({ name: '', scope: 'read' });
    create.setError(null);
  };
  const revoke = async (key: ApiKey) => {
    if (revokingRef.current.has(key.id)) return;
    revokingRef.current.add(key.id);
    setRevoking((prev) => ({ ...prev, [key.id]: true }));
    setRevokeError(null);
    try {
      await api.delete(`/api-keys/${encodeURIComponent(key.id)}`);
      toast(`${key.name} revoked`);
      reload();
    } catch (err) {
      setRevokeError(err);
    } finally {
      revokingRef.current.delete(key.id);
      setRevoking((prev) => {
        const next = { ...prev };
        delete next[key.id];
        return next;
      });
    }
  };
  return (
    <section className="card" aria-labelledby="keys-title">
      <div className="card__header">
        <h2 id="keys-title">API keys</h2>
        <button className="btn btn--secondary btn--sm" type="button" onClick={openCreate}>
          <Icon name="key" small />
          Create key
        </button>
      </div>
      <div className="card__body">
        <p className="text-sm text-muted">
          Keys act with your role in this workspace. Send them as <code>Authorization: Bearer &lt;key&gt;</code> to <code>/api</code>.
        </p>
      </div>
      <ErrorAlert error={error} />
      <ErrorAlert error={revokeError} />
      {loading && !data ? (
        <Loading />
      ) : !data ? null : data.keys.length === 0 ? (
        <Empty icon="key" title="No API keys yet" />
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Scope</th>
                <th scope="col">Last used</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.keys.map((k) => (
                <tr key={k.id}>
                  <td>
                    <span className="table__primary">{k.name}</span>
                    <span className="table__secondary mono">
                      kp_live_{k.prefix}_•••• · {k.created_by_name}
                    </span>
                  </td>
                  <td>
                    <Badge tone={k.scope === 'write' ? 'warning' : 'neutral'}>{k.scope === 'write' ? 'Read and write' : 'Read only'}</Badge>
                  </td>
                  <td>{k.revoked_at ? <Badge tone="danger">Revoked</Badge> : relative(k.last_used_at)}</td>
                  <td className="text-right">
                    {!k.revoked_at ? (
                      <button
                        className="btn btn--ghost btn--sm"
                        type="button"
                        disabled={Boolean(revoking[k.id])}
                        aria-busy={Boolean(revoking[k.id])}
                        onClick={() => void revoke(k)}
                      >
                        Revoke
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Dialog
        open={open}
        title={created ? 'Copy your new key' : 'Create an API key'}
        onClose={closeCreate}
        onSubmit={create.run}
        actions={
          created ? null : (
            <button className="btn btn--primary" type="submit" aria-busy={create.busy}>
              Create key
            </button>
          )
        }
      >
        {created ? (
          <Alert tone="warning" title="This is the only time the key is shown">
            <code className="secret">{created}</code>
          </Alert>
        ) : (
          <>
            <ErrorAlert error={create.error} />
            <Field label="Name" hint="Where the key is used, e.g. “ERP sync”." error={fieldError(create.error, 'name')}>
              {(p) => <input {...p} className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />}
            </Field>
            <Field label="Access" error={fieldError(create.error, 'scope')}>
              {(p) => (
                <select {...p} className="select" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })}>
                  <option value="read">Read only</option>
                  <option value="write">Read and create requests</option>
                </select>
              )}
            </Field>
          </>
        )}
      </Dialog>
    </section>
  );
}

interface AuditEvent {
  id: string;
  action: string;
  target_type: string;
  target_id: string;
  ip: string;
  metadata: Record<string, unknown>;
  created_at: string;
  actor_name: string | null;
  actor_email: string | null;
}

export function Audit() {
  const [filters, setFilters] = useState({ action: '', page: 1 });
  const [draft, setDraft] = useState('');
  const { data, error, loading } = useLoad(
    () => api.get<{ page: number; pageSize: number; total: number; events: AuditEvent[] }>(`/audit${query({ action: filters.action, page: filters.page, pageSize: 50 })}`),
    [filters.action, filters.page],
  );
  return (
    <>
      <PageHeader title="Audit log" subtitle="Every sign-in, approval and configuration change in this workspace." />
      <section className="card" aria-labelledby="audit-title">
        <h2 className="visually-hidden" id="audit-title">
          Events
        </h2>
        <form
          className="toolbar"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            setFilters({ action: draft.trim(), page: 1 });
          }}
        >
          <div className="field">
            <label className="field__label" htmlFor="audit-action">
              Event type
            </label>
            <select className="select" id="audit-action" value={draft} onChange={(e) => setDraft(e.target.value)}>
              <option value="">All events</option>
              <option value="auth.">Sign-in and passwords</option>
              <option value="request.">Requests</option>
              <option value="member.">Members</option>
              <option value="invite.">Invitations</option>
              <option value="api_key.">API keys</option>
              <option value="vendor.">Vendors</option>
              <option value="department.">Departments</option>
              <option value="org.">Workspace settings</option>
            </select>
          </div>
          <button className="btn btn--secondary" type="submit">
            <Icon name="filter" small />
            Apply
          </button>
        </form>
        <ErrorAlert error={error} />
        {loading && !data ? (
          <Loading rows={10} />
        ) : !data ? null : data.events.length === 0 ? (
          <Empty icon="shield" title="No events match" />
        ) : (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">When</th>
                    <th scope="col">Who</th>
                    <th scope="col">What</th>
                    <th scope="col">Target</th>
                    <th scope="col">IP address</th>
                  </tr>
                </thead>
                <tbody>
                  {data.events.map((e) => (
                    <tr key={e.id}>
                      <td>{dateTime(e.created_at)}</td>
                      <td>
                        <span className="table__primary">{e.actor_name ?? 'System'}</span>
                        <span className="table__secondary">{e.actor_email ?? ''}</span>
                      </td>
                      <td>
                        <span className="mono">{e.action}</span>
                        <span className="table__secondary">{actionLabel(e.action)}</span>
                      </td>
                      <td>{e.target_type ? `${e.target_type} ${e.target_id}` : '—'}</td>
                      <td className="mono">{e.ip || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={data.page} pageSize={data.pageSize} total={data.total} noun="events" onPage={(page) => setFilters({ ...filters, page })} />
          </>
        )}
      </section>
    </>
  );
}

export function Staff() {
  const toast = useToast();
  const orgs = useLoad(() => api.get<{ orgs: { id: string; name: string; slug: string; plan: string; members: string; requests: string; created_at: string }[] }>('/admin/orgs'), []);
  const [q, setQ] = useState('');
  const [filters, setFilters] = useState({ q: '', page: 1 });
  const users = useLoad(
    () =>
      api.get<{ page: number; pageSize: number; total: number; users: { id: string; name: string; email: string; is_staff: boolean; locked: boolean; last_login_at: string | null; orgs: string | null }[] }>(
        `/admin/users${query({ q: filters.q, page: filters.page, pageSize: 25 })}`,
      ),
    [filters.q, filters.page],
  );
  const [locking, setLocking] = useState<{ id: string; name: string; locked: boolean } | null>(null);
  const lock = useSubmit(async () => {
    await api.post(`/admin/users/${encodeURIComponent(locking!.id)}/lock`, { locked: !locking!.locked });
    toast(locking!.locked ? `${locking!.name} unlocked` : `${locking!.name} locked and signed out`);
    setLocking(null);
    users.reload();
  });
  const openLock = (target: { id: string; name: string; locked: boolean }) => {
    lock.setError(null);
    setLocking(target);
  };
  const closeLock = () => {
    setLocking(null);
    lock.setError(null);
  };
  return (
    <>
      <PageHeader title="Staff console" subtitle="Keystone platform support. Every action here is audited." />
      <div className="stack stack--lg">
        <section className="card" aria-labelledby="orgs-title">
          <div className="card__header">
            <h2 id="orgs-title">Workspaces</h2>
          </div>
          <ErrorAlert error={orgs.error} />
          {orgs.loading && !orgs.data ? (
            <Loading />
          ) : !orgs.data ? null : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Workspace</th>
                    <th scope="col">Plan</th>
                    <th scope="col" className="numeric">
                      Members
                    </th>
                    <th scope="col" className="numeric">
                      Requests
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {orgs.data.orgs.map((o) => (
                    <tr key={o.id}>
                      <td>
                        <span className="table__primary">{o.name}</span>
                        <span className="table__secondary">{o.slug}</span>
                      </td>
                      <td>{o.plan}</td>
                      <td className="numeric">{o.members}</td>
                      <td className="numeric">{o.requests}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <section className="card" aria-labelledby="users-title">
          <div className="card__header">
            <h2 id="users-title">Users</h2>
          </div>
          <form
            className="toolbar"
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              setFilters({ q: q.trim(), page: 1 });
            }}
          >
            <div className="field field--search">
              <label className="field__label" htmlFor="staff-q">
                Search
              </label>
              <input className="input" id="staff-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or email" />
            </div>
            <button className="btn btn--secondary" type="submit">
              Search
            </button>
          </form>
          <ErrorAlert error={users.error} />
          {users.loading && !users.data ? (
            <Loading />
          ) : !users.data ? null : (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">User</th>
                      <th scope="col">Status</th>
                      <th scope="col">Last active</th>
                      <th scope="col" className="text-right">
                        <span className="visually-hidden">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.data.users.map((u) => (
                      <tr key={u.id}>
                        <td>
                          <span className="table__primary">{u.name}</span>
                          <span className="table__secondary">
                            {u.email} · {u.orgs ?? 'no workspace'}
                          </span>
                        </td>
                        <td>{u.is_staff ? <Badge tone="info">Staff</Badge> : u.locked ? <Badge tone="danger">Locked</Badge> : <Badge tone="success">Active</Badge>}</td>
                        <td>{relative(u.last_login_at)}</td>
                        <td className="text-right">
                          {!u.is_staff ? (
                            <button className="btn btn--ghost btn--sm" type="button" onClick={() => openLock({ id: u.id, name: u.name, locked: u.locked })}>
                              {u.locked ? 'Unlock' : 'Lock'}
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination page={users.data.page} pageSize={users.data.pageSize} total={users.data.total} noun="users" onPage={(page) => setFilters({ ...filters, page })} />
            </>
          )}
        </section>
      </div>
      <Dialog
        open={locking !== null}
        title={locking?.locked ? `Unlock ${locking.name}?` : `Lock ${locking?.name}?`}
        onClose={closeLock}
        onSubmit={lock.run}
        actions={
          <button className={locking?.locked ? 'btn btn--primary' : 'btn btn--danger'} type="submit" aria-busy={lock.busy}>
            {locking?.locked ? 'Unlock' : 'Lock account'}
          </button>
        }
      >
        <p>{locking?.locked ? 'They will be able to sign in again.' : 'They are signed out everywhere and cannot sign in until unlocked.'}</p>
        <ErrorAlert error={lock.error} />
      </Dialog>
    </>
  );
}
