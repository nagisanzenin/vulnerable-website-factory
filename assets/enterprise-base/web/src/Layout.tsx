import { FormEvent, useEffect, useRef, useState } from 'react';
import { Link, Navigate, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { api } from './api';
import { initials } from './format';
import { useSession } from './session';
import { Icon, Loading, useToast } from './ui';

interface NavItem {
  to: string;
  label: string;
  icon: string;
  show: boolean;
  end?: boolean;
}

export function RequireAuth() {
  const { session } = useSession();
  const location = useLocation();
  if (!session) {
    return (
      <main className="page" id="main">
        <h1 className="visually-hidden">Loading</h1>
        <Loading />
      </main>
    );
  }
  if (!session.user) {
    const next = location.pathname + location.search;
    return <Navigate to={next === '/' ? '/login' : `/login?next=${encodeURIComponent(next)}`} replace />;
  }
  return <Shell />;
}

function Shell() {
  const { session, can, signOut, refresh } = useSession();
  const location = useLocation();
  const navigate = useNavigate();
  const toast = useToast();
  const [navOpen, setNavOpen] = useState(false);
  const [menuKey, setMenuKey] = useState(0);
  const [q, setQ] = useState('');
  const [signingOut, setSigningOut] = useState(false);
  const [switchingOrg, setSwitchingOrg] = useState(false);
  const menuRef = useRef<HTMLDetailsElement>(null);

  const user = session!.user!;
  const org = session!.org;

  useEffect(() => {
    setNavOpen(false);
    setMenuKey((k) => k + 1);
  }, [location.pathname, org?.id]);

  useEffect(() => {
    if (!navOpen) return undefined;
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && setNavOpen(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [navOpen]);

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      const menu = menuRef.current;
      if (menu?.open && event.target instanceof Node && !menu.contains(event.target)) {
        menu.open = false;
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && menuRef.current?.open) {
        menuRef.current.open = false;
        const summary = menuRef.current.querySelector('summary');
        if (summary instanceof HTMLElement) summary.focus();
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, []);

  const main: NavItem[] = [
    { to: '/', label: 'Overview', icon: 'home', show: !!org, end: true },
    { to: '/requests', label: 'Purchase requests', icon: 'file-text', show: !!org, end: true },
    { to: '/requests/new', label: 'New request', icon: 'plus', show: can('requests.create') },
    { to: '/approvals', label: 'Approvals', icon: 'check-circle', show: can('requests.approve') },
  ];
  const catalog: NavItem[] = [
    { to: '/vendors', label: 'Vendors', icon: 'truck', show: can('vendors.view') },
    { to: '/departments', label: can('budgets.view') ? 'Budgets' : 'Departments', icon: 'bar-chart', show: !!org },
  ];
  const workspace: NavItem[] = [
    { to: '/team', label: 'Team', icon: 'users', show: can('members.view') },
    { to: '/audit', label: 'Audit log', icon: 'shield', show: can('audit.view') },
    { to: '/settings', label: 'Settings', icon: 'sliders', show: can('settings.manage') || can('apikeys.manage') },
    { to: '/staff', label: 'Staff console', icon: 'lock', show: user.is_staff },
  ];

  const renderNav = (label: string | null, items: NavItem[]) =>
    items.some((item) => item.show) ? (
      <>
        {label ? <p className="nav__section">{label}</p> : null}
        <div className="nav">
      {items
        .filter((item) => item.show)
        .map((item) => (
          <NavLink key={item.to} className="nav__link" to={item.to} end={item.end}>
            <Icon name={item.icon} />
            {item.label}
          </NavLink>
        ))}
        </div>
      </>
    ) : null;

  const search = (event: FormEvent) => {
    event.preventDefault();
    navigate(`/requests${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''}`);
  };

  const switchOrg = async (orgId: string) => {
    if (switchingOrg) return;
    setSwitchingOrg(true);
    try {
      await api.post('/session/org', { orgId });
      await refresh();
      navigate('/');
      toast('Switched workspace');
    } catch {
      toast('Could not switch workspace', 'danger');
    } finally {
      setSwitchingOrg(false);
    }
  };

  const handleSignOut = async () => {
    if (signingOut) return;
    setSigningOut(true);
    try {
      await signOut();
      navigate('/login');
    } catch {
      toast('Could not sign out. Try again.', 'danger');
    } finally {
      setSigningOut(false);
    }
  };

  if (!org && user.is_staff && location.pathname !== '/staff' && location.pathname !== '/profile') {
    return <Navigate to="/staff" replace />;
  }

  if (!org && !user.is_staff) {
    return (
      <main className="standalone" id="main">
        <div className="standalone__body stack stack--lg">
          <h1>No active workspace</h1>
          <p className="text-muted">Your account is not an active member of any workspace. Ask an administrator for a new invitation.</p>
          <div className="cluster">
            <button className="btn btn--secondary" type="button" disabled={signingOut} aria-busy={signingOut} onClick={() => void handleSignOut()}>
              Sign out
            </button>
          </div>
        </div>
      </main>
    );
  }

  return (
    <>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <div className="app" data-nav-open={navOpen ? '' : undefined}>
        <aside className="sidebar" id="sidebar" aria-label="Primary">
          <div className="sidebar__brand">
            <Link className="brand" to={org ? '/' : '/staff'}>
              <span className="brand__mark" aria-hidden="true">
                K
              </span>
              Keystone Procure
            </Link>
          </div>
          <nav className="sidebar__nav" aria-label="Main">
            {renderNav(null, main)}
            {renderNav('Catalog', catalog)}
            {renderNav(org ? 'Workspace' : 'Platform', workspace)}
          </nav>
          <div className="sidebar__footer">
            <div className="workspace-chip">
              <span className="avatar" aria-hidden="true">
                {initials(org ? org.name : 'Keystone Support')}
              </span>
              <div className="workspace-chip__text text-sm">
                <div className="truncate">{org ? org.name : 'Keystone Support'}</div>
                <div className="text-subtle text-xs truncate">
                  {org ? `${session!.membership?.role_label} · ${org.plan} plan` : 'Platform staff'}
                </div>
              </div>
            </div>
          </div>
        </aside>
        <button className="scrim" type="button" tabIndex={-1} aria-label="Close navigation" hidden={!navOpen} onClick={() => setNavOpen(false)} />

        <div className="app__main">
          <header className="topbar">
            <button
              className="icon-btn topbar__menu"
              type="button"
              aria-controls="sidebar"
              aria-expanded={navOpen}
              onClick={() => setNavOpen((open) => !open)}
            >
              <Icon name="menu" />
              <span className="visually-hidden">Open navigation</span>
            </button>
            {org ? (
              <form className="topbar__search" role="search" onSubmit={search}>
                <label className="visually-hidden" htmlFor="global-search">
                  Search purchase requests
                </label>
                <Icon name="search" small />
                <input
                  className="input"
                  id="global-search"
                  type="search"
                  placeholder="Search requests, vendors, people"
                  autoComplete="off"
                  value={q}
                  onChange={(event) => setQ(event.target.value)}
                />
              </form>
            ) : null}
            <div className="topbar__actions">
              {org ? (
                <Link className="icon-btn" to="/notifications">
                  <Icon name="bell" />
                  {session!.unreadNotifications ? <span className="icon-btn__dot" aria-hidden="true" /> : null}
                  <span className="visually-hidden">Notifications ({session!.unreadNotifications ?? 0} unread)</span>
                </Link>
              ) : null}
              <details className="menu" key={menuKey} ref={menuRef}>
                <summary className="user-chip" aria-label={`Account menu for ${user.name}`}>
                  <span className="avatar" aria-hidden="true">
                    {initials(user.name)}
                  </span>
                  <Icon name="chevron-down" small />
                </summary>
                <div className="menu__list">
                  <div className="menu__item" aria-hidden="true">
                    <span className="text-sm">
                      <strong>{user.name}</strong>
                      <br />
                      <span className="text-subtle">{user.email}</span>
                    </span>
                  </div>
                  <hr className="menu__divider" />
                  <Link className="menu__item" to="/profile">
                    <Icon name="user" small />
                    Profile and security
                  </Link>
                  {(session!.orgs ?? []).length > 1 ? (
                    <>
                      <hr className="menu__divider" />
                      {(session!.orgs ?? []).map((o) => (
                        <button
                          key={o.id}
                          className="menu__item org-switch"
                          type="button"
                          disabled={switchingOrg}
                          aria-current={o.id === org?.id ? 'true' : undefined}
                          onClick={() => void switchOrg(o.id)}
                        >
                          <Icon name={o.id === org?.id ? 'check' : 'users'} small />
                          {o.name}
                        </button>
                      ))}
                    </>
                  ) : null}
                  <hr className="menu__divider" />
                  <button className="menu__item" type="button" disabled={signingOut} onClick={() => void handleSignOut()}>
                    <Icon name="log-out" small />
                    Sign out
                  </button>
                </div>
              </details>
            </div>
          </header>

          <main className="page" id="main">
            <div key={org?.id ?? 'no-org'}>
              <Outlet />
            </div>
          </main>
          <footer className="site-footer">© 2026 Keystone Procure, Inc. · Purchase requests, approvals and spend control</footer>
        </div>
      </div>
    </>
  );
}
