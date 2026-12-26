# Legal pages audit

This is an engineering audit of the public Privacy Policy and Cancellation and
Refund Policy against the repository as of 2026-12-23. It is an internal
checklist, not legal advice. The public pages themselves never say they are
templates; the READMEs carry that notice.

Status meanings:

- **verified** — the claim follows from code, configuration, or repository
  deployment defaults cited in the row.
- **owner decision** — the claim depends on a policy choice, an operational
  process, or an env value the owner must confirm. Defaults live in
  `frontend/src/legal/policy.ts`, `frontend/src/legal/facts.ts`, or
  `frontend/src/config.ts`.
- **not verifiable** — the repository cannot support or disprove the claim
  (for example third-party retention terms or bank timelines). Every such row is
  repeated in **Needs the owner** below.

## Privacy Policy

| # | Claim in the Privacy Policy | Supporting code / config | Status | Notes |
|---|---|---|---|---|
| P1 | The service is operated by the named operator, described as "a solo individual"; contact name, email, address, optional phone and jurisdiction city come from build env. | `frontend/src/config.ts:41-91`, `frontend/src/legal/facts.ts:18` | owner decision | Confirm the legal identity/entity really is a solo individual, that the env values are accurate, and which statutory grievance details apply. |
| P2 | The service is an AI assistant that answers from uploaded documents and optional web search, and allows credit purchases where payments are enabled. | `backend/agent/_loop.py:31-46,183-221`, `backend/tools/web_search.py:15-41,86-159`, `backend/api/v1/endpoints/payments.py:61-66,83-105` | verified | Web search is only active with a configured Tavily key; payments are gated by `PAYMENTS_ENABLED`. |
| P3 | Account data includes username, email, verification status/timestamps, account timestamps and role (user/admin). | `backend/db/models/user.py:22-34` | verified | |
| P4 | Passwords are stored only as an Argon2id hash. | `backend/api/v1/utils/for_auth_api.py:6-30`, `backend/api/v1/endpoints/auth.py:90-94` | verified | Parameters: time 2, memory 19,456 KiB, parallelism 1, hash 32, salt 16. |
| P5 | Verification and reset tokens are stored hashed and valid for 24 hours / 1 hour. | `backend/api/v1/dependencies/_auth.py:25-26`, `backend/api/v1/utils/for_auth_api.py:44-59`, `backend/db/models/auth_token.py:29-42`, `backend/api/v1/endpoints/auth.py:116,247,397` | verified | Tokens are random 32-byte URL-safe strings stored as SHA-256 hashes. |
| P6 | Used or expired tokens are purged periodically by housekeeping, by default about once an hour, configurable in deployment. | `backend/services/housekeeping.py:17-102`, `backend/core/config.py:225-228`, `backend/server.py:163-164` | verified | Default `AUTH_TOKEN_PURGE_INTERVAL_SECONDS=3600`, batch 1000; interval is configurable. Wording was changed from "deleted hourly". |
| P7 | Login session records store a token hash, creation/expiry times and whether the session was revoked. | `backend/db/models/user.py:37-45`, `backend/api/v1/dependencies/_auth.py:53-73` | verified | |
| P8 | Uploaded files are PDF/TXT/MD/DOCX with filename, file type, processing status and error message. | `backend/db/models/document.py:28-70`, `backend/core/config.py:244` | verified | `ALLOWED_EXTENSIONS` is env-configured; default/repo example matches these four types. Owner should keep the env list aligned. |
| P9 | Document text is extracted, chunked with metadata, and stored with numerical embeddings. | `backend/db/models/document.py:73-87`, `backend/services/ingestion.py:813-829`, `backend/services/embedding.py:167-244` | verified | |
| P10 | A temporary upload copy is deleted after processing; leftovers without an in-progress document are swept after a configured orphan age, default 24 hours. | `backend/core/config.py:239-242`, `backend/services/ingestion.py:173-238,1279-1349`, `backend/api/v1/endpoints/documents.py:407-419`, `backend/app.env.example:196` | verified | Default `UPLOAD_ORPHAN_MAX_AGE_SECONDS=86400`; wording derives from the default rather than promising a fixed hour. |
| P11 | Chat sessions store titles/timestamps; messages store content and sources; agent checkpoints are stored in PostgreSQL. | `backend/db/models/chat.py:26-66`, `backend/agent/checkpointer.py:44-90` | verified | Checkpoints use LangGraph `AsyncPostgresSaver`. |
| P12 | Credit balance and ledger entries include grants, purchases, usage, reversals, refunds and adjustments. | `backend/db/models/credit.py:43-113` | verified | Kind check constraint lists those six kinds. |
| P13 | Usage records include model, input/output tokens, estimated flag, tool charges, total units; document indexing records embedding usage. | `backend/services/metering.py:17-140`, `backend/agent/_loop.py:31-46,103-130`, `backend/services/ingestion.py:582-626,683-712` | verified | Chat usage metadata is settled by the chat endpoint; document settlement is once per document/attempt. |
| P14 | Payment orders store pack, amount paise, INR currency, credits, status, Razorpay order/payment IDs, refunded amount and timestamps; card details are entered in Razorpay Checkout and not sent to or stored by the service. | `backend/db/models/payment.py:1-6,43-97`, `backend/api/v1/endpoints/payments.py:147-206,209-307`, `backend/services/payments/razorpay.py:226-234,236-258`, `frontend/src/components/billing/BuyCreditsModal.tsx:296-305`, `frontend/src/components/billing/razorpayCheckout.ts:4-11` | verified | Payment models explicitly store no raw provider payloads, card data or contact details. |
| P15 | API/container logs may include IP addresses, method/path, status, request IDs, timings, account/document IDs, errors and short hashes instead of email addresses or rejected queries. | `backend/server.py:51-107`, `backend/core/request_context.py:1-78`, `backend/services/email.py:18-21,78-86`, `backend/tools/web_search.py:60-67`, `deploy/docker-compose.prod.yml:14-18`, `deploy/Caddyfile` | verified | "May include" is intentional: access logging comes from the container/proxy configuration; concrete log contents depend on runtime logging level. |
| P16 | Rate-limit counters are held in Redis, keyed by IP, account ID or email hash, and expire with their windows. | `backend/core/_limiter.py:20-42,112-165`, `backend/api/v1/endpoints/auth.py:76,145,230,382,425` | verified | Per-IP, per-user UUID and SHA-256 email keys are used; moving-window limits expire automatically. |
| P17 | Data is used to operate accounts, index documents, answer questions, meter credits, process payments/refunds, send service emails, prevent abuse and enforce the Terms. | `backend/api/v1/endpoints/auth.py:70-145,376-467`, `backend/api/v1/endpoints/chat.py:1011-1039`, `backend/api/v1/endpoints/documents.py:377-419`, `backend/services/payments/fulfilment.py:88-308,423-463`, `backend/services/email.py:54-102` | verified | |
| P18 | Records may be kept to meet legal or accounting obligations applying to the operator. | — | owner decision | No statutory retention schedule is implemented in code. Owner must identify applicable legal/accounting retention duties and keep the wording accurate. |
| P19 | The operator does not use documents or conversations for advertising or to train AI models. | Repository scan: `backend/`, `frontend/` (no advertising/analytics/training code; see P30) | verified | Applies to the operator's own code. Third-party model vendor terms are separate (P21). |
| P20 | OpenRouter requests contain the system prompt, conversation history, retrieved document excerpts and tool results; the app does not add email/account ID; OpenRouter returns the answer and token usage. | `backend/agent/_loop.py:31-46,103-130,183-221`, `backend/agent/prompts.py:1-100`, `backend/agent/state.py` | verified | The LLM node builds system + state messages; tool outputs and retrieved excerpts are part of state. |
| P21 | OpenRouter and underlying model vendors set their own retention, logging and training terms; the operator does not control them; some providers, especially free/promotional tiers, may log or use prompts; terms vary by model/provider. | No vendor contract/terms in repository; backend only calls OpenRouter at `backend/agent/_loop.py:31-46` | not verifiable | Hedged with "may". Owner must check the current OpenRouter/model provider terms and keep this disclosure or add stronger notice if required. |
| P22a | Cohere receives chunk text during indexing and query text during questions; no email/account ID is added; returns vectors. | `backend/services/embedding.py:19-23,123-244`, `backend/services/ingestion.py:584-610` | verified | |
| P22b | Cohere handles data under its own terms and privacy policy. | No Cohere terms in repository | not verifiable | Owner must obtain/check Cohere terms and retention settings. |
| P23a | Tavily receives the agent's search query when a Tavily key is configured and returns titles, URLs and snippets; identifier-like, UUID, long-digit, long-hex and overlong queries are rejected before sending, but ordinary queries can contain personal data. | `backend/tools/web_search.py:40-100,86-159`, `backend/core/config.py` (web search settings) | verified | Rejected-query logs use a 12-char SHA-256 hash (`backend/tools/web_search.py:60-67`). |
| P23b | Tavily handles data under its own terms and privacy policy. | No Tavily terms in repository | not verifiable | Owner must check Tavily's retention and processing terms. |
| P24a | SMTP provider receives recipient address, subject and HTML message with verification/reset token; email failures log only subject, hashed recipient and exception type. | `backend/services/email.py:18-21,54-102` | verified | |
| P24b | The email provider handles data under its own terms and privacy policy. | No SMTP provider terms in repository | not verifiable | Depends on the provider behind `SMTP_HOST`; owner must check it. |
| P25a | Static frontend is hosted on Cloudflare (Workers static assets and DNS), Cloudflare provides DNS, API hostname is DNS-only in the deployment guide, and the static frontend holds no account data. | `frontend/wrangler.jsonc`, `frontend/public/_headers`, `deploy/README.md:176-189` | verified | Local storage holds only theme/layout/active conversation id (P43); account data is API-side. |
| P25b | Cloudflare may handle standard web request data (IP, browser/request headers) under its own terms and policies. | No Cloudflare contract/configuration for retention in repository | not verifiable | "May" hedged; owner must review Cloudflare terms/data settings. |
| P26a | The API, PostgreSQL, Redis, logs, temporary uploads and backups run on an Amazon Web Services (AWS) EC2 server; AWS hosts that infrastructure and stored data. | `deploy/README.md:23-56`, `deploy/docker-compose.prod.yml:86-192`, `deploy/backup.sh`, `deploy/systemd/app-backup.timer` | verified | |
| P26b | AWS may process infrastructure logs under its own terms and policies. | No AWS contract/config for retention in repository | not verifiable | "May" hedged; owner must review AWS terms and actual logging/retention. |
| P27 | Razorpay Checkout loads from Razorpay; backend creates an order with amount, INR, receipt, order/pack notes; checkout is opened with order ID, amount, currency, product/pack name and account email prefill; payment details go to Razorpay; backend receives payment/webhook IDs, status, amount and signatures for verification/refunds/disputes. | `backend/api/v1/endpoints/payments.py:108-206,209-307,310-417`, `backend/services/payments/razorpay.py:48,236-307,376-395`, `backend/services/payments/fulfilment.py:88-308,423-463`, `frontend/src/components/billing/BuyCreditsModal.tsx:296-305`, `frontend/src/components/billing/razorpayCheckout.ts:4-11` | verified | Backend stores only neutral payment fields (P14). |
| P28 | Razorpay may set its own cookies or similar storage when checkout opens, under its own policies, and the operator does not control them. | No Razorpay cookie/client-storage code or terms in repository | not verifiable | Hedged with "may". Owner must check Razorpay Checkout behaviour/terms or remove the sentence if it cannot be supported. |
| P29 | The operator does not sell personal data. | No sale/lead-sharing code or integration in repository | owner decision | Code has no data-sale path; owner must confirm no off-repo practice contradicts this. |
| P30 | The service itself includes no advertising or analytics trackers. | Repository scan: `frontend/package.json` dependencies, `frontend/index.html`, `frontend/src/`, `backend/` | verified | No first-party analytics/ad SDK or cookie was found. Razorpay Checkout is a third-party script loaded only when the Buy credits dialog opens; Cloudflare/AWS infrastructure metrics are separate. |
| P31 | Account data, documents, chunks, embeddings, chat, checkpoints, credit records and payment orders are stored in PostgreSQL on the server; temp uploads/logs are on the server; Redis holds short-lived counters and has no disk persistence in the provided deployment. | `deploy/docker-compose.prod.yml:86-192`, `deploy/README.md` architecture sections, `backend/agent/checkpointer.py:44-90` | verified | Redis command uses `--appendonly no --save ""`; PostgreSQL/Redis expose no host ports. |
| P32 | If `VITE_HOSTING_REGION` is set, the Privacy Policy states "Data is stored on servers in <region>"; if unset, the sentence is omitted. | `frontend/src/config.ts:76,85`, `frontend/src/pages/PrivacyPage.tsx` region conditional, `frontend/README.md` env table | owner decision | Default is `null`. Owner must set the real region (for example `Asia Pacific (Sydney)`) if they want it disclosed, and must not guess. |
| P33 | Data may be processed outside India by the AWS server and AI/embedding/search/email/payment providers; privacy laws there may differ; operator does not control provider locations. | No provider processing-location evidence in repository | not verifiable | Wording is hedged. Owner must confirm actual AWS region and provider processing locations. |
| P34 | Account data is kept while the account is open except backups/logs; deleting a document cascades to chunks; deleting a conversation deletes messages and its agent checkpoint thread. | `backend/api/v1/endpoints/documents.py:382-419`, `backend/api/v1/endpoints/chat.py:1011-1039`, `backend/db/models/document.py:73-86`, `backend/db/models/chat.py:26-66` | verified | |
| P35 | Account deletion is in Settings > Account, requires current password; backend deletes agent checkpoint threads then user; cascades remove profile/sessions/tokens/documents/chats/credits/orders; session cookie clears; frontend clears local active conversation ID. | `backend/api/v1/endpoints/auth.py:425-467`, `backend/db/models/user.py:37-45`, `backend/db/models/document.py:32,77-80`, `backend/db/models/credit.py:43-48,70-77`, `backend/db/models/payment.py:52-56`, `frontend/src/auth/AuthContext.tsx:49-55,178-183`, `frontend/src/components/settings/AccountSettings.tsx` | verified | |
| P36 | Payment event records contain only provider, provider event ID, event type and received/processed timestamps, with no user link. | `backend/db/models/payment.py:139-155` | verified | Composite primary key `(provider, event_id)`; no `user_id` column. |
| P37 | The unsettled-usage log may contain account ID, credit units, reference, usage metadata and timestamp until cleared or replayed. | `backend/api/v1/endpoints/chat.py:81-100`, `backend/core/config.py:167-168`, `deploy/docker-compose.prod.yml:86-121` | verified | JSONL written by `_append_unsettled_log`; mounted under `/data/logs`. |
| P38 | Server/container logs rotate by default up to 5 files of 10 MB per service and may contain account/document IDs including the deletion event. | `deploy/docker-compose.prod.yml:14-18`, `backend/api/v1/endpoints/auth.py:445` | verified | Docker json-file defaults in the provided compose file; wording says "by default". |
| P39 | Rate-limit counters in Redis are not linked to a profile and expire automatically. | `backend/core/_limiter.py:20-42,112-165` | verified | Keys use IP, user UUID or email hash; windows expire. |
| P40a | Deployment defaults run a nightly validated PostgreSQL backup and keep the newest 14 dumps on the server. | `deploy/backup.sh:24-25,46-79`, `deploy/systemd/app-backup.timer`, `deploy/README.md:466-512` | verified | Custom-format `pg_dump`, `pg_restore --list` check, retention `KEEP=14`. |
| P40b | Deleted data may remain in backups about 14 days if nightly rotations run normally; the operator may keep off-server copies until deleted. | `deploy/backup.sh:24-25,70-79`, `deploy/README.md:503-512` | owner decision | Script/timer support this, but whether the timer is enabled and whether off-server copies actually exist is operational. AWS Free plan suspension makes off-server copies important. |
| P41 | Third parties such as Razorpay and the email provider may hold their own copies under their policies; operator may request deletion where supported but does not control them. | No provider retention/deletion API or terms in repository | not verifiable | Owner must check Razorpay/email provider retention and deletion options. |
| P42 | One cookie `memora_session` is HttpOnly, SameSite=Lax, scoped to API domain/path `/`, Secure when enabled (required in production HTTPS); backend stores a hash; cookie up to 30 days; sessions expire after 7 days inactivity with 30-day absolute limit. | `backend/api/v1/dependencies/_auth.py:17-39,53-73,76-114`, `backend/core/config.py:513-539`, `backend/api/v1/utils/for_auth_api.py:44-52` | verified | Cookie `domain=None` (host-only), `path="/"`, `max_age=30 days`; sliding refresh capped at creation + 30 days. |
| P43 | Local storage holds `memora.theme`, `memora.sidebarCollapsed` and `memora.activeSessionId`; theme/sidebar persist until cleared; active session id is cleared on sign-in, sign-out, account deletion or session end. | `frontend/src/utils/preferences.ts:11-42`, `frontend/src/hooks/useSessions.ts:19-33`, `frontend/src/auth/AuthContext.tsx:49-55,80,108,133,162,173,180,206` | verified | |
| P44 | The operator uses no analytics/advertising cookies. | Repository scan: `frontend/src/`, `frontend/index.html`, `frontend/public/_headers`, `backend/` | verified | No first-party analytics cookie exists; Razorpay cookie claim is separate (P28). |
| P45 | Security: Argon2id passwords; hashed session/verification/reset tokens; HttpOnly/SameSite=Lax cookie sent over HTTPS in production; request-origin checks; rate limits; provider keys server-side; PostgreSQL/Redis not internet-exposed in provided deployment. | `backend/api/v1/utils/for_auth_api.py:6-30,44-59`, `backend/api/v1/dependencies/_auth.py:29-39`, `backend/core/security.py:271-330`, `backend/core/_limiter.py:20-42`, `backend/server.py:300-320`, `deploy/docker-compose.prod.yml:180-192`, `backend/core/config.py:505-545` | verified | Production guard refuses `COOKIE_SECURE=false`; DB/Redis publish no ports. |
| P46 | No system is completely secure; the operator cannot guarantee unauthorised access, loss or misuse will never happen. | No technical claim to verify | owner decision | Standard risk disclaimer; owner should have it reviewed with the rest of the Terms/Privacy. |
| P47a | Users can delete their account directly in Settings under Account or request privacy help by email. | `backend/api/v1/endpoints/auth.py:425-467`, `frontend/src/components/settings/AccountSettings.tsx`, `frontend/src/config.ts` support email | verified | Self-service deletion exists; other request handling is manual. |
| P47b | Access/correction/restriction/objection/copy requests are handled manually; there is no self-service export tool; operator may verify identity; some records may be kept where law requires. | No export/admin privacy-request feature in repository; `frontend/src/legal/facts.ts` support contact via env | owner decision | Owner must define the request workflow, response handling and identity check; "where law requires" needs legal confirmation. |
| P47c | Applicable data-protection law may give additional rights and the operator will handle requests in line with applicable law. | — | not verifiable | Legal compliance question; the page no longer cites a specific statute section. Owner needs qualified advice on Indian and other applicable law. |
| P48 | Service is not intended for under-18s; operator does not knowingly collect their data; suspect accounts are reviewed and deleted where appropriate. | `frontend/src/legal/policy.ts:18-21` (`MINIMUM_AGE=18`), `backend/db/models/user.py:22-34` (no age field), signup `backend/api/v1/endpoints/auth.py:70-120` (no age gate) | owner decision | The age limit is contractual only; no age verification is implemented. Owner must decide whether that is adequate or add an age gate and legal review. |
| P49 | Policy may be updated; current version is posted with "Last updated"; material changes may be notified by email or in-app notice where practical; continued use means acceptance; users may stop and delete their account. | `frontend/src/components/legal/LegalLayout.tsx:80-83`, `frontend/src/legal/policy.ts:13-16`; no legal-change notification feature in repository | owner decision | Last-updated display is verified; notification is manual if the owner chooses to do it. Wording was softened from a promise to make reasonable efforts before changes take effect. |
| P50 | Contact/grievance details render from config; operator aims to respond within the configured support target; links to Contact/Terms/Refund. | `frontend/src/legal/policy.ts:34-37`, `frontend/src/config.ts:41-91`, `frontend/src/components/legal/SupportEmail.tsx`, `SiteFooter`/page links | owner decision | `SUPPORT_RESPONSE_TIME` default is "within 3 business days" and is only an aim, not a guarantee. Owner must confirm statutory grievance requirements and actual support capacity. |

