/**
 * Billing endpoints.
 *
 * Mirrors backend/api/v1/endpoints/billing.py. The balance is exposed as both
 * stored units and a decimal credit string; the UI displays the string and
 * only uses the units for comparisons.
 */

import { http } from './client';
import type {
  BalanceDto,
  CheckoutResponseDto,
  CheckoutVerifyRequestDto,
  CheckoutVerifyResponseDto,
  CreditPacksDto,
  LedgerPageDto,
} from '../types/api';

/** GET /billing/balance -> the current account balance. */
export function getBalance(): Promise<BalanceDto> {
  return http.get<BalanceDto>('/billing/balance');
}

/** GET /billing/ledger -> newest-first keyset page of ledger entries. */
export function getLedger(options: {
  limit?: number;
  beforeId?: number;
} = {}): Promise<LedgerPageDto> {
  return http.get<LedgerPageDto>('/billing/ledger', {
    limit: options.limit,
    before_id: options.beforeId,
  });
}

/** GET /billing/packs -> configured packs. Public; returns enabled:false when disabled. */
export function getPacks(): Promise<CreditPacksDto> {
  return http.get<CreditPacksDto>('/billing/packs');
}

/** POST /billing/checkout -> create a local order and a provider order for a pack. */
export function createCheckout(packId: string): Promise<CheckoutResponseDto> {
  return http.post<CheckoutResponseDto>('/billing/checkout', { pack_id: packId });
}

/** POST /billing/checkout/verify -> ask the server to verify a checkout result. */
export function verifyCheckout(
  payload: CheckoutVerifyRequestDto,
): Promise<CheckoutVerifyResponseDto> {
  return http.post<CheckoutVerifyResponseDto>('/billing/checkout/verify', payload);
}
