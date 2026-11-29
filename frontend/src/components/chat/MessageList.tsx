import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { MessageItem } from './MessageItem';
import { Button } from '../ui/Button';
import { MessageSkeleton } from '../ui/Skeleton';
import { IconArrowDown } from '../ui/Icon';
import type { ChatMessage } from '../../hooks/useChat';

/**
 * Scrollable transcript.
 *
 * Auto-scroll follows the stream only while the reader is already at the
 * bottom. Scrolling up is treated as an intent to read, so incoming tokens do
 * not yank the viewport away; a jump-to-latest control appears instead.
 *
 * When an older page is prepended, the viewport is shifted by the height that
 * was added above it, so the message the reader was looking at stays put.
 *
 * `conversationId` identifies the transcript. A change resets the scroll
 * state and returns to the newest message, which also covers switching
 * directly between two existing sessions while the page stays mounted.
 */

interface MessageListProps {
  conversationId: string | null;
  messages: ChatMessage[];
  loading: boolean;
  hasSession: boolean;
  /**
   * Rendered immediately above the final message, so tool activity stays
   * attached to the answer it belongs to instead of floating at the top.
   */
  activitySlot?: ReactNode;
  emptyAction?: ReactNode;
  /** True while the backend reports an older history page. */
  hasOlder: boolean;
  loadingOlder: boolean;
  olderError: string | null;
  onLoadOlder: () => void;
}

/** Distance from the bottom, in px, still treated as "following along". */
const STICKY_THRESHOLD_PX = 80;

export function MessageList({
  conversationId,
  messages,
  loading,
  hasSession,
  activitySlot,
  emptyAction,
  hasOlder,
  loadingOlder,
  olderError,
  onLoadOlder,
}: MessageListProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
  const previous = useRef<{
    firstId: string | undefined;
    scrollHeight: number;
  } | null>(null);
  const conversationRef = useRef(conversationId);

  const onScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    setPinned(distance <= STICKY_THRESHOLD_PX);
  }, []);

  /*
   * A different transcript starts at its newest message. Resetting `pinned`
   * here is what makes the next message replacement scroll to the bottom even
   * if the reader had scrolled up in the previous conversation.
   */
  useEffect(() => {
    if (conversationRef.current === conversationId) return;
    conversationRef.current = conversationId;
    previous.current = null;
    setPinned(true);
  }, [conversationId]);

  /*
   * Runs before paint so tokens never appear one frame at the wrong offset.
   * Instant scroll is deliberate: smooth behaviour lags a fast token stream
   * and leaves the caret behind the text.
   */
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;

    const before = previous.current;
    const firstId = messages[0]?.id;
    // A prepend is a new first message while the old first message still
    // exists further down: only then is the height difference above content.
    const prepended =
      before?.firstId !== undefined &&
      firstId !== before.firstId &&
      messages.some((message) => message.id === before.firstId);

    if (prepended && before) {
      el.scrollTop = el.scrollTop + (el.scrollHeight - before.scrollHeight);
    } else if (pinned) {
      bottomRef.current?.scrollIntoView({ block: 'end' });
    }

    previous.current = { firstId, scrollHeight: el.scrollHeight };
  }, [messages, pinned]);

  // Jump to the newest message when a conversation is first opened.
  useEffect(() => {
    if (!hasSession) {
      setPinned(true);
      return;
    }
    bottomRef.current?.scrollIntoView({ block: 'end' });
  }, [hasSession]);

  const jumpToLatest = useCallback(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' });
    setPinned(true);
  }, []);

  if (!hasSession) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center px-6 pb-16 text-center">
        <h2 className="text-2xl font-semibold tracking-tight text-ink sm:text-[28px]">
          How can I help you today?
        </h2>
        <p className="mt-2 max-w-sm text-sm leading-relaxed text-ink-soft">
          Ask a question and Memora will search your uploaded documents to answer it.
        </p>
        {emptyAction && <div className="mt-5">{emptyAction}</div>}
      </div>
    );
  }

  const showOlderControl = hasOlder || loadingOlder || olderError !== null;

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={scrollRef}
        onScroll={onScroll}
        // Manual prepend compensation assumes the browser does no anchoring.
        style={{ overflowAnchor: 'none' }}
        className="scrollbar-thin h-full overflow-y-auto overscroll-contain px-3 py-4 sm:px-6"
      >
        <div className="mx-auto w-full max-w-3xl">
          {showOlderControl && (
            <div className="mb-3 flex flex-col items-center gap-1.5">
              <Button
                variant="ghost"
                size="sm"
                onClick={onLoadOlder}
                disabled={loadingOlder}
              >
                {loadingOlder ? 'Loading older messages...' : 'Load older messages'}
              </Button>
              {olderError && <p className="text-[11px] text-ink-muted">{olderError}</p>}
            </div>
          )}

          {loading && messages.length === 0 ? (
            <MessageSkeleton />
          ) : (
            messages.map((message, index) => (
              <div key={message.id}>
                {/* Activity belongs to the turn being produced, so it sits
                    directly above the newest message rather than the top. */}
                {activitySlot && index === messages.length - 1 && activitySlot}
                <MessageItem
                  message={message}
                  animate={message.id.startsWith('local-')}
                />
              </div>
            ))
          )}
          <div ref={bottomRef} />
        </div>
      </div>

      {!pinned && messages.length > 0 && (
        <div className="pointer-events-none absolute inset-x-0 bottom-4 flex justify-center">
          <Button
            variant="subtle"
            size="sm"
            onClick={jumpToLatest}
            icon={<IconArrowDown className="h-3.5 w-3.5" />}
            className="pointer-events-auto rounded-full shadow-[0_6px_20px_-8px_rgb(0_0_0/0.5)]"
          >
            Latest
          </Button>
        </div>
      )}
    </div>
  );
}
