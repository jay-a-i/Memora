import type { ReactNode } from 'react';
import { operator } from '../../config';
import { useTheme } from '../../hooks/useTheme';
import { SiteFooter } from '../layout/SiteFooter';
import { IconMoon, IconSun } from '../ui/Icon';

interface AuthLayoutProps {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer?: ReactNode;
}

/** Centred card used by the sign-in, sign-up and verification screens. */
export function AuthLayout({ title, subtitle, children, footer }: AuthLayoutProps) {
  const { theme, toggleTheme } = useTheme();
  const nextTheme = theme === 'dark' ? 'light' : 'dark';

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-app">
      <header className="flex shrink-0 items-center justify-between px-5 py-4 sm:px-6">
        <span className="text-sm font-semibold tracking-tight text-ink">
          {operator.productName}
        </span>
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
      </header>

      <main className="flex flex-1 justify-center px-4 py-8">
        <div className="my-auto w-full max-w-sm">
          <h1 className="text-2xl font-semibold tracking-tight text-ink">{title}</h1>
          <p className="mt-2 text-sm leading-relaxed text-ink-soft">{subtitle}</p>

          <div className="mt-6 rounded-2xl border border-line bg-surface p-5 shadow-[0_18px_48px_-32px_rgb(0_0_0/0.6)] sm:p-6">
            {children}
          </div>

          {footer && <div className="mt-5 text-center text-xs text-ink-soft">{footer}</div>}
          <SiteFooter className="mt-6" />
        </div>
      </main>
    </div>
  );
}
