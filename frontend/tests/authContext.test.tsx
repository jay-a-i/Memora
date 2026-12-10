import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, reportUnauthorized } from '../src/api/client';
import { getCurrentUser } from '../src/api/auth';
import { AuthProvider, useAuth } from '../src/auth/AuthContext';
import type { UserMetadataDto } from '../src/types/api';

vi.mock('../src/api/auth', () => ({
  deleteAccount: vi.fn(),
  getCurrentUser: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  logoutAll: vi.fn(),
  resendVerification: vi.fn(),
  signup: vi.fn(),
  verifyEmail: vi.fn(),
}));

const getCurrentUserMock = vi.mocked(getCurrentUser);

const USER: UserMetadataDto = {
  id: 'user-1',
  username: 'jdoe',
  email: 'jdoe@example.com',
  role: 'user',
  email_verified_at: '2026-12-09T00:00:00Z',
};

function Probe() {
  const auth = useAuth();
  return (
    <div>
      <span data-testid="status">{auth.status}</span>
      <span data-testid="username">{auth.user?.username ?? ''}</span>
      <span data-testid="auth-error">{auth.authError ?? ''}</span>
      <button onClick={() => void auth.retryAuth()}>retry</button>
      <button onClick={() => void auth.refreshUser()}>refresh</button>
    </div>
  );
}

function renderAuth(children: ReactNode = <Probe />) {
  return render(<AuthProvider>{children}</AuthProvider>);
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe('AuthContext session handling', () => {
  it('loads the current user when the cookie is valid', async () => {
    getCurrentUserMock.mockResolvedValueOnce(USER);

    renderAuth();

    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('authenticated'));
    expect(screen.getByTestId('username').textContent).toBe('jdoe');
  });

  it('treats only 401 as an ended session', async () => {
    window.localStorage.setItem('memora.activeSessionId', 'session-1');
    getCurrentUserMock.mockRejectedValueOnce(new ApiError('Session expired.', 401));

    renderAuth();

    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('unauthenticated'));
    expect(window.localStorage.getItem('memora.activeSessionId')).toBeNull();
  });

  it('shows a retryable unavailable state for a 503 and recovers', async () => {
    getCurrentUserMock
      .mockRejectedValueOnce(new ApiError('Service temporarily unavailable.', 503))
      .mockResolvedValueOnce(USER);

    renderAuth();

    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('unavailable'));
    expect(screen.getByTestId('auth-error').textContent).toBe(
      'Service temporarily unavailable.',
    );

    act(() => screen.getByText('retry').click());

    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('authenticated'));
  });

  it('moves to unauthenticated when any request reports a 401', async () => {
    getCurrentUserMock.mockResolvedValueOnce(USER);
    renderAuth();
    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('authenticated'));

    act(() => reportUnauthorized('/documents/'));

    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('unauthenticated'));
    expect(screen.getByTestId('username').textContent).toBe('');
  });

  it('clears the user when refreshUser gets a 401', async () => {
    getCurrentUserMock
      .mockResolvedValueOnce(USER)
      .mockRejectedValueOnce(new ApiError('Session expired.', 401));

    renderAuth();
    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('authenticated'));

    act(() => screen.getByText('refresh').click());

    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('unauthenticated'));
  });

  it('keeps the authenticated user when refreshUser fails temporarily', async () => {
    getCurrentUserMock
      .mockResolvedValueOnce(USER)
      .mockRejectedValueOnce(new ApiError('Service temporarily unavailable.', 503));

    renderAuth();
    await waitFor(() => expect(screen.getByTestId('status').textContent).toBe('authenticated'));

    act(() => screen.getByText('refresh').click());

    await waitFor(() =>
      expect(screen.getByTestId('auth-error').textContent).toBe(
        'Service temporarily unavailable.',
      ),
    );
    expect(screen.getByTestId('status').textContent).toBe('authenticated');
    expect(screen.getByTestId('username').textContent).toBe('jdoe');
  });
});
