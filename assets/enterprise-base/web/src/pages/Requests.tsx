import { FormEvent, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, query } from '../api';
import { date, money } from '../format';
import { useSession } from '../session';
import { Badge, Empty, ErrorAlert, Icon, Loading, PageHeader, Pagination, StatusBadge, useLoad } from '../ui';

export interface RequestSummary {
  id: string;
  number: string;
  title: string;
  status: string;
  amount_cents: number;
  requester_id: string;
  requester_name: string;
  department_name: string;
  vendor_name: string | null;
  category: string;
  confidential: boolean;
  needed_by: string | null;
  submitted_at: string | null;
  created_at: string;
  updated_at: string;
}

interface ListResponse {
  page: number;
  pageSize: number;
  total: number;
  requests: RequestSummary[];
}

export interface Option {
  id: string;
  name: string;
}

const TABS: [string, string][] = [
  ['', 'All'],
  ['submitted', 'Awaiting approval'],
  ['changes_requested', 'Changes requested'],
  ['approved', 'Approved'],
  ['ordered', 'Ordered'],
  ['received', 'Received'],
  ['rejected', 'Rejected'],
  ['draft', 'Drafts'],
];

const SORTABLE: [string, string, boolean][] = [
  ['number', 'Request', false],
  ['updated', 'Updated', false],
  ['needed_by', 'Needed by', false],
  ['amount', 'Amount', true],
];

export function useOptions() {
  const departments = useLoad(() => api.get<{ departments: Option[] }>('/departments').then((r) => r.departments), []);
  const vendors = useLoad(
    () => api.get<{ vendors: (Option & { status: string })[] }>('/vendors?pageSize=100').then((r) => r.vendors),
    [],
  );
  return { departments: departments.data ?? [], vendors: vendors.data ?? [] };
}

export function Requests() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const status = params.get('status') ?? '';
  const sort = params.get('sort') ?? 'updated';
  const dir = params.get('dir') ?? 'desc';
  const page = Number(params.get('page') ?? '1') || 1;
  const { departments, vendors } = useOptions();
  const paramsKey = params.toString();
  const [draft, setDraft] = useState({
    q: params.get('q') ?? '',
    department: params.get('department') ?? '',
    vendor: params.get('vendor') ?? '',
    mine: params.get('mine') === '1',
  });

  useEffect(() => {
    setDraft({
      q: params.get('q') ?? '',
      department: params.get('department') ?? '',
      vendor: params.get('vendor') ?? '',
      mine: params.get('mine') === '1',
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paramsKey]);

  const { data, error, loading } = useLoad(
    () =>
      api.get<ListResponse>(
        `/requests${query({
          q: params.get('q'),
          status,
          department: params.get('department'),
          vendor: params.get('vendor'),
          mine: params.get('mine') === '1' ? '1' : undefined,
          sort,
          dir,
          page,
          pageSize: 20,
        })}`,
      ),
    [paramsKey],
  );

  const update = (changes: Record<string, string | undefined>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    if (!('page' in changes)) next.delete('page');
    setParams(next);
  };

  const apply = (event: FormEvent) => {
    event.preventDefault();
    update({ q: draft.q.trim() || undefined, department: draft.department || undefined, vendor: draft.vendor || undefined, mine: draft.mine ? '1' : undefined });
  };

  const toggleSort = (key: string, numeric: boolean) => {
    if (sort === key) update({ sort: key, dir: dir === 'asc' ? 'desc' : 'asc' });
    else update({ sort: key, dir: numeric || key === 'updated' ? 'desc' : 'asc' });
  };

  return (
    <>
      <PageHeader title="Purchase requests" subtitle="Every request you can see in this workspace, newest activity first.">
        {can('requests.create') ? (
          <Link className="btn btn--primary" to="/requests/new">
            <Icon name="plus" small />
            New request
          </Link>
        ) : null}
      </PageHeader>

      <div className="stack stack--lg">
        <nav className="tabs" aria-label="Request status">
          {TABS.map(([value, label]) => (
            <Link
              key={value || 'all'}
              className="tabs__link"
              to={`/requests${query({ ...Object.fromEntries(params), status: value, page: undefined })}`}
              aria-current={status === value ? 'page' : undefined}
            >
              {label}
            </Link>
          ))}
        </nav>

        <section className="card" aria-labelledby="requests-title">
          <h2 className="visually-hidden" id="requests-title">
            Request list
          </h2>
          <form className="toolbar" onSubmit={apply}>
            <div className="field field--search">
              <label className="field__label" htmlFor="filter-q">
                Search
              </label>
              <input
                className="input"
                id="filter-q"
                type="search"
                placeholder="Title, number, requester or vendor"
                value={draft.q}
                onChange={(e) => setDraft({ ...draft, q: e.target.value })}
              />
            </div>
            <div className="field">
              <label className="field__label" htmlFor="filter-department">
                Department
              </label>
              <select className="select" id="filter-department" value={draft.department} onChange={(e) => setDraft({ ...draft, department: e.target.value })}>
                <option value="">All departments</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label className="field__label" htmlFor="filter-vendor">
                Vendor
              </label>
              <select className="select" id="filter-vendor" value={draft.vendor} onChange={(e) => setDraft({ ...draft, vendor: e.target.value })}>
                <option value="">All vendors</option>
                {vendors.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.name}
                  </option>
                ))}
              </select>
            </div>
            <label className="check">
              <input type="checkbox" checked={draft.mine} onChange={(e) => setDraft({ ...draft, mine: e.target.checked })} />
              <span>Only mine</span>
            </label>
            <button className="btn btn--secondary" type="submit">
              <Icon name="filter" small />
              Apply
            </button>
          </form>

          <ErrorAlert error={error} />
          {loading && !data ? (
            <Loading rows={8} />
          ) : !data ? null : data.requests.length === 0 ? (
            <Empty icon="search" title="No matching requests">
              Try a different status tab or clear the filters.
            </Empty>
          ) : (
            <>
              <div className="table-wrap">
                <table className="table">
                  <caption className="visually-hidden">Purchase requests</caption>
                  <thead>
                    <tr>
                      {SORTABLE.slice(0, 1).map(([key, label, numeric]) => (
                        <SortHeader key={key} active={sort === key} dir={dir} label={label} onClick={() => toggleSort(key, numeric)} />
                      ))}
                      <th scope="col">Status</th>
                      <th scope="col">Department</th>
                      {SORTABLE.slice(1).map(([key, label, numeric]) => (
                        <SortHeader key={key} active={sort === key} dir={dir} label={label} numeric={numeric} onClick={() => toggleSort(key, numeric)} />
                      ))}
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
                            {r.number} · {r.requester_name}
                            {r.vendor_name ? ` · ${r.vendor_name}` : ''}
                          </span>
                        </td>
                        <td>
                          <div className="cluster">
                            <StatusBadge status={r.status} />
                            {r.confidential ? (
                              <Badge tone="neutral">
                                <Icon name="lock" small />
                                Confidential
                              </Badge>
                            ) : null}
                          </div>
                        </td>
                        <td>{r.department_name}</td>
                        <td>{date(r.updated_at)}</td>
                        <td>{date(r.needed_by)}</td>
                        <td className="numeric">{money(r.amount_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination page={data.page} pageSize={data.pageSize} total={data.total} noun="requests" onPage={(p) => update({ page: String(p) })} />
            </>
          )}
        </section>
      </div>
    </>
  );
}

