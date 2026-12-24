# Memora — Frontend

A minimal, monochrome workspace for chatting with the Memora knowledge base.

## Stack

React 19 · TypeScript (strict) · Vite 6 · Tailwind CSS 4 · React Router 7

Only two additional runtime dependencies were added beyond the stack above:

- `react-markdown` + `remark-gfm` — assistant answers need real Markdown
  (tables, fenced code, lists). Hand-rolling a parser would be far more code
  and less correct. **No syntax highlighter** is installed, because every
  highlighter introduces colour and this UI is restricted to grey.

## Running

```bash
cd frontend
cp .env.example .env
npm install
npm run dev               # http://localhost:3000
```

The dev server is pinned to **port 3000** because the backend's default
`CORS_ORIGINS` is `["http://localhost:3000"]` (`backend/core/config.py`).
Vite's default 5173 is not on that list and every `/api/v1` request would be
blocked by preflight.

| Script | Purpose |
| --- | --- |
| `npm run dev` | Dev server with HMR |
| `npm run build` | Typecheck, then production build |
| `npm run preview` | Serve the built output |
| `npm run typecheck` | Types only |
| `npm test` | Focused Vitest suite (SSE parser, auth session, chat, credits, document polling) |

## Testing

`npm test` runs the Vitest suite in `tests/`. It uses jsdom to render hooks and
fake timers to exercise schedulers:

- `sse.ts`: frames split across chunk boundaries, CRLF and multi-line `data:`
  fields, comments, unknown event types, malformed JSON, the `[DONE]` sentinel,
  a stream that ends without it, structured error bodies, caller aborts, the
  idle watchdog, and keep-alive comments resetting that watchdog without
  dispatching events.
- `AuthContext`: valid session, `401` clears the session, `503` shows a
  retryable unavailable state, `reportUnauthorized` from any request, and a
  failed refresh that keeps the current user.
- `useChat`: a new turn sends one stable `turn_id`, a stream without `[DONE]`
  becomes an interrupted (resumable) turn, retry reuses the original `turn_id`,
  stop aborts without an error, and an ambiguous failure returns the question
  to the composer.
- `useDocuments`: 2.5-second cadence while a document is `PROCESSING`, stopping
  when quiescent or when the only documents are `FAILED`; 2/4/8/16/30-second
  exponential backoff with jitter after `503`/network failures, capped at 30
  seconds locally; `Retry-After` parsed as integer seconds or an HTTP-date,
  validated, and used as a floor (`max(local backoff, server delay)`, capped at
  60 seconds); no retry after `401`, `422` or other non-retryable `4xx`
  responses; backoff reset after a successful refresh; single-flight manual
  refreshes and upload-triggered refreshes; timers cleaned up on unmount;
  documents preserved when a refresh or delete fails.

## Configuration

| Variable | Required | Purpose |
| --- | --- | --- |
| `VITE_API_BASE_URL` | yes | API root, including the `/api/v1` prefix |
| `VITE_OPERATOR_NAME` | yes for legal pages | Operator's name shown on the public legal and contact pages |
| `VITE_SUPPORT_EMAIL` | yes for legal pages | Support email shown on the public legal and contact pages |
| `VITE_OPERATOR_ADDRESS` | yes for legal pages | Postal address shown on the public legal and contact pages |
| `VITE_OPERATOR_PHONE` | no | Optional phone number; the phone line is omitted when empty |
| `VITE_PRODUCT_NAME` | no | Product name used in page titles and policy text; defaults to `Memora` |
| `VITE_JURISDICTION_CITY` | yes for legal pages | City whose courts have jurisdiction under the Terms; shows `[SET VITE_JURISDICTION_CITY]` when missing |
| `VITE_HOSTING_REGION` | no | Optional hosting region shown in the Privacy Policy (for example `Asia Pacific (Sydney)`); the region sentence is omitted when empty |

`VITE_API_BASE_URL` is required for `npm run build`. The Vite config fails the
build when it is missing, and `src/config.ts` also throws if a production
bundle is somehow created without it, so a deploy cannot silently point at
`http://localhost:8000`. `npm run dev` keeps the localhost fallback for
convenience. Copy `.env.example` to `.env` for local development.

