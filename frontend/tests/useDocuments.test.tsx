import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../src/api/client';
import {
  deleteDocument,
  listDocuments,
  uploadDocument,
} from '../src/api/documents';
import { retryDelay, useDocuments } from '../src/hooks/useDocuments';
import type { DocumentDto, DocumentListDto } from '../src/types/api';

vi.mock('../src/api/documents', () => ({
  listDocuments: vi.fn(),
  uploadDocument: vi.fn(),
  deleteDocument: vi.fn(),
}));

const listMock = vi.mocked(listDocuments);
const uploadMock = vi.mocked(uploadDocument);
const deleteMock = vi.mocked(deleteDocument);

const PROCESSING_POLL_MS = 2500;

function doc(overrides: Partial<DocumentDto> = {}): DocumentDto {
  return {
    id: 'doc-1',
    filename: 'report.pdf',
    file_type: 'pdf',
    status: 'PROCESSING',
    error_message: null,
    created_at: '2026-12-08T00:00:00Z',
    ...overrides,
  };
}

function page(documents: DocumentDto[]): DocumentListDto {
  return { documents, total: documents.length };
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
  });
}

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  // Jitter factor becomes exactly 1.0, so the documented delays are exact.
  vi.spyOn(Math, 'random').mockReturnValue(0.5);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  listMock.mockReset();
  uploadMock.mockReset();
  deleteMock.mockReset();
});

describe('retryDelay', () => {
  it('follows 2, 4, 8, 16, 30 seconds and stays capped', () => {
    expect([1, 2, 3, 4, 5].map((attempt) => retryDelay(attempt))).toEqual([
      2000, 4000, 8000, 16000, 30000,
    ]);
    expect(retryDelay(50)).toBe(30000);

    vi.mocked(Math.random).mockReturnValue(0.999);
    expect(retryDelay(50)).toBeLessThanOrEqual(30000);
  });

  it('uses the larger of local backoff and a server Retry-After', () => {
    expect(retryDelay(1, 5000)).toBe(5000);
    expect(retryDelay(2, 500)).toBe(4000);
    expect(retryDelay(1, 0)).toBe(2000);
  });

  it('caps an unreasonable server delay and ignores invalid values', () => {
    expect(retryDelay(1, 10 * 60_000)).toBe(60_000);
    expect(retryDelay(1, Number.NaN)).toBe(2000);
    expect(retryDelay(1, -5000)).toBe(2000);
  });
});

