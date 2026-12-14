import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../src/api/client';
import { streamChat } from '../src/utils/sse';
import type { StreamEvent } from '../src/types/api';

function streamOf(chunks: string[], close = true): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      if (close) controller.close();
    },
  });
}

function okResponse(body: ReadableStream<Uint8Array> | null): Response {
  return {
    ok: true,
    status: 200,
    body,
    json: async () => ({}),
  } as unknown as Response;
}

function run(
  body: ReadableStream<Uint8Array> | null,
  onEvent: (event: StreamEvent) => void,
  idleTimeoutMs?: number,
  signal = new AbortController().signal,
) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(okResponse(body)));
  return streamChat({
    request: { session_id: 'session-1', messages: [], turn_id: 'turn-1' },
    signal,
    onEvent,
    idleTimeoutMs,
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('streamChat SSE parsing', () => {
  it('reassembles frames split across chunk boundaries and ignores comments', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'data: {"type":"chunk","content":"Hel',
      'lo"}\r\n\r\n: keep-alive\r\n\r\ndata: {"type":"chunk","content":" world"}\r\n\r\n',
      'data: [DONE]\n\n',
    ]);

    await run(body, (event) => events.push(event));

    expect(events).toEqual([
      { type: 'chunk', content: 'Hello' },
      { type: 'chunk', content: ' world' },
    ]);
  });

  it('joins multiple data lines and flushes a final frame without a blank line', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'data: {"type":"chunk",\ndata: "content":"split"}\n\n',
      'data: {"type":"chunk","content":"tail"}',
    ]);

    await run(body, (event) => events.push(event));

    expect(events).toEqual([
      { type: 'chunk', content: 'split' },
      { type: 'chunk', content: 'tail' },
    ]);
  });

  it('skips unknown event types and malformed JSON without breaking the stream', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'data: {"type":"mystery","value":1}\n\n',
      'data: not-json\n\n',
      'data: {"type":"tool_start","name":"web_search","status":"Searching"}\n\n',
      'data: {"type":"done","session_id":"session-1"}\n\n',
      'data: [DONE]\n\n',
    ]);

    await run(body, (event) => events.push(event));

    expect(events).toEqual([
      { type: 'tool_start', name: 'web_search', status: 'Searching' },
      { type: 'done', session_id: 'session-1' },
    ]);
  });

  it('carries the additive usage payload on the done event', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'data: {"type":"chunk","content":"answer"}\n\n',
      'data: {"type":"done","session_id":"session-1","usage":{"credits_charged":"0.005","balance":"999.995"}}\n\n',
      'data: [DONE]\n\n',
    ]);

    await run(body, (event) => events.push(event));

    expect(events).toEqual([
      { type: 'chunk', content: 'answer' },
      {
        type: 'done',
        session_id: 'session-1',
        usage: { credits_charged: '0.005', balance: '999.995' },
      },
    ]);
  });

  it('keeps the done event but drops a malformed usage payload', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'data: {"type":"done","session_id":"session-1","usage":{"credits_charged":0.005}}\n\n',
      'data: [DONE]\n\n',
    ]);

    await run(body, (event) => events.push(event));

    expect(events).toEqual([{ type: 'done', session_id: 'session-1' }]);
  });

  it('stops at the sentinel even if more frames follow', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'data: {"type":"chunk","content":"kept"}\n\n',
      'data: [DONE]\n\n',
      'data: {"type":"chunk","content":"ignored"}\n\n',
    ]);

    await run(body, (event) => events.push(event));

    expect(events).toEqual([{ type: 'chunk', content: 'kept' }]);
  });

  it('resolves when the stream ends without [DONE]; useChat turns that into an error', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf(['data: {"type":"chunk","content":"partial"}\n\n']);

    await expect(run(body, (event) => events.push(event))).resolves.toBeUndefined();
    expect(events).toEqual([{ type: 'chunk', content: 'partial' }]);
  });

  it('treats keep-alive comments as activity without dispatching events', async () => {
    vi.useFakeTimers();
    const encoder = new TextEncoder();
    const events: StreamEvent[] = [];
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({
      start(streamController) {
        controller = streamController;
      },
    });

    // The watchdog is 20ms. Comments arrive every 15ms, so a parser that only
    // reset the timer on dispatched events would abort before the first chunk.
    const promise = run(body, (event) => events.push(event), 20);
    await vi.advanceTimersByTimeAsync(0);

    for (let index = 0; index < 3; index += 1) {
      await vi.advanceTimersByTimeAsync(15);
      controller.enqueue(encoder.encode(': keep-alive\n\n'));
      await vi.advanceTimersByTimeAsync(0);
    }

    await vi.advanceTimersByTimeAsync(15);
    controller.enqueue(encoder.encode('data: {"type":"chunk","content":"complete"}\n\n'));
    await vi.advanceTimersByTimeAsync(0);
    controller.enqueue(encoder.encode('data: [DONE]\n\n'));
    await vi.advanceTimersByTimeAsync(0);

    await expect(promise).resolves.toBeUndefined();
    expect(events).toEqual([{ type: 'chunk', content: 'complete' }]);
  });

  it('rejects and aborts after the idle timeout with no data', async () => {
    const body = new ReadableStream<Uint8Array>({ start() {} });
    const events: StreamEvent[] = [];

    const promise = run(body, (event) => events.push(event), 20);
    const error = (await promise.catch((cause: unknown) => cause)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(0);
    expect(error.isNetworkError).toBe(true);
    expect(error.message).toContain('stopped sending data');
    expect(events).toEqual([]);
  });

  it('rejects promptly when the caller aborts', async () => {
    const body = new ReadableStream<Uint8Array>({ start() {} });
    const controller = new AbortController();

    const promise = run(body, () => {}, 60_000, controller.signal);
    controller.abort();

    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('surfaces a structured error body before streaming starts', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 403,
        body: null,
        json: async () => ({
          detail: {
            code: 'email_not_verified',
            message: 'Verify your email address to use this feature.',
          },
        }),
      } as unknown as Response),
    );

    const error = (await streamChat({
      request: { session_id: 'session-1', messages: [], turn_id: 'turn-1' },
      signal: new AbortController().signal,
      onEvent: () => {},
    }).catch((cause: unknown) => cause)) as ApiError;

    expect(error.status).toBe(403);
    expect(error.code).toBe('email_not_verified');
    expect(error.message).toBe('Verify your email address to use this feature.');
  });

  it('rejects an empty response body as a stream error', async () => {
    const error = (await run(null, () => {}).catch((cause: unknown) => cause)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.message).toContain('empty stream');
  });
});
