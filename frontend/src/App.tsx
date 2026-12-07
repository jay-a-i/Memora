import type { ReactNode } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { ChatPage } from './pages/ChatPage';
import { LoginPage } from './pages/LoginPage';
import { SignupPage } from './pages/SignupPage';
import { VerifyEmailPage } from './pages/VerifyEmailPage';
import { useAuth } from './auth/AuthContext';
import { IconSpinner } from './components/ui/Icon';

/**
 * Routing.
 *
 * `<Routes>` renders exactly one matched element, so switching between "/" and
 * "/c/:id" swaps the parameter without changing the element type or its
 * position in the tree. ChatPage therefore stays mounted and an in-flight
 * stream is not torn down by navigating.
 *
 * The auth provider resolves the session cookie before any route renders, so
 * an unauthenticated visitor never sees the chat workspace.
 */

function LoadingScreen() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 bg-app text-ink-muted">
      <IconSpinner className="h-5 w-5 animate-spin" />
      <p className="text-xs" role="status" aria-live="polite">
        Loading Memora...
      </p>
    </div>
  );
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();

  if (status !== 'authenticated') {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    );
  }

  return <>{children}</>;
}

function PublicOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();

  if (status === 'authenticated') {
    // The sign-in page may carry the route that sent the visitor here. Honour
    // it on this redirect too, so it does not race the page's own navigate().
    const from = (location.state as { from?: string } | null)?.from;
    return <Navigate to={from && from !== '/login' ? from : '/'} replace />;
  }

  return <>{children}</>;
}

export function App() {
  const { status } = useAuth();

  if (status === 'loading') return <LoadingScreen />;

  return (
    <Routes>
      <Route
        path="/login"
        element={
          <PublicOnly>
            <LoginPage />
          </PublicOnly>
        }
      />
      <Route
        path="/signup"
        element={
          <PublicOnly>
            <SignupPage />
          </PublicOnly>
        }
      />
      {/* Verification links may be opened in a browser without a session. */}
      <Route path="/verify-email" element={<VerifyEmailPage />} />
      <Route
        path="/c/:sessionId"
        element={
          <RequireAuth>
            <ChatPage />
          </RequireAuth>
        }
      />
      <Route
        path="/"
        element={
          <RequireAuth>
            <ChatPage />
          </RequireAuth>
        }
      />
      <Route
        path="*"
        element={<Navigate to={status === 'authenticated' ? '/' : '/login'} replace />}
      />
    </Routes>
  );
}
