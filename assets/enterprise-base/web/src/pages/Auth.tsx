import { ReactNode, useState } from 'react';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { api, query } from '../api';
import { useSession } from '../session';
import { Alert, ErrorAlert, Field, fieldError, Icon, useLoad, useSubmit, useTitle } from '../ui';

const AUTH_PATHS = new Set(['/login', '/signup', '/forgot-password', '/reset-password']);

/** Only same-site paths: never `//host`, `https://...`, or auth self-redirect loops. */
export function safeNext(raw: string | null): string {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || raw.startsWith('/\\')) return '/';
  const pathname = raw.split(/[?#]/, 1)[0] ?? '/';
  if (AUTH_PATHS.has(pathname)) return '/';
  return raw;
}

function AuthLayout({ title, lead, children }: { title: string; lead: ReactNode; children: ReactNode }) {
  useTitle(title);
  return (
    <div className="auth">
      <aside className="auth__aside" aria-label="About Keystone Procure">
        <Link className="brand" to="/login">
          <span className="brand__mark" aria-hidden="true">
            K
          </span>
          Keystone Procure
        </Link>
        <div className="stack stack--lg">
          <p className="auth__lead">Spend control for operations teams that move fast and answer to auditors.</p>
          <ul className="auth__points">
            <li>
              <Icon name="check-circle" />
              Approval chains with limits and two-person sign-off
            </li>
            <li>
              <Icon name="check-circle" />
              Department budgets that update the moment spend is approved
            </li>
            <li>
              <Icon name="check-circle" />
              A complete audit trail for finance and compliance
            </li>
          </ul>
        </div>
        <p className="text-sm">© 2026 Keystone Procure, Inc.</p>
      </aside>
      <main className="auth__panel" id="main">
        <div className="auth__form stack stack--lg">
          <div className="auth__mobile-brand">
            <Link className="brand" to="/login">
              <span className="brand__mark" aria-hidden="true">
                K
              </span>
              Keystone Procure
            </Link>
          </div>
          <div className="stack stack--sm">
            <h1>{title}</h1>
            <p className="text-muted">{lead}</p>
          </div>
          {children}
        </div>
      </main>
    </div>
  );
}

export function Login() {
  const { session, refresh } = useSession();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const { busy, error, run } = useSubmit(async () => {
    await api.post('/auth/login', { email, password });
    await refresh();
    navigate(safeNext(params.get('next')), { replace: true });
  });
  if (session?.user) return <Navigate to={safeNext(params.get('next'))} replace />;

  return (
    <AuthLayout title="Sign in" lead="Welcome back. Use your work email to continue.">
      {params.get('reset') ? <Alert tone="success" title="Password updated. Sign in with your new password." /> : null}
      <ErrorAlert error={error} />
      <form className="stack" onSubmit={run} noValidate>
        <Field label="Work email">
          {(props) => (
            <input {...props} className="input" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
          )}
        </Field>
        <div className="field">
          <div className="cluster cluster--between">
            <label className="field__label" htmlFor="password">
              Password
            </label>
            <Link className="text-sm" to="/forgot-password">
              Forgot password?
            </Link>
          </div>
          <input className="input" id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        <button className="btn btn--primary btn--block" type="submit" aria-busy={busy}>
          Sign in
        </button>
      </form>
      {session?.allowSignup ? (
        <p className="text-sm text-muted">
          New to Keystone Procure? <Link to="/signup">Start a free trial</Link>
        </p>
      ) : (
        <p className="text-sm text-muted">New here? Ask your workspace administrator for an invitation.</p>
      )}
    </AuthLayout>
  );
}

export function Signup() {
  const { session, refresh } = useSession();
  const navigate = useNavigate();
  const [form, setForm] = useState({ name: '', email: '', company: '', password: '' });
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: e.target.value });
  const { busy, error, run } = useSubmit(async () => {
    await api.post('/auth/signup', form);
    await refresh();
    navigate('/', { replace: true });
  });
  if (session?.user) return <Navigate to="/" replace />;
  if (session && !session.allowSignup) {
    return (
      <AuthLayout title="Sign-ups are closed" lead="New workspaces are created by invitation only.">
        <Alert tone="info" title="Self-service sign-up is disabled">
          <p>Ask your workspace administrator for an invitation, or sign in with an existing account.</p>
        </Alert>
        <p className="text-sm text-muted">
          Already have an account? <Link to="/login">Sign in</Link>
        </p>
      </AuthLayout>
    );
  }
  return (
    <AuthLayout title="Start your trial" lead="Set up a workspace for your company in under a minute. No card required.">
      <ErrorAlert error={error} />
      <form className="stack" onSubmit={run} noValidate>
        <Field label="Full name" error={fieldError(error, 'name')}>
          {(p) => <input {...p} className="input" autoComplete="name" value={form.name} onChange={set('name')} />}
        </Field>
        <Field label="Work email" error={fieldError(error, 'email')}>
          {(p) => <input {...p} className="input" type="email" autoComplete="email" value={form.email} onChange={set('email')} />}
        </Field>
        <Field label="Company" error={fieldError(error, 'company')}>
          {(p) => <input {...p} className="input" autoComplete="organization" value={form.company} onChange={set('company')} />}
        </Field>
        <Field label="Password" hint="At least 12 characters." error={fieldError(error, 'password')}>
          {(p) => <input {...p} className="input" type="password" autoComplete="new-password" value={form.password} onChange={set('password')} />}
        </Field>
        <button className="btn btn--primary btn--block" type="submit" aria-busy={busy} disabled={!session}>
          Create workspace
        </button>
      </form>
      <p className="text-sm text-muted">
        Already have an account? <Link to="/login">Sign in</Link>
      </p>
    </AuthLayout>
  );
}