The operator values are also read at build time and baked into the bundle.
Real operator details are never committed to the repository: set them in your
local `.env` for testing and in the deployment build environment (Cloudflare
Workers build variables) for production. When a required operator
value (`VITE_OPERATOR_NAME`, `VITE_SUPPORT_EMAIL`, `VITE_OPERATOR_ADDRESS` or
`VITE_JURISDICTION_CITY`) is missing, the public pages show a clearly marked
placeholder such as `[SET VITE_OPERATOR_NAME]` (never `undefined`) and
`npm run build` prints one consolidated warning naming every missing variable,
but the build still succeeds.

## Public legal and contact pages

Public routes, readable signed in or out and without API calls:

- `/terms` — Terms of Service
- `/privacy` — Privacy Policy
- `/refund-policy` — Cancellation and Refund Policy
- `/contact` — Contact details and what to include for billing questions

They share `LegalLayout` (title, last-updated date, table of contents on the
long pages, link back to the app) and `SiteFooter` (Terms, Privacy, Refund
policy, Contact, Pricing). The footer is also shown on the login, signup,
email-verification, forgot-password and reset-password pages. The routes are
lazy-loaded from `src/App.tsx`; `wrangler.jsonc` sets
`assets.not_found_handling` to `single-page-application` so direct links and
reloads work on Cloudflare Workers static assets.

The texts are templates grounded in what the code does, not legal advice. Every
policy choice the operator must make is a `// DECISION FOR OWNER` constant in
`src/legal/policy.ts` (see the file for the full list and defaults).
Operational facts shared by several pages (operator role wording, token purge and
orphan-upload timing, log rotation, backup retention, third-party processor list
and the statement helpers built from the constants) live in
`src/legal/facts.ts`. Privacy and Terms open with a plain-language "In short"
summary box generated from those same helpers, so the summary cannot drift from
the policy body. `tests/legalFacts.test.ts` fails if a legal page or `/pricing`
hard-codes a number or shared phrase that exists in `policy.ts` or `facts.ts`.

`docs/legal-audit.md` audits the Privacy Policy and Cancellation and Refund
Policy claim by claim against the code, lists wording that was softened or
removed, and ends with a "Needs the owner" checklist for statements that are
policy choices or cannot be verified from the repository (third-party provider
terms, hosting regions, backups, refund operations and so on). Refresh the
audit whenever a policy text or the underlying code changes.

### Preview the pages

```bash
cd frontend
cp .env.example .env    # fill in the operator values for a realistic preview
npm run build
npm run preview
```

Open `/terms`, `/privacy`, `/refund-policy` and `/contact` directly (for
example `http://localhost:4173/terms`), or run `npm run dev` and open them at
`http://localhost:3000/terms` and the other paths. Operator values are embedded
at build time, so rerun `npm run build` after changing them.

### Update the "last updated" date

Edit `LEGAL_LAST_UPDATED` in `src/legal/policy.ts` (ISO `YYYY-MM-DD`). The
formatted date is shown on every legal page. Change it whenever the wording
changes or before launch.

### Owner checklist before applying for a payment gateway review

1. Fill the build-time env values: `VITE_OPERATOR_NAME`, `VITE_SUPPORT_EMAIL`,
   `VITE_OPERATOR_ADDRESS`, `VITE_JURISDICTION_CITY`, and optionally
   `VITE_OPERATOR_PHONE`, `VITE_PRODUCT_NAME` and `VITE_HOSTING_REGION`.
   Do not commit them.
2. Decide every `DECISION FOR OWNER` constant in `src/legal/policy.ts`. Confirm
   the refund window, expiry rule, response time, refund timeline and liability
   cap/floor are what you intend to offer.
3. Work through the "Needs the owner" list at the end of `docs/legal-audit.md`
   (legal review, provider terms and processing locations, refund process,
   backup practice, privacy request workflow and similar items).
4. Read the three policies (Terms, Privacy, Cancellation and Refund) and the
   Contact page against the real product, hosting and payment setup; update any
   statement that no longer matches what the service does.
5. Have the texts reviewed by a qualified person (for example a lawyer) if
   possible. They are templates, not legal advice.
6. Deploy the frontend build with the values set and confirm the build output
   no longer warns about missing operator variables.
7. Open every page logged out in a private/incognito window: `/terms`,
   `/privacy`, `/refund-policy`, `/contact` and `/pricing`, plus the footer
   links on login and signup. Check that no placeholders remain, the contact
   email is a working `mailto:` link, the last-updated date is visible and
   reloading each URL directly works.

