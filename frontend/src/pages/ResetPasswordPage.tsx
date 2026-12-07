import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { AuthLayout } from '../components/auth/AuthLayout';
import { Button } from '../components/ui/Button';
import { FormError } from '../components/ui/FormError';
import { IconCheck } from '../components/ui/Icon';
import { TextField } from '../components/ui/TextField';
import { ApiError } from '../api/client';
import { resetPassword } from '../api/auth';

/** Consumes the emailed reset token and lets the user choose a new password. */
export function ResetPasswordPage() {
  const [params, setParams] = useSearchParams();
  // Capture the token once, then strip it from the visible URL.
  const token = useRef(params.get('token')).current;

  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  useEffect(() => {
    if (!params.has('token')) return;
    const next = new URLSearchParams(params);
    next.delete('token');
    setParams(next, { replace: true });
  }, [params, setParams]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || !token) return;

    if (password !== confirm) {
      setError('The passwords do not match.');
      return;
    }

    setPending(true);
    setError(null);
    try {
      const response = await resetPassword(token, password, confirm);
      setSuccess(response.message);
      setPassword('');
      setConfirm('');
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : 'Could not reset the password. Please request a new link.',
      );
    } finally {
      setPending(false);
    }
  }

  const footer = (
    <>
      Need a new link?{' '}
      <Link
        to="/forgot-password"
        className="font-medium text-ink underline underline-offset-2"
      >
        Request another reset email
      </Link>
    </>
  );

  if (!token) {
    return (
      <AuthLayout
        title="Reset your password"
        subtitle="This page needs the token from your reset email."
        footer={footer}
      >
        <div className="space-y-5">
          <FormError>This reset link is missing its token.</FormError>
          <Link
            to="/login"
            className="flex h-10 w-full items-center justify-center rounded-lg border border-line bg-app text-sm font-medium text-ink transition-colors hover:bg-surface-hover"
          >
            Back to sign in
          </Link>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title="Choose a new password"
      subtitle="Use at least 12 characters. You will be signed out of all devices."
      footer={footer}
    >
      {success ? (
        <div className="space-y-5">
          <div className="flex items-start gap-3">
            <span className="mt-0.5 flex h-6 w-6 items-center justify-center rounded-full border border-line bg-surface-raised text-ink">
              <IconCheck className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-sm font-medium text-ink">Password updated</p>
              <p className="mt-1 text-xs leading-relaxed text-ink-soft">{success}</p>
            </div>
          </div>
          <Link
            to="/login"
            className="flex h-10 w-full items-center justify-center rounded-lg border border-line bg-app text-sm font-medium text-ink transition-colors hover:bg-surface-hover"
          >
            Go to sign in
          </Link>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          <TextField
            label="New password"
            type="password"
            name="new-password"
            autoComplete="new-password"
            required
            minLength={12}
            maxLength={128}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="At least 12 characters"
            hint="Use 12 or more characters."
            disabled={pending}
          />

          <TextField
            label="Confirm new password"
            type="password"
            name="confirm-password"
            autoComplete="new-password"
            required
            minLength={12}
            maxLength={128}
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
            placeholder="Repeat your new password"
            disabled={pending}
          />

          {error && <FormError>{error}</FormError>}

          <Button type="submit" variant="solid" className="w-full" disabled={pending}>
            {pending ? 'Updating password...' : 'Update password'}
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
