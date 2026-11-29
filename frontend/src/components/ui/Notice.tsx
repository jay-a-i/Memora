import type { ReactNode } from 'react';

/**
 * Inline notice.
 *
 * Tone is expressed through border weight and surface level rather than a
 * colour wash, keeping the palette monochrome in both themes.
 */

type Tone = 'error' | 'warning' | 'info';

interface NoticeProps {
  tone?: Tone;
  title: string;
  children?: ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
  onDismiss?: () => void;
}

const TONES: Record<Tone, string> = {
  error: 'border-line border-l-ink bg-surface',
  warning: 'border-line bg-surface',
  info: 'border-line bg-surface-raised',
};

export function Notice({
  tone = 'error',
  title,
  children,
  onRetry,
  retryLabel = 'Try again',
  onDismiss,
}: NoticeProps) {
  return (
    <div
      role="alert"
      className={`rounded-xl border px-3.5 py-3 ${TONES[tone]} ${
        tone === 'error' ? 'border-l-[3px]' : ''
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-ink">{title}</p>
          {children && (
            <div className="mt-1 text-xs leading-relaxed text-ink-soft">{children}</div>
          )}
        </div>
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            aria-label="Dismiss"
            className="-mr-1 -mt-0.5 shrink-0 rounded-md px-1.5 py-0.5 text-xs text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
          >
            Dismiss
          </button>
        )}
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-2.5 rounded-lg border border-line bg-surface-raised px-2.5 py-1 text-xs font-medium text-ink transition-colors hover:bg-surface-hover"
        >
          {retryLabel}
        </button>
      )}
    </div>
  );
}
