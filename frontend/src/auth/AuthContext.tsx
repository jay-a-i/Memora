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

export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated' | 'unavailable';

export interface AuthContextValue {
  status: AuthStatus;
  user: UserMetadataDto | null;
  /** Explanation shown when the authentication service cannot be reached. */
  authError: string | null;
  login: (usernameOrEmail: string, password: string) => Promise<void>;
  signup: (username: string, email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  deleteAccount: (password: string) => Promise<void>;
  resendVerification: () => Promise<string>;
  verifyEmail: (token: string) => Promise<string>;
  refreshUser: () => Promise<void>;
  /** Retries the initial /auth/me check without discarding a possible session. */
  retryAuth: () => Promise<void>;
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
  const [authError, setAuthError] = useState<string | null>(null);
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
      setAuthError(null);
      setStatus('unauthenticated');
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  /**
   * Resolves the cookie into a user.
   *
   * Only HTTP 401 proves the session is invalid. A network failure or a 5xx
   * leaves the cookie untouched, so it must surface as an unavailable-service
   * state with a retry action instead of redirecting to the sign-in screen.
   */
  const initializeAuth = useCallback(async () => {
    setStatus('loading');
    setAuthError(null);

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
        return;
      }

      setUser(null);
      setAuthError(
        cause instanceof ApiError
          ? cause.message
          : 'Could not verify your session. The service may be temporarily unavailable.',
      );
      setStatus('unavailable');
    }
  }, []);

  useEffect(() => {
    void initializeAuth();
  }, [initializeAuth]);

  const retryAuth = useCallback(async () => {
    await initializeAuth();
  }, [initializeAuth]);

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
      setAuthError(null);
      setStatus('authenticated');
    } catch (cause) {
      if (!mounted.current) return;

      if (cause instanceof ApiError && cause.status === 401) {
        clearAccountScopedState();
        setUser(null);
        setAuthError(null);
        setStatus('unauthenticated');
        return;
      }

      /*
       * A network failure or a 5xx is not proof that the session ended. Keep
       * the current user and authenticated state, but surface the failure so
       * the application does not silently pretend the refresh succeeded. If
       * there is no known user yet, show the retryable unavailable screen.
       */
      setAuthError(
        cause instanceof ApiError
          ? cause.message
          : 'Could not refresh your account. The service may be temporarily unavailable.',
      );
      setStatus((current) => (current === 'authenticated' ? 'authenticated' : 'unavailable'));
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      authError,
      login,
      signup,
      logout,
      logoutAll,
      deleteAccount,
      resendVerification,
      verifyEmail,
      refreshUser,
      retryAuth,
    }),
    [
      status,
      user,
      authError,
      login,
      signup,
      logout,
      logoutAll,
      deleteAccount,
      resendVerification,
      verifyEmail,
      refreshUser,
      retryAuth,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside AuthProvider.');
  return context;
}