## Cancellation and Refund Policy

| # | Claim in the Refund Policy | Supporting code / config | Status | Notes |
|---|---|---|---|---|
| R1 | The service sells one-time credit packs; there is no subscription. | `backend/api/v1/endpoints/payments.py:83-105,108-206`, `backend/db/models/payment.py:30-36,43-97`; no subscription/recurring billing code in repository | verified | Only one-off `PaymentOrder` rows and credit ledger grants exist. |
| R2 | The policy forms part of the Terms; the service is operated by the named operator ("solo individual"). | `frontend/src/pages/RefundPolicyPage.tsx` Terms link, `frontend/src/legal/facts.ts:17`, `frontend/src/config.ts:41-91` | owner decision | Same identity/role confirmation as P1. |
| R3 | Credits are bought from Pricing or the Buy credits dialog when payments are enabled; prices are shown in INR. | `backend/api/v1/endpoints/payments.py:55-58,61-105`, `frontend/src/pages/PricingPage.tsx`, `frontend/src/components/billing/BuyCreditsModal.tsx` | verified | Pack prices/credits come from `settings.CREDIT_PACKS`; currency is enforced as INR. |
| R4 | Payment is handled by Razorpay; backend creates the order; card/payment details are entered in Razorpay and not sent to the service. | `backend/api/v1/endpoints/payments.py:164-170,108-206`, `backend/services/payments/razorpay.py:236-258`, `backend/db/models/payment.py:1-6`, `frontend/src/components/billing/razorpayCheckout.ts:4-11` | verified | |
| R5 | Credits are added only after server confirmation; closing checkout without paying adds none. | `backend/api/v1/endpoints/payments.py:209-307`, `backend/services/payments/fulfilment.py:88-163` | verified | `fulfil_order` verifies amount/currency/provider payment before idempotent `purchase` grant. |
| R6 | If debited but credits are missing after checkout, refresh balance; if still missing contact support with account email and payment ID. | Balance refresh: `frontend/src/hooks/useCredits.ts:19-42`; support email `frontend/src/config.ts:69-88`; Payment ID in ledger JSON `backend/api/v1/endpoints/billing.py:101-116,141-165` and shown in Settings > Billing `frontend/src/components/billing/BillingHistory.tsx` | owner decision | The app now shows the Razorpay Payment ID (purchase) and Refund ID (reversal) in the billing history with a copy button. Owner still needs a monitored support inbox and manual payment lookup process. |
| R7a | A failed payment order is not fulfilled and adds no credits. | `backend/api/v1/endpoints/payments.py:164-191,209-307`, `backend/services/payments/fulfilment.py:311-321,410-421` | verified | Failed/unpaid orders cannot trigger a `purchase` grant; only verified/captured provider payments fulfil. |
| R7b | Any failed-attempt debit is "normally reversed by your bank or Razorpay"; if not, contact support and the operator checks the order. | No bank/Razorpay reversal timing in repository | not verifiable | External provider/bank behaviour; owner should confirm wording with Razorpay or hedge further. Manual order check is an owner process. |
| R8 | Duplicate/incorrect charges: contact support; after checking payment records the operator refunds the duplicate/incorrect charge to the original payment method, and approved refunds remove credits. | Refund webhook reversal: `backend/services/payments/fulfilment.py:214-308,423-463`; no refund-creation API/method in `backend/services/payments/razorpay.py` (manual Razorpay dashboard/API process) | owner decision | Backend only reacts to provider `refund.processed`/dispute webhooks; the operator must actually initiate refunds in Razorpay. Owner must confirm process and that refunds are always honoured. |
| R9 | Users should not send password, full card number, CVV, UPI PIN or OTP; Razorpay payment ID is enough to look up the payment. | Lookup support: `backend/db/models/payment.py:69`, `backend/api/v1/endpoints/billing.py:101-116`, `frontend/src/components/billing/BillingHistory.tsx`, `backend/services/payments/fulfilment.py:336-345` (provider payment lookup); external `pay_` ID format | owner decision | Security instruction is owner policy; technical lookup by provider payment id exists and the ledger exposes the reference for purchase/reversal rows only. `pay_` prefix/confirmation appearance is Razorpay external behaviour (see R15a). |
| R10 | Unused credits from a purchase can be refunded on request within 7 days of purchase (default window). | `frontend/src/legal/policy.ts:23-26` (`UNUSED_CREDIT_REFUND_WINDOW_DAYS=7`); no self-service refund-request endpoint in repository | owner decision | Owner must implement/perform manual refund handling and decide whether 7 days is offered. |
| R11 | Used credits are not refundable; free/promotional credits have no cash value and are not refundable; approved refunds remove corresponding credits. | Usage deduction: `backend/services/credits.py:175-229`; grant kinds: `backend/services/credits.py:31,125-172`; reversal: `backend/services/credits.py:232-303`, `backend/services/payments/fulfilment.py:214-308` | owner decision | Backend has no cash-out or free-credit cash value; refund approval/denial is a manual policy. Reversal supports removing units. |
| R12 | Credits do not expire while the account remains open (default). | `frontend/src/legal/policy.ts:28-32` (`CREDIT_EXPIRY_DAYS=null`); no credit-expiry job in repository | owner decision | Default matches code (no expiry logic). If the owner sets a number, expiry must be implemented in the backend and product first. |
| R13 | Technical fault: operator reviews ledger/usage records and can restore affected credits when the fault is confirmed. | Ledger stores usage and adjustment kinds (`backend/db/models/credit.py:70-113`); no admin adjustment UI/endpoint in repository | owner decision | Restoring requires a manual operator process (script/DB/admin action). Owner must define and test it; no automated restoration exists. |
| R14 | Refund request emails from account address; include account email, Razorpay payment ID, pack/date/amount and description; operator may ask for details and aims to respond within the configured support target. | `frontend/src/config.ts:69-88` (support email), `frontend/src/legal/policy.ts:34-37` (`SUPPORT_RESPONSE_TIME`) | owner decision | Support mailbox/process and response target are operational; default target is "within 3 business days". |
| R15a | The Razorpay payment ID usually starts with `pay_` and is shown in the billing history in the app or in the Razorpay payment confirmation if received. | In-app display: `backend/api/v1/endpoints/billing.py:101-116`, `frontend/src/components/billing/BillingHistory.tsx`, `frontend/src/components/settings/SettingsModal.tsx`; no `pay_` prefix validation or receipt wording in repository; Razorpay returns the `id` in `backend/services/payments/razorpay.py:226-234` | not verifiable | The in-app billing history is verified; the `pay_` prefix and payment confirmation/receipt appearance are external Razorpay behaviour the owner should confirm with Razorpay or keep the "usually" hedge. |
| R16 | Approved refunds are sent to the original payment method through Razorpay; they are "typically within 5 to 10 business days depending on your bank"; exact time depends on Razorpay/bank; operator cannot refund a different card/wallet/account. | `frontend/src/legal/policy.ts:39-43` (`REFUND_TIMELINE` default); webhook handling `backend/services/payments/fulfilment.py:423-463`; no refund initiation API in repository | owner decision | Timeline/provider behaviour is not verifiable from the repo. Owner must confirm Razorpay refund method constraints, whether refunds will be initiated manually, and bank timing; keep "expectation, not a guarantee". |
| R17 | There is no subscription/recurring payment, so nothing to cancel; stop using and delete account in Settings > Account. | `backend/api/v1/endpoints/auth.py:425-467`, `frontend/src/components/settings/AccountSettings.tsx`; no subscription code in repository | verified | |
| R18 | Deleting the account is permanent; remaining credits are deleted with it, cannot be used/transferred/restored, and are not automatically refunded. | `backend/api/v1/endpoints/auth.py:425-467`, `backend/db/models/credit.py:43-48,70-77` (user cascade), no refund-on-delete code in repository | verified | Credit account/ledger cascade on user deletion; no automatic refund path is implemented. |
| R19 | If unused credits are within the refund window, ask for a refund before deleting the account; deletion removes associated payment order records from the live database, so a refund request may not be possible afterwards. | `backend/db/models/payment.py:52-56` (user cascade), `backend/api/v1/endpoints/auth.py:464` | verified | Payment orders are removed with the user; provider-side records may remain (P41). Manual refund feasibility after deletion is limited. |

