import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, MAX_RETRY_DELAY_MS } from '../api/client';
import {
  deleteDocument as deleteDocumentRequest,
  listDocuments,
  uploadDocument as uploadDocumentRequest,
} from '../api/documents';
import { ALLOWED_EXTENSIONS, MAX_UPLOAD_BYTES } from '../config';
import type { DocumentDto } from '../types/api';

/**
 * Ingestion is a background task, so the list is polled while anything is
 * PROCESSING. Two and a half seconds keeps progress visible without turning a
 * long ingestion into a stream of requests.
 */
const PROCESSING_POLL_MS = 2500;

/**
 * Retry delays after a failed *list* request. A 503 caused by a database or
 * network outage is temporary, so retrying is correct; doing it at the normal
 * poll cadence would hammer a service that is already unhealthy. The sequence
 * is capped at 30s and jittered so multiple tabs do not synchronise.
 */
const RETRY_DELAYS_MS = [2000, 4000, 8000, 16000, 30000] as const;

function isRetryable(error: ApiError): boolean {
  return error.isNetworkError || error.status === 429 || error.status >= 500;
}

/**
 * Bounded exponential backoff with ±20% jitter, never above 30s locally.
 *
 * A valid server `Retry-After` is a floor: the next attempt waits for
 * `max(local backoff, server delay)`, capped at one minute so a malformed or
 * unreasonable value cannot park polling indefinitely.
 */
export function retryDelay(attempt: number, retryAfterMs: number | null = null): number {
  const base = RETRY_DELAYS_MS[Math.min(Math.max(attempt, 1), RETRY_DELAYS_MS.length) - 1];
  const jittered = base * (0.8 + Math.random() * 0.4);
  const localDelay = Math.min(30000, Math.round(jittered));
  const serverDelay =
    retryAfterMs !== null && Number.isFinite(retryAfterMs) && retryAfterMs > 0
      ? Math.round(retryAfterMs)
      : 0;
  return Math.min(MAX_RETRY_DELAY_MS, Math.max(localDelay, serverDelay));
}

export interface UploadRejection {
  filename: string;
  reason: string;
}

export interface UseDocumentsResult {
  documents: DocumentDto[];
  loading: boolean;
  error: ApiError | null;
  uploading: boolean;
  /** Non-null after a client-side or server-side upload rejection. */
  rejection: UploadRejection | null;
  upload: (file: File) => Promise<boolean>;
  remove: (id: string) => Promise<void>;
  refresh: (options?: { force?: boolean }) => Promise<void>;
  dismissRejection: () => void;
}

/**
 * Rejects a file before it reaches the network when it cannot possibly be
 * accepted, so the user gets an immediate reason rather than a round trip.
 */
function validateFile(file: File): string | null {
  const name = file.name.toLowerCase();

  if (!ALLOWED_EXTENSIONS.some((allowed) => name.endsWith(allowed))) {
    return `Unsupported format. Allowed formats: ${ALLOWED_EXTENSIONS.join(', ')}`;
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return `File exceeds the ${Math.round(MAX_UPLOAD_BYTES / (1024 * 1024))} MB limit.`;
  }
  if (file.size === 0) {
    return 'The file is empty.';
  }
  return null;
}

