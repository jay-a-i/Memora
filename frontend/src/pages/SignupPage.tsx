import { useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { AuthLayout } from '../components/auth/AuthLayout';
import { Button } from '../components/ui/Button';
import { FormError } from '../components/ui/FormError';
import { TextField } from '../components/ui/TextField';
import { ApiError } from '../api/client';
import { useAuth } from '../auth/AuthContext';

interface LocationState {
  from?: string;
}

function describeError(cause: unknown): string {
  if (cause instanceof ApiError) return cause.message;
  return 'Could not create the account. Please try again.';
}

export function SignupPage() {
  const { signup } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [agreed, setAgreed] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    if (!agreed) {
      setError('Please agree to the Terms and the Privacy Policy to continue.');
      return;
    }

    if (password !== confirm) {
      setError('The passwords do not match.');
      return;
    }

    setPending(true);
    setError(null);
    try {
      await signup(username.trim(), email.trim(), password);
      const target = (location.state as LocationState | null)?.from;
      navigate(target && target !== '/login' ? target : '/', { replace: true });
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setPending(false);
    }
  }

  return (
    <AuthLayout
      title="Create your account"
      subtitle="Start building a searchable memory of your documents."
      footer={
        <>
          Already have an account?{' '}
          <Link to="/login" className="font-medium text-ink underline underline-offset-2">
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <TextField
          label="Username"
          name="username"
          autoComplete="username"
          required
          maxLength={128}
          value={username}
          onChange={(event) => setUsername(event.target.value)}
          placeholder="jdoe"
          hint="Letters, numbers, underscores and hyphens only."
          disabled={pending}
        />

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

        <TextField
          label="Password"
          type="password"
          name="password"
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
          label="Confirm password"
          type="password"
          name="confirm-password"
          autoComplete="new-password"
          required
          minLength={12}
          maxLength={128}
          value={confirm}
          onChange={(event) => setConfirm(event.target.value)}
          placeholder="Repeat your password"
          disabled={pending}
        />

        <label
          htmlFor="signup-consent"
          className="flex items-start gap-2.5 text-xs leading-relaxed text-ink-soft"
        >
          <input
            id="signup-consent"
            type="checkbox"
            name="consent"
            checked={agreed}
            onChange={(event) => setAgreed(event.target.checked)}
            disabled={pending}
            className="mt-0.5 h-4 w-4 shrink-0 rounded border-line accent-[var(--text-primary)]"
          />
          <span>
            By creating an account you agree to the{' '}
            <Link
              to="/terms"
              className="font-medium text-ink underline underline-offset-2"
            >
              Terms
            </Link>{' '}
            and the{' '}
            <Link
              to="/privacy"
              className="font-medium text-ink underline underline-offset-2"
            >
              Privacy Policy
            </Link>
            .
          </span>
        </label>

        {error && <FormError>{error}</FormError>}

        <Button type="submit" variant="solid" className="w-full" disabled={pending}>
          {pending ? 'Creating account...' : 'Create account'}
        </Button>

        <p className="text-center text-[11px] leading-relaxed text-ink-muted">
          A verification link will be sent to your email. You can resend it later from
          Settings.
        </p>
      </form>
    </AuthLayout>
  );
}
