/**
 * Billing endpoints.
 *
 * Mirrors backend/api/v1/endpoints/billing.py. The balance is exposed as both
 * stored units and a decimal credit string; the UI displays the string and
 * only uses the units for comparisons.
 */

import { http } from './client';
import type { BalanceDto, LedgerPageDto } from '../types/api';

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
