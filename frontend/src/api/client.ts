/**
 * HTTP transport shared by every endpoint module.
 *
 * Owns base-URL joining, cookie credentials, JSON decoding, and the
 * translation of transport failures into a single ApiError shape so callers
 * never inspect raw Responses.
 *
 * Authentication uses the backend's HttpOnly session cookie. Every request
 * therefore carries `credentials: 'include'`; no token is stored in JS.
 */

import { config } from '../config';

/**
 * Upper bound for a server-requested delay. A malformed or hostile header
 * must not park polling for hours; the local backoff is capped at 30 seconds.
 */
export const MAX_RETRY_DELAY_MS = 60_000;

/**
 * Parses the standard `Retry-After` forms: integer seconds or an HTTP-date.
 *
 * Returns milliseconds, or null when the header is missing or malformed.
 * Negative values, non-integers and dates that cannot be parsed are ignored;
 * a date in the past means "retry now" and becomes 0.
 */
export function parseRetryAfter(value: string | null): number | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (!trimmed) return null;

  if (/^\d+$/.test(trimmed)) {
    const seconds = Number(trimmed);
    if (!Number.isSafeInteger(seconds) || seconds < 0) return null;
    return Math.min(seconds * 1000, MAX_RETRY_DELAY_MS);
  }

  // Reject numeric-looking values such as "-5" or "1.5" rather than letting
  // Date.parse interpret them as an (often past) date.
  if (/^[-+]?\d/.test(trimmed)) return null;

  const timestamp = Date.parse(trimmed);
  if (!Number.isFinite(timestamp)) return null;

  const delay = timestamp - Date.now();
  if (delay <= 0) return 0;
  return Math.min(delay, MAX_RETRY_DELAY_MS);
}

/** Stable action codes the backend may return in a structured `detail`. */
export const EMAIL_NOT_VERIFIED_CODE = 'email_not_verified';

export class ApiError extends Error {
  readonly status: number;
  /** True when the failure is a connectivity problem rather than an HTTP status. */
  readonly isNetworkError: boolean;
  /** Validated server backoff hint in milliseconds, or null when absent. */
  readonly retryAfterMs: number | null;
  /** Machine-readable code from the response body, when the backend sends one. */
  readonly code: string | null;

  constructor(
    message: string,
    status: number,
    isNetworkError = false,
    retryAfterMs: number | null = null,
    code: string | null = null,
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.isNetworkError = isNetworkError;
    this.retryAfterMs = retryAfterMs;
    this.code = code;
  }

  /** 401 means the session is missing, expired or revoked. */
  get isAuthError(): boolean {
    return this.status === 401;
  }

  /** The account exists and is signed in, but its email is unconfirmed. */
  get isEmailNotVerified(): boolean {
    return this.status === 403 && this.code === EMAIL_NOT_VERIFIED_CODE;
  }

  /** 404 means the session/document disappeared or never existed. */
  get isNotFound(): boolean {
    return this.status === 404;
  }

  /** 402 means the account is below the credit balance required to start. */
  get isInsufficientCredits(): boolean {
    return this.status === 402;
  }

  /** 409 signals a reused turn or an unfinished earlier turn. */
  get isConflict(): boolean {
    return this.status === 409;
  }

  /** 422 is FastAPI's request-validation failure. */
  get isValidationError(): boolean {
    return this.status === 422;
  }

  /**
   * A request the backend rejected before it could claim a turn. These are
   * conclusive: the question can be returned to the composer for editing.
   * 402 belongs here because the credit gate runs before the turn is claimed.
   */
  get isClientRejection(): boolean {
    return (
      this.status === 400 ||
      this.status === 401 ||
      this.status === 402 ||
      this.status === 403 ||
      this.status === 404 ||
      this.status === 422
    );
  }
}

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

/**
 * Registers the single consumer (the auth provider) for expired sessions.
 *
 * Login and signup are exempt because their 401 means "incorrect credentials",
 * not "expired session". Account deletion now returns 403 for a bad password,
 * so its 401 unambiguously means the session is no longer valid.
 */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

const UNAUTHORIZED_EXEMPT_PATHS = new Set(['/auth/login', '/auth/signup']);

/** Lets the SSE transport report an expired session through the same path. */
export function reportUnauthorized(path: string): void {
  if (UNAUTHORIZED_EXEMPT_PATHS.has(path)) return;
  unauthorizedHandler?.();
}

function buildUrl(path: string, query?: Record<string, string | number | undefined>): string {
  const url = `${config.baseUrl}${path}`;
  if (!query) return url;

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined) params.set(key, String(value));
  }
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

export interface ErrorBody {
  /** Human-readable text, when the body carries one. */
  message: string | null;
  /** Stable code from a structured `detail` object, when present. */
  code: string | null;
}

/**
 * Pulls the message and machine-readable code out of a FastAPI error body.
 *
 * Handles the shapes this backend produces: `{"detail": "..."}` from a plain
 * HTTPException, `{"detail": {"code": "...", "message": "..."}}` from a coded
 * rejection such as an unverified email, the list-of-objects form from a 422
 * validation failure, and the generic fallback.
 */
