/**
 * Shared facts and derived wording for the public legal pages.
 *
 * Owner choices live in `policy.ts`; this module turns them plus fixed facts
 * mirrored from the backend/deployment into statements the pages interpolate.
 * Keeping every number and shared phrase here means the Privacy, Terms,
 * Refund, Contact and Pricing pages cannot drift apart or quietly hard-code a
 * different value.
 */
import {
  CREDIT_EXPIRY_DAYS,
  LIABILITY_CAP_MONTHS,
  LIABILITY_FLOOR_INR,
  UNUSED_CREDIT_REFUND_WINDOW_DAYS,
} from './policy';

/** Wording shared by every page that names the operator. */
export const OPERATOR_ROLE = 'a solo individual';

/** Where users can find the Razorpay Payment ID to quote to support. */
export const PAYMENT_ID_SOURCE_TEXT =
  'shown in your billing history in the app, or in your Razorpay payment confirmation if you received one';

/* Fixed facts mirrored from backend/deployment code (see docs/legal-audit.md). */
export const EMAIL_VERIFICATION_TOKEN_TTL_HOURS = 24;
export const PASSWORD_RESET_TOKEN_TTL_HOURS = 1;
export const SESSION_INACTIVITY_DAYS = 7;
export const SESSION_ABSOLUTE_MAX_DAYS = 30;
export const AUTH_TOKEN_PURGE_INTERVAL_SECONDS = 3600;
export const UPLOAD_ORPHAN_MAX_AGE_HOURS = 24;
export const LOG_MAX_FILE_MB = 10;
export const LOG_MAX_FILES = 5;
export const BACKUP_RETENTION_DAYS = 14;

/** Third parties that may receive data to run the service. */
export const THIRD_PARTY_PROCESSORS = [
  'OpenRouter and the model vendors it routes to',
  'Cohere',
  'Tavily (when web search is configured)',
  'the email provider',
  'Cloudflare',
  'Amazon Web Services (AWS)',
  'Razorpay (when payments are enabled)',
] as const;

/** Join a list as "a, b and c". */
export function formatList(items: readonly string[]): string {
  if (items.length === 0) return '';
  if (items.length === 1) return items[0] ?? '';
  if (items.length === 2) return `${items[0]} and ${items[1]}`;
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

/** The service providers listed in the Privacy Policy summary. */
export function processorList(): string {
  return formatList(THIRD_PARTY_PROCESSORS);
}

/** Credit expiry rule, derived from CREDIT_EXPIRY_DAYS. */
export function creditExpiryStatement(): string {
  return CREDIT_EXPIRY_DAYS === null
    ? 'Credits do not expire while your account remains open.'
    : `Credits expire ${CREDIT_EXPIRY_DAYS} days after they are added to your balance, unless stated otherwise when they are granted.`;
}

/** Refund window phrase, e.g. "7 days", derived from the owner constant. */
export function refundWindowPhrase(): string {
  return `${UNUSED_CREDIT_REFUND_WINDOW_DAYS} days`;
}

/** Format a duration for prose without hard-coding its unit conversion. */
function scheduleLabel(seconds: number): string {
  if (seconds % 3600 === 0) {
    const hours = seconds / 3600;
    return hours === 1 ? 'about once an hour' : `about every ${hours} hours`;
  }
  const minutes = Math.max(1, Math.round(seconds / 60));
  return `about every ${minutes} minute${minutes === 1 ? '' : 's'}`;
}

/** How used/expired auth tokens are cleared (default sweep interval). */
export function authTokenPurgeStatement(): string {
  return `Used or expired tokens are purged periodically by a housekeeping task (by default ${scheduleLabel(
    AUTH_TOKEN_PURGE_INTERVAL_SECONDS,
  )}; the interval is configurable in the deployment).`;
}

/** How leftover temporary uploads are reaped (default orphan age). */
export function uploadOrphanCleanupStatement(): string {
  return `Leftover temporary files that have no in-progress document are removed by a periodic recovery sweep once they are older than the configured orphan age (by default ${UPLOAD_ORPHAN_MAX_AGE_HOURS} hours).`;
}

/** Liability floor formatted for the Terms, e.g. "INR 1,000". */
export function formatLiabilityFloor(): string {
  return `INR ${LIABILITY_FLOOR_INR.toLocaleString('en-IN')}`;
}

/** The full liability-cap phrase used in the Terms and its summary. */
export function liabilityCapPhrase(): string {
  return `the greater of (a) the total amount you paid the operator for credits in the ${LIABILITY_CAP_MONTHS} months before the event giving rise to the claim, or (b) ${formatLiabilityFloor()}`;
}

/**
 * One-sentence deletion summary shared by the Privacy summary box and the
 * retention section. Detailed exceptions remain in the section below.
 */
export function accountDeletionSummary(): string {
  return 'Deleting your account removes your profile, login sessions, verification and reset tokens, documents and chunks, conversations and agent checkpoints, credit records and payment orders from the live service.';
}