export function ForgotPassword() {
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState(false);
  const { busy, error, run } = useSubmit(async () => {
    await api.post('/auth/forgot', { email });
    setSent(true);
  });
  return (
    <AuthLayout title="Reset your password" lead="We will email you a link to choose a new password.">
      {sent ? (
        <Alert tone="success" title="Check your inbox">
          <p>If an account exists for {email}, a reset link is on its way. The link expires in 30 minutes.</p>
        </Alert>
      ) : (
        <>
          <ErrorAlert error={error} />
          <form className="stack" onSubmit={run} noValidate>
            <Field label="Work email" error={fieldError(error, 'email')}>
              {(p) => <input {...p} className="input" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} />}
            </Field>
            <button className="btn btn--primary btn--block" type="submit" aria-busy={busy}>
              Send reset link
            </button>
          </form>
        </>
      )}
      <p className="text-sm text-muted">
        <Link to="/login">Back to sign in</Link>
      </p>
    </AuthLayout>
  );
}

export function ResetPassword() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [password, setPassword] = useState('');
  const { busy, error, run } = useSubmit(async () => {
    await api.post('/auth/reset', { token: params.get('token') ?? '', password });
    navigate('/login?reset=1', { replace: true });
  });
  const tokenError = fieldError(error, 'token');
  return (
    <AuthLayout title="Choose a new password" lead="Signing in elsewhere? Those sessions end when you save.">
      {tokenError ? (
        <Alert tone="danger" title={tokenError}>
          <p>
            <Link to="/forgot-password">Request a new reset link</Link>.
          </p>
        </Alert>
      ) : (
        <ErrorAlert error={error} />
      )}
      <form className="stack" onSubmit={run} noValidate>
        <Field label="New password" hint="At least 12 characters." error={fieldError(error, 'password')}>
          {(p) => <input {...p} className="input" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        <button className="btn btn--primary btn--block" type="submit" aria-busy={busy}>
          Save password
        </button>
      </form>
    </AuthLayout>
  );
}

export function AcceptInvite() {
  const { session, refresh } = useSession();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const token = params.get('token') ?? '';
  const preview = useLoad(
    () => api.get<{ org_name: string; role_label: string; email: string; inviter: string; hasAccount: boolean }>(`/invites/preview${query({ token })}`),
    [token],
  );
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const { busy, error, run } = useSubmit(async () => {
    if (!session) return;
    await api.post('/invites/accept', session.user ? { token } : { token, name, password });
    await refresh();
    navigate('/', { replace: true });
  });

  if (preview.error) {
    return (
      <AuthLayout title="Invitation unavailable" lead="This invitation is invalid, expired, or has already been used.">
        <p className="text-sm text-muted">
          Ask the person who invited you for a new link, or <Link to="/login">sign in</Link>.
        </p>
      </AuthLayout>
    );
  }
  const invite = preview.data;
  return (
    <AuthLayout
      title={invite ? `Join ${invite.org_name}` : 'Join your team'}
      lead={invite ? `${invite.inviter} invited ${invite.email} to join as ${invite.role_label}.` : 'Checking your invitation…'}
    >
      <ErrorAlert error={error} />
      <form className="stack" onSubmit={run} noValidate>
        {!session ? (
          <p className="text-sm text-muted">Checking your session…</p>
        ) : session.user ? (
          <p className="text-sm">
            You are signed in as <strong>{session.user.email}</strong>.
          </p>
        ) : invite?.hasAccount ? (
          <Alert tone="info" title="You already have an account">
            <p>
              <Link to={`/login?next=${encodeURIComponent(`/invite?token=${token}`)}`}>Sign in</Link> to accept this invitation.
            </p>
          </Alert>
        ) : (
          <>
            <Field label="Full name" error={fieldError(error, 'name')}>
              {(p) => <input {...p} className="input" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />}
            </Field>
            <Field label="Password" hint="At least 12 characters." error={fieldError(error, 'password')}>
              {(p) => <input {...p} className="input" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}
            </Field>
          </>
        )}
        <button className="btn btn--primary btn--block" type="submit" aria-busy={busy} disabled={!session || !invite || (!session.user && invite.hasAccount)}>
          Accept invitation
        </button>
      </form>
    </AuthLayout>
  );
}
