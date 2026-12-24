import { lazy, Suspense, type ReactNode } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { useAuth } from './auth/AuthContext';
import { Button } from './components/ui/Button';
import { IconSpinner } from './components/ui/Icon';

/**
 * Routes are code-split so the marketing/public pages do not pay for the chat
 * workspace and its markdown renderer. Both ChatPage routes reference the same
 * lazy component constant: React therefore keeps it mounted when navigating
 * between "/" and "/c/:id", and an in-flight stream is not torn down.
 */
const ChatPage = lazy(() =>
  import('./pages/ChatPage').then((module) => ({ default: module.ChatPage })),
);
const LoginPage = lazy(() =>
  import('./pages/LoginPage').then((module) => ({ default: module.LoginPage })),
);
const SignupPage = lazy(() =>
  import('./pages/SignupPage').then((module) => ({ default: module.SignupPage })),
);
const VerifyEmailPage = lazy(() =>
  import('./pages/VerifyEmailPage').then((module) => ({ default: module.VerifyEmailPage })),
);
const ForgotPasswordPage = lazy(() =>
  import('./pages/ForgotPasswordPage').then((module) => ({
    default: module.ForgotPasswordPage,
  })),
);
const ResetPasswordPage = lazy(() =>
  import('./pages/ResetPasswordPage').then((module) => ({
    default: module.ResetPasswordPage,
  })),
);
const PricingPage = lazy(() =>
  import('./pages/PricingPage').then((module) => ({
    default: module.PricingPage,
  })),
);
const TermsPage = lazy(() =>
  import('./pages/TermsPage').then((module) => ({ default: module.TermsPage })),
);
const PrivacyPage = lazy(() =>
  import('./pages/PrivacyPage').then((module) => ({ default: module.PrivacyPage })),
);
const RefundPolicyPage = lazy(() =>
  import('./pages/RefundPolicyPage').then((module) => ({
    default: module.RefundPolicyPage,
  })),
);
const ContactPage = lazy(() =>
  import('./pages/ContactPage').then((module) => ({ default: module.ContactPage })),
);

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

/**
 * Shown when /auth/me could not be reached or returned a server error.
 *
 * The session cookie is deliberately left alone: a backend outage is not
 * evidence that the user signed out.
 */
function AuthUnavailableScreen({
  message,
  onRetry,
}: {
  message: string | null;
  onRetry: () => void;
}) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 bg-app px-6 text-center">
      <div className="max-w-sm">
        <p className="text-sm font-semibold text-ink">Can't reach Memora right now</p>
        <p className="mt-1.5 text-xs leading-relaxed text-ink-soft">
          {message ?? 'The authentication service is temporarily unavailable.'}
        </p>
        <p className="mt-1.5 text-[11px] text-ink-muted">
          Your session has not been cleared. Try again in a moment.
        </p>
      </div>
      <Button variant="solid" onClick={onRetry}>
        Try again
      </Button>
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
  const { status, authError, retryAuth } = useAuth();

  if (status === 'loading') return <LoadingScreen />;
  if (status === 'unavailable') {
    return (
      <AuthUnavailableScreen
        message={authError}
        onRetry={() => void retryAuth()}
      />
    );
  }

  return (
    <Suspense fallback={<LoadingScreen />}>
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
        {/* Verification and reset links may be opened without a session. */}
        <Route path="/verify-email" element={<VerifyEmailPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
        {/* Public pricing page: no session required. */}
        <Route path="/pricing" element={<PricingPage />} />
        {/* Public legal pages: readable signed in or signed out. */}
        <Route path="/terms" element={<TermsPage />} />
        <Route path="/privacy" element={<PrivacyPage />} />
        <Route path="/refund-policy" element={<RefundPolicyPage />} />
        <Route path="/contact" element={<ContactPage />} />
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
    </Suspense>
  );
}
