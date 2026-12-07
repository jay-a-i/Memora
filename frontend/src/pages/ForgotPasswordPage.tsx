import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { AuthLayout } from '../components/auth/AuthLayout';
import { Button } from '../components/ui/Button';
import { FormError } from '../components/ui/FormError';
import { IconCheck } from '../components/ui/Icon';
import { TextField } from '../components/ui/TextField';
import { ApiError } from '../api/client';
import { forgotPassword } from '../api/auth';

/** Requests a password-reset link without revealing whether the email exists. */
export function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    setPending(true);
    setError(null);
    try {
      const response = await forgotPassword(email.trim());
      setSent(response.message);
      setEmail('');
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : 'Could not request a reset link. Please try again.',
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <AuthLayout
      title="Reset your password"
      subtitle="Enter the email address attached to your Memora account."
      footer={
        <>
          Remembered it?{' '}
          <Link to="/login" className="font-medium text-ink underline underline-offset-2">
            Back to sign in
          </Link>
        </>
      }
    >
      {sent ? (
        <div className="space-y-5">
          <div className="flex items-start gap-3">
            <span className="mt-0.5 flex h-6 w-6 items-center justify-center rounded-full border border-line bg-surface-raised text-ink">
              <IconCheck className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-sm font-medium text-ink">Check your inbox</p>
              <p className="mt-1 text-xs leading-relaxed text-ink-soft">{sent}</p>
            </div>
          </div>
          <Link
            to="/login"
            className="flex h-10 w-full items-center justify-center rounded-lg border border-line bg-app text-sm font-medium text-ink transition-colors hover:bg-surface-hover"
          >
            Back to sign in
          </Link>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          <TextField
            label="Email"
            type="email"
            name="email"
            autoComplete="email"
            required
            maxLength={255}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="you@example.com"
            disabled={pending}
          />

          {error && <FormError>{error}</FormError>}

          <Button type="submit" variant="solid" className="w-full" disabled={pending}>
            {pending ? 'Sending reset link...' : 'Send reset link'}
          </Button>

          <p className="text-center text-[11px] leading-relaxed text-ink-muted">
            For security, this page confirms the request without revealing whether an
            account exists.
          </p>
        </form>
      )}
    </AuthLayout>
  );
}