export function useDocuments(): UseDocumentsResult {
  const [documents, setDocuments] = useState<DocumentDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [uploading, setUploading] = useState(false);
  const [rejection, setRejection] = useState<UploadRejection | null>(null);

  const mounted = useRef(true);
  /** Shared promise so a poll, a retry and an upload cannot overlap. */
  const inFlight = useRef<Promise<void> | null>(null);
  const consecutiveFailures = useRef(0);

  const refresh = useCallback(
    (options?: { force?: boolean }): Promise<void> => {
      const force = options?.force ?? false;
      const existing = inFlight.current;

      // Single-flight: joining the current request is what prevents the
      // overlapping GETs that made the reported outage worse. Every caller
      // still observes completion through the returned promise.
      if (existing && !force) return existing;

      let request!: Promise<void>;
      request = (async () => {
        // A forced refresh follows a mutation (upload or delete). If a list
        // request was already running, its response may predate the mutation,
        // so wait for it and then read the list again. Requests stay sequential.
        if (existing) await existing;

        try {
          const data = await listDocuments();
          if (!mounted.current) return;
          setDocuments(data.documents);
          setError(null);
          consecutiveFailures.current = 0;
        } catch (cause) {
          if (!mounted.current) return;
          const apiError =
            cause instanceof ApiError
              ? cause
              : new ApiError('Failed to load documents.', 0, true);

          // Existing documents are intentionally left untouched. An outage
          // must not make the list look empty, and an expired session must not
          // look like a retryable server problem.
          setError(apiError);
          if (apiError.isAuthError) {
            consecutiveFailures.current = 0;
          } else if (isRetryable(apiError)) {
            consecutiveFailures.current += 1;
          } else {
            consecutiveFailures.current = 0;
          }
        } finally {
          // A forced request replaces the in-flight reference. The older
          // request must not clear the newer one when it settles.
          if (inFlight.current === request) {
            inFlight.current = null;
            if (mounted.current) setLoading(false);
          }
        }
      })();

      inFlight.current = request;
      return request;
    },
    [],
  );

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
    };
  }, [refresh]);

  const hasProcessing = documents.some((doc) => doc.status === 'PROCESSING');
  const retryableError = error !== null && isRetryable(error);
  const authExpired = error?.isAuthError ?? false;

  /*
   * Recursive setTimeout rather than setInterval: the next poll is scheduled
   * only after the previous response (or failure) has rendered. Combined with
   * the single-flight request above this guarantees one list request at a
   * time, even if a response is slower than the poll interval.
   */
  useEffect(() => {
    if (authExpired) return;
    // Retryable failures keep scheduling with backoff. A conclusive error
    // (for example 404) stops automatic polling and leaves manual Retry.
    if (!retryableError && (!hasProcessing || error !== null)) return;

    const delay = retryableError
      ? retryDelay(consecutiveFailures.current, error?.retryAfterMs ?? null)
      : PROCESSING_POLL_MS;
    const timer = window.setTimeout(() => {
      void refresh();
    }, delay);

    return () => window.clearTimeout(timer);
    // `error` is included so a second consecutive failure reschedules with the
    // next backoff step even though `retryableError` is still true.
  }, [authExpired, documents, error, hasProcessing, retryableError, refresh]);

  const upload = useCallback(
    async (file: File): Promise<boolean> => {
      const invalid = validateFile(file);
      if (invalid) {
        setRejection({ filename: file.name, reason: invalid });
        return false;
      }

      setUploading(true);
      setRejection(null);
      try {
        await uploadDocumentRequest(file);
        // The response already reports PROCESSING; refresh picks it up along
        // with anything else that changed in the meantime. Forcing a fresh
        // read avoids joining a list request that started before the upload.
        await refresh({ force: true });
        return true;
      } catch (cause) {
        setRejection({
          filename: file.name,
          reason:
            cause instanceof ApiError
              ? cause.message
              : 'The upload could not be completed.',
        });
        return false;
      } finally {
        setUploading(false);
      }
    },
    [refresh],
  );

  const remove = useCallback(
    async (id: string) => {
      // Optimistic removal keeps the list responsive; a failure restores it.
      const snapshot = documents;
      setDocuments((current) => current.filter((doc) => doc.id !== id));
      try {
        await deleteDocumentRequest(id);
      } catch (cause) {
        setDocuments(snapshot);
        setError(
          cause instanceof ApiError ? cause : new ApiError('Could not delete the document.', 0, true),
        );
        return;
      }

      // A list request that started before the deletion could still contain
      // the row. Force a post-delete read so a stale response cannot restore
      // it; a failure here leaves the optimistic removal in place.
      await refresh({ force: true });
    },
    [documents, refresh],
  );

  const dismissRejection = useCallback(() => setRejection(null), []);

  return {
    documents,
    loading,
    error,
    uploading,
    rejection,
    upload,
    remove,
    refresh,
    dismissRejection,
  };
}
