import { Link } from 'react-router-dom';
import { api } from '../api';
import { money, moneyCompact, relative } from '../format';
import { useSession } from '../session';
import { Alert, Empty, ErrorAlert, Icon, Loading, PageHeader, StatusBadge, useLoad } from '../ui';

interface DashboardData {
  stats: { openRequests: number; myOpenRequests: number; awaitingMe: number; approvedThisMonthCents: number; approvedThisMonthCount: number };
  recent: { id: string; number: string; title: string; status: string; amount_cents: number; requester_name: string; vendor_name: string | null; updated_at: string }[];
  budgets: { id: string; name: string; code: string; budget_cents: number; committed_cents: number }[] | null;
}

export function Dashboard() {
  const { session, can } = useSession();
  const { data, error, loading } = useLoad(() => api.get<DashboardData>('/dashboard'), []);
  const first = session?.user?.name.split(' ')[0];

  return (
    <>
      <PageHeader title="Overview" subtitle={`Good to see you, ${first}. Here is where spend stands in ${session?.org?.name}.`}>
        {can('requests.create') ? (
          <Link className="btn btn--primary" to="/requests/new">
            <Icon name="plus" small />
            New request
          </Link>
        ) : null}
      </PageHeader>
      <ErrorAlert error={error} />
      {loading && !data ? (
        <Loading rows={6} />
      ) : !data ? null : (
        <div className="stack stack--lg">
          {data.stats.awaitingMe > 0 ? (
            <Alert tone="warning" title={`${data.stats.awaitingMe} request${data.stats.awaitingMe === 1 ? '' : 's'} waiting for your decision`}>
              <p>
                Requesters are blocked until you approve, reject or send back. <Link to="/approvals">Open the approval queue</Link>
              </p>
            </Alert>
          ) : null}

          <section className="grid grid--quad" aria-label="Spend summary">
            <div className="card stat">
              <span className="stat__label">Approved this month</span>
              <span className="stat__value">{money(data.stats.approvedThisMonthCents)}</span>
              <span className="text-sm text-muted">{data.stats.approvedThisMonthCount} requests</span>
            </div>
            <div className="card stat">
              <span className="stat__label">Awaiting approval</span>
              <span className="stat__value">{data.stats.openRequests}</span>
              <span className="text-sm text-muted">visible to you</span>
            </div>
            <div className="card stat">
              <span className="stat__label">Your open requests</span>
              <span className="stat__value">{data.stats.myOpenRequests}</span>
              <Link className="text-sm" to="/requests?mine=1">
                View mine
              </Link>
            </div>
            <div className="card stat">
              <span className="stat__label">Waiting on you</span>
              <span className="stat__value">{data.stats.awaitingMe}</span>
              <span className="text-sm text-muted">{can('requests.approve') ? 'approval decisions' : 'you do not approve spend'}</span>
            </div>
          </section>

          <div className="split">
            <section className="card" aria-labelledby="recent-title">
              <div className="card__header">
                <h2 id="recent-title">Recently updated</h2>
                <Link className="btn btn--ghost btn--sm" to="/requests">
                  View all
                  <Icon name="chevron-right" small />
                </Link>
              </div>
              {data.recent.length === 0 ? (
                <Empty title="No requests yet">Raise a purchase request and it will show up here.</Empty>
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
                      {data.recent.map((r) => (
                        <tr key={r.id}>
                          <td>
                            <Link className="table__primary" to={`/requests/${r.id}`}>
                              {r.title}
                            </Link>
                            <span className="table__secondary">
                              {r.number} · {r.requester_name}
                              {r.vendor_name ? ` · ${r.vendor_name}` : ''} · updated {relative(r.updated_at)}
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

            <section className="card" aria-labelledby="budget-title">
              <div className="card__header">
                <h2 id="budget-title">Department budgets</h2>
                <Link className="btn btn--ghost btn--sm" to="/departments">
                  Details
                  <Icon name="chevron-right" small />
                </Link>
              </div>
              <div className="card__body stack">
                {data.budgets ? (
                  data.budgets.map((b) => (
                    <div className="budget" key={b.id}>
                      <div className="cluster cluster--between text-sm">
                        <span>{b.name}</span>
                        <span className="text-muted">
                          {moneyCompact(b.committed_cents)} of {moneyCompact(b.budget_cents)}
                        </span>
                      </div>
                      <progress className="progress" value={b.committed_cents} max={Math.max(1, b.budget_cents)} aria-label={`${b.name} budget used`} />
                    </div>
                  ))
                ) : (
                  <p className="text-sm text-muted">Budget figures are visible to approvers, auditors and administrators.</p>
                )}
              </div>
            </section>
          </div>
        </div>
      )}
    </>
  );
}
