import { Markdown } from './Markdown';
import { StreamingCursor } from './StreamingCursor';
import { Sources } from './Sources';
import type { ChatMessage } from '../../hooks/useChat';

/**
 * One conversation turn.
 *
 * User turns are compact and right-aligned on a raised surface; assistant
 * turns get the full reading measure with markdown. Neither is wrapped in a
 * heavy card -- separation comes from alignment, spacing and typography.
 *
 * `animate` is true only for messages created in this browser session, so
 * history loaded from the database appears without motion.
 */

interface MessageItemProps {
  message: ChatMessage;
  animate?: boolean;
}

export function MessageItem({ message, animate = false }: MessageItemProps) {
  const enter = animate ? 'animate-message-in' : '';

  if (message.role === 'user') {
    return (
      <div className={`flex justify-end px-1 py-2.5 ${enter}`}>
        <div className="max-w-[85%] rounded-2xl rounded-br-md bg-surface-raised px-4 py-2.5 sm:max-w-[75%]">
          <p className="prose-user">{message.content}</p>
        </div>
      </div>
    );
  }

  const isEmpty = message.content.length === 0;

  return (
    <div className={`px-1 py-3 ${enter}`}>
      <div className="max-w-3xl">
        {isEmpty && message.streaming ? (
          // Nothing has arrived yet; the ToolActivity slot above carries the moment.
          <p className="text-sm italic text-ink-muted">Thinking…</p>
        ) : (
          <Markdown>{message.content}</Markdown>
        )}

        {message.streaming && !isEmpty && <StreamingCursor />}

        {/* Sources appear only after the assistant has finished responding. */}
        {!message.streaming && <Sources sources={message.sources} />}
      </div>
    </div>
  );
}