function SortHeader({ label, active, dir, numeric, onClick }: { label: string; active: boolean; dir: string; numeric?: boolean; onClick(): void }) {
  return (
    <th scope="col" className={numeric ? 'numeric' : undefined} aria-sort={active ? (dir === 'asc' ? 'ascending' : 'descending') : undefined}>
      <button className="sort" type="button" onClick={onClick}>
        {label}
        {active ? <Icon name={dir === 'asc' ? 'chevron-up' : 'chevron-down'} small /> : null}
      </button>
    </th>
  );
}

interface QueueRow extends RequestSummary {
  within_limit: boolean;
  needs_two: boolean;
}

export function Approvals() {
  const { data, error, loading } = useLoad(() => api.get<{ requests: QueueRow[]; limit_cents: number }>('/approvals/queue'), []);
  const { session } = useSession();
  const owner = session?.membership?.role === 'owner';
  return (
    <>
      <PageHeader
        title="Approvals"
        subtitle={
          data
            ? owner
              ? 'Requests waiting for your decision. As an owner you can approve any amount.'
              : `Requests waiting for your decision. Your approval limit is ${money(data.limit_cents)} per request.`
            : 'Requests waiting for your decision.'
        }
      />
      <ErrorAlert error={error} />
      {loading && !data ? (
        <Loading rows={6} />
      ) : !data ? null : data.requests.length === 0 ? (
        <div className="card">
          <Empty icon="check-circle" title="You are all caught up">
            New requests that need your approval will appear here.
          </Empty>
        </div>
      ) : (
        <section className="card" aria-labelledby="queue-title">
          <div className="card__header">
            <h2 id="queue-title">{data.requests.length} waiting, oldest first</h2>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Request</th>
                  <th scope="col">Department</th>
                  <th scope="col">Submitted</th>
                  <th scope="col">Rules</th>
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
                        {r.number} · {r.requester_name}
                      </span>
                    </td>
                    <td>{r.department_name}</td>
                    <td>{date(r.submitted_at ?? r.created_at)}</td>
                    <td>
                      <div className="cluster">
                        {r.needs_two ? <Badge tone="info">Two approvers</Badge> : null}
                        {!r.within_limit ? <Badge tone="danger">Over your limit</Badge> : null}
                        {r.confidential ? <Badge tone="neutral">Confidential</Badge> : null}
                      </div>
                    </td>
                    <td className="numeric">{money(r.amount_cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}
