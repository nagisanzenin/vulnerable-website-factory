import { FormEvent, useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { api, ApiError, query } from '../api';
import { date, money } from '../format';
import { useSession } from '../session';
import {
  Badge, Breadcrumbs, Dialog, Empty, ErrorAlert, Field, fieldError, Icon, Loading, PageHeader, Pagination, StatusBadge, useLoad, useSubmit, useToast, VendorBadge,
} from '../ui';

interface Vendor {
  id: string;
  name: string;
  category: string;
  status: string;
  risk_tier: string;
  payment_terms: string;
  contact_name?: string;
  contact_email?: string;
  tax_id_last4?: string;
  spend_cents?: number;
  created_at: string;
}

const TERMS = ['Net 15', 'Net 30', 'Net 45', 'Net 60', 'Due on receipt'];
const CATEGORIES = ['Software', 'Hardware', 'Professional services', 'Facilities', 'Marketing', 'Travel', 'Training', 'Logistics', 'Office supplies'];
const RISK_TONE: Record<string, 'success' | 'warning' | 'danger'> = { low: 'success', medium: 'warning', high: 'danger' };

export function Vendors() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const paramsKey = params.toString();
  const [q, setQ] = useState(params.get('q') ?? '');
  const [creating, setCreating] = useState(false);
  const page = Number(params.get('page') ?? '1') || 1;

  useEffect(() => {
    setQ(params.get('q') ?? '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paramsKey]);

  const { data, error, loading, reload } = useLoad(
    () => api.get<{ page: number; pageSize: number; total: number; vendors: Vendor[] }>(`/vendors${query({ q: params.get('q'), status: params.get('status'), page, pageSize: 25 })}`),
    [paramsKey],
  );
  const set = (key: string, value?: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key !== 'page') next.delete('page');
    setParams(next);
  };

  return (
    <>
      <PageHeader title="Vendors" subtitle="Approved suppliers, their terms and what you have spent with them.">
        {can('vendors.manage') ? (
          <button className="btn btn--primary" type="button" onClick={() => setCreating(true)}>
            <Icon name="plus" small />
            Add vendor
          </button>
        ) : null}
      </PageHeader>
      <div className="stack stack--lg">
        <nav className="tabs" aria-label="Vendor status">
          {[
            ['', 'All'],
            ['active', 'Active'],
            ['pending_review', 'Pending review'],
            ['blocked', 'Blocked'],
          ].map(([value, label]) => (
            <Link key={value || 'all'} className="tabs__link" to={`/vendors${query({ q: params.get('q'), status: value })}`} aria-current={(params.get('status') ?? '') === value ? 'page' : undefined}>
              {label}
            </Link>
          ))}
        </nav>
        <section className="card" aria-labelledby="vendor-list">
          <h2 className="visually-hidden" id="vendor-list">
            Vendor list
          </h2>
          <form
            className="toolbar"
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              set('q', q.trim() || undefined);
            }}
          >
            <div className="field field--search">
              <label className="field__label" htmlFor="vendor-q">
                Search
              </label>
              <input className="input" id="vendor-q" type="search" placeholder="Vendor name or category" value={q} onChange={(e) => setQ(e.target.value)} />
            </div>
            <button className="btn btn--secondary" type="submit">
              <Icon name="search" small />
              Search
            </button>
          </form>
          <ErrorAlert error={error} />
          {loading && !data ? (
            <Loading rows={8} />
          ) : !data ? null : data.vendors.length === 0 ? (
            <Empty icon="truck" title="No vendors found" />
          ) : (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">Vendor</th>
                      <th scope="col">Status</th>
                      <th scope="col">Risk</th>
                      <th scope="col">Terms</th>
                      <th scope="col" className="numeric">
                        Approved spend
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.vendors.map((v) => (
                      <tr key={v.id}>
                        <td>
                          <Link className="table__primary" to={`/vendors/${v.id}`}>
                            {v.name}
                          </Link>
                          <span className="table__secondary">{v.category}</span>
                        </td>
                        <td>
                          <VendorBadge status={v.status} />
                        </td>
                        <td>
                          <Badge tone={RISK_TONE[v.risk_tier] ?? 'warning'}>{v.risk_tier}</Badge>
                        </td>
                        <td>{v.payment_terms}</td>
                        <td className="numeric">{money(v.spend_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination page={data.page} pageSize={data.pageSize} total={data.total} noun="vendors" onPage={(p) => set('page', String(p))} />
            </>
          )}
        </section>
      </div>
      {creating ? <VendorDialog open onClose={() => setCreating(false)} onSaved={reload} /> : null}
    </>
  );
}

function VendorDialog({ open, vendor, onClose, onSaved }: { open: boolean; vendor?: Vendor; onClose(): void; onSaved(): void }) {
  const toast = useToast();
  const [form, setForm] = useState({
    name: vendor?.name ?? '',
    category: vendor?.category ?? 'Software',
    status: vendor?.status ?? 'pending_review',
    risk_tier: vendor?.risk_tier ?? 'low',
    contact_name: vendor?.contact_name ?? '',
    contact_email: vendor?.contact_email ?? '',
    payment_terms: vendor?.payment_terms ?? 'Net 30',
    tax_id_last4: vendor?.tax_id_last4 ?? '',
  });
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [key]: e.target.value });
  const { busy, error, run } = useSubmit(async () => {
    if (vendor) await api.patch(`/vendors/${vendor.id}`, form);
    else await api.post('/vendors', form);
    toast(vendor ? 'Vendor updated' : 'Vendor added');
    onSaved();
    onClose();
  });
  return (
    <Dialog
      open={open}
      wide
      title={vendor ? `Edit ${vendor.name}` : 'Add a vendor'}
      onClose={onClose}
      onSubmit={run}
      actions={
        <button className="btn btn--primary" type="submit" aria-busy={busy}>
          {vendor ? 'Save vendor' : 'Add vendor'}
        </button>
      }
    >
      {error && !(error instanceof ApiError && Object.keys(error.fields).length) ? <ErrorAlert error={error} /> : null}
      <div className="form-grid form-grid--2">
        <Field label="Legal name" error={fieldError(error, 'name')}>
          {(p) => <input {...p} className="input" value={form.name} onChange={set('name')} />}
        </Field>
        <Field label="Category" error={fieldError(error, 'category')}>
          {(p) => (
            <select {...p} className="select" value={form.category} onChange={set('category')}>
              {CATEGORIES.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Status" error={fieldError(error, 'status')}>
          {(p) => (
            <select {...p} className="select" value={form.status} onChange={set('status')}>
              <option value="active">Active</option>
              <option value="pending_review">Pending review</option>
              <option value="blocked">Blocked</option>
            </select>
          )}
        </Field>
        <Field label="Risk tier" error={fieldError(error, 'risk_tier')}>
          {(p) => (
            <select {...p} className="select" value={form.risk_tier} onChange={set('risk_tier')}>
              <option value="low">Low</option>
              <option value="medium">Medium</option>
              <option value="high">High</option>
            </select>
          )}
        </Field>
        <Field label="Contact name" optional error={fieldError(error, 'contact_name')}>
          {(p) => <input {...p} className="input" value={form.contact_name} onChange={set('contact_name')} />}
        </Field>
        <Field label="Contact email" optional error={fieldError(error, 'contact_email')}>
          {(p) => <input {...p} className="input" type="email" value={form.contact_email} onChange={set('contact_email')} />}
        </Field>
        <Field label="Payment terms" error={fieldError(error, 'payment_terms')}>
          {(p) => (
            <select {...p} className="select" value={form.payment_terms} onChange={set('payment_terms')}>
              {TERMS.map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Tax ID (last 4)" optional error={fieldError(error, 'tax_id_last4')}>
          {(p) => <input {...p} className="input" inputMode="numeric" maxLength={4} value={form.tax_id_last4} onChange={set('tax_id_last4')} />}
        </Field>
      </div>
    </Dialog>
  );
}

export function VendorDetail() {
  const { id = '' } = useParams();
  const { can } = useSession();
  const [editing, setEditing] = useState(false);
  const { data, error, loading, reload } = useLoad(
    () => api.get<{ vendor: Vendor; requests: { id: string; number: string; title: string; status: string; amount_cents: number; created_at: string }[]; requestCount: number }>(`/vendors/${encodeURIComponent(id)}`),
    [id],
  );
  if (error) {
    return (
      <>
        <PageHeader title={error instanceof ApiError && error.status === 404 ? 'Vendor not found' : 'Could not load vendor'} />
        <ErrorAlert error={error} />
      </>
    );
  }
  if (loading && !data) {
    return (
      <>
        <h1 className="visually-hidden">Vendor</h1>
        <Loading rows={6} />
      </>
    );
  }
  if (!data) return null;
  const v = data.vendor;
  return (
    <div className="stack stack--lg">
      <Breadcrumbs items={[{ label: 'Vendors', to: '/vendors' }, { label: v.name }]} />
      <PageHeader title={v.name} subtitle={`${v.category} · Supplier since ${date(v.created_at)}`}>
        <VendorBadge status={v.status} />
        {can('vendors.manage') ? (
          <button className="btn btn--secondary" type="button" onClick={() => setEditing(true)}>
            <Icon name="edit" small />
            Edit
          </button>
        ) : null}
      </PageHeader>
      <div className="split">
        <section className="card" aria-labelledby="vendor-requests">
          <div className="card__header">
            <h2 id="vendor-requests">Recent requests</h2>
            <Link className="btn btn--ghost btn--sm" to={`/requests?vendor=${v.id}`}>
              All {data.requestCount}
              <Icon name="chevron-right" small />
            </Link>
          </div>
          {data.requests.length === 0 ? (
            <Empty title="No requests with this vendor yet" />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Request</th>
                    <th scope="col">Status</th>
                    <th scope="col" className="numeric">
                      Amount
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.requests.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <Link className="table__primary" to={`/requests/${r.id}`}>
                          {r.title}
                        </Link>
                        <span className="table__secondary">
                          {r.number} · {date(r.created_at)}
                        </span>
                      </td>
                      <td>
                        <StatusBadge status={r.status} />
                      </td>
                      <td className="numeric">{money(r.amount_cents)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <section className="card" aria-labelledby="vendor-profile">
          <div className="card__header">
            <h2 id="vendor-profile">Profile</h2>
          </div>
          <div className="card__body">
            <dl className="details-list">
              <div>
                <dt>Risk tier</dt>
                <dd>
                  <Badge tone={RISK_TONE[v.risk_tier] ?? 'warning'}>{v.risk_tier}</Badge>
                </dd>
              </div>
              <div>
                <dt>Payment terms</dt>
                <dd>{v.payment_terms}</dd>
              </div>
              <div>
                <dt>Contact</dt>
                <dd>{v.contact_name || '—'}</dd>
              </div>
              <div>
                <dt>Email</dt>
                <dd>{v.contact_email ? <a href={`mailto:${v.contact_email}`}>{v.contact_email}</a> : '—'}</dd>
              </div>
              <div>
                <dt>Tax ID</dt>
                <dd>{v.tax_id_last4 ? `•••• ${v.tax_id_last4}` : '—'}</dd>
              </div>
            </dl>
          </div>
        </section>
      </div>
      {editing ? <VendorDialog open vendor={v} onClose={() => setEditing(false)} onSaved={reload} /> : null}
    </div>
  );
}
