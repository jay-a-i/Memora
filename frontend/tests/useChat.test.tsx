import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../src/api/client';
import { getSessionHistory } from '../src/api/chat';
import { useChat } from '../src/hooks/useChat';
import { streamChat } from '../src/utils/sse';
import type { ChatHistoryDto, ChatRequestDto } from '../src/types/api';

vi.mock('../src/api/chat', () => ({
  getSessionHistory: vi.fn(),
}));

vi.mock('../src/utils/sse', () => ({
  streamChat: vi.fn(),
}));

const historyMock = vi.mocked(getSessionHistory);
const streamMock = vi.mocked(streamChat);

const EMPTY_HISTORY: ChatHistoryDto = {
  messages: [],
  next_before_seq: null,
};

function useTestChat() {
  return useChat({
    sessionId: 'session-1',
    ensureSession: vi.fn().mockResolvedValue('session-1'),
  });
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
  });
}

beforeEach(() => {
  historyMock.mockResolvedValue(EMPTY_HISTORY);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('useChat stream outcomes', () => {
  it('streams a new turn with one stable turn id', async () => {
    let request: ChatRequestDto | null = null;
    streamMock.mockImplementation(async (options) => {
      request = options.request;
      options.onEvent({ type: 'chunk', content: 'Hi' });
      options.onEvent({ type: 'done', session_id: 'session-1' });
    });

    const { result } = renderHook(useTestChat);
    await flush();

    await act(async () => {
      await result.current.sendMessage('Hello');
    });

    const sent = request as ChatRequestDto;
    expect(sent.turn_id).toBeTruthy();
    expect(result.current.messages).toEqual([
      expect.objectContaining({ role: 'user', content: 'Hello', turnId: sent.turn_id }),
      expect.objectContaining({ role: 'assistant', content: 'Hi', turnId: sent.turn_id }),
    ]);
    expect(result.current.error).toBeNull();
    expect(result.current.interrupted).toBe(false);
    expect(result.current.sending).toBe(false);
  });

  it('treats a stream that ends without [DONE] as an unfinished turn', async () => {
    streamMock.mockImplementation(async (options) => {
      options.onEvent({ type: 'chunk', content: 'Partial' });
      // No done event, no sentinel: the parser returns normally.
    });

    const { result } = renderHook(useTestChat);
    await flush();

    await act(async () => {
      await result.current.sendMessage('Hello');
    });

    expect(result.current.interrupted).toBe(true);
    expect(result.current.hasPartialAnswer).toBe(true);
    expect(result.current.error?.message).toContain('ended before it was marked complete');
    expect(result.current.messages.at(-1)).toEqual(
      expect.objectContaining({ role: 'assistant', content: 'Partial', failed: true }),
    );
    expect(result.current.needsResume).toBe(true);
  });

  it('retries with the original turn id instead of creating a new turn', async () => {
    const requests: ChatRequestDto[] = [];
    streamMock
      .mockImplementationOnce(async (options) => {
        requests.push(options.request);
        options.onEvent({ type: 'chunk', content: 'Partial' });
      })
      .mockImplementationOnce(async (options) => {
        requests.push(options.request);
        options.onEvent({ type: 'chunk', content: 'Complete' });
        options.onEvent({ type: 'done', session_id: 'session-1' });
      });

    const { result } = renderHook(useTestChat);
    await flush();

    await act(async () => {
      await result.current.sendMessage('Hello');
    });
    expect(result.current.interrupted).toBe(true);

    await act(async () => {
      await result.current.retry();
    });

    expect(requests).toHaveLength(2);
    expect(requests[1].turn_id).toBe(requests[0].turn_id);
    expect(requests[1].messages).toEqual(requests[0].messages);
    expect(result.current.interrupted).toBe(false);
    expect(result.current.error).toBeNull();
    expect(result.current.messages.at(-1)).toEqual(
      expect.objectContaining({ role: 'assistant', content: 'Complete' }),
    );
  });

  it('stop aborts the stream and keeps the partial answer resumable', async () => {
    streamMock.mockImplementation(
      ({ signal }) =>
        new Promise((_, reject) => {
          signal.addEventListener(
            'abort',
            () => reject(new DOMException('Aborted', 'AbortError')),
            { once: true },
          );
        }),
    );

    const { result } = renderHook(useTestChat);
    await flush();

    let sending!: Promise<void>;
    act(() => {
      sending = result.current.sendMessage('Hello');
    });
    await waitFor(() => expect(streamMock).toHaveBeenCalledTimes(1));

    act(() => result.current.stop());
    await act(async () => {
      await sending;
    });

    expect(result.current.interrupted).toBe(true);
    expect(result.current.error).toBeNull();
    expect(result.current.sending).toBe(false);
  });

  it('returns the question to the composer when the stream fails ambiguously', async () => {
    streamMock.mockRejectedValue(new ApiError('Network unavailable.', 0, true));

    const { result } = renderHook(useTestChat);
    await flush();

    await act(async () => {
      await result.current.sendMessage('Hello');
    });

    // The resync found no stored turn, so the question is editable again.
    await waitFor(() => expect(result.current.draft).toBe('Hello'));
    expect(result.current.error).toBeNull();
    expect(result.current.needsResume).toBe(false);
    expect(historyMock).toHaveBeenCalledTimes(2);
  });

  it('reports insufficient credits clearly and returns the question to the composer', async () => {
    streamMock.mockRejectedValue(new ApiError('Insufficient credits', 402));

    const { result } = renderHook(useTestChat);
    await flush();

    await act(async () => {
      await result.current.sendMessage('Hello');
    });

    expect(result.current.error?.isInsufficientCredits).toBe(true);
    expect(result.current.error?.message.toLowerCase()).toContain('not enough credits');
    expect(result.current.draft).toBe('Hello');
    expect(result.current.messages).toEqual([]);
    expect(result.current.needsResume).toBe(false);
    // The gate rejects before a turn is claimed, so no history resync is needed.
    expect(historyMock).toHaveBeenCalledTimes(1);
  });

  it('forwards the done usage payload to onUsage', async () => {
    const onUsage = vi.fn();
    streamMock.mockImplementation(async (options) => {
      options.onEvent({
        type: 'done',
        session_id: 'session-1',
        usage: { credits_charged: '0.005', balance: '999.995' },
      });
    });

    const { result } = renderHook(() =>
      useChat({
        sessionId: 'session-1',
        ensureSession: vi.fn().mockResolvedValue('session-1'),
        onUsage,
      }),
    );
    await flush();

    await act(async () => {
      await result.current.sendMessage('Hello');
    });

    expect(onUsage).toHaveBeenCalledWith({
      credits_charged: '0.005',
      balance: '999.995',
    });
  });
});
