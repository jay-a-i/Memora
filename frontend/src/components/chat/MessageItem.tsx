import { Markdown } from './Markdown';
import { StreamingCursor } from './StreamingCursor';
import { Sources } from './Sources';
import { ToolActivity } from './ToolActivity';
import type { ChatMessage } from '../../hooks/useChat';

/**
 * One conversation turn.
 *
 * User turns are compact and right-aligned on a raised surface; assistant
 * turns get the full reading measure with markdown. Neither is wrapped in a
 * heavy card -- separation comes from alignment, spacing and typography.
 *
 * Tool activity is rendered inside the assistant turn, directly above the
 * answer, so it stays attached to the response it produced.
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

  const isEmpty = message.content.trim().length === 0;

  return (
    <div className={`px-1 py-3 ${enter}`}>
      <div className="max-w-3xl">
        <ToolActivity
          activities={message.toolActivity}
          streaming={message.streaming ?? false}
          showThinking={isEmpty}
        />

        {!isEmpty && <Markdown>{message.content}</Markdown>}

        {message.streaming && !isEmpty && <StreamingCursor />}

        {/* Appears with the first source and stays attached for history. */}
        <Sources sources={message.sources} />
      </div>
    </div>
  );
}
