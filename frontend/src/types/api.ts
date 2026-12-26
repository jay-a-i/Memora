/**
 * Types mirroring the backend contract.
 *
 * Sourced from backend/schemas/*.py. Keep these in sync with the Pydantic
 * models rather than loosening them, so a contract change surfaces as a
 * type error instead of a runtime surprise.
 */

/** backend/schemas/auth_schemas.py: UserMetadata */
export interface UserMetadataDto {
  id: string;
  username: string;
  email: string;
  role: 'user' | 'admin';
  email_verified_at: string | null;
}

/**
 * backend/schemas/auth_schemas.py: UserResponse
 *
 * The session token is delivered only in the HttpOnly `memora_session`
 * cookie, so this body contains user metadata and nothing else.
 */
export interface UserResponseDto {
  user_metadata: UserMetadataDto;
}

/** backend/schemas/auth_schemas.py: VerificationResponse */
export interface VerificationResponseDto {
  message: string;
}

/** backend/schemas/chat_schemas.py: MessageRole */
export type MessageRole = 'user' | 'assistant' | 'system' | 'tool';

/**
 * backend/schemas/chat_schemas.py: ChatMessageInputSchema
 *
 * The request body only carries a role and content per message. `turn_id`
 * belongs to the request as a whole, not to each message.
 */
export interface ChatMessageInputDto {
  role: MessageRole;
  content: string;
}

/**
 * backend/schemas/chat_schemas.py: ChatMessageSchema
 *
 * Stored/historical messages additionally carry the turn they belong to, so
 * the client can pair a user turn with its assistant answer. Assistant
 * messages may also carry the sources that were persisted with the answer;
 * older rows have none.
 */
export interface ChatMessageDto {
  role: MessageRole;
  content: string;
  turn_id: string;
  sources?: RetrievalSource[] | null;
}

/** backend/schemas/chat_schemas.py: ChatRequestSchema */
export interface ChatRequestDto {
  session_id: string;
  /** At least one message; the final one must have the user role. */
  messages: ChatMessageInputDto[];
  /**
   * Stable identifier for one logical user turn. Reused verbatim when the
   * same turn is retried or resumed; 1-64 characters.
   */
  turn_id: string;
}

/** backend/schemas/chat_schemas.py: ChatSessionCreateSchema */
export interface ChatSessionCreateDto {
  title?: string | null;
}

/** backend/schemas/chat_schemas.py: ChatSessionUpdateSchema */
export interface ChatSessionUpdateDto {
  title: string;
}

/** backend/schemas/chat_schemas.py: ChatSessionResponseSchema */
export interface ChatSessionDto {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

/** backend/schemas/chat_schemas.py: ChatHistoryResponseSchema */
export interface ChatHistoryDto {
  session_id: string;
  messages: ChatMessageDto[];
  /** Cursor for the next older page; null when there is nothing older. */
  next_before_seq: number | null;
}

/** backend/schemas/document_schemas.py: DocumentStatus */
export type DocumentStatus = 'PROCESSING' | 'COMPLETED' | 'FAILED';

/** backend/schemas/document_schemas.py: DocumentResponse */
export interface DocumentDto {
  id: string;
  filename: string;
  file_type: string;
  status: DocumentStatus;
  error_message: string | null;
  created_at: string;
}

/** backend/schemas/document_schemas.py: DocumentListResponse */
export interface DocumentListDto {
  documents: DocumentDto[];
  total: number;
}

/** backend/schemas/document_schemas.py: DocumentUploadResponse */
export interface DocumentUploadDto {
  document_id: string;
  filename: string;
  status: DocumentStatus;
  message: string;
}

/** backend/schemas/common_schemas.py: HealthCheckResponse */
export interface HealthDto {
  status: 'healthy' | 'unhealthy';
  database: Record<string, string>;
  version: string;
}

/** backend/schemas/billing_schemas.py: BalanceResponse */
export interface BalanceDto {
  balance_units: number;
  /** Decimal string in user-facing credits; never parse this as a float. */
  balance_credits: string;
}

/** backend/schemas/billing_schemas.py: LedgerEntryResponse */
export interface LedgerEntryDto {
  id: number;
  kind: 'grant' | 'purchase' | 'usage' | 'refund' | 'adjustment' | 'reversal';
  amount_units: number;
  amount_credits: string;
  balance_after_units: number;
  balance_after_credits: string;
  summary: string;
  /** Provider payment/refund id, present only for purchase and reversal rows. */
  reference?: string | null;
  created_at: string;
}

/** backend/schemas/billing_schemas.py: LedgerResponse */
export interface LedgerPageDto {
  entries: LedgerEntryDto[];
  next_before_id: number | null;
}

/** backend/schemas/billing_schemas.py: CreditPackResponse */
export interface CreditPackDto {
  id: string;
  name: string;
  price_paise: number;
  price_display: string;
  credits: number;
}

/** backend/schemas/billing_schemas.py: CreditPacksResponse */
export interface CreditPacksDto {
  enabled: boolean;
  currency: string;
  packs: CreditPackDto[];
}

/** backend/schemas/billing_schemas.py: CheckoutRequest */
export interface CheckoutRequestDto {
  pack_id: string;
}

/** backend/schemas/billing_schemas.py: CheckoutResponse */
export interface CheckoutResponseDto {
  order_id: string;
  provider: string;
  provider_order_id: string;
  key_id: string;
  amount_paise: number;
  currency: string;
  pack_name: string;
  prefill_email: string;
}

/** backend/schemas/billing_schemas.py: CheckoutVerifyRequest */
export interface CheckoutVerifyRequestDto {
  order_id: string;
  provider_payment_id: string;
  signature: string;
}

/** backend/schemas/billing_schemas.py: CheckoutVerifyResponse */
export interface CheckoutVerifyResponseDto {
  status: 'paid' | 'pending';
  balance_units: number | null;
  balance_credits: string | null;
}

/**
 * backend/api/v1/endpoints/chat.py: `done.usage`
 *
 * Additive on the final done event. Both values are decimal strings so the
 * browser never performs floating-point arithmetic on stored credit units.
 */
export interface CreditUsageDto {
  credits_charged: string;
  balance: string;
}

/**
 * Events emitted by POST /chat/stream.
 *
 * Produced by chat.py's `_sse()` calls: chunk, tool_start, tool_end, sources,
 * done and error. The stream also terminates with a bare `data: [DONE]`
 * sentinel, handled separately in the SSE parser.
 */
export type StreamEvent =
  | { type: 'chunk'; content: string }
  | {
      type: 'tool_start';
      name: string;
      status: string;
      call_id?: string;
      label?: string;
    }
  | { type: 'tool_end'; name: string; call_id?: string; status?: string }
  | { type: 'done'; session_id: string; usage?: CreditUsageDto }
  | { type: 'error'; message: string }
  | { type: 'sources'; sources: RetrievalSource[] };

/** Internal document retrieval or an external web page. */
export type SourceKind = 'document' | 'web';

/**
 * A retrieval source attached to an assistant answer.
 *
 * Internal sources carry document/chunk identity; web sources carry the real
 * page title and URL. `kind` defaults to `document` for rows written before
 * web sources existed. Only `label` is required so a partial payload still
 * renders; nothing is filled in client-side when a field is absent.
 */
export interface RetrievalSource {
  kind?: SourceKind;
  label: string;
  filename?: string;
  document_id?: string;
  chunk?: number | string;
  score?: number;
  snippet?: string;
  title?: string;
  url?: string;
}
