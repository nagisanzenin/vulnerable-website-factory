import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api, setCsrf } from './api';

export type Permission =
  | 'requests.create' | 'requests.view_all' | 'requests.approve' | 'vendors.view' | 'vendors.manage'
  | 'members.view' | 'members.manage' | 'departments.manage' | 'budgets.view' | 'settings.manage'
  | 'apikeys.manage' | 'audit.view';

export interface SessionData {
  product: string;
  allowSignup: boolean;
  csrf?: string;
  user: { id: string; email: string; name: string; title: string; is_staff: boolean } | null;
  org?: { id: string; name: string; slug: string; plan: string; currency: string; dual_approval_cents: number } | null;
  membership?: { id: string; role: string; role_label: string; department_id: string | null; approval_limit_cents: number } | null;
  permissions?: Permission[];
  orgs?: { id: string; name: string; slug: string; role: string }[];
  unreadNotifications?: number;
}

interface SessionValue {
  session: SessionData | null;
  refresh(): Promise<SessionData>;
  can(permission: Permission): boolean;
  signOut(): Promise<void>;
}

const SessionContext = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<SessionData | null>(null);

  const refresh = useCallback(async () => {
    const data = await api.get<SessionData>('/session');
    setCsrf(data.csrf);
    setSession(data);
    return data;
  }, []);

  useEffect(() => {
    refresh().catch(() => setSession({ product: 'Keystone Procure', allowSignup: false, user: null }));
  }, [refresh]);

  const value = useMemo<SessionValue>(
    () => ({
      session,
      refresh,
      can: (permission) => Boolean(session?.permissions?.includes(permission)),
      async signOut() {
        await api.post('/auth/logout').catch(() => undefined);
        setCsrf(undefined);
        await refresh();
      },
    }),
    [session, refresh],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error('useSession outside SessionProvider');
  return value;
}
