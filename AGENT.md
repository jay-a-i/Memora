# Credits implementation log

Task: `PROMPT.md` — credits ledger and per-turn token metering, without payments.
Branch: `feat/credits`, based on `main` at `22b8b59`.

## Step 0 — OpenRouter usage spike

Added `backend/scripts/spike_usage.py` and ran one real request with the configured model, `streaming=True` and `stream_usage=True`.

Observed output (API key omitted):

```text
model: nvidia/nemotron-3.5-super-vl:free
usage_metadata: {'input_tokens': 23, 'output_tokens': 32, 'total_tokens': 55, 'input_token_details': {'audio': 0, 'cache_creation': 0, 'cache_read': 0}, 'output_token_details': {'audio': 0, 'reasoning': 27}}
response_metadata: {'finish_reason': 'stopstop', 'normalized_finish_reason': 'stopstop', 'model_name': 'nvidia/nemotron-3.5-super-vl:freenvidia/nemotron-3.5-super-vl:free', 'model_provider': 'openai'}
```

Conclusion: token counts arrive through OpenRouter with streaming enabled. No provider `cost` field is present, so pricing must be computed locally from token counts and configured Decimal prices. Reasoning tokens are included in the reported output count, consistent with the conservative billing rule.

## Step 1 — Schema (`5195af8`)

- `credit_accounts` (one row per user, `BIGINT balance`) and append-only `credit_ledger` (`BIGINT amount`, `balance_after`, unique `(kind, ref)`).
- CHECK constraints: `usage` amount <= 0; `grant`/`purchase`/`refund` >= 0; `adjustment` may have either sign.
- Alembic revision `0003_credits`, mirrored in `db/schema.sql`; a database built from the snapshot is stamped `head`.
- Tests: `test_credit_schema.py`.

## Step 2 — Pricing and ledger services (`10501a2`)

- `services/pricing.py` converts token counts to integer units with `Decimal` throughout and rounds up.
- `services/credits.py` provides `ensure_account`, `get_balance`, `grant`, `settle_usage`, `credits_as_text`.
- Balance changes lock the account row `FOR UPDATE`; `(kind, ref)` plus `ON CONFLICT DO NOTHING` is the idempotency backstop. Settlement clamps at zero and a zero-unit settle writes no row.
- `MODEL_PRICES` is required and validated at Settings construction; the configured `LLM` must have an entry or startup fails.
- Tests: `test_pricing.py`, `test_credits_validation.py`, `test_integration_credits.py`.

## Step 3 — Metering (`323390a`)

- `services/metering.py` (`UsageMeter`) records one `LlmUsage` per model call and flat tool charges, and produces a JSON-safe breakdown.
- `AgentContext.meter` carries the meter; the LLM is called with `stream_usage=True`.
- Before each model call the turn's recorded cost is checked against `MAX_TURN_CREDIT_UNITS`.
- If a stream ends with a call in flight, `finalize_interrupted` charges the prompt size plus streamed text at four characters per token and marks the call `estimated`.
- A successful Tavily search adds one flat `WEB_SEARCH_CREDIT_UNITS` charge.
- Tests: `test_metering.py`, `test_llm_metering.py`.

## Step 4 — Chat gate and settlement (`07a8ef8`, `7ab5633`)

- `services/run_limits.py` (`RunLimiter`) caps simultaneous runs per user in-process.
- `POST /chat/stream` returns `402` below `MIN_CREDIT_UNITS_TO_START` and `429` above `MAX_CONCURRENT_RUNS_PER_USER`. Both checks run before the turn is claimed, so a rejected question stays submittable.
- Settlement runs exactly once in the outermost `finally`, in a fresh `AsyncSessionLocal` through a shielded, strongly referenced task. A replay settles zero and writes no ledger row.
- The final `done` event carries additive `usage` (`credits_charged`, `balance`) as decimal strings.
- Tests: `test_chat_credits.py`, `test_run_limits.py`; existing chat/keep-alive tests updated.

## Step 5 — Billing and admin endpoints (`ab8d870`)

