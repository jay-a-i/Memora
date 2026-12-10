import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../src/api/client';
import { useAuth } from '../src/auth/AuthContext';
import { EmailVerificationNotice } from '../src/components/auth/EmailVerificationNotice';
import type { UserMetadataDto } from '../src/types/api';

vi.mock('../src/auth/AuthContext', () => ({
  useAuth: vi.fn(),
}));

const useAuthMock = vi.mocked(useAuth);

function user(emailVerifiedAt: string | null): UserMetadataDto {
  return {
    id: 'user-1',
    username: 'jdoe',
    email: 'jdoe@example.com',
    role: 'user',
    email_verified_at: emailVerifiedAt,
  };
}

function mockAuth(emailVerifiedAt: string | null, resendVerification = vi.fn()) {
  useAuthMock.mockReturnValue({
    status: 'authenticated',
    user: user(emailVerifiedAt),
    authError: null,
    login: vi.fn(),
    signup: vi.fn(),
    logout: vi.fn(),
    logoutAll: vi.fn(),
    deleteAccount: vi.fn(),
    resendVerification,
    verifyEmail: vi.fn(),
    refreshUser: vi.fn(),
    retryAuth: vi.fn(),
  });
  return resendVerification;
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('EmailVerificationNotice', () => {
  it('offers the existing resend action for an unverified account', async () => {
    const resendVerification = mockAuth(null, vi.fn().mockResolvedValue('Verification email sent.'));
    render(<EmailVerificationNotice />);

    expect(screen.getByText('Verify your email to continue')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Resend verification email' }));

    await waitFor(() => {
      expect(resendVerification).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByText('Verification email sent.')).toBeTruthy();
  });

  it('shows a generic error when the resend request fails', async () => {
    mockAuth(null, vi.fn().mockRejectedValue(new ApiError('Mail is unavailable.', 503)));
    render(<EmailVerificationNotice />);

    fireEvent.click(screen.getByRole('button', { name: 'Resend verification email' }));

    await waitFor(() => {
      expect(screen.getByText('Mail is unavailable.')).toBeTruthy();
    });
  });

  it('stays hidden once the account is verified', () => {
    mockAuth('2026-12-09T00:00:00Z');
    const { container } = render(<EmailVerificationNotice />);

    expect(container.firstChild).toBeNull();
  });

  it('can be forced by the stable server code without a redirect', () => {
    mockAuth('2026-12-09T00:00:00Z');
    render(<EmailVerificationNotice required />);

    expect(screen.getByText('Verify your email to continue')).toBeTruthy();
    expect(window.location.pathname).toBe('/');
  });
});
