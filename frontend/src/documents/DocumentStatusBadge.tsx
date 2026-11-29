import { IconCheck, IconSpinner, IconWarning } from '../components/ui/Icon';
import type { DocumentStatus } from '../types/api';

/**
 * Processing state, expressed without colour.
 *
 * Each state is distinguished by icon, border weight, letter-spacing and
 * opacity together, so the three remain separable at a glance and under any
 * monochrome rendering.
 */

interface DocumentStatusBadgeProps {
  status: DocumentStatus;
  compact?: boolean;
}

export function DocumentStatusBadge({ status, compact = false }: DocumentStatusBadgeProps) {
  if (status === 'COMPLETED') {
    return (
      <span className="inline-flex items-center gap-1 text-[10px] font-medium uppercase tracking-[0.07em] text-ink-muted">
        <IconCheck className="h-3 w-3 text-ink-soft" />
        {!compact && 'Indexed'}
      </span>
    );
  }

  if (status === 'FAILED') {
    return (
      <span className="inline-flex items-center gap-1 rounded border border-line px-1 py-px text-[10px] font-semibold uppercase tracking-[0.07em] text-ink">
        <IconWarning className="h-3 w-3" />
        {!compact && 'Failed'}
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-1 text-[10px] font-medium uppercase tracking-[0.07em] text-ink-muted">
      <IconSpinner className="h-3 w-3 animate-spin text-ink-muted" />
      {!compact && 'Processing'}
    </span>
  );
}
