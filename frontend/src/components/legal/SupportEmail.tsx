import { operator } from '../../config';

/**
 * Support email from build-time config. When VITE_SUPPORT_EMAIL is missing the
 * clearly marked placeholder is shown, never a mailto link to a placeholder.
 */
export function SupportEmail() {
  if (!operator.hasSupportEmail) {
    return (
      <span className="rounded border border-dashed border-line bg-surface-raised px-1 font-mono text-[12px] text-ink">
        {operator.supportEmail}
      </span>
    );
  }

  return (
    <a href={`mailto:${operator.supportEmail}`}>{operator.supportEmail}</a>
  );
}
