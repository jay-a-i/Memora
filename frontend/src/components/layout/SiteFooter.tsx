import { Link } from 'react-router-dom';

const FOOTER_LINKS = [
  { to: '/terms', label: 'Terms' },
  { to: '/privacy', label: 'Privacy' },
  { to: '/refund-policy', label: 'Refund policy' },
  { to: '/contact', label: 'Contact' },
  { to: '/pricing', label: 'Pricing' },
] as const;

interface SiteFooterProps {
  className?: string;
}

/** Compact public footer with legal, contact and pricing links. */
export function SiteFooter({ className = '' }: SiteFooterProps) {
  return (
    <footer className={`text-[11px] leading-relaxed text-ink-muted ${className}`}>
      <nav
        aria-label="Legal and pricing"
        className="flex flex-wrap items-center justify-center gap-x-3 gap-y-1"
      >
        {FOOTER_LINKS.map((item) => (
          <Link
            key={item.to}
            to={item.to}
            className="underline-offset-2 transition-colors hover:text-ink hover:underline"
          >
            {item.label}
          </Link>
        ))}
      </nav>
    </footer>
  );
}
