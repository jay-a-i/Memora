import type { ButtonHTMLAttributes, ReactNode, Ref } from 'react';

/**
 * Monochrome button.
 *
 * Variants differ by surface and text contrast, never by hue: `solid` is the
 * single primary action and inverts with the theme, `subtle`, `outline` and
 * `ghost` recede into the surface behind them.
 */

type Variant = 'solid' | 'subtle' | 'ghost' | 'outline' | 'danger';
type Size = 'sm' | 'md';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  /** Rendered before the label; decorative, so hidden from assistive tech. */
  icon?: ReactNode;
  /** Forwarded to the underlying <button> (React 19 ref-as-prop). */
  ref?: Ref<HTMLButtonElement>;
}

const VARIANTS: Record<Variant, string> = {
  solid:
    'bg-ink text-app border border-ink hover:opacity-90 active:opacity-80 disabled:bg-surface-hover disabled:border-line disabled:text-ink-muted disabled:opacity-100',
  subtle:
    'bg-surface-raised text-ink border border-line hover:bg-surface-hover active:bg-surface-hover disabled:text-ink-muted disabled:hover:bg-surface-raised',
  outline:
    'bg-transparent text-ink-soft border border-line hover:bg-surface-hover hover:text-ink active:bg-surface-hover disabled:text-ink-muted disabled:hover:bg-transparent',
  ghost:
    'bg-transparent text-ink-soft border border-transparent hover:bg-surface-hover hover:text-ink active:bg-surface-hover disabled:text-ink-muted disabled:hover:bg-transparent',
  danger:
    'bg-danger text-app border border-danger hover:opacity-90 active:opacity-80 disabled:opacity-60',
};

const SIZES: Record<Size, string> = {
  sm: 'h-7 px-2.5 text-xs gap-1.5',
  md: 'h-9 px-3.5 text-sm gap-2',
};

export function Button({
  variant = 'subtle',
  size = 'md',
  icon,
  className = '',
  children,
  type = 'button',
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      className={`inline-flex shrink-0 items-center justify-center rounded-lg font-medium transition-colors duration-150 disabled:cursor-not-allowed ${VARIANTS[variant]} ${SIZES[size]} ${className}`}
      {...rest}
    >
      {icon}
      {children}
    </button>
  );
}
