import { useState } from 'react';
import { ApiError } from '../../api/client';
import { useAuth } from '../../auth/AuthContext';
import { Notice } from '../ui/Notice';

/**
 * Persistent notice for an account whose email is not confirmed yet.
 *
 * Chat, session creation and uploads are refused with the stable
 * `email_not_verified` code, but the user is already signed in. Signing them
 * out or redirecting would loop, so the notice stays in place and offers the
 * existing resend action. It disappears once `email_verified_at` is set.
 */

interface EmailVerificationNoticeProps {
  /** Force the notice when the server rejected an action with the code. */
  required?: boolean;
}

export function EmailVerificationNotice({ required = false }: EmailVerificationNoticeProps) {
  const { user, resendVerification } = useAuth();
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const unverified = user !== null && user.email_verified_at === null;
  if (!unverified && !required) return null;

  async function handleResend() {
    if (sending) return;
    setSending(true);
    setNotice(null);
    setError(null);
    try {
      setNotice(await resendVerification());
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : 'Could not send the verification email. Try again shortly.',
      );
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="px-3 pt-3 sm:px-5">
      <Notice
        tone="warning"
        title="Verify your email to continue"
        onRetry={() => void handleResend()}
        retryLabel={sending ? 'Sending…' : 'Resend verification email'}
      >
        We sent a confirmation link to {user?.email ?? 'your email address'}. Open it, then
        reload this page. Sending messages and uploading documents stay disabled until the
        address is confirmed.
        {notice && (
          <p role="status" className="mt-1.5 text-ink">
            {notice}
          </p>
        )}
        {error && (
          <p role="status" className="mt-1.5 text-ink">
            {error}
          </p>
        )}
      </Notice>
    </div>
  );
}