- `GET /billing/balance` and `GET /billing/ledger` (newest-first keyset with `limit`/`before_id`). Responses expose signed units, decimal credit strings and a whitelisted summary; raw `meta` is never returned.
- Billing reads use a hardcoded per-user `60/minute` limit under the `billing` namespace and stay available to unverified accounts.
- `POST /admin/credits/grant` is admin-only, uses `grant(kind='adjustment', ref=idempotency_key)`, and returns `409` if the key already belongs to another user.
- Signup grant applies only on the unverified → verified transition, only when `SIGNUP_GRANT_UNITS > 0`; a billing failure is logged and does not fail verification.
- Tests: `test_billing_endpoints.py`, `test_admin_credits.py`, auth endpoint tests, integration tests.

## Step 6 — Frontend (`92959cd`)

- `src/api/billing.ts` and `src/hooks/useCredits.ts` load `GET /billing/balance` when the authenticated workspace mounts.
- The chat header shows the balance as the backend's decimal string; `done.usage.balance` updates it after every completed turn.
- `402` is treated as a conclusive client rejection: the question returns to the composer, a "Not enough credits" notice is shown, and the balance is refreshed. The message can be sent again after a top-up.
- `src/utils/sse.ts` validates the additive `done.usage` payload and drops a malformed one without losing the `done` event.
- Tests: `sse.test.tsx`, `useChat.test.tsx`, `useCredits.test.tsx`.

## Settings

All are documented in `backend/app.env.example` and `backend/README.md`.

| Setting | Default | Meaning |
| --- | --- | --- |
| `MODEL_PRICES` | required | JSON map of model id to `{"input_per_mtok_usd", "output_per_mtok_usd"}` decimal strings. The configured `LLM` must have an entry. |
| `CREDIT_UNITS_PER_USD` | `1000` | Units per US dollar of provider spend before markup. |
| `CREDIT_UNITS_PER_CREDIT` | `1000` | Units per user-facing credit (display only). |
| `MARKUP` | `1.0` | Decimal multiplier on computed LLM cost. |
| `WEB_SEARCH_CREDIT_UNITS` | `1000` | Flat charge per successful Tavily search. |
| `MAX_TURN_CREDIT_UNITS` | `20000` | Per-turn cap checked before each model call. |
| `MIN_CREDIT_UNITS_TO_START` | `100` | Minimum balance to start a non-replay run; below it `402`. |
| `MAX_CONCURRENT_RUNS_PER_USER` | `2` | In-process per-user run cap; above it `429`. |
| `SIGNUP_GRANT_UNITS` | `0` | Opt-in trial grant on email verification; `0` disables it. |

## Validation

- `pytest -q`: 397 passed, 29 skipped.
- `pytest -m integration -q` against real PostgreSQL 18.4 + pgvector 0.8.2: 28 passed, 1 skipped (exit code 0).
- `alembic upgrade head` on an empty database: reaches `0003_credits (head)`.
- `alembic upgrade 0002_file_type_token_index` then `alembic upgrade head`: reaches `0003_credits (head)`.
- Schema parity is covered by `test_integration_schema_parity.py` (builds one database from `schema.sql`, one through Alembic, compares the credit objects).
- Frontend `npm run typecheck`: exit 0.
- Frontend `npm test`: 61 passed across 7 files.

## Unverified / limitations

- No payment gateway, webhook, checkout or purchase endpoint exists by design. `purchase` is only a permitted ledger kind for future use.
- Provider cost is not reported by OpenRouter, so charges are only as accurate as `MODEL_PRICES`. A stale price silently over- or under-charges; there is no automatic price refresh.
- The interrupted-call estimate (prompt tokens plus four characters per streamed token) is approximate and can differ from the provider's final count.
- Reasoning tokens are charged as output tokens because the provider includes them in `output_tokens`.
- The frontend balance display is best-effort: a failed balance fetch keeps the last known value and does not show an error.
- `MAX_CONCURRENT_RUNS_PER_USER` is in-process state, consistent with the single-worker deployment constraint; it is not shared across replicas.
