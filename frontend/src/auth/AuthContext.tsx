import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { ApiError, setUnauthorizedHandler } from '../api/client';
import {
  deleteAccount as deleteAccountRequest,
  getCurrentUser,
  login as loginRequest,
  logout as logoutRequest,
  logoutAll as logoutAllRequest,
  resendVerification as resendVerificationRequest,
  signup as signupRequest,
  verifyEmail as verifyEmailRequest,
} from '../api/auth';
import type { UserMetadataDto } from '../types/api';

export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated';

export interface AuthContextValue {
  status: AuthStatus;
  user: UserMetadataDto | null;
  login: (usernameOrEmail: string, password: string) => Promise<void>;
  signup: (username: string, email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  deleteAccount: (password: string) => Promise<void>;
  resendVerification: () => Promise<string>;
  verifyEmail: (token: string) => Promise<string>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/**
 * Drops state that belongs to a signed-in account so the next user does not
 * restore the previous user's conversation. Theme and layout preferences stay.
 */
function clearAccountScopedState(): void {
  try {
    window.localStorage.removeItem('memora.activeSessionId');
  } catch {
    // Storage can be unavailable; the rest of the flow still works.
  }
}

/**
 * Central authentication state.
 *
 * On mount it asks the backend which user owns the HttpOnly session cookie.
 * An expired or revoked session is reported by the API client and moves the
 * app back to the unauthenticated state without a full reload.
 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [user, setUser] = useState<UserMetadataDto | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (!mounted.current) return;
      clearAccountScopedState();
      setUser(null);
      setStatus('unauthenticated');
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    let active = true;

    getCurrentUser()
      .then((current) => {
        if (!active) return;
        setUser(current);
        setStatus('authenticated');
      })
      .catch(() => {
        if (!active) return;
        // A network failure is not proof of an invalid session, but the only
        // actionable state is the sign-in screen, which surfaces the reason
        // when the user tries to sign in.
        setUser(null);
        setStatus('unauthenticated');
      });

    return () => {
      active = false;
    };
  }, []);

  const adoptSession = useCallback((current: UserMetadataDto) => {
    clearAccountScopedState();
    setUser(current);
    setStatus('authenticated');
  }, []);

  const login = useCallback(
    async (usernameOrEmail: string, password: string) => {
      const response = await loginRequest(usernameOrEmail, password);
      adoptSession(response.user_metadata);
    },
    [adoptSession],
  );

  const signup = useCallback(
    async (username: string, email: string, password: string) => {
      const response = await signupRequest(username, email, password);
      adoptSession(response.user_metadata);
    },
    [adoptSession],
  );

  const logout = useCallback(async () => {
    try {
      await logoutRequest();
    } catch (cause) {
      // An already-invalid session is effectively logged out. Any other
      // failure leaves the cookie in place, so do not pretend it was revoked.
      if (!(cause instanceof ApiError && cause.status === 401)) throw cause;
    }
    clearAccountScopedState();
    setUser(null);
    setStatus('unauthenticated');
  }, []);

  const logoutAll = useCallback(async () => {
    try {
      await logoutAllRequest();
    } catch (cause) {
      if (!(cause instanceof ApiError && cause.status === 401)) throw cause;
    }
    clearAccountScopedState();
    setUser(null);
    setStatus('unauthenticated');
  }, []);

  const deleteAccount = useCallback(async (password: string) => {
    await deleteAccountRequest(password);
    clearAccountScopedState();
    setUser(null);
    setStatus('unauthenticated');
  }, []);

  const resendVerification = useCallback(async () => {
    const response = await resendVerificationRequest();
    return response.message;
  }, []);

  const verifyEmail = useCallback(async (token: string) => {
    const response = await verifyEmailRequest(token);
    return response.message;
  }, []);

  const refreshUser = useCallback(async () => {
    try {
      const current = await getCurrentUser();
      if (!mounted.current) return;
      setUser(current);
      setStatus('authenticated');
    } catch (cause) {
      if (!mounted.current) return;
      if (cause instanceof ApiError && cause.status === 401) {
        clearAccountScopedState();
        setUser(null);
        setStatus('unauthenticated');
      }
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      login,
      signup,
      logout,
      logoutAll,
      deleteAccount,
      resendVerification,
      verifyEmail,
      refreshUser,
    }),
    [
      status,
      user,
      login,
      signup,
      logout,
      logoutAll,
      deleteAccount,
      resendVerification,
      verifyEmail,
      refreshUser,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside AuthProvider.');
  return context;
}