export function extractErrorBody(body: unknown): ErrorBody {
  const empty: ErrorBody = { message: null, code: null };
  if (typeof body !== 'object' || body === null) return empty;

  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === 'string') return { message: detail, code: null };

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item !== 'object' || item === null) return null;
        const entry = item as { msg?: unknown; loc?: unknown };
        if (typeof entry.msg !== 'string') return null;

        // Pydantic wraps messages raised by field validators as
        // "Value error, <our message>". The location prefix ("body.username")
        // and the wrapper are implementation detail, not something to show.
        if (entry.msg.startsWith('Value error, ')) {
          return entry.msg.slice('Value error, '.length);
        }

        const field = Array.isArray(entry.loc)
          ? entry.loc.filter((p) => typeof p === 'string' || typeof p === 'number').join('.')
          : '';
        return field ? `${field}: ${entry.msg}` : entry.msg;
      })
      .filter((v): v is string => Boolean(v));

    if (messages.length > 0) return { message: messages.join('; '), code: null };
  }

  if (typeof detail === 'object' && detail !== null) {
    const entry = detail as { code?: unknown; message?: unknown };
    return {
      message: typeof entry.message === 'string' ? entry.message : null,
      code: typeof entry.code === 'string' ? entry.code : null,
    };
  }

  return empty;
}

/** Backwards-compatible message-only view used by callers that only display text. */
export function extractErrorDetail(body: unknown): string | null {
  return extractErrorBody(body).message;
}

async function toApiError(response: Response): Promise<ApiError> {
  let detail: string | null = null;
  let code: string | null = null;
  try {
    const parsed = extractErrorBody(await response.json());
    detail = parsed.message;
    code = parsed.code;
  } catch {
    // Non-JSON error body; fall through to the status-based message.
  }

  const retryAfterMs = parseRetryAfter(response.headers.get('Retry-After'));

  if (response.status === 401) {
    return new ApiError(
      detail ?? 'Your session has expired. Please sign in again.',
      401,
      false,
      null,
      code,
    );
  }
  if (response.status === 403) {
    return new ApiError(
      detail ?? 'You do not have permission to perform this action.',
      403,
      false,
      null,
      code,
    );
  }
  if (response.status === 404) {
    return new ApiError(
      detail ?? 'The requested resource was not found.',
      404,
      false,
      null,
      code,
    );
  }
  if (response.status === 409) {
    return new ApiError(
      detail ?? 'The conversation is in a state that does not allow this request.',
      409,
      false,
      null,
      code,
    );
  }
  if (response.status === 422) {
    return new ApiError(
      detail ?? 'The request contained invalid values.',
      422,
      false,
      null,
      code,
    );
  }
  if (response.status === 429) {
    return new ApiError(
      detail ?? 'Too many requests. Wait a moment and try again.',
      429,
      false,
      retryAfterMs,
      code,
    );
  }
  if (response.status >= 500) {
    return new ApiError(
      detail ?? 'The server could not complete the request.',
      response.status,
      false,
      retryAfterMs,
      code,
    );
  }
  return new ApiError(
    detail ?? `Request failed with status ${response.status}.`,
    response.status,
    false,
    retryAfterMs,
    code,
  );
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  query?: Record<string, string | number | undefined>,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(buildUrl(path, query), {
      ...init,
      credentials: 'include',
      headers: {
        Accept: 'application/json',
        ...init.headers,
      },
    });
  } catch {
    // fetch only rejects on network-level failure, which in practice means
    // the backend is not running or the origin is not reachable.
    throw new ApiError(
      "Couldn't connect to Memora. Check your internet connection, then try again.",
      0,
      true,
    );
  }

  if (!response.ok) {
    const error = await toApiError(response);
    if (error.isAuthError) reportUnauthorized(path);
    throw error;
  }

  if (response.status === 204) return undefined as T;

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError('The server returned a malformed response.', response.status);
  }
}

export const http = {
  get<T>(path: string, query?: Record<string, string | number | undefined>): Promise<T> {
    return request<T>(path, { method: 'GET' }, query);
  },

  post<T>(path: string, body: unknown): Promise<T> {
    return request<T>(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  },

  /** DELETE with an optional JSON body, used by account deletion. */
  delete<T>(path: string, body?: unknown): Promise<T> {
    if (body === undefined) {
      return request<T>(path, { method: 'DELETE' });
    }
    return request<T>(path, {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  },

  /** PATCH with a JSON body, used by session rename. */
  patch<T>(path: string, body: unknown): Promise<T> {
    return request<T>(path, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  },

  /**
   * Multipart upload.
   *
   * Content-Type is intentionally omitted so the browser sets the multipart
   * boundary; setting it manually produces a body the server cannot parse.
   */
  upload<T>(path: string, file: File): Promise<T> {
    const form = new FormData();
    form.append('file', file);
    return request<T>(path, { method: 'POST', body: form });
  },
};

export { buildUrl };
