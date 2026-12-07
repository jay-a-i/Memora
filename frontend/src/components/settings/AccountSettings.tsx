import { useState, type FormEvent } from 'react';
import { ApiError } from '../../api/client';
import { useAuth } from '../../auth/AuthContext';
import { Button } from '../ui/Button';
import { FormError } from '../ui/FormError';
import { IconCheck, IconMail, IconShield } from '../ui/Icon';
import { TextField } from '../ui/TextField';

type View = 'overview' | 'logout-confirm' | 'delete-warning' | 'delete-password';

/** Keeps the domain readable while hiding most of the local part. */
function maskEmail(email: string): string {
  const [local, domain] = email.split('@');
  if (!domain) return email;

  const visible = local.slice(0, Math.min(2, local.length));
  const hidden = Math.max(3, local.length - visible.length);
  return `${visible}${'•'.repeat(hidden)}@${domain}`;
}

function describeError(cause: unknown, fallback: string): string {
  return cause instanceof ApiError ? cause.message : fallback;
}

export function AccountSettings() {
  const { user, authError, logoutAll, deleteAccount, resendVerification } = useAuth();

  const [view, setView] = useState<View>('overview');
  const [pending, setPending] = useState(false);
  const [resending, setResending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [password, setPassword] = useState('');

  if (!user) return null;

  const verified = user.email_verified_at !== null;

  function reset(next: View) {
    setView(next);
    setError(null);
    setNotice(null);
    setPassword('');
  }

  async function handleResend() {
    if (resending) return;
    setResending(true);
    setError(null);
    setNotice(null);
    try {
      const message = await resendVerification();
      setNotice(message);
    } catch (cause) {
      setError(describeError(cause, 'Could not send the verification email.'));
    } finally {
      setResending(false);
    }
  }

  async function handleLogoutAll() {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await logoutAll();
    } catch (cause) {
      setError(describeError(cause, 'Could not sign out of all devices.'));
      setPending(false);
    }
  }

  async function handleDelete(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || password.length === 0) return;

    setPending(true);
    setError(null);
    try {
      await deleteAccount(password);
    } catch (cause) {
      setError(describeError(cause, 'Could not delete the account.'));
      setPending(false);
    }
  }

  return (
    <div className="space-y-6">
      {authError && (
        <p
          role="status"
          className="rounded-lg border border-line bg-surface-raised px-3 py-2 text-[11px] leading-relaxed text-ink-soft"
        >
          {authError}
        </p>
      )}

      {/* Email + verification status */}
      <section>
        <h3 className="text-sm font-semibold text-ink">Account</h3>
        <p className="mt-1 text-xs leading-relaxed text-ink-soft">
          The address used to sign in and receive verification links.
        </p>

        <div className="mt-4 rounded-xl border border-line bg-app px-3.5 py-3">
          <div className="flex items-start gap-2.5">
            <IconMail className="mt-0.5 h-4 w-4 text-ink-muted" />
            <div className="min-w-0 flex-1">
              <p className="break-all text-sm font-medium text-ink">
                {maskEmail(user.email)}
              </p>
              <p className="mt-1 flex items-center gap-1.5 text-[11px] text-ink-muted">
                <span className="font-medium text-ink">{user.username}</span>
                {verified ? (
                  <>
                    <IconCheck className="h-3 w-3" />
                    Verified
                  </>
                ) : (
                  'Not verified'
                )}
              </p>
            </div>
            {!verified && (
              <Button
                variant="outline"
                size="sm"
                onClick={handleResend}
                disabled={resending}
              >
                {resending ? 'Sending...' : 'Resend link'}
              </Button>
            )}
          </div>
        </div>

        {notice && (
          <p className="mt-2 rounded-lg border border-line bg-surface-raised px-3 py-2 text-[11px] leading-relaxed text-ink-soft">
            {notice}
          </p>
        )}
        {view === 'overview' && error && (
          <div className="mt-2">
            <FormError>{error}</FormError>
          </div>
        )}
      </section>

      {view === 'overview' && (
        <>
          {/* Sessions */}
          <section className="border-t border-line pt-5">
            <h3 className="text-sm font-semibold text-ink">Active sessions</h3>
            <p className="mt-1 text-xs leading-relaxed text-ink-soft">
              Signing out here also ends this session and every other browser that is
              currently signed in.
            </p>
            <div className="mt-3 flex items-center justify-between gap-3 rounded-xl border border-line bg-app px-3.5 py-3">
              <span className="flex items-center gap-2 text-xs text-ink-soft">
                <IconShield className="h-4 w-4 text-ink-muted" />
                All devices
              </span>
              <Button variant="outline" size="sm" onClick={() => reset('logout-confirm')}>
                Log out of all devices
              </Button>
            </div>
          </section>

          {/* Destructive */}
          <section className="border-t border-line pt-5">
            <h3 className="text-sm font-semibold text-ink">Delete account</h3>
            <p className="mt-1 text-xs leading-relaxed text-ink-soft">
              Permanently remove your account and its conversations, documents and
              indexed content.
            </p>
            <div className="mt-3 flex items-center justify-between gap-3 rounded-xl border border-danger-border bg-danger-surface px-3.5 py-3">
              <span className="text-xs text-danger">This action cannot be undone.</span>
              <Button variant="danger" size="sm" onClick={() => reset('delete-warning')}>
                Delete account
              </Button>
            </div>
          </section>
        </>
      )}

      {view === 'logout-confirm' && (
        <section className="border-t border-line pt-5">
          <div className="rounded-xl border border-line bg-surface-raised px-4 py-4">
            <p className="text-sm font-semibold text-ink">Log out of all devices?</p>
            <p className="mt-1.5 text-xs leading-relaxed text-ink-soft">
              Every active session will be invalidated, including this one. You will need
              to sign in again on each device.
            </p>

            {error && <div className="mt-3"><FormError>{error}</FormError></div>}

            <div className="mt-4 flex justify-end gap-2">
              <Button variant="ghost" onClick={() => reset('overview')} disabled={pending}>
                Cancel
              </Button>
              <Button variant="solid" onClick={handleLogoutAll} disabled={pending}>
                {pending ? 'Signing out...' : 'Log out of all devices'}
              </Button>
            </div>
          </div>
        </section>
      )}

      {view === 'delete-warning' && (
        <section className="border-t border-line pt-5">
          <div className="rounded-xl border border-danger-border bg-danger-surface px-4 py-4">
            <p className="text-sm font-semibold text-danger">Delete your account?</p>
            <p className="mt-1.5 text-xs leading-relaxed text-ink-soft">
              This permanently deletes your account and its associated conversations,
              uploaded documents and indexed content. This cannot be undone.
            </p>

            <div className="mt-4 flex justify-end gap-2">
              <Button variant="ghost" onClick={() => reset('overview')}>
                Cancel
              </Button>
              <Button variant="danger" onClick={() => reset('delete-password')}>
                Continue
              </Button>
            </div>
          </div>
        </section>
      )}

      {view === 'delete-password' && (
        <section className="border-t border-line pt-5">
          <form
            onSubmit={handleDelete}
            className="rounded-xl border border-danger-border bg-danger-surface px-4 py-4"
          >
            <p className="text-sm font-semibold text-danger">Confirm your password</p>
            <p className="mt-1.5 text-xs leading-relaxed text-ink-soft">
              Enter your current password to permanently delete this account.
            </p>

            <div className="mt-3">
              <TextField
                label="Current password"
                type="password"
                autoComplete="current-password"
                required
                maxLength={128}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                disabled={pending}
                autoFocus
              />
            </div>

            {error && <div className="mt-3"><FormError>{error}</FormError></div>}

            <div className="mt-4 flex justify-end gap-2">
              <Button
                variant="ghost"
                onClick={() => reset('overview')}
                disabled={pending}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant="danger"
                disabled={pending || password.length === 0}
              >
                {pending ? 'Deleting...' : 'Delete account'}
              </Button>
            </div>
          </form>
        </section>
      )}
    </div>
  );
}
