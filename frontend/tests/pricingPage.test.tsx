import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getPacks } from '../src/api/billing';
import { creditExpiryStatement, refundWindowPhrase } from '../src/legal/facts';
import { REFUND_TIMELINE } from '../src/legal/policy';
import { PricingPage } from '../src/pages/PricingPage';

vi.mock('../src/api/billing', () => ({
  getPacks: vi.fn(),
}));

const getPacksMock = vi.mocked(getPacks);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('PricingPage', () => {
  it('lists configured packs in INR with derived per-credit pricing and a refund policy link', async () => {
    getPacksMock.mockResolvedValue({
      enabled: true,
      currency: 'INR',
      packs: [
        { id: 'starter', name: 'Starter', price_paise: 10000, price_display: '₹100', credits: 100 },
        { id: 'pro', name: 'Pro', price_paise: 50000, price_display: '₹500', credits: 600 },
      ],
    });

    render(
      <MemoryRouter>
        <PricingPage />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText('Starter')).toBeTruthy());
    expect(screen.getByText('Pro')).toBeTruthy();
    expect(screen.getByText('₹100')).toBeTruthy();
    expect(screen.getByText('₹500')).toBeTruthy();
    expect(screen.getByText(/Prices are in Indian rupees \(INR\)/)).toBeTruthy();
    expect(screen.getByText('What a credit buys')).toBeTruthy();
    expect(screen.getByText('₹1 / credit')).toBeTruthy();
    expect(screen.getByText('₹0.83 / credit')).toBeTruthy();
    const refundLink = screen.getByRole('link', { name: 'refund policy' });
    expect(refundLink.getAttribute('href')).toBe('/refund-policy');
    expect(screen.getByText('Before you buy')).toBeTruthy();
    const text = (document.body.textContent ?? '').replace(/\s+/g, ' ');
    expect(text).toContain(`within ${refundWindowPhrase()} of purchase`);
    expect(text).toContain(creditExpiryStatement());
    expect(text).toContain(`are ${REFUND_TIMELINE}`);
  });

  it('explains that purchases are unavailable when payments are disabled', async () => {
    getPacksMock.mockResolvedValue({ enabled: false, currency: 'INR', packs: [] });

    render(
      <MemoryRouter>
        <PricingPage />
      </MemoryRouter>,
    );

    await waitFor(() =>
      expect(screen.getByText('Credit purchases are currently unavailable')).toBeTruthy(),
    );
    expect(screen.queryByText(/per credit/)).toBeNull();
  });
});
