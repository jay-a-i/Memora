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
  return 'Could not sign in. Please try again.';
}

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [usernameOrEmail, setUsernameOrEmail] = useState('');
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    setPending(true);
    setError(null);
    try {
      await login(usernameOrEmail.trim(), password);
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
      title="Welcome back"
      subtitle="Sign in to continue to your conversations and documents."
      footer={
        <>
          New to Memora?{' '}
          <Link to="/signup" className="font-medium text-ink underline underline-offset-2">
            Create an account
          </Link>
          <span className="mt-2 block">
            <Link
              to="/pricing"
              className="text-[11px] font-medium text-ink-muted underline-offset-2 hover:text-ink hover:underline"
            >
              Pricing
            </Link>
          </span>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <TextField
          label="Username or email"
          name="username-or-email"
          autoComplete="username"
          required
          maxLength={255}
          value={usernameOrEmail}
          onChange={(event) => setUsernameOrEmail(event.target.value)}
          placeholder="jdoe or you@example.com"
          disabled={pending}
        />

        <div className="space-y-1.5">
          <TextField
            label="Password"
            type="password"
            name="password"
            autoComplete="current-password"
            required
            minLength={12}
            maxLength={128}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="Your password"
            disabled={pending}
          />
          <div className="flex justify-end">
            <Link
              to="/forgot-password"
              className="text-[11px] font-medium text-ink-muted underline-offset-2 hover:text-ink hover:underline"
            >
              Forgot password?
            </Link>
          </div>
        </div>

        {error && <FormError>{error}</FormError>}

        <Button type="submit" variant="solid" className="w-full" disabled={pending}>
          {pending ? 'Signing in...' : 'Sign in'}
        </Button>
      </form>
    </AuthLayout>
  );
}