## Softened or removed wording

- **Token purge timing:** "Used or expired tokens are deleted hourly" was
  replaced with periodic purge wording derived from the configurable default
  (`AUTH_TOKEN_PURGE_INTERVAL_SECONDS=3600`), not a fixed hourly guarantee.
- **Orphan upload timing:** "Leftover temporary files older than 24 hours are
  removed automatically" now says a periodic recovery sweep removes leftovers
  older than the configurable orphan age (default 24 hours, derived from
  `UPLOAD_ORPHAN_MAX_AGE_SECONDS=86400`).
- **Retention while account open:** clarified that account data is kept while
  open "except for copies in backups, logs and records described below".
- **DPDP Act citation:** removed "Digital Personal Data Protection Act, 2023
  and the rules made under it" and the corresponding grievance-law citation;
  replaced with neutral "applicable law" wording that does not assert an
  unverified statute section.
- **Change notification:** "will make reasonable efforts to notify ... before
  it takes effect" softened to "may notify ... by email or an in-app notice
  where practical"; no legal-change notification mechanism exists in code.
  Terms change notice similarly softened from "will ... give notice ... before
  it takes effect" to "may give notice ... where practical".
- **Child account deletion:** "the operator will delete the account and data"
  softened to "will review the account and delete it and its associated data
  where appropriate".
