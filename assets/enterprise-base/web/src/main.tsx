import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter, Link, RouterProvider } from 'react-router-dom';
import { RequireAuth } from './Layout';
import { Notifications, Profile } from './pages/Account';
import { AcceptInvite, ForgotPassword, Login, ResetPassword, Signup } from './pages/Auth';
import { Audit, Settings, Staff } from './pages/Admin';
import { Dashboard } from './pages/Dashboard';
import { RequestDetail } from './pages/RequestDetail';
import { RequestForm } from './pages/RequestForm';
import { Approvals, Requests } from './pages/Requests';
import { Departments, Team } from './pages/Team';
import { VendorDetail, Vendors } from './pages/Vendors';
import { SessionProvider } from './session';
import { ToastProvider, useTitle } from './ui';
import './styles/tokens.css';
import './styles/theme.css';
import './styles/base.css';
import './styles/layout.css';
import './styles/components.css';
import './styles/app.css';

function NotFound() {
  useTitle('Page not found');
  return (
    <main className="standalone" id="main">
      <div className="standalone__body stack stack--lg">
        <p className="standalone__code">404</p>
        <div className="stack stack--sm">
          <h1>We can’t find that page</h1>
          <p className="text-muted">The link may be out of date, or the page may have moved.</p>
        </div>
        <div className="cluster">
          <Link className="btn btn--primary" to="/">
            Go to overview
          </Link>
        </div>
      </div>
    </main>
  );
}

const router = createBrowserRouter([
  { path: '/login', element: <Login /> },
  { path: '/signup', element: <Signup /> },
  { path: '/forgot-password', element: <ForgotPassword /> },
  { path: '/reset-password', element: <ResetPassword /> },
  { path: '/invite', element: <AcceptInvite /> },
  {
    element: <RequireAuth />,
    children: [
      { path: '/', element: <Dashboard /> },
      { path: '/requests', element: <Requests /> },
      { path: '/requests/new', element: <RequestForm key="new" /> },
      { path: '/requests/:id', element: <RequestDetail /> },
      { path: '/requests/:id/edit', element: <RequestForm key="edit" /> },
      { path: '/approvals', element: <Approvals /> },
      { path: '/vendors', element: <Vendors /> },
      { path: '/vendors/:id', element: <VendorDetail /> },
      { path: '/departments', element: <Departments /> },
      { path: '/team', element: <Team /> },
      { path: '/settings', element: <Settings /> },
      { path: '/audit', element: <Audit /> },
      { path: '/staff', element: <Staff /> },
      { path: '/profile', element: <Profile /> },
      { path: '/notifications', element: <Notifications /> },
    ],
  },
  { path: '*', element: <NotFound /> },
]);

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <SessionProvider>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </SessionProvider>
  </StrictMode>,
);