Authentication uses the backend's PostgreSQL-backed HttpOnly
`memora_session` cookie. Every request — including the SSE `fetch()` — sends
`credentials: 'include'`; no token or API key is stored in localStorage,
sessionStorage or React state. `AuthProvider` resolves the session with
`GET /auth/me` before the app renders and returns the UI to the sign-in screen
when the backend reports an expired session.

An account whose email is not verified stays signed in but sees an
`EmailVerificationNotice` in the workspace. Chat, session creation and uploads
are refused by the backend with the stable `email_not_verified` code; the
notice offers the existing resend action instead of redirecting, so a missing
mail cannot create a navigation loop. `ApiError` keeps that code alongside the
human-readable message.

## Production deployment (Cloudflare Workers)

The static build is served by a Cloudflare Workers static-assets project at
`https://app.<DOMAIN>` while the API runs on the VM at `https://api.<DOMAIN>`
(same registrable domain, so the session cookie is same-site). `wrangler.jsonc`
configures the Worker (`name` `memora`, `assets.directory` `./dist`,
`assets.not_found_handling` `single-page-application`). Worker build settings:

| Setting | Value |
| --- | --- |
| Root directory | `frontend` |
| Build command | `npm ci && npm run build` |
| Deploy command | `npx wrangler deploy` |
| Build output directory | `dist` |
| Node.js version | `22` (see `frontend/.nvmrc`; also set `NODE_VERSION=22` if your Worker build defaults otherwise) |

### Cloudflare build variables

Set **every** variable below in the Cloudflare dashboard under **Settings >
Variables and Secrets > Build variables** for the Worker (the same values go
in your local `frontend/.env` for development). All of them are read by Vite
**at build time** and baked into the bundle, so **changing any value requires
redeploying** the Worker; editing a variable alone does not update the live
site.

| Variable | Required | Example value | Purpose |
| --- | --- | --- | --- |
| `VITE_API_BASE_URL` | yes | `https://api.example.com/api/v1` | API root, including the `/api/v1` prefix |
| `VITE_OPERATOR_NAME` | yes | `Asha Rao` | Operator's name on the legal and contact pages |
| `VITE_SUPPORT_EMAIL` | yes | `support@example.com` | Support email shown on the legal and contact pages |
| `VITE_OPERATOR_ADDRESS` | yes | `1 Example Road, Example City, India` | Postal address shown on the legal and contact pages |
| `VITE_OPERATOR_PHONE` | no | `+91 98765 43210` | Optional phone number; omit the line when empty |
| `VITE_PRODUCT_NAME` | no | `Memora` | Product name in titles and policy text; defaults to `Memora` |
| `VITE_JURISDICTION_CITY` | yes | `Bengaluru` | City whose courts have jurisdiction under the Terms |
| `VITE_HOSTING_REGION` | no | `Asia Pacific (Mumbai)` | Optional region shown in the Privacy Policy; omitted when empty |

`VITE_API_BASE_URL` is read **at build time** and baked into the bundle:
changing the API domain means changing the variable and redeploying, not
just editing a served config file. The same applies to every variable in the
table above, including the legal/contact values.

The Worker's custom domain `app.<DOMAIN>` is added under the Worker's
**Settings > Domains & Routes** in the Cloudflare dashboard. SPA deep links are handled by
`wrangler.jsonc` (`assets.not_found_handling: "single-page-application"`), and
`public/_headers` sets `X-Content-Type-Options: nosniff`, `Referrer-Policy:
strict-origin-when-cross-origin` and `X-Frame-Options: DENY` on every
response. No Content-Security-Policy is set yet: adding one safely
requires testing the built app in a browser, with `connect-src` naming
the API origin from the build environment. If credit purchases are enabled,
a future CSP must also allow `https://checkout.razorpay.com` for `script-src`
and `frame-src` and `https://api.razorpay.com` for `connect-src` (Razorpay
Checkout is loaded lazily from that origin only when the Buy credits dialog
opens).

Backend settings that make the two-subdomain shape work (all in
`deploy/.env.production`): `FRONTEND_URL=https://app.<DOMAIN>`,
`CORS_ORIGINS=["https://app.<DOMAIN>"]`, `COOKIE_SECURE=true`. The
session cookie itself is `HttpOnly`, `SameSite=Lax` and host-only (no
`Domain` attribute — it belongs to the API subdomain alone); there is no
cookie-domain setting to configure. `backend/tests/test_prod_origins.py`
proves this exact origin/cookie behaviour.