- **Analytics/ad claims:** "No advertising or analytics providers are used"
  changed to "The service itself includes no advertising or analytics
  trackers", and third-party Razorpay/Cloudflare/AWS processes are described
  separately as their own terms/policies.
- **Razorpay cookies:** "Razorpay may set its own cookies" changed to "may set
  its own cookies or similar storage ... under its own policies; the operator
  does not control those technologies" and marked not verifiable.
- **Cloudflare/AWS/Cohere/Tavily/email vendor practices:** statements about
  standard request data, infrastructure logs and provider handling were hedged
  ("may") and marked not verifiable where no vendor terms exist in the repo.
- **Data-subject copy/export:** the promise of a portable copy was qualified:
  there is no self-service export tool, so the operator handles such requests
  manually where applicable.
- **Third-party deletion requests:** "The operator can request deletion where a
  provider supports it" softened to "may request deletion ... but does not
  control those systems".
- **Account deletion/orphan/localStorage accuracy:** added the locally stored
  active conversation ID clearing behaviour and the configurable token/orphan
  facts rather than fixed claims.
- **Cross-border processing:** replaced any implication that processing is
  India-only with a neutral paragraph stating data may be processed outside
  India and that provider locations are not controlled by the operator.
- **AI provider disclosure:** added explicit OpenRouter/model-vendor
  retention, logging and training terms disclosure, including the free or
  promotional tier prompt-logging/use warning and the "do not upload
  uncomfortable content" advice.
