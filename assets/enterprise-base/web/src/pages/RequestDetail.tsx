import { FormEvent, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, ApiError } from '../api';
import { actionLabel, date, dateTime, initials, money, relative } from '../format';
import { useSession } from '../session';
import {
  Alert, Avatar, Badge, Breadcrumbs, Dialog, Empty, ErrorAlert, Field, Icon, Loading, PageHeader, StatusBadge, useLoad, useSubmit, useToast,
} from '../ui';
import { RequestSummary } from './Requests';

interface Detail {
  request: RequestSummary & { description: string; vendor_id: string | null; department_id: string; decided_at: string | null };
  lines: { id: string; position: number; description: string; quantity: number; unit_cents: number }[];
  approvals: { id: string; decision: string; note: string; created_at: string; approver_name: string; approver_title: string }[];
  approvalsNeeded: number;
  approvalsHave: number;
  comments: { id: string; body: string; html: string; created_at: string; author_name: string }[];
  attachments: { id: string; filename: string; content_type: string; size_bytes: number; created_at: string; uploader_name: string }[];
  history: { id?: string; action: string; created_at: string; actor_name: string | null }[];
  can: { edit: boolean; submit: boolean; cancel: boolean; decide: boolean; fulfil: boolean; comment: boolean; attach: boolean };
}

type Decision = 'approved' | 'rejected' | 'changes_requested';

const DECISION_COPY: Record<Decision, { title: string; button: string; tone: string }> = {
  approved: { title: 'Approve this request?', button: 'Approve', tone: 'btn--primary' },
  rejected: { title: 'Reject this request?', button: 'Reject request', tone: 'btn--danger' },
  changes_requested: { title: 'Send back for changes?', button: 'Send back', tone: 'btn--primary' },
};

