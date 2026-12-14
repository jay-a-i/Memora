/**
 * SSE parsing for POST /chat/stream.
 *
 * EventSource cannot be used here: the endpoint is POST-only and must carry the
 * HttpOnly session cookie, neither of which EventSource supports by default.
 * The body is therefore read from a fetch() ReadableStream and decoded here.
 *
 * The parser follows the SSE framing rules that matter for this backend:
 * frames separated by a blank line, `data:` lines joined with newlines, and
 * comments (`:` prefixed) ignored.
 */

import {
  ApiError,
  buildUrl,
  extractErrorBody,
  reportUnauthorized,
} from '../api/client';
import type {
  ChatRequestDto,
  CreditUsageDto,
  RetrievalSource,
  StreamEvent,
} from '../types/api';

/** The backend's terminal sentinel, sent as a bare `data: [DONE]`. */
const DONE_SENTINEL = '[DONE]';

/**
 * Default maximum gap between received transport chunks. Every `read()` starts
 * a fresh timer, so the backend's `: keep-alive` comment frames count as
 * activity and reset the watchdog even though they dispatch no event. Only 60
 * seconds with no bytes at all means the connection is stuck.
 */
export const SSE_IDLE_TIMEOUT_MS = 60_000;

function isDoneSentinel(data: string): boolean {
  return data.trim() === DONE_SENTINEL;
}

/**
 * Narrows a decoded payload to a known StreamEvent.
 *
 * The backend is trusted to send well-formed JSON, but an unrecognised or
 * partially-typed event is skipped rather than thrown on, so an added event
 * type degrades to "ignored" instead of breaking the stream.
 */
/**
 * Validates the additive `usage` payload on a done event.
 *
 * Both fields are decimal strings. A malformed payload is dropped rather than
 * forwarded with partial data, so the balance display keeps its last value.
 */
function parseUsage(raw: unknown): CreditUsageDto | null {
  if (typeof raw !== 'object' || raw === null) return null;
  const usage = raw as Record<string, unknown>;
  if (typeof usage.credits_charged !== 'string' || typeof usage.balance !== 'string') {
    return null;
  }
  return {
    credits_charged: usage.credits_charged,
    balance: usage.balance,
  };
}

function parseEvent(data: string): StreamEvent | null {
  let payload: unknown;
  try {
    payload = JSON.parse(data);
  } catch {
    return null;
  }

  if (typeof payload !== 'object' || payload === null) return null;

  const event = payload as { type?: unknown } & Record<string, unknown>;
  switch (event.type) {
    case 'chunk':
      return typeof event.content === 'string'
        ? { type: 'chunk', content: event.content }
        : null;

    case 'tool_start':
      return {
        type: 'tool_start',
        name: typeof event.name === 'string' ? event.name : 'tool',
        status: typeof event.status === 'string' ? event.status : '',
        ...(typeof event.call_id === 'string' ? { call_id: event.call_id } : {}),
        ...(typeof event.label === 'string' ? { label: event.label } : {}),
      };

    case 'tool_end':
      return {
        type: 'tool_end',
        name: typeof event.name === 'string' ? event.name : 'tool',
        ...(typeof event.call_id === 'string' ? { call_id: event.call_id } : {}),
        ...(typeof event.status === 'string' ? { status: event.status } : {}),
      };

    case 'done': {
      const usage = parseUsage(event.usage);
      return {
        type: 'done',
        session_id: typeof event.session_id === 'string' ? event.session_id : '',
        ...(usage ? { usage } : {}),
      };
    }

    case 'error':
      return {
        type: 'error',
        message: typeof event.message === 'string' ? event.message : 'The stream failed.',
      };

    case 'sources': {
      // Emitted by tool_executor for internal document retrieval and web
      // search. Each entry keeps every field the backend sends; entries
      // without a usable label are dropped rather than shown as blank rows.
      const raw = event.sources;
      if (!Array.isArray(raw)) return null;

      const sources = raw
        .map((entry): RetrievalSource | null => {
          if (typeof entry !== 'object' || entry === null) return null;
          const item = entry as Record<string, unknown>;
          const kind = item.kind === 'web' ? 'web' : 'document';
          const label =
            typeof item.label === 'string'
              ? item.label
              : typeof item.title === 'string'
                ? item.title
                : typeof item.filename === 'string'
                  ? item.filename
                  : typeof item.url === 'string'
                    ? item.url
                    : '';
          if (!label) return null;

          return {
            kind,
            label,
            ...(typeof item.filename === 'string' ? { filename: item.filename } : {}),
            ...(typeof item.document_id === 'string'
              ? { document_id: item.document_id }
              : {}),
            ...(typeof item.chunk === 'number' || typeof item.chunk === 'string'
              ? { chunk: item.chunk }
              : {}),
            ...(typeof item.score === 'number' ? { score: item.score } : {}),
            ...(typeof item.snippet === 'string' ? { snippet: item.snippet } : {}),
            ...(typeof item.title === 'string' ? { title: item.title } : {}),
            ...(typeof item.url === 'string' ? { url: item.url } : {}),
          };
        })
        .filter((s): s is RetrievalSource => s !== null);

      return sources.length > 0 ? { type: 'sources', sources } : null;
    }

    default:
      return null;
  }
}

/**
 * Splits a buffer into complete SSE frames plus the unconsumed remainder.
 *
 * Chunk boundaries do not align with frame boundaries, so the tail is carried
 * over to the next read.
 */