- **Shared summary boxes and facts:** added plain-language "In short" boxes to
  Privacy and Terms generated from `frontend/src/legal/policy.ts` / `frontend/src/legal/facts.ts`; aligned
  Privacy/Terms/Refund/Contact/Pricing on shared operator wording, refund
  window, expiry, response time, minimum age, refund timeline and liability
  wording. A source-scanning vitest fails if a page hard-codes a policy
  constant or shared phrase.

## Needs the owner

Every item below is either `not verifiable` in the tables above or an owner
choice/operational fact that cannot be settled from the code. The owner should
review these with the READMEs' reminder that these texts are templates, not
legal advice.

1. **Legal review and compliance:** have a qualified person review the Terms,
   Privacy Policy, Refund Policy and Contact page; confirm Indian and other
   applicable data-protection, consumer, contract and grievance requirements
   without relying on the removed statute citation (P47c, P50, P49).
2. **Operator identity and contact details:** confirm the real operator legal
   name/entity ("a solo individual" may not fit an incorporated entity), support
   email, postal address, optional phone, jurisdiction city and grievance
   contact; set `VITE_OPERATOR_NAME`, `VITE_SUPPORT_EMAIL`,
   `VITE_OPERATOR_ADDRESS`, optional `VITE_OPERATOR_PHONE`,
   `VITE_JURISDICTION_CITY` (P1, P50).
