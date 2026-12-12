import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getBalance } from '../src/api/billing';
import { useCredits } from '../src/hooks/useCredits';

vi.mock('../src/api/billing', () => ({
  getBalance: vi.fn(),
}));

const balanceMock = vi.mocked(getBalance);

beforeEach(() => {
  balanceMock.mockResolvedValue({ balance_units: 1500, balance_credits: '1.5' });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('useCredits', () => {
  it('loads the account balance on mount', async () => {
    const { result } = renderHook(() => useCredits());

    expect(result.current.balance).toBeNull();
    await waitFor(() => expect(result.current.balance).toBe('1.5'));
  });

  it('applies the balance reported by a completed turn', async () => {
    const { result } = renderHook(() => useCredits());
    await waitFor(() => expect(result.current.balance).toBe('1.5'));

    act(() => result.current.applyBalance('0.75'));

    expect(result.current.balance).toBe('0.75');
  });

  it('keeps the last known balance when the fetch fails', async () => {
    balanceMock.mockRejectedValue(new Error('unavailable'));

    const { result } = renderHook(() => useCredits());
    await act(async () => {
      await result.current.refresh();
    });

    expect(result.current.balance).toBeNull();
  });
});
