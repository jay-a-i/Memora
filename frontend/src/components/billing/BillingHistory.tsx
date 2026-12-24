import { useEffect, useState } from 'react';
import { getLedger } from '../../api/billing';
import type { LedgerEntryDto } from '../../types/api';
import { Button } from '../ui/Button';
import { Notice } from '../ui/Notice';
import { Skeleton } from '../ui/Skeleton';

/** Number of ledger rows fetched per page. */
export const LEDGER_PAGE_SIZE = 50;

type Phase = 'loading' | 'ready' | 'error';

const ENTRY_DATE_FORMATTER = new Intl.DateTimeFormat(undefined, {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
});

function formatEntryDate(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : ENTRY_DATE_FORMATTER.format(date);
}

/** Label the provider reference by ledger kind; only these two kinds carry one. */
export function referenceLabel(kind: LedgerEntryDto['kind']): string | null {
  if (kind === 'purchase') return 'Payment ID';
  if (kind === 'reversal') return 'Refund ID';
  return null;
}

async function writeClipboard(value: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // Permission denied or an insecure context: fall back to selection copy.
    }
  }
  try {
    const area = document.createElement('textarea');
    area.value = value;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.top = '-1000px';
    document.body.appendChild(area);
    area.select();
    const copied =
      typeof document.execCommand === 'function' && document.execCommand('copy');
    document.body.removeChild(area);
    return copied;
  } catch {
    return false;
  }
}

function signedCredits(credits: string): string {
  if (credits.startsWith('-') || /^0+(?:\.0+)?$/.test(credits)) return credits;
  return `+${credits}`;
}

/**
 * Billing history from GET /billing/ledger.
 *
 * Purchase and reversal rows expose the provider reference (Payment ID or
 * Refund ID) so users can quote it to support or copy it; other rows have no
 * reference and the component never invents one.
 */
export function BillingHistory() {
  const [entries, setEntries] = useState<LedgerEntryDto[]>([]);
  const [nextBeforeId, setNextBeforeId] = useState<number | null>(null);
  const [phase, setPhase] = useState<Phase>('loading');
  const [reloadToken, setReloadToken] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [copyErrorId, setCopyErrorId] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    setPhase('loading');
    setEntries([]);
    setNextBeforeId(null);
    setLoadMoreError(null);
    setCopiedId(null);
    setCopyErrorId(null);

    getLedger({ limit: LEDGER_PAGE_SIZE })
      .then((page) => {
        if (cancelled) return;
        setEntries(page.entries);
        setNextBeforeId(page.next_before_id);
        setPhase('ready');
      })
      .catch(() => {
        if (cancelled) return;
        setPhase('error');
      });

    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  async function loadMore() {
    if (loadingMore || nextBeforeId === null) return;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const page = await getLedger({
        limit: LEDGER_PAGE_SIZE,
        beforeId: nextBeforeId,
      });
      setEntries((current) => [...current, ...page.entries]);
      setNextBeforeId(page.next_before_id);
    } catch {
      setLoadMoreError('Could not load older entries. Please try again.');
    } finally {
      setLoadingMore(false);
    }
  }

  async function handleCopy(entry: LedgerEntryDto) {
    if (!entry.reference) return;
    const copied = await writeClipboard(entry.reference);
    if (copied) {
      setCopiedId(entry.id);
      setCopyErrorId(null);
    } else {
      setCopiedId(null);
      setCopyErrorId(entry.id);
    }
  }

  return (
    <section aria-labelledby="billing-history-heading" className="space-y-4">
      <div>
        <h3 id="billing-history-heading" className="text-sm font-semibold text-ink">
          Billing history
        </h3>
        <p className="mt-1 text-xs leading-relaxed text-ink-soft">
          Purchases and refunds include the Payment ID or Refund ID to quote when you
          contact support. Copy an ID to include it in your message.
        </p>
      </div>

      {phase === 'loading' && (
        <div role="status" aria-label="Loading billing history" className="space-y-2">
          <span className="sr-only">Loading billing history...</span>
          <Skeleton className="h-16 w-full rounded-xl" />
          <Skeleton className="h-16 w-full rounded-xl" />
        </div>
      )}

      {phase === 'error' && (
        <Notice
          title="Could not load billing history"
          onRetry={() => setReloadToken((value) => value + 1)}
        >
          Check your connection and try again.
        </Notice>
      )}

      {phase === 'ready' && entries.length === 0 && (
        <p className="rounded-xl border border-line bg-app px-3.5 py-3 text-xs text-ink-soft">
          No billing activity yet.
        </p>
      )}

      {phase === 'ready' && entries.length > 0 && (
        <>
          <ul aria-label="Billing history" className="space-y-2">
            {entries.map((entry) => {
              const label = referenceLabel(entry.kind);
              const reference = label && entry.reference ? entry.reference : null;
              const copied = copiedId === entry.id;
              const copyFailed = copyErrorId === entry.id;

              return (
                <li
                  key={entry.id}
                  className="rounded-xl border border-line bg-app px-3.5 py-3"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-xs font-medium text-ink">{entry.summary}</p>
                      <time
                        dateTime={entry.created_at}
                        className="mt-0.5 block text-[11px] text-ink-muted"
                      >
                        {formatEntryDate(entry.created_at)}
                      </time>
                    </div>
                    <div className="shrink-0 text-right">
                      <p className="text-xs font-semibold tabular-nums text-ink">
                        {signedCredits(entry.amount_credits)} credits
                      </p>
                      <p className="mt-0.5 text-[11px] tabular-nums text-ink-muted">
                        Balance {entry.balance_after_credits}
                      </p>
                    </div>
                  </div>

                  {reference && label && (
                    <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface-raised px-2.5 py-2">
                      <span className="text-[11px] font-medium text-ink-soft">{label}</span>
                      <code className="min-w-0 break-all font-mono text-[11px] text-ink">
                        {reference}
                      </code>
                      <Button
                        variant="outline"
                        size="sm"
                        className="ml-auto"
                        aria-label={`Copy ${label}`}
                        onClick={() => void handleCopy(entry)}
                      >
                        {copied ? 'Copied' : 'Copy'}
                      </Button>
                      {copied && (
                        <span role="status" className="sr-only">
                          {label} copied to clipboard
                        </span>
                      )}
                      {copyFailed && (
                        <span role="status" className="text-[11px] text-danger">
                          Could not copy; select the ID manually.
                        </span>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>

          {loadMoreError && (
            <p role="status" className="text-[11px] text-danger">
              {loadMoreError}
            </p>
          )}

          {nextBeforeId !== null && (
            <div className="flex justify-center">
              <Button variant="outline" size="sm" onClick={() => void loadMore()} disabled={loadingMore}>
                {loadingMore ? 'Loading...' : 'Load older entries'}
              </Button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