3. **Hosting region and cross-border facts:** set or intentionally leave unset
   `VITE_HOSTING_REGION` (Privacy omits the sentence when blank—do not guess);
   confirm the AWS region where data actually resides and the processing
   locations of OpenRouter/model vendors, Cohere, Tavily, the email provider,
   Cloudflare, AWS and Razorpay; update the hedged cross-border paragraph if a
   stricter disclosure is required (P32, P33, P25b, P26b, P28).
4. **Model vendor retention/training terms:** check the current OpenRouter and
   underlying model provider terms, especially free/promotional tiers that may
   log or use prompts, and confirm whether the Privacy wording and user warning
   are sufficient for the chosen model(s); check Cohere, Tavily, email provider,
   Cloudflare, AWS and Razorpay terms and cookie/storage behaviour
   (P21, P22b, P23b, P24b, P25b, P26b, P28, P41).
5. **Data-sale statement, analytics, and off-repo processing:** confirm the
   operator does not sell personal data and that no analytics/advertising
   tracker or Cloudflare/AWS feature outside the repository is enabled or
   intended (P19, P29, P30, P44).
6. **Privacy request workflow:** decide how access, correction, deletion,
   restriction/objection and copy requests (including identity verification and
   the absence of an export tool) will be handled, what records will be kept
   where law requires, and who monitors the support inbox (P18, P47b, P50).
