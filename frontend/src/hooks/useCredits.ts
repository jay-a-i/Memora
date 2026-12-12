import { useCallback, useEffect, useRef, useState } from 'react';
import { getBalance } from '../api/billing';

export interface UseCreditsResult {
  /** Decimal credit string, or null until the first balance request lands. */
  balance: string | null;
  /** Applies the balance reported by a completed chat turn. */
  applyBalance: (balance: string) => void;
  refresh: () => Promise<void>;
}

/**
 * Loads the account balance for the signed-in workspace and keeps it current.
 *
 * ChatPage only mounts for an authenticated user, so mounting is "after login".
 * A failed balance request is deliberately silent: the chat transcript and its
 * own error notices remain the source of truth for whether the API is healthy.
 */
export function useCredits(): UseCreditsResult {
  const [balance, setBalance] = useState<string | null>(null);
  const mounted = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const current = await getBalance();
      if (mounted.current) setBalance(current.balance_credits);
    } catch {
      // Best-effort display; chat requests surface connectivity errors.
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
    };
  }, [refresh]);

  const applyBalance = useCallback((next: string) => {
    setBalance(next);
  }, []);

  return { balance, applyBalance, refresh };
}
