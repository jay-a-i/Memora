import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { getPacks } from '../api/billing';
import { Notice } from '../components/ui/Notice';
import { Skeleton } from '../components/ui/Skeleton';
import { IconMoon, IconSun } from '../components/ui/Icon';
import { operator } from '../config';
import { usePageMeta } from '../hooks/usePageMeta';
import { useTheme } from '../hooks/useTheme';
import {
  OPERATOR_ROLE,
  creditExpiryStatement,
  refundWindowPhrase,
} from '../legal/facts';
import { REFUND_TIMELINE } from '../legal/policy';
import type { CreditPackDto, CreditPacksDto } from '../types/api';

function formatPaise(paise: number): string {
  const safe = Math.max(0, Math.round(paise));
  const rupees = Math.floor(safe / 100);
  const remainder = safe % 100;
  const grouped = rupees.toLocaleString('en-IN');
  return remainder === 0 ? `₹${grouped}` : `₹${grouped}.${String(remainder).padStart(2, '0')}`;
}

/**
 * Effective price per credit, derived from the server-configured pack price
 * and credit count. Returns null when a pack has no credits to divide by.
 */
export function perCreditDisplay(pack: CreditPackDto): string | null {
  if (pack.credits <= 0) return null;
  return formatPaise(Math.round(pack.price_paise / pack.credits));
}

/**
 * Public pricing page.
 *
 * Reachable without a session so prospective users can see the configured
 * packs. Figures come from GET /billing/packs; no prices or usage amounts are
 * hard-coded here.
 */
export function PricingPage() {
  const { theme, toggleTheme } = useTheme();
  const nextTheme = theme === 'dark' ? 'light' : 'dark';
  usePageMeta(
    `Pricing — ${operator.productName}`,
    `Credit packs and pricing for ${operator.productName}, in Indian rupees.`,
  );
  const [data, setData] = useState<CreditPacksDto | null>(null);
  const [phase, setPhase] = useState<'loading' | 'ready' | 'error'>('loading');
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setPhase('loading');
    getPacks()
      .then((result) => {
        if (cancelled) return;
        setData(result);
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

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-app">
      <header className="flex shrink-0 items-center justify-between px-5 py-4 sm:px-6">
        <Link to="/" className="text-sm font-semibold tracking-tight text-ink">
          {operator.productName}
        </Link>
        <div className="flex items-center gap-1">
          <Link
            to="/login"
            className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
          >
            Sign in
          </Link>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={`Switch to ${nextTheme} theme`}
            className="rounded-lg p-2 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
          >
            {theme === 'dark' ? (
              <IconSun className="h-4 w-4" />
            ) : (
              <IconMoon className="h-4 w-4" />
            )}
          </button>
        </div>
      </header>

      <main className="mx-auto w-full max-w-3xl flex-1 px-4 pb-16 pt-8 sm:px-6">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">Pricing</h1>
        <p className="mt-2 max-w-xl text-sm leading-relaxed text-ink-soft">
          Buy credits to keep using {operator.productName}. Prices are in Indian rupees (INR).
        </p>

        <section aria-labelledby="packs-heading" className="mt-8">
          <h2 id="packs-heading" className="sr-only">
            Credit packs
          </h2>

          {phase === 'loading' && (
            <div className="grid gap-3 sm:grid-cols-2" role="status" aria-label="Loading credit packs">
              <span className="sr-only">Loading credit packs...</span>
              <Skeleton className="h-32 w-full rounded-2xl" />
              <Skeleton className="h-32 w-full rounded-2xl" />
            </div>
          )}

          {phase === 'error' && (
            <Notice
              title="Could not load credit packs"
              onRetry={() => setReloadToken((value) => value + 1)}
            >
              Check your connection and try again.
            </Notice>
          )}

          {phase === 'ready' && data && !data.enabled && (
            <Notice tone="info" title="Credit purchases are currently unavailable">
              Credit packs are not on sale right now. Please check back later.
            </Notice>
          )}

          {phase === 'ready' && data?.enabled && data.packs.length === 0 && (
            <Notice tone="info" title="No credit packs are available right now">
              Please check back later.
            </Notice>
          )}

          {phase === 'ready' && data?.enabled && data.packs.length > 0 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {data.packs.map((pack) => {
                const perCredit = perCreditDisplay(pack);
                return (
                  <article
                    key={pack.id}
                    className="flex flex-col rounded-2xl border border-line bg-surface p-4 shadow-[0_18px_48px_-32px_rgb(0_0_0/0.6)]"
                  >
                    <h3 className="text-sm font-semibold text-ink">{pack.name}</h3>
                    <p className="mt-2 text-xs text-ink-soft">
                      <span className="text-2xl font-semibold tabular-nums text-ink">
                        {pack.credits}
                      </span>{' '}
                      credits
                    </p>
                    <p className="mt-auto pt-4 text-lg font-semibold tabular-nums text-ink">
                      {pack.price_display}
                    </p>
                    {perCredit && (
                      <p className="mt-0.5 text-[11px] tabular-nums text-ink-muted">
                        {perCredit} per credit
                      </p>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <section className="mt-10 rounded-2xl border border-line bg-surface p-5 sm:p-6">
          <h2 className="text-base font-semibold tracking-tight text-ink">
            What a credit buys
          </h2>
          <p className="mt-2 text-sm leading-relaxed text-ink-soft">
            Credits are the unit {operator.productName} uses to meter usage. Chat answers,
            document indexing and web searches draw from your credit balance as
            you use them. The exact number of credits an action uses depends on
            the model and the length of the request, and is applied
            automatically.
          </p>

          {phase === 'ready' && data?.enabled && data.packs.length > 0 && (
            <div className="mt-4 rounded-xl border border-line bg-surface-raised px-3.5 py-3">
              <p className="text-xs font-medium text-ink">
                Effective price per credit, derived from the configured packs:
              </p>
              <ul className="mt-2 space-y-1">
                {data.packs.map((pack) => {
                  const perCredit = perCreditDisplay(pack);
                  return (
                    <li
                      key={pack.id}
                      className="flex flex-wrap items-baseline justify-between gap-x-3 text-xs text-ink-soft"
                    >
                      <span>
                        {pack.name} — {pack.credits} credits for {pack.price_display}
                      </span>
                      {perCredit && (
                        <span className="tabular-nums text-ink">{perCredit} / credit</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          <p className="mt-3 text-[11px] leading-relaxed text-ink-muted">
            Prices are in INR. The figures above are derived from the configured
            pack prices and credit counts; no usage amount is estimated here.
          </p>
        </section>

        <section className="mt-4 rounded-2xl border border-line bg-surface p-5 sm:p-6">
          <h2 className="text-base font-semibold tracking-tight text-ink">Before you buy</h2>
          <p className="mt-2 text-sm leading-relaxed text-ink-soft">
            Credit packs are sold by {operator.name}, {OPERATOR_ROLE}.{' '}
            {creditExpiryStatement()} Unused credits from a purchase may be refunded on
            request within {refundWindowPhrase()} of purchase, as described in the{' '}
            <Link
              to="/refund-policy"
              className="font-medium text-ink underline underline-offset-2"
            >
              Cancellation and Refund Policy
            </Link>
            . Approved refunds are sent to the original payment method and are{' '}
            {REFUND_TIMELINE}.
          </p>
        </section>

        <p className="mt-6 text-xs leading-relaxed text-ink-soft">
          Questions about a purchase? Read our{' '}
          <Link
            to="/refund-policy"
            className="font-medium text-ink underline underline-offset-2"
          >
            refund policy
          </Link>
          .
        </p>
      </main>
    </div>
  );
}
