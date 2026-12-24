import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getLedger } from '../src/api/billing';
import { BillingHistory } from '../src/components/billing/BillingHistory';
import { SettingsModal } from '../src/components/settings/SettingsModal';
import type { LedgerEntryDto, LedgerPageDto } from '../src/types/api';

vi.mock('../src/api/billing', () => ({
  getLedger: vi.fn(),
}));

const getLedgerMock = vi.mocked(getLedger);

const ENTRIES: LedgerEntryDto[] = [
  {
    id: 4,
    kind: 'purchase',
    amount_units: 10_000,
    amount_credits: '10',
    balance_after_units: 10_000,
    balance_after_credits: '10',
    summary: 'Purchased Starter pack',
    reference: 'pay_test_purchase_123',
    created_at: '2026-12-20T10:00:00Z',
  },
  {
    id: 3,
    kind: 'reversal',
    amount_units: -10_000,
    amount_credits: '-10',
    balance_after_units: 0,
    balance_after_credits: '0',
    summary: 'Refund adjustment',
    reference: 'rfnd_test_refund_456',
    created_at: '2026-12-21T10:00:00Z',
  },
  {
    id: 2,
    kind: 'usage',
    amount_units: -2_500,
    amount_credits: '-0.25',
    balance_after_units: 7_500,
    balance_after_credits: '7.5',
    summary: '2 model calls, 1 web search',
    created_at: '2026-12-19T10:00:00Z',
  },
  {
    id: 1,
    kind: 'grant',
    amount_units: 1_000,
    amount_credits: '1',
    balance_after_units: 1_000,
    balance_after_credits: '1',
    summary: 'Welcome credits',
    created_at: '2026-12-18T10:00:00Z',
  },
];

const PAGE: LedgerPageDto = { entries: ENTRIES, next_before_id: null };

beforeEach(() => {
  getLedgerMock.mockReset();
  getLedgerMock.mockResolvedValue(PAGE);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: undefined,
  });
});

describe('BillingHistory', () => {
  it('shows Payment ID and Refund ID only for purchase and reversal rows', async () => {
    render(<BillingHistory />);

    expect(await screen.findByText('Purchased Starter pack')).toBeTruthy();
    expect(getLedgerMock).toHaveBeenCalledWith({ limit: 50 });
    expect(screen.getAllByText('Payment ID')).toHaveLength(1);
    expect(screen.getAllByText('Refund ID')).toHaveLength(1);
    expect(screen.getByText('pay_test_purchase_123')).toBeTruthy();
    expect(screen.getByText('rfnd_test_refund_456')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /^Copy / })).toHaveLength(2);

    const usageRow = screen.getByText('2 model calls, 1 web search').closest('li');
    const grantRow = screen.getByText('Welcome credits').closest('li');
    expect(usageRow).not.toBeNull();
    expect(grantRow).not.toBeNull();
    expect(within(usageRow as HTMLElement).queryByRole('button')).toBeNull();
    expect(within(grantRow as HTMLElement).queryByRole('button')).toBeNull();
    expect(within(usageRow as HTMLElement).queryByText(/Payment ID|Refund ID/)).toBeNull();
    expect(within(grantRow as HTMLElement).queryByText(/Payment ID|Refund ID/)).toBeNull();
  });

  it('copies the payment ID with the copy button', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    render(<BillingHistory />);

    const copyPayment = await screen.findByRole('button', { name: 'Copy Payment ID' });
    fireEvent.click(copyPayment);

    await waitFor(() => expect(writeText).toHaveBeenCalledWith('pay_test_purchase_123'));
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Copy Payment ID' }).textContent,
      ).toBe('Copied'),
    );
    expect(screen.getByText('Payment ID copied to clipboard')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Copy Refund ID' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('rfnd_test_refund_456'));
    expect(
      screen.getByRole('button', { name: 'Copy Refund ID' }).textContent,
    ).toBe('Copied');
  });

  it('loads older entries with the ledger cursor', async () => {
    const older: LedgerEntryDto = {
      id: 0,
      kind: 'usage',
      amount_units: -100,
      amount_credits: '-0.01',
      balance_after_units: 900,
      balance_after_credits: '0.9',
      summary: 'Older usage row',
      created_at: '2026-12-17T10:00:00Z',
    };
    getLedgerMock
      .mockResolvedValueOnce({ entries: [ENTRIES[0]], next_before_id: 4 })
      .mockResolvedValueOnce({ entries: [older], next_before_id: null });

    render(<BillingHistory />);

    fireEvent.click(await screen.findByRole('button', { name: 'Load older entries' }));

    expect(await screen.findByText('Older usage row')).toBeTruthy();
    expect(getLedgerMock).toHaveBeenLastCalledWith({ limit: 50, beforeId: 4 });
    expect(screen.queryByRole('button', { name: 'Load older entries' })).toBeNull();
  });

  it('shows an empty state when there are no entries', async () => {
    getLedgerMock.mockResolvedValue({ entries: [], next_before_id: null });

    render(<BillingHistory />);

    expect(await screen.findByText('No billing activity yet.')).toBeTruthy();
  });
});

describe('SettingsModal billing section', () => {
  it('opens the billing history from the Billing settings tab', async () => {
    render(
      <SettingsModal
        open
        onClose={() => {}}
        theme="dark"
        onThemeChange={() => {}}
      />,
    );

    expect(getLedgerMock).not.toHaveBeenCalled();
    const nav = screen.getByRole('navigation', { name: 'Settings sections' });
    fireEvent.click(within(nav).getByRole('button', { name: 'Billing' }));

    expect(await screen.findByText('Purchased Starter pack')).toBeTruthy();
    expect(getLedgerMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Payment ID')).toBeTruthy();
    expect(screen.getByText('pay_test_purchase_123')).toBeTruthy();
  });
});