## Backend contract

Everything the app knows about the API lives in `src/api/` and `src/types/api.ts`,
both derived from the backend Pydantic schemas. No component calls `fetch`.

| Route | Notes |
| --- | --- |
| `POST /auth/signup`, `/auth/login`, `/auth/logout`, `/auth/logout-all` | Cookie sessions |
| `GET /auth/me` | Current user, including `email_verified_at` |
| `POST /auth/resend-verification`, `/auth/verify-email` | Email verification |
| `POST /auth/forgot-password`, `/auth/reset-password` | Password reset |
| `DELETE /auth/account` | Password-confirmed account deletion |
| `POST /chat/stream` | SSE over **POST** — see below |
| `POST /chat/sessions` | 201 with the new session |
| `GET /chat/sessions` | Most recently active first |
| `GET /chat/sessions/{id}` | One history page, oldest first; accepts `limit` and `before_seq` and returns `next_before_seq` |
| `PATCH /chat/sessions/{id}` | Rename a conversation |
| `DELETE /chat/sessions/{id}` | 204; messages cascade |
| `POST /documents/upload` | 202; ingestion continues in the background |
| `GET /documents/` | Note the trailing slash |
| `GET /documents/{id}` | Current ingestion status |
| `GET /documents/{id}/chunks` | `chunk_index`, `content`, `metadata` |
| `DELETE /documents/{id}` | 204; chunks cascade |
| `GET /billing/balance` | Integer units plus a decimal credit string |
| `GET /billing/ledger` | Newest-first keyset page; accepts `limit` and `before_id`. Entries include a `reference` only for `purchase` (Payment ID) and `reversal` (Refund ID) rows; `meta` is never returned |
| `POST /admin/credits/grant` | Admin only; body carries the idempotency key |

Four contract details that drove real implementation decisions:

1. **`EventSource` cannot be used.** `POST /chat/stream` is a POST and must
   carry the session cookie, neither of which `EventSource` supports by
   default. The stream is read from a `fetch()` `ReadableStream` with
   `credentials: 'include'` and parsed in `src/utils/sse.ts`.
   The parser aborts and surfaces an `ApiError` after 60 seconds without
   received bytes (`SSE_IDLE_TIMEOUT_MS`), so a dead connection cannot leave a
   turn spinning forever. The backend sends `: keep-alive` comment frames while
   the agent is silent; they reset that timer but never dispatch an event.
   `[DONE]` is the only terminal success marker: a clean EOF without it is
   treated by `useChat` as an interrupted turn that can be resumed with the
   same `turn_id`, not as a completed answer.

2. **The server discards text emitted before a tool boundary.** `chat.py`
   resets `current_parts` on both `tool_start` and `tool_end` and persists only
   the final segment. The client mirrors this, so what is on screen matches
   what is stored and re-read on reload. See the `tool_start`/`tool_end` cases
   in `src/hooks/useChat.ts`.

3. **Sessions are created lazily.** An abandoned empty conversation would
   otherwise litter the sidebar, so the first send creates the session and
   navigates to `/c/{id}`.

4. **Every turn carries a stable `turn_id`.** The ID is generated once per new
   question, sent at the top level of the `/chat/stream` body, and reused when
   the same turn is retried or resumed. Stopping a stream or reloading the page
   leaves the turn recoverable: history messages expose `turn_id`, so a user
   message without a matching assistant answer is shown with a Resume action.
   The frontend never submits a new question while an earlier turn is
   unfinished; the backend rejects that with HTTP 409.

### Document polling and retries

Ingestion is a FastAPI background task, so the client cannot know when it has
finished. `useDocuments` polls `GET /documents/` every **2.5 seconds** while at
least one document is `PROCESSING`, and stops as soon as the list is quiescent.

- **One request in flight.** `refresh()` returns the shared in-flight promise,
  so a poll, a manual retry and an upload-triggered refresh cannot overlap.
  The next poll is a recursive `setTimeout` scheduled after the previous
  response, not a `setInterval`. A mutation forces a new read: after an upload
  or a successful delete, if a list request started earlier, the forced refresh
  waits for it and then fetches the post-mutation list instead of reusing a
  stale snapshot.
- **Failures back off, documents survive.** Network errors, `429` and any
  `5xx` retry after **2, 4, 8, 16, then 30 seconds**, each with ±20% jitter and
  capped at 30 seconds. The last successfully loaded document list is kept on
  screen; an outage never produces a false "No documents yet" state.
