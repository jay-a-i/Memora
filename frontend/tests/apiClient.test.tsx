import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  EMAIL_NOT_VERIFIED_CODE,
  extractErrorBody,
  extractErrorDetail,
  http,
  parseRetryAfter,
} from '../src/api/client';

function errorResponse(status: number, retryAfter?: string) {
  const headers = new Headers();
  if (retryAfter !== undefined) headers.set('Retry-After', retryAfter);
  return {
    ok: false,
    status,
    headers,
    json: async () => ({ detail: 'Service temporarily unavailable.' }),
  } as unknown as Response;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('parseRetryAfter', () => {
  it('parses integer seconds', () => {
    expect(parseRetryAfter('5')).toBe(5000);
    expect(parseRetryAfter(' 0 ')).toBe(0);
  });

  it('caps unreasonable values', () => {
    expect(parseRetryAfter('3600')).toBe(60_000);
    expect(parseRetryAfter('999999999999999999999')).toBeNull();
  });

  it('ignores missing or malformed values', () => {
    expect(parseRetryAfter(null)).toBeNull();
    expect(parseRetryAfter('')).toBeNull();
    expect(parseRetryAfter('   ')).toBeNull();
    expect(parseRetryAfter('-5')).toBeNull();
    expect(parseRetryAfter('1.5')).toBeNull();
    expect(parseRetryAfter('soon')).toBeNull();
  });

  it('parses an HTTP-date relative to now', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-09T12:00:00Z'));

    const future = new Date(Date.now() + 5000).toUTCString();
    expect(parseRetryAfter(future)).toBe(5000);

    const past = new Date(Date.now() - 5000).toUTCString();
    expect(parseRetryAfter(past)).toBe(0);
  });
});

describe('ApiError transport', () => {
  it('preserves a valid Retry-After from a retryable response', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(errorResponse(503, '5')));

    const error = await http.get('/documents/').catch((cause: unknown) => cause);

    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.status).toBe(503);
    expect(apiError.retryAfterMs).toBe(5000);
    expect(apiError.message).toBe('Service temporarily unavailable.');
  });

  it('leaves Retry-After null when the header is absent or invalid', async () => {
    for (const header of [undefined, 'not-a-date']) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(errorResponse(503, header)));
      const error = (await http.get('/documents/').catch((cause: unknown) => cause)) as ApiError;
      expect(error.retryAfterMs).toBeNull();
    }
  });

  it('does not attach a server delay to a network failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));

    const error = (await http.get('/documents/').catch((cause: unknown) => cause)) as ApiError;

    expect(error.isNetworkError).toBe(true);
    expect(error.retryAfterMs).toBeNull();
  });
});

describe('extractErrorBody', () => {
  it('keeps the code from a structured detail object', () => {
    expect(
      extractErrorBody({
        detail: {
          code: EMAIL_NOT_VERIFIED_CODE,
          message: 'Verify your email address to use this feature.',
        },
      }),
    ).toEqual({
      code: EMAIL_NOT_VERIFIED_CODE,
      message: 'Verify your email address to use this feature.',
    });
  });

  it('still reads plain string details', () => {
    expect(extractErrorDetail({ detail: 'Not authenticated' })).toBe('Not authenticated');
    expect(extractErrorBody({ detail: 'Not authenticated' })).toEqual({
      message: 'Not authenticated',
      code: null,
    });
  });

  it('recognises the verification code on ApiError', () => {
    const error = new ApiError('Verify your email.', 403, false, null, EMAIL_NOT_VERIFIED_CODE);
    expect(error.isEmailNotVerified).toBe(true);
    expect(new ApiError('Forbidden.', 403).isEmailNotVerified).toBe(false);
    const unauthorized = new ApiError('Forbidden.', 401, false, null, EMAIL_NOT_VERIFIED_CODE);
    expect(unauthorized.isEmailNotVerified).toBe(false);
  });
});
