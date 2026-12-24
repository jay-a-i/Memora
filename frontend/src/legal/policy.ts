/**
 * Policy choices for the public legal pages.
 *
 * These are templates grounded in what the code does, not legal advice. Every
 * choice the operator must make lives here as a named constant so it can be
 * reviewed and changed in one place before launch. Each constant is marked
 * `DECISION FOR OWNER`; the PR description lists every one with its default
 * and rationale.
 */

// DECISION FOR OWNER: Date shown as "Last updated" on every legal page.
// Default: the date these templates were prepared (2026-12-23). Change it
// whenever the wording changes or before launch.
export const LEGAL_LAST_UPDATED = '2026-12-23';

// DECISION FOR OWNER: Minimum age for using the service.
// Default: 18, so the service is limited to adults and the operator does not
// knowingly collect personal data from minors.
export const MINIMUM_AGE = 18;

// DECISION FOR OWNER: City whose courts have jurisdiction under the Terms.
// Default: a clearly marked placeholder, because the repository contains no
// operator address or city and choosing one would invent a fact. Replace
// [SET JURISDICTION_CITY] with the operator's chosen city before launch.
export const JURISDICTION_CITY = '[SET JURISDICTION_CITY]';

// DECISION FOR OWNER: Cloud hosting region shown in the Privacy Policy.
// Default: null, which omits any region statement because the repository has
// no region fact to state. When set (for example 'Asia Pacific (Sydney)'), the
// Privacy Policy states "Data is stored on servers in <region>".
export const HOSTING_REGION: string | null = null;

// DECISION FOR OWNER: Number of days after purchase during which unused
// credits from that purchase can be refunded on request.
// Default: 7 days, matching the task's suggested default.
export const UNUSED_CREDIT_REFUND_WINDOW_DAYS = 7;

// DECISION FOR OWNER: Credit expiry rule. `null` means credits do not expire
// while the account remains open, which matches the current backend (there is
// no expiry logic in the code). Only set a number of days if expiry is also
// implemented in the backend and product.
export const CREDIT_EXPIRY_DAYS: number | null = null;

// DECISION FOR OWNER: Expected support response time shown on the Contact
// page and legal pages. Default: "within 3 business days" — a modest target
// for a solo operator, not a guarantee.
export const SUPPORT_RESPONSE_TIME = 'within 3 business days';

// DECISION FOR OWNER: Expected time for approved refunds to reach the original
// payment method. Default matches the task's suggested wording; it is an
// expectation that depends on the bank/payment provider, not a guarantee.
export const REFUND_TIMELINE =
  'typically within 5 to 10 business days depending on your bank';

// DECISION FOR OWNER: Look-back period for the liability cap in the Terms.
// Default: 12 months of paid credit purchases before the event giving rise to
// the claim. This is a template default for a solo operator and should be
// reviewed by a qualified person.
export const LIABILITY_CAP_MONTHS = 12;

// DECISION FOR OWNER: Minimum liability floor in the Terms, used when the
// user has paid less than this in the look-back period.
// Default: INR 1,000. Review with a qualified person alongside the cap.
export const LIABILITY_FLOOR_INR = 1_000;
