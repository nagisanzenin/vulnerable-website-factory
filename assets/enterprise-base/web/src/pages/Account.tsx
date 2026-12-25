import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api';
import { dateTime, relative } from '../format';
import { useSession } from '../session';
import { Badge, Empty, ErrorAlert, Field, fieldError, Loading, PageHeader, useLoad, useSubmit, useToast } from '../ui';

export function Profile() {
  const { session, refresh } = useSession();
  const toast = useToast();
  const user = session!.user!;
  const [profile, setProfile] = useState({ name: user.name, title: user.title });
  const [passwords, setPasswords] = useState({ current: '', next: '' });
  const sessions = useLoad(
    () => api.get<{ sessions: { id: string; ip: string; user_agent: string; created_at: string; last_seen_at: string; current: boolean }[] }>('/account/sessions'),
    [],
  );

  const saveProfile = useSubmit(async () => {
    await api.patch('/account', profile);
    await refresh();
    toast('Profile saved');
  });
  const savePassword = useSubmit(async () => {
    await api.post('/account/password', passwords);
    setPasswords({ current: '', next: '' });
    sessions.reload();
    toast('Password changed. Other sessions were signed out.');
  });
  const endOthers = useSubmit(async () => {
    const res = await api.delete<{ ended: number }>('/account/sessions/others');
    sessions.reload();
    toast(`${res.ended} other session${res.ended === 1 ? '' : 's'} signed out`);
  });

  return (
    <>
      <PageHeader title="Profile and security" subtitle={user.email} />
      <div className="stack stack--lg">
        <form className="form-section" onSubmit={saveProfile.run} noValidate aria-labelledby="profile-heading">
          <div className="form-section__intro">
            <h2 id="profile-heading">Your details</h2>
            <p>Shown to colleagues on requests, approvals and comments.</p>
          </div>
          <div className="stack">
            {saveProfile.error && !fieldError(saveProfile.error, 'name') && !fieldError(saveProfile.error, 'title') ? <ErrorAlert error={saveProfile.error} /> : null}
            <div className="form-grid form-grid--2">
              <Field label="Full name" error={fieldError(saveProfile.error, 'name')}>
                {(p) => <input {...p} className="input" autoComplete="name" value={profile.name} onChange={(e) => setProfile({ ...profile, name: e.target.value })} />}
              </Field>
              <Field label="Job title" optional error={fieldError(saveProfile.error, 'title')}>
                {(p) => <input {...p} className="input" autoComplete="organization-title" value={profile.title} onChange={(e) => setProfile({ ...profile, title: e.target.value })} />}
              </Field>
            </div>
            <div className="cluster">
              <button className="btn btn--primary" type="submit" aria-busy={saveProfile.busy}>
                Save details
              </button>
            </div>
          </div>
        </form>

        <form className="form-section" onSubmit={savePassword.run} noValidate aria-labelledby="password-heading">
          <div className="form-section__intro">
            <h2 id="password-heading">Password</h2>
            <p>Changing it signs you out on every other device.</p>
          </div>
          <div className="stack">
            {savePassword.error && !fieldError(savePassword.error, 'next') && !fieldError(savePassword.error, 'current') ? <ErrorAlert error={savePassword.error} /> : null}
            <div className="form-grid form-grid--2">
              <Field label="Current password" error={fieldError(savePassword.error, 'current')}>
                {(p) => <input {...p} className="input" type="password" autoComplete="current-password" value={passwords.current} onChange={(e) => setPasswords({ ...passwords, current: e.target.value })} />}
              </Field>
              <Field label="New password" hint="At least 12 characters." error={fieldError(savePassword.error, 'next')}>
                {(p) => <input {...p} className="input" type="password" autoComplete="new-password" value={passwords.next} onChange={(e) => setPasswords({ ...passwords, next: e.target.value })} />}
              </Field>
            </div>
            <div className="cluster">
              <button className="btn btn--secondary" type="submit" aria-busy={savePassword.busy}>
                Change password
              </button>
            </div>
          </div>
        </form>

        <section className="card" aria-labelledby="sessions-title">
          <div className="card__header">
            <h2 id="sessions-title">Signed-in devices</h2>
            <button className="btn btn--ghost btn--sm" type="button" aria-busy={endOthers.busy} onClick={() => void endOthers.run()}>
              Sign out other devices
            </button>
          </div>
          <ErrorAlert error={sessions.error} />
          <ErrorAlert error={endOthers.error} />
          {sessions.loading && !sessions.data ? (
            <Loading />
          ) : !sessions.data ? null : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Device</th>
                    <th scope="col">IP address</th>
                    <th scope="col">Signed in</th>
                    <th scope="col">Last active</th>
                  </tr>
                </thead>
                <tbody>
                  {sessions.data.sessions.map((s) => (
                    <tr key={s.id}>
                      <td>
                        <span className="table__primary">{s.user_agent.slice(0, 80) || 'Unknown device'}</span>
                        {s.current ? <Badge tone="success">This device</Badge> : null}
                      </td>
                      <td className="mono">{s.ip || '—'}</td>
                      <td>{dateTime(s.created_at)}</td>
                      <td>{relative(s.last_seen_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </>
  );
}

export function Notifications() {
  const { refresh } = useSession();
  const toast = useToast();
  const { data, error, loading, reload } = useLoad(
    () => api.get<{ notifications: { id: string; title: string; body: string; link: string; created_at: string; read_at: string | null }[] }>('/notifications'),
    [],
  );
  const markAll = useSubmit(async () => {
    await api.post('/notifications/read', {});
    await refresh();
    reload();
  });
  const markingRef = useRef<Set<string>>(new Set());
  const [marking, setMarking] = useState<Record<string, boolean>>({});
  const [markOneError, setMarkOneError] = useState<unknown>(null);
  const markOne = async (id: string) => {
    if (markingRef.current.has(id)) return;
    markingRef.current.add(id);
    setMarking((prev) => ({ ...prev, [id]: true }));
    setMarkOneError(null);
    try {
      await api.post('/notifications/read', { id });
      await refresh();
      reload();
    } catch (err) {
      setMarkOneError(err);
      toast('Could not mark notification as read', 'danger');
    } finally {
      markingRef.current.delete(id);
      setMarking((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
    }
  };
  return (
    <>
      <PageHeader title="Notifications" subtitle="Approvals, decisions and comments that involve you.">
        <button className="btn btn--secondary" type="button" aria-busy={markAll.busy} onClick={() => void markAll.run()}>
          Mark all as read
        </button>
      </PageHeader>
      <ErrorAlert error={error} />
      <ErrorAlert error={markAll.error} />
      <ErrorAlert error={markOneError} />
      {loading && !data ? (
        <Loading rows={6} />
      ) : !data ? null : data.notifications.length === 0 ? (
        <div className="card">
          <Empty icon="bell" title="Nothing new">
            You will hear about approvals and comments here.
          </Empty>
        </div>
      ) : (
        <section className="card" aria-labelledby="notif-title">
          <h2 className="visually-hidden" id="notif-title">
            Latest notifications
          </h2>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Notification</th>
                  <th scope="col" className="text-right">
                    When
                  </th>
                  <th scope="col" className="text-right">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.notifications.map((n) => (
                  <tr key={n.id} className={n.read_at ? undefined : 'notification--unread'}>
                    <td>
                      {n.link.startsWith('/') && !n.link.startsWith('//') ? (
                        <Link className="table__primary" to={n.link} onClick={() => { if (!n.read_at) void markOne(n.id); }}>
                          {n.title}
                        </Link>
                      ) : (
                        <span className="table__primary">{n.title}</span>
                      )}
                      <span className="table__secondary">{n.body}</span>
                    </td>
                    <td className="text-right text-sm text-muted">{relative(n.created_at)}</td>
                    <td className="text-right">
                      {!n.read_at ? (
                        <button
                          className="btn btn--ghost btn--sm"
                          type="button"
                          disabled={Boolean(marking[n.id])}
                          aria-busy={Boolean(marking[n.id])}
                          onClick={() => void markOne(n.id)}
                        >
                          Mark read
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
    </>
  );
}