- **The server can ask for a longer wait.** `ApiError.retryAfterMs` preserves
  a valid `Retry-After` header, as integer seconds or an HTTP-date. The next
  delay is `max(local backoff, server delay)`; malformed, negative, numeric
  non-integer and past-date values are ignored or treated as zero, and every
  delay is capped at 60 seconds. The backend's database/Redis `503` responses
  send `Retry-After: 5`, so a client no longer retries sooner than requested.
  The backend also sends `Access-Control-Expose-Headers: Retry-After`; without
  that CORS header the browser would hide `Retry-After` from JavaScript even
  though the response contains it.
- **Auth expiry is different from an outage.** A `401` stops automatic polling
  and is handed to `AuthProvider`, which returns the user to sign-in. A `503`
  or network error keeps the session and shows "Documents are temporarily
  unavailable" with an explanation and a manual **Try again** action.
- **Non-retryable client errors stop the timer.** `401`, `422`, `404` and other
  permanent failures are not retried automatically; `FAILED` documents are a
  terminal status, not a reason to keep polling. The failure message and status
  badge are shown, and existing upload/delete controls remain available.
- **Retry is always available** for non-auth errors. A manual retry shares the
  single-flight request and leaves the loaded list untouched.

Route components are loaded with `React.lazy` and a shared `Suspense` fallback.
The chat workspace is a separate chunk from the public auth pages, and both
`/` and `/c/:id` reference the same lazy component so a conversation stays
mounted when the session id changes. This resolved Vite's >500 kB chunk
warning without raising the warning limit.

### History pagination

`getSessionHistory()` accepts `limit` and `before_seq`. The first page stores
`next_before_seq`; "Load older messages" requests that cursor, prepends the
result without duplicates, and `MessageList` compensates for the added height
so the reader's position does not jump.

### Citations

`Sources.tsx` renders a compact `Sources · N documents` line attached to the
bottom of the assistant answer. Expanding it shows grouped document excerpts
and external web pages. Internal chunks are grouped by document so one file
does not appear as several unrelated sources; web sources use their real title
and URL and open safely in a new tab. Snippets are plain text, long snippets
can be expanded, and retrieval scores are not shown by default. Events are
accumulated and deduplicated per turn, then persisted by the backend with the
assistant message, so citations also survive a reload.

## Layout

```
src/
  api/         transport + one module per resource (client, auth, chat, documents)
  auth/        AuthProvider and the useAuth hook
  components/
    ui/        Button, Icon, Modal, Notice, Skeleton, TextField, ErrorBoundary
    chat/      MessageList, MessageItem, MessageComposer, ToolActivity, Sources
    auth/      AuthLayout
    billing/   BuyCreditsModal, BillingHistory, razorpayCheckout
    settings/  SettingsModal, ThemeSettings, AccountSettings
  sidebar/     Sidebar, ProfileMenu, SessionList, SessionItem
  documents/   UploadDocument, DocumentItem, DocumentStatusBadge
  hooks/       useChat, useSessions, useDocuments, useTheme
  types/       mirrors of the backend schemas
  pages/       ChatPage, LoginPage, SignupPage, VerifyEmailPage
  utils/       sse.ts, preferences.ts
  config.ts    API base URL and shared limits
tests/         focused useDocuments polling tests (Vitest + jsdom)
```

State is React state and hooks only — no Redux or global store. The backend
stays the source of truth for auth, chat, sessions and documents; localStorage
holds only the last active session id, the selected theme and the sidebar
collapse preference.

## Design system

A neutral grey palette. Surfaces, borders and text are the same grey at
different lightness or opacity, with one reserved red token used only for
destructive account actions. Document states are separated by icon, border
weight, letter-spacing and opacity rather than colour:

- **PROCESSING** — spinner icon, muted text
- **COMPLETED** — check icon, muted text
- **FAILED** — warning icon, heavier border, heavier text, error detail shown

There are no emojis in the interface. Icons are inline SVG drawn with
`currentColor`, so they inherit the text colour by construction.

## Auth and UI behavior

Auth uses the backend's PostgreSQL-backed **HttpOnly `memora_session`** cookie; no token is sent in JSON. The `AuthProvider` distinguishes between service‑unavailable errors (5xx, network) and expired sessions (401). Unavailability shows a clear retry screen without clearing the session cookie, while expired sessions return to the sign‑in screen.