function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function RequestDetail() {
  const { id = '' } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const { refresh } = useSession();
  const encodedId = encodeURIComponent(id);
  const { data, error, loading, reload } = useLoad(() => api.get<Detail>(`/requests/${encodedId}`), [id]);
  const [decision, setDecision] = useState<Decision | null>(null);
  const [note, setNote] = useState('');
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [comment, setComment] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  const decide = useSubmit(async () => {
    const result = await api.post<{ status: string; approvalsNeeded: number; approvalsHave: number }>(`/requests/${encodedId}/decision`, { decision: decision!, note });
    setDecision(null);
    setNote('');
    toast(
      result.status === 'submitted'
        ? `Approval recorded. ${result.approvalsHave} of ${result.approvalsNeeded} approvals in.`
        : `Request ${result.status === 'changes_requested' ? 'sent back' : result.status}.`,
    );
    try {
      await refresh();
    } catch {
      // Session refresh is best-effort after decision succeeds.
    }
    reload();
  });

  const openDecision = (next: Decision) => {
    setNote('');
    decide.setError(null);
    setDecision(next);
  };

  const closeDecision = () => {
    setDecision(null);
    setNote('');
    decide.setError(null);
  };

  const [actBusy, setActBusy] = useState(false);
  const actBusyRef = useRef(false);
  const [actError, setActError] = useState<unknown>(null);
  const act = async (path: string, body: Record<string, unknown>, message: string) => {
    if (actBusyRef.current) return;
    actBusyRef.current = true;
    setActBusy(true);
    setActError(null);
    try {
      await api.post(`/requests/${encodedId}/${path}`, body);
      toast(message);
      reload();
    } catch (err) {
      setActError(err);
    } finally {
      actBusyRef.current = false;
      setActBusy(false);
      setConfirmCancel(false);
    }
  };

  const postComment = useSubmit(async () => {
    await api.post(`/requests/${encodedId}/comments`, { body: comment });
    setComment('');
    reload();
  });

  const upload = useSubmit(async () => {
    const file = fileRef.current?.files?.[0];
    if (!file) throw new ApiError(400, 'bad_request', 'Choose a file to upload.');
    const form = new FormData();
    form.append('file', file);
    await api.post(`/requests/${encodedId}/attachments`, form);
    if (fileRef.current) fileRef.current.value = '';
    toast(`${file.name} attached`);
    reload();
  });

  if (error instanceof ApiError && error.status === 404) {
    return (
      <>
        <PageHeader title="Request not found" />
        <div className="card">
          <Empty icon="search" title="This request does not exist or you do not have access to it">
            <Link to="/requests">Back to purchase requests</Link>
          </Empty>
        </div>
      </>
    );
  }
  if (loading && !data) {
    return (
      <>
        <h1 className="visually-hidden">Purchase request</h1>
        <Loading rows={8} />
      </>
    );
  }
  if (!data) {
    return (
      <>
        <PageHeader title="Could not load request" />
        <ErrorAlert error={error} />
      </>
    );
  }

  const r = data.request;
  const total = data.lines.reduce((sum, l) => sum + l.quantity * l.unit_cents, 0);
  const latestChangesRequest = data.approvals
    .filter((a) => a.decision === 'changes_requested')
    .reduce<Detail['approvals'][number] | null>(
      (latest, entry) => (!latest || new Date(entry.created_at).getTime() >= new Date(latest.created_at).getTime() ? entry : latest),
      null,
    );
  const historyKeyCounts = new Map<string, number>();
  const historyRows = data.history.map((h) => {
    const base = h.id ?? `${h.created_at}|${h.action}|${h.actor_name ?? ''}`;
    const seen = historyKeyCounts.get(base) ?? 0;
    historyKeyCounts.set(base, seen + 1);
    return { item: h, key: seen === 0 ? base : `${base}#${seen}` };
  });

  return (
    <div className="stack stack--lg">
      <Breadcrumbs items={[{ label: 'Purchase requests', to: '/requests' }, { label: r.number }]} />
      <PageHeader
        title={r.title}
        subtitle={
          <>
            {r.number} · Raised by {r.requester_name} on {date(r.created_at)} · {r.department_name}
          </>
        }
      >
        <StatusBadge status={r.status} />
        {data.can.edit ? (
          <Link className="btn btn--secondary" to={`/requests/${r.id}/edit`}>
            <Icon name="edit" small />
            Edit
          </Link>
        ) : null}
        {data.can.submit ? (
          <button className="btn btn--primary" type="button" disabled={actBusy} aria-busy={actBusy} onClick={() => void act('submit', {}, 'Submitted for approval')}>
            <Icon name="send" small />
            Submit
          </button>
        ) : null}
        {data.can.decide ? (
          <>
            <button className="btn btn--secondary" type="button" onClick={() => openDecision('changes_requested')}>
              Request changes
            </button>
            <button className="btn btn--danger" type="button" onClick={() => openDecision('rejected')}>
              Reject
            </button>
            <button className="btn btn--primary" type="button" onClick={() => openDecision('approved')}>
              <Icon name="check" small />
              Approve
            </button>
          </>
        ) : null}
        {data.can.fulfil ? (
          <button
            className="btn btn--primary"
            type="button"
            disabled={actBusy}
            aria-busy={actBusy}
            onClick={() => {
              const step = r.status === 'approved' ? 'ordered' : 'received';
              void act('fulfilment', { step }, step === 'ordered' ? 'Marked as ordered' : 'Marked as received');
            }}
          >
            {r.status === 'approved' ? 'Mark as ordered' : 'Mark as received'}
          </button>
        ) : null}
        {data.can.cancel ? (
          <button className="btn btn--ghost" type="button" onClick={() => setConfirmCancel(true)}>
            Cancel request
          </button>
        ) : null}
      </PageHeader>

      <ErrorAlert error={actError} />
      {r.confidential ? (
        <Alert tone="info" title="Confidential request">
          <p>Only the requester and workspace administrators can see this request.</p>
        </Alert>
      ) : null}
      {r.status === 'changes_requested' ? (
        <Alert tone="warning" title="Changes requested">
          <p>{latestChangesRequest?.note || 'An approver asked for updates before approving this request.'}</p>
        </Alert>
      ) : null}

      <div className="split">
        <div className="stack stack--lg">
          <section className="card" aria-labelledby="details-title">
            <div className="card__header">
              <h2 id="details-title">Details</h2>
            </div>
            <div className="card__body stack">
              <dl className="details-list">
                <div>
                  <dt>Amount</dt>
                  <dd>{money(r.amount_cents)} USD</dd>
                </div>
                <div>
                  <dt>Category</dt>
                  <dd>{r.category}</dd>
                </div>
                <div>
                  <dt>Vendor</dt>
                  <dd>{r.vendor_id ? <Link to={`/vendors/${r.vendor_id}`}>{r.vendor_name}</Link> : 'Not chosen yet'}</dd>
                </div>
                <div>
                  <dt>Needed by</dt>
                  <dd>{date(r.needed_by)}</dd>
                </div>
                <div>
                  <dt>Submitted</dt>
                  <dd>{dateTime(r.submitted_at)}</dd>
                </div>
                <div>
                  <dt>Approvals</dt>
                  <dd>
                    {data.approvalsHave} of {data.approvalsNeeded} required
                  </dd>
                </div>
              </dl>
              {r.description ? <p className="text-sm">{r.description}</p> : null}
            </div>
          </section>

          <section className="card" aria-labelledby="lines-title">
            <div className="card__header">
              <h2 id="lines-title">Line items</h2>
            </div>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Description</th>
                    <th scope="col" className="numeric">
                      Qty
                    </th>
                    <th scope="col" className="numeric">
                      Unit price
                    </th>
                    <th scope="col" className="numeric">
                      Total
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.lines.map((l) => (
                    <tr key={l.id}>
                      <td>{l.description}</td>
                      <td className="numeric">{l.quantity}</td>
                      <td className="numeric">{money(l.unit_cents)}</td>
                      <td className="numeric">{money(l.quantity * l.unit_cents)}</td>
                    </tr>
                  ))}
                  <tr className="table__total">
                    <th scope="row" colSpan={3}>
                      Total
                    </th>
                    <td className="numeric">
                      <strong>{money(total)}</strong>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section className="card" aria-labelledby="comments-title">
            <div className="card__header">
              <h2 id="comments-title">Discussion</h2>
              <span className="text-sm text-muted">{data.comments.length === 1 ? '1 comment' : `${data.comments.length} comments`}</span>
            </div>
            <div className="card__body stack stack--lg">
              {data.comments.length === 0 ? <p className="text-sm text-muted">No comments yet. Questions for the requester or approvers go here.</p> : null}
              {data.comments.map((c) => (
                <article key={c.id} className="comment">
                  <Avatar label={initials(c.author_name)} />
                  <div className="stack stack--sm">
                    <p className="text-sm">
                      <strong>{c.author_name}</strong> <span className="text-subtle">{relative(c.created_at)}</span>
                    </p>
                    <div className="comment__body" dangerouslySetInnerHTML={{ __html: c.html }} />
                  </div>
                </article>
              ))}
              {data.can.comment ? (
                <form className="stack" onSubmit={postComment.run}>
                  <Field label="Add a comment" hint="Supports **bold**, _italic_, `code`, [links](https://…) and @mentions.">
                    {(p) => <textarea {...p} className="textarea" rows={3} value={comment} onChange={(e) => setComment(e.target.value)} />}
                  </Field>
                  <ErrorAlert error={postComment.error} />
                  <div className="cluster">
                    <button className="btn btn--secondary" type="submit" aria-busy={postComment.busy} disabled={!comment.trim()}>
                      <Icon name="message" small />
                      Comment
                    </button>
                  </div>
                </form>
              ) : null}
            </div>
          </section>
        </div>

        <div className="stack stack--lg">
          <section className="card" aria-labelledby="approvals-title">
            <div className="card__header">
              <h2 id="approvals-title">Approvals</h2>
              {data.approvalsNeeded > 1 ? <Badge tone="info">Two approvers</Badge> : null}
            </div>
            <div className="card__body">
              {data.approvals.length === 0 ? (
                <p className="text-sm text-muted">{r.status === 'draft' ? 'Submit the request to start approval.' : 'No decisions yet.'}</p>
              ) : (
                <ol className="timeline">
                  {data.approvals.map((a) => (
                    <li key={a.id} className="timeline__item">
                      <Avatar label={initials(a.approver_name)} />
                      <div>
                        <p className="text-sm">
                          <strong>{a.approver_name}</strong> {actionLabel(`request.${a.decision}`)}
                        </p>
                        {a.note ? <p className="text-sm text-muted">“{a.note}”</p> : null}
                        <p className="timeline__meta">
                          {a.approver_title} · {dateTime(a.created_at)}
                        </p>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </section>

          <section className="card" aria-labelledby="files-title">
            <div className="card__header">
              <h2 id="files-title">Documents</h2>
            </div>
            <div className="card__body stack">
              {data.attachments.length === 0 ? <p className="text-sm text-muted">No quotes or documents attached.</p> : null}
              {data.attachments.map((a) => (
                <div key={a.id} className="cluster cluster--between">
                  <div className="text-sm">
                    <a href={`/api/attachments/${a.id}/download`}>
                      <Icon name="paperclip" small /> {a.filename}
                    </a>
                    <div className="text-subtle text-xs">
                      {size(a.size_bytes)} · {a.uploader_name} · {date(a.created_at)}
                    </div>
                  </div>
                  <a className="icon-btn" href={`/api/attachments/${a.id}/download`}>
                    <Icon name="download" small />
                    <span className="visually-hidden">Download {a.filename}</span>
                  </a>
                </div>
              ))}
              {data.can.attach ? (
                <form className="stack stack--sm" onSubmit={upload.run}>
                  <Field label="Attach a document" hint="PDF, PNG, JPEG, CSV, TXT or XLSX up to 5 MB.">
                    {(p) => <input {...p} ref={fileRef} className="input" type="file" accept=".pdf,.png,.jpg,.jpeg,.csv,.txt,.xlsx" />}
                  </Field>
                  <ErrorAlert error={upload.error} />
                  <div className="cluster">
                    <button className="btn btn--secondary btn--sm" type="submit" aria-busy={upload.busy}>
                      Upload
                    </button>
                  </div>
                </form>
              ) : null}
            </div>
          </section>

          <section className="card" aria-labelledby="history-title">
            <div className="card__header">
              <h2 id="history-title">History</h2>
            </div>
            <div className="card__body">
              <ol className="timeline">
                {historyRows.map(({ item: h, key }) => (
                  <li key={key} className="timeline__item">
                    <Avatar label={initials(h.actor_name ?? 'System')} />
                    <div>
                      <p className="text-sm">
                        <strong>{h.actor_name ?? 'System'}</strong> {actionLabel(h.action)}
                      </p>
                      <p className="timeline__meta">{dateTime(h.created_at)}</p>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          </section>
        </div>
      </div>

      <Dialog
        open={decision !== null}
        title={decision ? DECISION_COPY[decision].title : ''}
        onClose={closeDecision}
        onSubmit={(e: FormEvent) => void decide.run(e)}
        actions={
          decision ? (
            <button className={`btn ${DECISION_COPY[decision].tone}`} type="submit" aria-busy={decide.busy}>
              {DECISION_COPY[decision].button}
            </button>
          ) : null
        }
      >
        <p>
          {r.number} · {money(r.amount_cents)} for {r.department_name}. {r.requester_name} will be notified.
        </p>
        <Field label={decision === 'approved' ? 'Note' : 'Reason'} optional={decision === 'approved'} error={decide.error instanceof ApiError ? decide.error.fields.note : undefined}>
          {(p) => <textarea {...p} className="textarea" rows={3} value={note} onChange={(e) => setNote(e.target.value)} />}
        </Field>
        {decide.error && !(decide.error instanceof ApiError && decide.error.fields.note) ? <ErrorAlert error={decide.error} /> : null}
      </Dialog>

      <Dialog
        open={confirmCancel}
        title="Cancel this request?"
        onClose={() => setConfirmCancel(false)}
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          void act('cancel', {}, 'Request cancelled');
        }}
        actions={
          <button className="btn btn--danger" type="submit" disabled={actBusy} aria-busy={actBusy}>
            Cancel request
          </button>
        }
      >
        <p>Approvers will no longer see it and it cannot be reopened. Raise a new request if you need it later.</p>
      </Dialog>

      <div className="cluster">
        <button className="btn btn--ghost btn--sm" type="button" onClick={() => navigate(-1)}>
          <Icon name="chevron-left" small />
          Back
        </button>
      </div>
    </div>
  );
}
