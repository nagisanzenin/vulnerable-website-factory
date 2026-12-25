import {
  createContext, FormEvent, ReactNode, useCallback, useContext, useEffect, useId, useRef, useState,
} from 'react';
import { Link } from 'react-router-dom';
import { ApiError } from './api';
import { STATUS, VENDOR_STATUS } from './format';

export function Icon({ name, small }: { name: string; small?: boolean }) {
  return (
    <svg className={small ? 'icon icon--sm' : 'icon'} aria-hidden="true">
      <use href={`/icons.svg#${name}`} />
    </svg>
  );
}

export function useTitle(title: string): void {
  useEffect(() => {
    document.title = title ? `${title} · Keystone Procure` : 'Keystone Procure';
  }, [title]);
}

export function PageHeader({ title, subtitle, children }: { title: string; subtitle?: ReactNode; children?: ReactNode }) {
  useTitle(title);
  return (
    <div className="page__header">
      <div>
        <h1>{title}</h1>
        {subtitle ? <p className="page__subtitle">{subtitle}</p> : null}
      </div>
      {children ? <div className="cluster">{children}</div> : null}
    </div>
  );
}

type Tone = 'success' | 'warning' | 'danger' | 'info' | 'neutral';

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={tone === 'neutral' ? 'badge' : `badge badge--${tone}`}>{children}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  const s = STATUS[status] ?? { label: status, tone: 'neutral' as const };
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