7. **Children/minimum age:** confirm the 18+ rule and whether contractual wording
   alone is enough; no age gate or age field exists in signup (P48 and
   `MINIMUM_AGE`).
8. **Refund operation and payment-ID wording:** define and test the manual
   refund process via Razorpay (no refund-creation API exists in the backend).
   The app now shows the Payment ID for purchases and Refund ID for reversals
   in Settings > Billing; confirm the "usually starts with `pay_`" /
   confirmation wording with Razorpay, and confirm the duplicate/failed-payment,
   technical-fault credit restoration and "normally reversed by your bank or
   Razorpay" claims (R6–R9, R13–R16).
9. **Decision constants:** review and confirm every `DECISION FOR OWNER`
   default: `LEGAL_LAST_UPDATED='2026-12-23'`, `MINIMUM_AGE=18`,
   `UNUSED_CREDIT_REFUND_WINDOW_DAYS=7`, `CREDIT_EXPIRY_DAYS=null`,
   `SUPPORT_RESPONSE_TIME='within 3 business days'`, `REFUND_TIMELINE='typically
   within 5 to 10 business days depending on your bank'`,
   `LIABILITY_CAP_MONTHS=12`, `LIABILITY_FLOOR_INR=1_000`. Confirm the
   refund window, expiry rule, response time, timeline, liability cap/floor and
   last-updated date are what you intend to offer (R10–R12, R14, R16, Terms
   liability paragraphs).
10. **Backups and retention in practice:** confirm the nightly backup timer is
    enabled on the AWS EC2 host, that backups are copied off the server
    (especially because AWS Free plan credits last at most six months before
    suspension), the 14-dump server retention and off-server copy practice, and
    that log rotation/retention matches the default 5 × 10 MB per service
    wording if the deployment is changed (P37–P41).
11. **Changes notice:** decide whether the operator will actually send email or
    in-app notice of material legal changes (no legal-change notification
    feature exists in code), or rely on posting the updated "Last updated" date
    (P49).
12. **Legal review of limits/disclaimers:** review the liability cap/floor,
    warranty/limitation wording, suspension/termination, governing-law and
    "no system is completely secure" disclaimers with qualified counsel; these
    remain template positions (P46, `LIABILITY_CAP_MONTHS`, `LIABILITY_FLOOR_INR`).