function extractFrames(buffer: string): { frames: string[]; rest: string } {
  // Normalise CRLF so a single split handles both line endings.
  const normalised = buffer.replace(/\r\n/g, '\n');
  const parts = normalised.split('\n\n');
  const rest = parts.pop() ?? '';
  return { frames: parts, rest };
}

/** Collapses the `data:` lines of one frame into the event payload. */
function frameData(frame: string): string | null {
  const lines: string[] = [];

  for (const line of frame.split('\n')) {
    if (line.startsWith(':')) continue; // comment / keep-alive
    if (!line.startsWith('data:')) continue;
    // A single leading space after the colon is part of the framing.
    lines.push(line.slice(5).replace(/^ /, ''));
  }

  if (lines.length === 0) return null;
  return lines.join('\n');
}

export interface StreamChatOptions {
  request: ChatRequestDto;
  signal: AbortSignal;
  onEvent: (event: StreamEvent) => void;
  /**
   * Abort the request when no data arrives for this many milliseconds.
   * Defaults to {@link SSE_IDLE_TIMEOUT_MS}; exposed for tests.
   */
  idleTimeoutMs?: number;
}

/**
 * Reads one chunk, rejecting with an ApiError and aborting the request when
 * the server stays silent for too long.
 *
 * The timer is fresh for every read. A stalled connection therefore fails
 * after the configured gap, while a slow model that still yields tool/chunk
 * frames keeps the stream alive.
 */
function readWithIdleTimeout(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  timeoutMs: number,
  controller: AbortController,
): Promise<ReadableStreamReadResult<Uint8Array>> {
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException('The request was aborted.', 'AbortError'));
    };

    const timer = setTimeout(() => {
      // Reject before aborting so the watchdog message wins over AbortError.
      controller.signal.removeEventListener('abort', onAbort);
      reject(
        new ApiError(
          'The response stopped sending data. Resume this turn to finish it.',
          0,
          true,
        ),
      );
      controller.abort();
    }, timeoutMs);

    if (controller.signal.aborted) {
      onAbort();
      return;
    }
    controller.signal.addEventListener('abort', onAbort, { once: true });

    reader.read().then(
      (result) => {
        clearTimeout(timer);
        controller.signal.removeEventListener('abort', onAbort);
        resolve(result);
      },
      (error: unknown) => {
        clearTimeout(timer);
        controller.signal.removeEventListener('abort', onAbort);
        reject(error);
      },
    );
  });
}

/**
 * Opens the chat stream and dispatches parsed events until completion.
 *
 * Throws ApiError on transport failure. An `error` event from the backend is
 * delivered through onEvent rather than thrown, because the response has
 * already begun by that point and the partial text is still worth showing.
 */
export async function streamChat({
  request,
  signal,
  onEvent,
  idleTimeoutMs = SSE_IDLE_TIMEOUT_MS,
}: StreamChatOptions): Promise<void> {
  /*
   * The caller's signal and the idle watchdog both need to tear down the same
   * fetch. Mirror the external signal into an internal controller so the
   * watchdog can abort without mutating a controller owned by useChat.
   */
  const controller = new AbortController();
  const abortFromCaller = () => controller.abort();
  if (signal.aborted) controller.abort();
  else signal.addEventListener('abort', abortFromCaller, { once: true });

  try {
    let response: Response;

    try {
      response = await fetch(buildUrl('/chat/stream'), {
        method: 'POST',
        credentials: 'include',
        headers: {
          Accept: 'text/event-stream',
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(request),
        signal: controller.signal,
      });
    } catch (cause) {
      if (signal.aborted) throw cause;
      throw new ApiError(
        'Could not reach the Memora API. Check that the backend is running.',
        0,
        true,
      );
    }

    if (!response.ok) {
      let detail: string | null = null;
      let code: string | null = null;
      try {
        const parsed = extractErrorBody(await response.json());
        detail = parsed.message;
        code = parsed.code;
      } catch {
        // Fall through to the status message.
      }
      const error = new ApiError(
        detail ?? `The stream request failed (${response.status}).`,
        response.status,
        false,
        null,
        code,
      );
      if (error.isAuthError) reportUnauthorized('/chat/stream');
      throw error;
    }

    if (!response.body) {
      throw new ApiError('The server returned an empty stream.', response.status);
    }

    const reader = response.body.getReader();
    // stream: true keeps multi-byte characters intact across chunk boundaries.
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let sawSentinel = false;

    try {
      for (;;) {
        const { done, value } = await readWithIdleTimeout(
          reader,
          idleTimeoutMs,
          controller,
        );
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const { frames, rest } = extractFrames(buffer);
        buffer = rest;

        for (const frame of frames) {
          const data = frameData(frame);
          if (data === null) continue;

          if (isDoneSentinel(data)) {
            sawSentinel = true;
            break;
          }

          const event = parseEvent(data);
          if (event) onEvent(event);
        }

        if (sawSentinel) break;
      }

      // Flush any frame that arrived without its terminating blank line.
      if (!sawSentinel) {
        buffer += decoder.decode();
        const trailing = frameData(buffer);
        if (trailing && !isDoneSentinel(trailing)) {
          const event = parseEvent(trailing);
          if (event) onEvent(event);
        }
      }
    } finally {
      // Cancel on every exit path. After an idle timeout or caller abort there
      // may still be a pending reader.read(); releaseLock() would throw.
      try {
        await reader.cancel();
      } catch {
        // The stream may already be closed or aborted.
      }
      try {
        reader.releaseLock();
      } catch {
        // Releasing is best-effort; the controller has already torn down fetch.
      }
    }
  } finally {
    signal.removeEventListener('abort', abortFromCaller);
  }
}