export function VendorBadge({ status }: { status: string }) {
  const s = VENDOR_STATUS[status] ?? { label: status, tone: 'warning' as const };
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

export function Avatar({ label }: { label: string }) {
  return (
    <span className="avatar" aria-hidden="true">
      {label}
    </span>
  );
}

export function Alert({ tone, title, children }: { tone: 'info' | 'success' | 'warning' | 'danger'; title?: string; children?: ReactNode }) {
  const icon = tone === 'success' ? 'check-circle' : tone === 'info' ? 'info' : 'alert-triangle';
  return (
    <div className={`alert alert--${tone}`} role={tone === 'danger' ? 'alert' : 'status'}>
      <Icon name={icon} />
      <div className="alert__body">
        {title ? <p className="alert__title">{title}</p> : null}
        {children}
      </div>
    </div>
  );
}

export function ErrorAlert({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof ApiError ? error.message : 'Something went wrong. Try again.';
  return <Alert tone="danger" title={message} />;
}

export function Empty({ icon = 'inbox', title, children }: { icon?: string; title: string; children?: ReactNode }) {
  return (
    <div className="empty-state">
      <span className="empty-state__icon">
        <Icon name={icon} />
      </span>
      <h3>{title}</h3>
      {children ? <p>{children}</p> : null}
    </div>
  );
}

export function Loading({ rows = 4 }: { rows?: number }) {
  return (
    <div className="card">
      <div className="card__body stack" aria-busy="true" aria-live="polite">
        <span className="visually-hidden">Loading</span>
        <span className="skeleton skeleton--lg" />
        {Array.from({ length: rows }, (_, i) => (
          <span key={i} className="skeleton" />
        ))}
      </div>
    </div>
  );
}

export function fieldError(error: unknown, name: string): string | undefined {
  return error instanceof ApiError ? error.fields[name] : undefined;
}

interface FieldProps {
  label: string;
  hint?: ReactNode;
  error?: string;
  optional?: boolean;
  children: (props: { id: string; 'aria-invalid'?: true; 'aria-describedby'?: string }) => ReactNode;
}

export function Field({ label, hint, error, optional, children }: FieldProps) {
  const id = useId();
  const described = [hint ? `${id}-hint` : '', error ? `${id}-error` : ''].filter(Boolean).join(' ') || undefined;
  return (
    <div className="field">
      <label className="field__label" htmlFor={id}>
        {label}
        {optional ? <span className="field__optional"> (optional)</span> : null}
      </label>
      {children({ id, 'aria-invalid': error ? true : undefined, 'aria-describedby': described })}
      {hint ? (
        <p className="field__hint" id={`${id}-hint`}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="field__error" id={`${id}-error`}>
          {error}
        </p>
      ) : null}
    </div>
  );
}

export function Pagination({ page, pageSize, total, noun, onPage }: { page: number; pageSize: number; total: number; noun: string; onPage(page: number): void }) {
  const first = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const last = Math.min(total, page * pageSize);
  return (
    <nav className="pagination" aria-label="Pagination">
      <span>
        Showing <strong>{first}–{last}</strong> of <strong>{total.toLocaleString('en-US')}</strong> {noun}
      </span>
      <div className="cluster">
        <button className="btn btn--secondary btn--sm" type="button" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          <Icon name="chevron-left" small />
          Previous
        </button>
        <button className="btn btn--secondary btn--sm" type="button" disabled={last >= total} onClick={() => onPage(page + 1)}>
          Next
          <Icon name="chevron-right" small />
        </button>
      </div>
    </nav>
  );
}

export function Breadcrumbs({ items }: { items: { label: string; to?: string }[] }) {
  return (
    <nav className="breadcrumbs" aria-label="Breadcrumb">
      <ol>
        {items.map((item, i) => (
          <li key={item.label}>
            {item.to && i < items.length - 1 ? <Link to={item.to}>{item.label}</Link> : <span aria-current="page">{item.label}</span>}
          </li>
        ))}
      </ol>
    </nav>
  );
}

interface DialogProps {
  open: boolean;
  title: string;
  wide?: boolean;
  onClose(): void;
  onSubmit?(event: FormEvent): void;
  actions?: ReactNode;
  children: ReactNode;
}

export function Dialog({ open, title, wide, onClose, onSubmit, actions, children }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return (
    <dialog ref={ref} className={wide ? 'dialog dialog--wide' : 'dialog'} aria-labelledby={titleId} onClose={onClose}>
      <form onSubmit={onSubmit ?? ((event) => event.preventDefault())} noValidate>
        <div className="dialog__body stack">
          <h2 id={titleId}>{title}</h2>
          {open ? children : null}
        </div>
        <div className="dialog__actions">
          <button className="btn btn--secondary" type="button" onClick={onClose}>
            {actions ? 'Cancel' : 'Close'}
          </button>
          {actions}
        </div>
      </form>
    </dialog>
  );
}

/** Wraps an async submit: tracks busy state and the last error, and blocks double submission. */
export function useSubmit<T>(action: () => Promise<T>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const busyRef = useRef(false);
  const actionRef = useRef(action);
  actionRef.current = action;
  const run = useCallback(async (event?: FormEvent) => {
    event?.preventDefault();
    if (busyRef.current) return undefined;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      return await actionRef.current();
    } catch (err) {
      setError(err);
      return undefined;
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, []);
  return { busy, error, run, setError };
}

export function useLoad<T>(loader: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [version, setVersion] = useState(0);
  const prevDeps = useRef<unknown[]>(deps);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  const depsChanged =
    prevDeps.current.length !== deps.length ||
    deps.some((dep, i) => !Object.is(dep, prevDeps.current[i]));

  useEffect(() => {
    let live = true;
    const changed =
      prevDeps.current.length !== deps.length ||
      deps.some((dep, i) => !Object.is(dep, prevDeps.current[i]));
    prevDeps.current = deps;
    if (changed) setData(null);
    setLoading(true);
    setError(null);
    let promise: Promise<T>;
    try {
      promise = loader();
    } catch (err) {
      setError(err);
      setLoading(false);
      return undefined;
    }
    promise
      .then((value) => {
        if (live) setData(value);
      })
      .catch((err) => {
        if (live) setError(err);
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version]);

  return {
    data: depsChanged ? null : data,
    error: depsChanged ? null : error,
    loading: depsChanged ? true : loading,
    reload,
    setData,
  };
}

interface ToastItem {
  id: number;
  message: string;
  tone: 'success' | 'danger';
}

const ToastContext = createContext<(message: string, tone?: 'success' | 'danger') => void>(() => undefined);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const push = useCallback((message: string, tone: 'success' | 'danger' = 'success') => {
    const id = Date.now() + Math.random();
    setItems((list) => [...list, { id, message, tone }]);
    window.setTimeout(() => setItems((list) => list.filter((t) => t.id !== id)), 4500);
  }, []);
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="toast-region" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className="toast">
            <Icon name={t.tone === 'success' ? 'check-circle' : 'alert-triangle'} small />
            <span>{t.message}</span>
            <button className="icon-btn" type="button" onClick={() => setItems((list) => list.filter((x) => x.id !== t.id))}>
              <Icon name="x" small />
              <span className="visually-hidden">Dismiss</span>
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
