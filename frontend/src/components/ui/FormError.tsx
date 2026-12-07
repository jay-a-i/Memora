import type { ReactNode } from 'react';

/** Inline, non-dismissible error for form-level failures. */
export function FormError({ children }: { children: ReactNode }) {
  return (
    <p
      role="alert"
      className="rounded-lg border border-danger-border bg-danger-surface px-3 py-2 text-xs leading-relaxed text-danger"
    >
      {children}
    </p>
  );
}
