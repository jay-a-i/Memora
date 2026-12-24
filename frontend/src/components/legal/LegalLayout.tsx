import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { operator } from '../../config';
import { usePageMeta } from '../../hooks/usePageMeta';
import { useTheme } from '../../hooks/useTheme';
import { LEGAL_LAST_UPDATED } from '../../legal/policy';
import { SiteFooter } from '../layout/SiteFooter';
import { IconMoon, IconSun } from '../ui/Icon';

export interface LegalTocItem {
  id: string;
  label: string;
}

interface LegalLayoutProps {
  title: string;
  metaDescription: string;
  toc?: readonly LegalTocItem[];
  children: ReactNode;
}

const DATE_FORMATTER = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
});

function formatLegalDate(isoDate: string): string {
  return DATE_FORMATTER.format(new Date(`${isoDate}T00:00:00Z`));
}

/**
 * Shared shell for the public legal and contact pages.
 *
 * Public (no auth), theme-aware, scrollable independently because the document
 * body itself never scrolls. Long pages pass a table of contents.
 */
export function LegalLayout({
  title,
  metaDescription,
  toc,
  children,
}: LegalLayoutProps) {
  const { theme, toggleTheme } = useTheme();
  const nextTheme = theme === 'dark' ? 'light' : 'dark';

  usePageMeta(`${title} — ${operator.productName}`, metaDescription);

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-app">
      <header className="flex shrink-0 items-center justify-between gap-3 px-5 py-4 sm:px-6">
        <Link to="/" className="text-sm font-semibold tracking-tight text-ink">
          {operator.productName}
        </Link>
        <div className="flex items-center gap-1">
          <Link
            to="/"
            className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
          >
            Back to app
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

      <main className="mx-auto w-full max-w-2xl flex-1 px-4 pb-12 pt-8 sm:px-6">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">{title}</h1>
        <p className="mt-2 text-xs text-ink-muted">
          Last updated:{' '}
          <time dateTime={LEGAL_LAST_UPDATED}>{formatLegalDate(LEGAL_LAST_UPDATED)}</time>
        </p>

        {toc && toc.length > 0 && (
          <nav
            aria-label="On this page"
            className="mt-6 rounded-xl border border-line bg-surface px-4 py-3"
          >
            <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
              On this page
            </p>
            <ul className="mt-2 grid gap-x-4 gap-y-1.5 text-xs sm:grid-cols-2">
              {toc.map((item) => (
                <li key={item.id}>
                  <a
                    href={`#${item.id}`}
                    className="text-ink-soft underline-offset-2 hover:text-ink hover:underline"
                  >
                    {item.label}
                  </a>
                </li>
              ))}
            </ul>
          </nav>
        )}

        <article className="mt-8 space-y-8 text-sm leading-relaxed text-ink-soft [&_a]:font-medium [&_a]:text-ink [&_a]:underline [&_a]:underline-offset-2 [&_code]:rounded [&_code]:bg-surface-raised [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[12px] [&_code]:text-ink [&_h3]:pt-1 [&_h3]:text-xs [&_h3]:font-semibold [&_h3]:uppercase [&_h3]:tracking-wide [&_h3]:text-ink [&_li]:pl-0.5 [&_ol]:list-decimal [&_ol]:space-y-1.5 [&_ol]:pl-5 [&_ol]:marker:text-ink-muted [&_strong]:font-medium [&_strong]:text-ink [&_ul]:list-disc [&_ul]:space-y-1.5 [&_ul]:pl-5 [&_ul]:marker:text-ink-muted">
          {children}
        </article>
      </main>

      <div className="mx-auto w-full max-w-2xl px-4 pb-10 sm:px-6">
        <SiteFooter className="border-t border-line pt-4" />
      </div>
    </div>
  );
}

interface LegalSectionProps {
  id: string;
  title: string;
  children: ReactNode;
}

/** A titled section whose heading anchors are generated from `id`. */
export function LegalSection({ id, title, children }: LegalSectionProps) {
  return (
    <section id={id} aria-labelledby={`${id}-heading`} className="scroll-mt-6">
      <h2
        id={`${id}-heading`}
        className="text-base font-semibold tracking-tight text-ink"
      >
        {title}
      </h2>
      <div className="mt-2.5 space-y-3">{children}</div>
    </section>
  );
}

interface LegalSummaryProps {
  children: ReactNode;
}

/**
 * Plain-language summary box shown at the top of a legal page. Its text is
 * built from the same shared constants as the full policy sections so the
 * summary cannot drift from the terms below it.
 */
export function LegalSummary({ children }: LegalSummaryProps) {
  return (
    <aside
      aria-labelledby="legal-summary-heading"
      className="rounded-xl border border-line bg-surface-raised px-4 py-3.5 text-xs leading-relaxed text-ink-soft"
    >
      <h2
        id="legal-summary-heading"
        className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted"
      >
        In short
      </h2>
      <div className="mt-2 space-y-2">{children}</div>
    </aside>
  );
}