Password reset flow is available via public `/forgot-password` and `/reset-password` pages. The reset token is stripped from the URL once used so it never appears in the browser’s address bar.

**Sources:** The compact source section appears as soon as the first source arrives, even during streaming. Expanding it shows grouped document excerpts and clickable web pages. Snippets are rendered as plain text; long snippets can be expanded or collapsed. The expanded state is preserved while more sources arrive.

**Tool activity:** While a tool runs, a single understated status line sits directly above the answer. Once the turn ends it collapses to a small clickable summary such as “Searched your documents” or “Used 2 tools”. Expanding it shows a compact list of what happened. Repeated calls to the same tool remain distinct, and activity is attached to the assistant message that produced it.

**Conversation menu:** Each sidebar conversation has an always-visible ellipsis menu with Rename and Delete. Rename edits the title inline in the row; Save and Cancel are explicit, Escape cancels, and the menu supports keyboard navigation, outside-click dismissal and touch screens. The global chat header no longer contains rename controls.

**Security settings:** The backend enforces an allow‑list of `Origin` values and falls back to the `Sec‑Fetch‑Site` header. `cross-site` and `same-site` are rejected; a request with neither header is treated as a non‑browser client. Cookie security (`COOKIE_SECURE`) and proxy trust (`FORWARDED_ALLOW_IPS`) are configured via environment variables.

**Rate limiting:** Redis outages produce a controlled 503 with a `Retry-After: 5` header; the limiter never fails open.

**Credits:** The chat header shows the account balance as the backend's decimal credit string; the UI never parses it as a float. At the default backend scale one stored unit is $0.000001 (`CREDIT_UNITS_PER_USD=1_000_000`), and one displayed credit is 10,000 units, or $0.01 at `MARKUP=1`. `useCredits` loads the balance with `GET /billing/balance` when the authenticated workspace mounts and the final `done` event of a turn updates it from `usage.balance`. A `402` from `POST /chat/stream` is shown as a "Not enough credits" notice, the question is returned to the composer, and the balance is refreshed. The 402 payload also carries `available_units` (balance minus what concurrent runs have reserved); the client reads 402 by status, so the field is currently informational only. Because the backend checks credits before claiming the turn, the same question can be sent again after a top-up; a free replay of a completed turn succeeds even at zero balance. Settings > Billing shows the ledger from `GET /billing/ledger`; purchase rows label the provider payment id as "Payment ID" and reversal rows label the refund id as "Refund ID", each with a copy button for support or refund requests.

A reply stopped by `MAX_OUTPUT_TOKENS_PER_CALL` ends with the backend's `[Response cut off at the configured length limit.]` text. It arrives as an ordinary `chunk` and is rendered with the answer; the frontend needs no special handling.

## Recent changes

- Auth contract moved to cookie‑only sessions; TokenResponse removed from schemas.
- Added /forgot-password and /reset-password routes with secure token handling.
- Sources are compact, grouped, and support both internal documents and external web pages.
- Tool activity is a compact status line while running and a collapsible summary afterwards.
- Conversation rename moved from the global header into the sidebar ellipsis menu.
- Auth context distinguishes `unavailable` from `unauthenticated`; `refreshUser()` keeps a valid session on network/5xx failures.
- Origin allow‑list middleware with `Sec‑Fetch‑Site` fallback and contradictory cross-site rejection.
- Redis outage yields 503 via `StorageError`/`RedisError`; `FORWARDED_ALLOW_IPS` set to loopback.
- Session locks use a reference‑counted registry with cancellation-safe `async with`.
- All public credentials in test files replaced with placeholders.
- Type safety: `frontend/src/types/api.ts` mirrors the backend source contract.
- Document polling is single-flight, uses 2.5s cadence while processing and bounded jittered backoff on temporary failures; 401 and 503 are handled differently.
- Polling honours a validated server `Retry-After` as a floor on local backoff and stops retrying non-retryable `4xx` responses.
- Ingestion now uses database leases, heartbeats and attempt fencing; stale `PROCESSING` documents are recovered after a restart without duplicate chunks or resurrecting deleted rows.
- Routes are lazy-loaded, splitting the chat workspace from the public pages and removing the single >500 kB bundle warning.
- The chat header shows the credit balance from `GET /billing/balance` and updates it from `done.usage`; a `402` keeps the question editable and explains that credits are required.