describe('useDocuments polling', () => {
  it('polls every 2.5s while processing and stops when the list is quiescent', async () => {
    listMock
      .mockResolvedValueOnce(page([doc()]))
      .mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]));

    const { result } = renderHook(() => useDocuments());
    await flush();

    expect(result.current.loading).toBe(false);
    expect(result.current.documents).toHaveLength(1);
    expect(listMock).toHaveBeenCalledTimes(1);

    await advance(PROCESSING_POLL_MS);

    expect(listMock).toHaveBeenCalledTimes(2);
    expect(result.current.documents[0].status).toBe('COMPLETED');

    await advance(30000);
    expect(listMock).toHaveBeenCalledTimes(2);
  });

  it('backs off after a 503, preserves the list, and resumes after recovery', async () => {
    listMock
      .mockResolvedValueOnce(page([doc()]))
      .mockRejectedValueOnce(new ApiError('temporarily unavailable', 503))
      .mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]));

    const { result } = renderHook(() => useDocuments());
    await flush();
    const original = result.current.documents;

    await advance(PROCESSING_POLL_MS);
    expect(listMock).toHaveBeenCalledTimes(2);
    expect(result.current.error?.status).toBe(503);
    expect(result.current.documents).toEqual(original);

    // First retry is 2s, not the aggressive 2.5s processing cadence.
    await advance(1999);
    expect(listMock).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(listMock).toHaveBeenCalledTimes(3);

    expect(result.current.error).toBeNull();
    expect(result.current.documents[0].status).toBe('COMPLETED');

    await advance(30000);
    expect(listMock).toHaveBeenCalledTimes(3);
  });

  it('waits for a Retry-After header when it exceeds local backoff', async () => {
    listMock
      .mockResolvedValueOnce(page([doc()]))
      .mockRejectedValueOnce(new ApiError('temporarily unavailable', 503, false, 5000))
      .mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]));

    const { result } = renderHook(() => useDocuments());
    await flush();

    await advance(PROCESSING_POLL_MS);
    expect(result.current.error?.retryAfterMs).toBe(5000);

    // Local backoff is 2s, but the server asked for 5s.
    await advance(4999);
    expect(listMock).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(listMock).toHaveBeenCalledTimes(3);
    expect(result.current.error).toBeNull();
  });

  it('does not retry sooner than local backoff when Retry-After is smaller', async () => {
    listMock
      .mockResolvedValueOnce(page([doc()]))
      .mockRejectedValueOnce(new ApiError('temporarily unavailable', 503, false, 500))
      .mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]));

    const { result } = renderHook(() => useDocuments());
    await flush();

    await advance(PROCESSING_POLL_MS);
    expect(result.current.error?.status).toBe(503);

    await advance(1999);
    expect(listMock).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(listMock).toHaveBeenCalledTimes(3);
  });

  it('backs off after a network failure and preserves the list', async () => {
    listMock
      .mockResolvedValueOnce(page([doc()]))
      .mockRejectedValueOnce(new ApiError('Network unavailable.', 0, true))
      .mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]));

    const { result } = renderHook(() => useDocuments());
    await flush();
    const original = result.current.documents;

    await advance(PROCESSING_POLL_MS);
    expect(result.current.error?.isNetworkError).toBe(true);
    expect(result.current.documents).toEqual(original);

    // A network failure uses the same 2s first backoff as a 503.
    await advance(1999);
    expect(listMock).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(listMock).toHaveBeenCalledTimes(3);
    expect(result.current.error).toBeNull();
    expect(result.current.documents[0].status).toBe('COMPLETED');
  });

  it('resets the backoff after a successful refresh', async () => {
    listMock
      .mockResolvedValueOnce(page([doc()]))
      .mockRejectedValueOnce(new ApiError('temporarily unavailable', 503))
      .mockResolvedValueOnce(page([doc()]))
      .mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]));

    const { result } = renderHook(() => useDocuments());
    await flush();

    await advance(PROCESSING_POLL_MS); // poll 1 fails at 2500
    await advance(2000); // retry succeeds at 4500
    expect(listMock).toHaveBeenCalledTimes(3);
    expect(result.current.error).toBeNull();

    // Backoff was reset: next normal poll is 2.5s, not 4s.
    await advance(2499);
    expect(listMock).toHaveBeenCalledTimes(3);
    await advance(1);
    expect(listMock).toHaveBeenCalledTimes(4);
    expect(result.current.documents[0].status).toBe('COMPLETED');
  });

  it('does not retry an expired session', async () => {
    listMock.mockRejectedValueOnce(new ApiError('Your session has expired.', 401));

    const { result } = renderHook(() => useDocuments());
    await flush();

    expect(result.current.error?.isAuthError).toBe(true);
    await advance(10 * 60 * 1000);
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it('does not retry a validation error', async () => {
    listMock.mockRejectedValueOnce(new ApiError('Invalid request values.', 422));

    const { result } = renderHook(() => useDocuments());
    await flush();

    expect(result.current.error?.isValidationError).toBe(true);
    await advance(10 * 60 * 1000);
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it('stops polling when the only document is FAILED', async () => {
    listMock.mockResolvedValueOnce(
      page([doc({ status: 'FAILED', error_message: 'Could not read the file.' })]),
    );

    const { result } = renderHook(() => useDocuments());
    await flush();

    expect(result.current.documents[0].status).toBe('FAILED');
    expect(result.current.documents[0].error_message).toBe('Could not read the file.');
    await advance(30000);
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it('cleans up its timer on unmount', async () => {
    listMock.mockResolvedValue(page([doc()]));

    const { unmount } = renderHook(() => useDocuments());
    await flush();
    expect(listMock).toHaveBeenCalledTimes(1);

    unmount();
    expect(vi.getTimerCount()).toBe(0);

    await advance(30000);
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it('shares one in-flight request across manual refreshes', async () => {
    let resolveList!: (value: DocumentListDto) => void;
    listMock.mockReturnValueOnce(
      new Promise<DocumentListDto>((resolve) => {
        resolveList = resolve;
      }),
    );

    const { result } = renderHook(() => useDocuments());
    expect(listMock).toHaveBeenCalledTimes(1);

    let first!: Promise<void>;
    let second!: Promise<void>;
    await act(async () => {
      first = result.current.refresh();
      second = result.current.refresh();
    });

    expect(first).toBe(second);
    expect(listMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveList(page([doc({ status: 'COMPLETED' })]));
      await first;
    });

    expect(result.current.documents[0].status).toBe('COMPLETED');
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it('replaces a scheduled poll when the user refreshes manually', async () => {
    listMock.mockResolvedValue(page([doc()]));

    const { result } = renderHook(() => useDocuments());
    await flush();
    expect(listMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await result.current.refresh();
    });
    expect(listMock).toHaveBeenCalledTimes(2);

    // The old timer fired at t=2500 would be a duplicate. The effect must have
    // cancelled it and scheduled exactly one replacement.
    await advance(2499);
    expect(listMock).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(listMock).toHaveBeenCalledTimes(3);
  });

  it('refreshes after an upload and starts polling', async () => {
    listMock
      .mockResolvedValueOnce(page([]))
      .mockResolvedValueOnce(page([doc({ id: 'new-doc' })]));
    uploadMock.mockResolvedValueOnce({
      document_id: 'new-doc',
      filename: 'new.pdf',
      status: 'PROCESSING',
      message: 'Processing.',
    });

    const { result } = renderHook(() => useDocuments());
    await flush();

    let uploaded = false;
    await act(async () => {
      uploaded = await result.current.upload(
        new File(['content'], 'new.pdf', { type: 'application/pdf' }),
      );
    });

    expect(uploaded).toBe(true);
    expect(uploadMock).toHaveBeenCalledTimes(1);
    expect(listMock).toHaveBeenCalledTimes(2);
    expect(result.current.documents[0].id).toBe('new-doc');

    await advance(PROCESSING_POLL_MS);
    expect(listMock).toHaveBeenCalledTimes(3);
  });

  it('refetches after an upload instead of joining an older list request', async () => {
    let resolveInitial!: (value: DocumentListDto) => void;
    listMock
      .mockReturnValueOnce(
        new Promise<DocumentListDto>((resolve) => {
          resolveInitial = resolve;
        }),
      )
      .mockResolvedValueOnce(page([doc({ id: 'new-doc' })]));
    uploadMock.mockResolvedValueOnce({
      document_id: 'new-doc',
      filename: 'new.pdf',
      status: 'PROCESSING',
      message: 'Processing.',
    });

    const { result } = renderHook(() => useDocuments());
    expect(listMock).toHaveBeenCalledTimes(1);
    expect(result.current.loading).toBe(true);

    let uploadPromise!: Promise<boolean>;
    await act(async () => {
      uploadPromise = result.current.upload(
        new File(['content'], 'new.pdf', { type: 'application/pdf' }),
      );
      // Let the upload response resolve; the forced refresh then waits for
      // the list request that was already in flight.
      await Promise.resolve();
    });

    expect(uploadMock).toHaveBeenCalledTimes(1);
    expect(listMock).toHaveBeenCalledTimes(1);

    let uploaded = false;
    await act(async () => {
      resolveInitial(page([doc({ id: 'old-doc', status: 'COMPLETED' })]));
      uploaded = await uploadPromise;
    });

    expect(uploaded).toBe(true);
    expect(listMock).toHaveBeenCalledTimes(2);
    expect(result.current.documents.map((document) => document.id)).toEqual(['new-doc']);
    expect(result.current.loading).toBe(false);
  });

  it('keeps the list when delete fails and restores the row', async () => {
    listMock.mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]));
    deleteMock.mockRejectedValueOnce(new ApiError('temporarily unavailable', 503));

    const { result } = renderHook(() => useDocuments());
    await flush();

    await act(async () => {
      await result.current.remove('doc-1');
    });

    expect(result.current.documents).toHaveLength(1);
    expect(result.current.error?.status).toBe(503);
  });

  it('refreshes after a successful delete so stale data cannot restore the row', async () => {
    listMock
      .mockResolvedValueOnce(page([doc({ status: 'COMPLETED' })]))
      .mockResolvedValueOnce(page([]));
    deleteMock.mockResolvedValueOnce(undefined);

    const { result } = renderHook(() => useDocuments());
    await flush();

    await act(async () => {
      await result.current.remove('doc-1');
    });

    expect(deleteMock).toHaveBeenCalledWith('doc-1');
    expect(listMock).toHaveBeenCalledTimes(2);
    expect(result.current.documents).toEqual([]);
    expect(result.current.error).toBeNull();
  });
});
