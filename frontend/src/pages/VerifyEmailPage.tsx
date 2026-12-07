import { useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { AuthLayout } from '../components/auth/AuthLayout';
import { Button } from '../components/ui/Button';
import { FormError } from '../components/ui/FormError';
import { IconCheck, IconSpinner } from '../components/ui/Icon';
import { ApiError } from '../api/client';
import { useAuth } from '../auth/AuthContext';

type VerificationState = 'verifying' | 'success' | 'error';

export function VerifyEmailPage() {
  const [params, setParams] = useSearchParams();
  // Capture the token once; the effect below removes it from the visible URL.
  const token = useRef(params.get('token')).current;
  const navigate = useNavigate();
  const { status, verifyEmail, refreshUser } = useAuth();

  const started = useRef(false);
  const [state, setState] = useState<VerificationState>(
    token ? 'verifying' : 'error',
  );
  const [message, setMessage] = useState(
    token ? '' : 'This verification link is missing its token.',
  );

  useEffect(() => {
    if (!params.has('token')) return;
    const next = new URLSearchParams(params);
    next.delete('token');
    setParams(next, { replace: true });
  }, [params, setParams]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (!token) return;

    verifyEmail(token)
      .then((result) => {
        setMessage(result);
        setState('success');
        // The signed-in user's email_verified_at changed on the backend. If
        // there is no session, this resolves as unauthenticated and is ignored.
        void refreshUser();
      })
      .catch((cause: unknown) => {
        setMessage(
          cause instanceof ApiError
            ? cause.message
            : 'The verification link could not be completed.',
        );
        setState('error');
      });
  }, [token, verifyEmail, refreshUser]);

  return (
    <AuthLayout
      title="Email verification"
      subtitle="Confirming the address attached to your Memora account."
    >
      <div className="space-y-5">
        {state === 'verifying' && (
          <div className="flex items-start gap-3 text-sm text-ink-soft">
            <IconSpinner className="mt-0.5 h-4 w-4 animate-spin" />
            <p>Verifying your email address...</p>
          </div>
        )}

        {state === 'success' && (
          <div className="flex items-start gap-3">
            <span className="mt-0.5 flex h-6 w-6 items-center justify-center rounded-full border border-line bg-surface-raised text-ink">
              <IconCheck className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-sm font-medium text-ink">Email verified</p>
              <p className="mt-1 text-xs leading-relaxed text-ink-soft">
                {message || 'Your email address has been verified.'}
              </p>
            </div>
          </div>
        )}

        {state === 'error' && <FormError>{message}</FormError>}

        <Button
          variant="solid"
          className="w-full"
          onClick={() =>
            navigate(status === 'authenticated' ? '/' : '/login', { replace: true })
          }
        >
          {status === 'authenticated' ? 'Continue to Memora' : 'Go to sign in'}
        </Button>
      </div>
    </AuthLayout>
  );
}
