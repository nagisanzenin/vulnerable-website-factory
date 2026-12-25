import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, ApiError } from '../api';
import { centsFromInput, inputFromCents, money } from '../format';
import { useSession } from '../session';
import { Alert, Breadcrumbs, ErrorAlert, Field, fieldError, Icon, Loading, PageHeader, useLoad, useToast } from '../ui';
import { useOptions } from './Requests';

interface LineDraft {
  key: number;
  description: string;
  quantity: string;
  unit: string;
}

interface FormState {
  title: string;
  description: string;
  category: string;
  department_id: string;
  vendor_id: string;
  needed_by: string;
  confidential: boolean;
}

let lineKey = 0;
const newLine = (description = '', quantity = '1', unit = ''): LineDraft => ({ key: ++lineKey, description, quantity, unit });

const emptyForm = (departmentId: string): FormState => ({
  title: '',
  description: '',
  category: 'Software',
  department_id: departmentId,
  vendor_id: '',
  needed_by: '',
  confidential: false,
});

export function RequestForm() {
  const { id } = useParams();
  const editing = Boolean(id);
  const navigate = useNavigate();
  const toast = useToast();
  const { session, can } = useSession();
  const { departments, vendors } = useOptions();
  const categories = useLoad(() => api.get<{ categories: string[] }>('/meta/categories').then((r) => r.categories), []);
  const existing = useLoad(
    () => (id ? api.get<{ request: FormState & { status: string; number: string; vendor_id: string | null; needed_by: string | null }; lines: { description: string; quantity: number; unit_cents: number }[]; can: { edit: boolean } }>(`/requests/${encodeURIComponent(id)}`) : Promise.resolve(null)),
    [id],
  );
  const [form, setForm] = useState<FormState>(() => emptyForm(session?.membership?.department_id ?? ''));
  const [lines, setLines] = useState<LineDraft[]>([newLine()]);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setForm(emptyForm(session?.membership?.department_id ?? ''));
    setLines([newLine()]);
    setError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  useEffect(() => {
    const data = existing.data;
    if (!data) return;
    const r = data.request;
    setForm({
      title: r.title,
      description: r.description,
      category: r.category,
      department_id: r.department_id,
      vendor_id: r.vendor_id ?? '',
      needed_by: r.needed_by ?? '',
      confidential: r.confidential,
    });
    setLines(data.lines.map((l) => newLine(l.description, String(l.quantity), inputFromCents(l.unit_cents))));
  }, [existing.data]);

  const ownDepartmentOnly = !session?.permissions?.includes('requests.view_all');
  const total = lines.reduce((sum, l) => sum + (Number(l.quantity) || 0) * centsFromInput(l.unit), 0);
  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => setForm((f) => ({ ...f, [key]: value }));
  const setLine = (key: number, patch: Partial<LineDraft>) => setLines((list) => list.map((l) => (l.key === key ? { ...l, ...patch } : l)));

  const save = async (submit: boolean) => {
    if (busyRef.current) return;
    const fieldErrors: Record<string, string> = {};
    const parsedLines = lines.map((l, index) => {
      const unit_cents = centsFromInput(l.unit);
      if (!Number.isFinite(unit_cents)) {
        fieldErrors[`lines.${index}.unit_cents`] = 'Enter a valid non-negative dollar amount.';
      }
      return { description: l.description, quantity: Number(l.quantity) || 0, unit_cents };
    });
    if (Object.keys(fieldErrors).length > 0) {
      setError(new ApiError(400, 'validation_error', 'Check the highlighted fields below.', fieldErrors));
      window.scrollTo({ top: 0 });
      return;
    }
    busyRef.current = true;
    setBusy(true);
    setError(null);
    const payload = {
      title: form.title,
      description: form.description,
      category: form.category,
      department_id: form.department_id || undefined,
      vendor_id: form.vendor_id || null,
      needed_by: form.needed_by || null,
      confidential: form.confidential,
      lines: parsedLines,
    };
    try {
      let target = id;
      if (editing) {
        const encodedId = encodeURIComponent(id!);
        await api.patch(`/requests/${encodedId}`, payload);
        if (submit) await api.post(`/requests/${encodedId}/submit`);
      } else {
        const created = await api.post<{ id: string; number: string }>('/requests', { ...payload, submit });
        target = created.id;
      }
      toast(submit ? 'Submitted for approval' : 'Draft saved');
      navigate(`/requests/${target}`);
    } catch (err) {
      setError(err);
      window.scrollTo({ top: 0 });
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  if (!editing && !can('requests.create')) {
    return (
      <>
        <PageHeader title="Cannot create purchase requests" />
        <Alert tone="info" title="Your role does not have permission to create purchase requests.">
          <p>
            <Link to="/requests">Back to purchase requests</Link>
          </p>
        </Alert>
      </>
    );
  }
  if (editing && existing.error) return <ErrorAlert error={existing.error} />;
  if (editing && existing.loading && !existing.data) {
    return (
      <>
        <h1 className="visually-hidden">Edit request</h1>
        <Loading rows={8} />
      </>
    );
  }
  if (editing && !existing.data) return null;
  if (editing && existing.data && !existing.data.can.edit) {
    return (
      <>
        <PageHeader title="This request can no longer be edited" />
        <Alert tone="info" title="Only drafts and requests sent back for changes can be edited.">
          <p>
            <Link to={`/requests/${id}`}>Back to the request</Link>
          </p>
        </Alert>
      </>
    );
  }

  const lineError = (index: number, field: string) => fieldError(error, `lines.${index}.${field}`);

  return (
    <div className="stack stack--lg">
      <Breadcrumbs
        items={[
          { label: 'Purchase requests', to: '/requests' },
          ...(editing ? [{ label: existing.data!.request.number, to: `/requests/${id}` }] : []),
          { label: editing ? 'Edit' : 'New request' },
        ]}
      />
      <PageHeader
        title={editing ? `Edit ${existing.data!.request.number}` : 'New purchase request'}
        subtitle="Approvers see everything on this form. Requests over the two-person threshold need two approvals."
      />
      {error instanceof ApiError ? (
        <Alert tone="danger" title={error.message}>
          {Object.keys(error.fields).length ? <p>Check the highlighted fields below.</p> : null}
        </Alert>
      ) : (
        <ErrorAlert error={error} />
      )}

      <form
        className="stack stack--lg"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void save(true);
        }}
      >
        <section className="form-section" aria-labelledby="what-heading">
          <div className="form-section__intro">
            <h2 id="what-heading">What you are buying</h2>
            <p>A clear title and reason get approved faster.</p>
          </div>
          <div className="form-grid">
            <Field label="Title" error={fieldError(error, 'title')}>
              {(p) => <input {...p} className="input" value={form.title} maxLength={140} onChange={(e) => set('title', e.target.value)} />}
            </Field>
            <Field label="Business justification" optional error={fieldError(error, 'description')}>
              {(p) => <textarea {...p} className="textarea" rows={4} value={form.description} onChange={(e) => set('description', e.target.value)} />}
            </Field>
            <div className="form-grid form-grid--2">
              <Field label="Category" error={fieldError(error, 'category')}>
                {(p) => (
                  <select {...p} className="select" value={form.category} onChange={(e) => set('category', e.target.value)}>
                    {(categories.data ?? [form.category]).map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                )}
              </Field>
              <Field label="Needed by" optional error={fieldError(error, 'needed_by')}>
                {(p) => <input {...p} className="input" type="date" value={form.needed_by} onChange={(e) => set('needed_by', e.target.value)} />}
              </Field>
            </div>
          </div>
        </section>

        <section className="form-section" aria-labelledby="who-heading">
          <div className="form-section__intro">
            <h2 id="who-heading">Budget and supplier</h2>
            <p>Spend is committed against the department budget when the request is approved.</p>
          </div>
          <div className="form-grid form-grid--2">
            <Field
              label="Department"
              hint={ownDepartmentOnly ? 'You can raise requests for your own department.' : undefined}
              error={fieldError(error, 'department_id')}
            >
              {(p) => (
                <select {...p} className="select" value={form.department_id} disabled={ownDepartmentOnly} onChange={(e) => set('department_id', e.target.value)}>
                  <option value="">Choose a department</option>
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field label="Vendor" optional hint="Blocked vendors are not listed." error={fieldError(error, 'vendor_id')}>
              {(p) => (
                <select {...p} className="select" value={form.vendor_id} onChange={(e) => set('vendor_id', e.target.value)}>
                  <option value="">Decide later</option>
                  {vendors
                    .filter((v) => v.status !== 'blocked')
                    .map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.name}
                        {v.status === 'pending_review' ? ' (pending review)' : ''}
                      </option>
                    ))}
                </select>
              )}
            </Field>
          </div>
          <label className="check">
            <input type="checkbox" checked={form.confidential} onChange={(e) => set('confidential', e.target.checked)} />
            <span>Confidential — only administrators can see and approve it</span>
          </label>
        </section>

        <section className="form-section" aria-labelledby="lines-heading">
          <div className="form-section__intro">
            <h2 id="lines-heading">Line items</h2>
            <p>Prices in USD, before tax. The request total is the sum of the lines.</p>
          </div>
          <div className="lines">
            {lines.map((line, index) => (
              <div className="lines__row" key={line.key}>
                <Field label={`Item ${index + 1}`} error={lineError(index, 'description')}>
                  {(p) => <input {...p} className="input" value={line.description} onChange={(e) => setLine(line.key, { description: e.target.value })} />}
                </Field>
                <Field label="Qty" error={lineError(index, 'quantity')}>
                  {(p) => <input {...p} className="input" inputMode="numeric" value={line.quantity} onChange={(e) => setLine(line.key, { quantity: e.target.value.replace(/\D/g, '') })} />}
                </Field>
                <Field label="Unit price" error={lineError(index, 'unit_cents')}>
                  {(p) => (
                    <div className="input-group">
                      <span className="input-group__addon">$</span>
                      <input {...p} className="input" inputMode="decimal" value={line.unit} onChange={(e) => setLine(line.key, { unit: e.target.value })} />
                    </div>
                  )}
                </Field>
                <div className="lines__total text-sm">{money((Number(line.quantity) || 0) * centsFromInput(line.unit))}</div>
                <button
                  className="icon-btn"
                  type="button"
                  disabled={lines.length === 1}
                  onClick={() => setLines((list) => list.filter((l) => l.key !== line.key))}
                >
                  <Icon name="trash" small />
                  <span className="visually-hidden">Remove item {index + 1}</span>
                </button>
              </div>
            ))}
            <div className="cluster cluster--between">
              <button className="btn btn--ghost btn--sm" type="button" disabled={lines.length >= 50} onClick={() => setLines((list) => [...list, newLine()])}>
                <Icon name="plus" small />
                Add line
              </button>
              <p>
                Total <strong>{money(total)}</strong>
              </p>
            </div>
            {fieldError(error, 'lines') ? <p className="field__error">{fieldError(error, 'lines')}</p> : null}
          </div>
        </section>

        <div className="form-actions">
          <Link className="btn btn--ghost" to={editing ? `/requests/${id}` : '/requests'}>
            Cancel
          </Link>
          <button className="btn btn--secondary" type="button" aria-busy={busy} onClick={() => void save(false)}>
            {editing ? 'Save changes' : 'Save draft'}
          </button>
          <button className="btn btn--primary" type="submit" aria-busy={busy}>
            <Icon name="send" small />
            Submit for approval
          </button>
        </div>
      </form>
    </div>
  );
}
