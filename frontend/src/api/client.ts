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

export class ApiError extends Error {
  readonly status: number;
  /** True when the failure is a connectivity problem rather than an HTTP status. */
  readonly isNetworkError: boolean;

  constructor(message: string, status: number, isNetworkError = false) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.isNetworkError = isNetworkError;
  }

  /** 401 means the session is missing, expired or revoked. */
  get isAuthError(): boolean {
    return this.status === 401;
  }

  /** 404 means the session/document disappeared or never existed. */
  get isNotFound(): boolean {
    return this.status === 404;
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
   */
  get isClientRejection(): boolean {
    return (
      this.status === 400 ||
      this.status === 401 ||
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

/**
 * Pulls a human-readable message out of a FastAPI error body.
 *
 * Handles the shapes this backend produces: `{"detail": "..."}` from
 * HTTPException, the list-of-objects form from a 422 validation failure, and
 * the generic `{"detail": "Internal server error."}` fallback.
 */
export function extractErrorDetail(body: unknown): string | null {
  if (typeof body !== 'object' || body === null) return null;

  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === 'string') return detail;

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

    if (messages.length > 0) return messages.join('; ');
  }

  return null;
}

async function toApiError(response: Response): Promise<ApiError> {
  let detail: string | null = null;
  try {
    detail = extractErrorDetail(await response.json());
  } catch {
    // Non-JSON error body; fall through to the status-based message.
  }

  if (response.status === 401) {
    return new ApiError(detail ?? 'Your session has expired. Please sign in again.', 401);
  }
  if (response.status === 404) {
    return new ApiError(detail ?? 'The requested resource was not found.', 404);
  }
  if (response.status === 409) {
    return new ApiError(
      detail ?? 'The conversation is in a state that does not allow this request.',
      409,
    );
  }
  if (response.status === 422) {
    return new ApiError(detail ?? 'The request contained invalid values.', 422);
  }
  if (response.status === 429) {
    return new ApiError(
      detail ?? 'Too many requests. Wait a moment and try again.',
      429,
    );
  }
  if (response.status >= 500) {
    return new ApiError(detail ?? 'The server could not complete the request.', response.status);
  }
  return new ApiError(detail ?? `Request failed with status ${response.status}.`, response.status);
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
