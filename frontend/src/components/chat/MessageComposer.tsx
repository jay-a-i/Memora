import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Button } from '../ui/Button';
import { IconSend, IconStop } from '../ui/Icon';
import { MAX_MESSAGE_CHARS } from '../../config';

/**
 * Message composer.
 *
 * Enter sends, Shift+Enter inserts a newline, and the textarea grows smoothly
 * with its content up to a cap. While a reply is streaming the send control
 * becomes Stop. The 20,000-character limit mirrors the backend schema: a
 * message over the limit cannot be submitted, and the count appears only when
 * the user is close to it so the default state stays quiet.
 */

interface MessageComposerProps {
  /** True while a reply is streaming. */
  streaming: boolean;
  /** True while the transcript is loading or an unfinished turn awaits resume. */
  disabled?: boolean;
  /** Explains why the composer is disabled. */
  disabledHint?: string;
  /** A rejected question handed back for editing. */
  draft?: string | null;
  /** Called once the draft has been placed in the textarea. */
  onDraftConsumed?: () => void;
  onSend: (question: string) => void;
  onStop: () => void;
}

const MAX_TEXTAREA_HEIGHT = 200;
/** Show the counter from this point on, rather than all the time. */
const COUNTER_THRESHOLD = MAX_MESSAGE_CHARS * 0.9;

export function MessageComposer({
  streaming,
  disabled = false,
  disabledHint = 'Finish or resume the current response first',
  draft = null,
  onDraftConsumed,
  onSend,
  onStop,
}: MessageComposerProps) {
  const [value, setValue] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Grow with content, then scroll internally once the cap is reached.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_TEXTAREA_HEIGHT)}px`;
  }, [value]);

  // A conclusively rejected question comes back as an editable draft.
  useEffect(() => {
    if (draft === null) return;
    setValue(draft);
    onDraftConsumed?.();
    textareaRef.current?.focus();
  }, [draft, onDraftConsumed]);

  const tooLong = value.length > MAX_MESSAGE_CHARS;
  const canSend = value.trim().length > 0 && !streaming && !disabled && !tooLong;

  function submit() {
    const question = value.trim();
    if (!question || streaming || disabled || tooLong) return;
    onSend(question);
    setValue('');
    textareaRef.current?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  }

  const showCounter = value.length >= COUNTER_THRESHOLD;

  return (
    <div className="border-t border-line bg-app px-3 pb-3 pt-3 sm:px-6 sm:pb-5">
      <div className="mx-auto w-full max-w-3xl">
        <div
          className={`flex items-end gap-2 rounded-2xl border bg-surface px-3 py-2.5 shadow-[0_10px_30px_-18px_rgb(0_0_0/0.5)] transition-colors ${
            streaming ? 'border-line' : 'border-line focus-within:border-ink-muted'
          }`}
        >
          <label htmlFor="composer" className="sr-only">
            Message Memora
          </label>
          <textarea
            id="composer"
            ref={textareaRef}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={
              disabled ? disabledHint : 'Ask a question about your documents'
            }
            rows={1}
            disabled={streaming || disabled}
            aria-describedby="composer-hint"
            className="max-h-[200px] min-h-[24px] w-full resize-none bg-transparent py-1 text-sm leading-relaxed text-ink transition-[height] duration-150 placeholder:text-ink-muted focus:outline-none disabled:cursor-not-allowed disabled:text-ink-muted"
          />

          {streaming ? (
            <Button
              variant="subtle"
              size="sm"
              onClick={onStop}
              aria-label="Stop response"
              className="mb-0.5 h-8 w-8 rounded-full border-line p-0"
              icon={<IconStop className="h-3.5 w-3.5" />}
            />
          ) : (
            <Button
              variant="solid"
              size="sm"
              onClick={submit}
              disabled={!canSend}
              aria-label="Send message"
              className="mb-0.5 h-8 w-8 rounded-full p-0"
              icon={<IconSend className="h-3.5 w-3.5" />}
            />
          )}
        </div>

        <div
          id="composer-hint"
          className="mt-1.5 flex items-center justify-between gap-3 px-1 text-[11px] text-ink-muted"
        >
          <span>
            {tooLong
              ? `Message is ${(value.length - MAX_MESSAGE_CHARS).toLocaleString()} characters over the limit.`
              : disabled && !streaming
                ? disabledHint
                : 'Enter to send, Shift+Enter for a new line.'}
          </span>
          {showCounter && (
            <span className={`tabular-nums ${tooLong ? 'font-medium text-ink' : ''}`}>
              {value.length.toLocaleString()} / {MAX_MESSAGE_CHARS.toLocaleString()}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
