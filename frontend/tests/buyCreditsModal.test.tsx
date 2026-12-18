import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createCheckout,
  getBalance,
  getPacks,
  verifyCheckout,
} from '../src/api/billing';
import { ApiError } from '../src/api/client';
import { BuyCreditsModal } from '../src/components/billing/BuyCreditsModal';
import {
  RAZORPAY_CHECKOUT_SCRIPT_URL,
  type RazorpayCheckoutConstructor,
  type RazorpayCheckoutOptions,
} from '../src/components/billing/razorpayCheckout';
import type { CheckoutResponseDto, CreditPackDto, CreditPacksDto } from '../src/types/api';

vi.mock('../src/api/billing', () => ({
  getPacks: vi.fn(),
  getBalance: vi.fn(),
  createCheckout: vi.fn(),
  verifyCheckout: vi.fn(),
}));

const getPacksMock = vi.mocked(getPacks);
const getBalanceMock = vi.mocked(getBalance);
const createCheckoutMock = vi.mocked(createCheckout);
const verifyCheckoutMock = vi.mocked(verifyCheckout);

const PACKS: CreditPackDto[] = [
  { id: 'starter', name: 'Starter', price_paise: 10000, price_display: '₹100', credits: 100 },
  { id: 'pro', name: 'Pro', price_paise: 50000, price_display: '₹500', credits: 600 },
];

const ORDER: CheckoutResponseDto = {
  order_id: '11111111-1111-1111-1111-111111111111',
  provider: 'razorpay',
  provider_order_id: 'order_test_1',
  key_id: 'server-provided-key-id',
  amount_paise: 10000,
  currency: 'INR',
  pack_name: 'Starter',
  prefill_email: 'jdoe@example.com',
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

class MockRazorpay {
  static instances: MockRazorpay[] = [];
  options: RazorpayCheckoutOptions;
  opened = false;

  constructor(options: RazorpayCheckoutOptions) {
    this.options = options;
    MockRazorpay.instances.push(this);
  }

  open() {
    this.opened = true;
  }
}

function checkoutScript(): HTMLScriptElement | null {
  return document.querySelector<HTMLScriptElement>('script[data-memora-razorpay-checkout]');
}

async function finishScriptLoad(): Promise<void> {
  const script = checkoutScript();
  if (!script) throw new Error('Checkout script was not inserted.');
  window.Razorpay = MockRazorpay as unknown as RazorpayCheckoutConstructor;
  await act(async () => {
    script.dispatchEvent(new Event('load'));
    await Promise.resolve();
  });
}

async function renderOpenWithPacks(onCreditsChanged?: () => void | Promise<void>) {
  const utils = render(
    <BuyCreditsModal open onClose={() => {}} onCreditsChanged={onCreditsChanged} />,
  );
  await waitFor(() => expect(checkoutScript()).not.toBeNull());
  await finishScriptLoad();
  await waitFor(() => expect(screen.getByText('Starter')).toBeTruthy());
  return utils;
}

beforeEach(() => {
  MockRazorpay.instances = [];
  getPacksMock.mockReset();
  getBalanceMock.mockReset();
  createCheckoutMock.mockReset();
  verifyCheckoutMock.mockReset();
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  document
    .querySelectorAll('script[data-memora-razorpay-checkout]')
    .forEach((node) => node.remove());
  delete window.Razorpay;
});

describe('BuyCreditsModal', () => {
  it('renders nothing and loads no checkout script when payments are disabled', async () => {
    getPacksMock.mockResolvedValue({ enabled: false, currency: 'INR', packs: [] });

    const { container } = render(<BuyCreditsModal open onClose={() => {}} />);

    await waitFor(() => expect(getPacksMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(container.firstChild).toBeNull();
    expect(checkoutScript()).toBeNull();
  });

  it('loads checkout.js lazily only after the dialog opens', async () => {
    getPacksMock.mockResolvedValue({ enabled: true, currency: 'INR', packs: PACKS });

    const { rerender } = render(<BuyCreditsModal open={false} onClose={() => {}} />);
    expect(checkoutScript()).toBeNull();
    expect(getPacksMock).not.toHaveBeenCalled();

    rerender(<BuyCreditsModal open onClose={() => {}} />);

    await waitFor(() => expect(checkoutScript()).not.toBeNull());
    expect(checkoutScript()?.src).toBe(RAZORPAY_CHECKOUT_SCRIPT_URL);
  });

  it('shows loading and error states for packs and retries', async () => {
    const pending = deferred<CreditPacksDto>();
    getPacksMock.mockReturnValueOnce(pending.promise);

    render(<BuyCreditsModal open onClose={() => {}} />);

    expect(await screen.findByRole('dialog')).toBeTruthy();
    expect(screen.getByText('Loading credit packs...')).toBeTruthy();

    await act(async () => {
      pending.reject(new Error('offline'));
      await Promise.resolve();
    });
    await waitFor(() => expect(screen.getByText('Could not load credit packs')).toBeTruthy());

    getPacksMock.mockResolvedValueOnce({ enabled: true, currency: 'INR', packs: PACKS });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    await waitFor(() => expect(screen.getByText('Starter')).toBeTruthy());
    await waitFor(() => expect(checkoutScript()).not.toBeNull());
  });

  it('shows packs, disables actions in flight, verifies callback values and refreshes credits', async () => {
    getPacksMock.mockResolvedValue({ enabled: true, currency: 'INR', packs: PACKS });
    getBalanceMock.mockResolvedValue({ balance_units: 1000, balance_credits: '0.1' });
    const checkout = deferred<CheckoutResponseDto>();
    createCheckoutMock.mockReturnValueOnce(checkout.promise);
    verifyCheckoutMock.mockResolvedValueOnce({
      status: 'paid',
      balance_units: 60000,
      balance_credits: '6',
    });
    const onCreditsChanged = vi.fn().mockResolvedValue(undefined);

    await renderOpenWithPacks(onCreditsChanged);

    expect(screen.getByText('100 credits')).toBeTruthy();
    expect(screen.getByText('600 credits')).toBeTruthy();
    expect(screen.getByText('₹100')).toBeTruthy();
    expect(screen.getByText('₹500')).toBeTruthy();

    const buyButtons = screen.getAllByRole('button', { name: /^Buy / });
    expect(buyButtons).toHaveLength(2);

    fireEvent.click(screen.getByRole('button', { name: /Buy Starter pack/i }));

    await waitFor(() => expect(createCheckoutMock).toHaveBeenCalledWith('starter'));
    for (const button of screen.getAllByRole('button', { name: /^Buy / })) {
      expect((button as HTMLButtonElement).disabled).toBe(true);
    }

    await act(async () => {
      checkout.resolve(ORDER);
      await Promise.resolve();
    });

    await waitFor(() => expect(MockRazorpay.instances).toHaveLength(1));
    const instance = MockRazorpay.instances[0];
    expect(instance.opened).toBe(true);
    expect(instance.options.key).toBe(ORDER.key_id);
    expect(instance.options.amount).toBe(ORDER.amount_paise);
    expect(instance.options.currency).toBe(ORDER.currency);
    expect(instance.options.order_id).toBe(ORDER.provider_order_id);
    expect(instance.options.prefill?.email).toBe(ORDER.prefill_email);

    await act(async () => {
      instance.options.handler({
        razorpay_payment_id: 'pay_callback_1',
        razorpay_order_id: 'order_callback_ignored',
        razorpay_signature: 'signature_from_callback',
      });
      await Promise.resolve();
    });

    await waitFor(() =>
      expect(verifyCheckoutMock).toHaveBeenCalledWith({
        order_id: ORDER.order_id,
        provider_payment_id: 'pay_callback_1',
        signature: 'signature_from_callback',
      }),
    );
    await waitFor(() => expect(onCreditsChanged).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByText('Payment successful')).toBeTruthy());
    for (const button of screen.getAllByRole('button', { name: /^Buy / })) {
      expect((button as HTMLButtonElement).disabled).toBe(false);
    }
  });

  it('does not credit or refresh on a pending verification until polling sees a server balance increase', async () => {
    getPacksMock.mockResolvedValue({ enabled: true, currency: 'INR', packs: PACKS });
    const polledBalance = deferred<{ balance_units: number; balance_credits: string }>();
    getBalanceMock
      .mockResolvedValueOnce({ balance_units: 1000, balance_credits: '0.1' })
      .mockReturnValueOnce(polledBalance.promise);
    createCheckoutMock.mockResolvedValueOnce(ORDER);
    verifyCheckoutMock.mockResolvedValueOnce({
      status: 'pending',
      balance_units: null,
      balance_credits: null,
    });
    const onCreditsChanged = vi.fn().mockResolvedValue(undefined);

    await renderOpenWithPacks(onCreditsChanged);

    fireEvent.click(screen.getByRole('button', { name: /Buy Starter pack/i }));

    await waitFor(() => expect(MockRazorpay.instances).toHaveLength(1));
    const instance = MockRazorpay.instances[0];

    await act(async () => {
      instance.options.handler({
        razorpay_payment_id: 'pay_pending_1',
        razorpay_signature: 'signature_pending_1',
      });
      await Promise.resolve();
    });

    await waitFor(() =>
      expect(screen.getByText('Payment received, credits are being added.')).toBeTruthy(),
    );
    expect(onCreditsChanged).not.toHaveBeenCalled();

    await act(async () => {
      polledBalance.resolve({ balance_units: 2000, balance_credits: '0.2' });
      await Promise.resolve();
    });

    await waitFor(() => expect(onCreditsChanged).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByText('Payment successful')).toBeTruthy());
    expect(
      screen.queryByText('Payment received, credits are being added.'),
    ).toBeNull();
    expect(getBalanceMock).toHaveBeenCalledTimes(2);
  });

  it('shows a neutral message and allows retry when checkout is dismissed', async () => {
    getPacksMock.mockResolvedValue({ enabled: true, currency: 'INR', packs: PACKS });
    getBalanceMock.mockResolvedValue({ balance_units: 1000, balance_credits: '0.1' });
    createCheckoutMock.mockResolvedValue(ORDER);

    await renderOpenWithPacks();

    fireEvent.click(screen.getByRole('button', { name: /Buy Starter pack/i }));
    await waitFor(() => expect(MockRazorpay.instances).toHaveLength(1));

    act(() => {
      MockRazorpay.instances[0].options.modal?.ondismiss?.();
    });

    await waitFor(() => expect(screen.getByText('Checkout closed')).toBeTruthy());
    expect(verifyCheckoutMock).not.toHaveBeenCalled();
    const retryButton = screen.getByRole('button', { name: /Buy Starter pack/i });
    expect((retryButton as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(retryButton);
    await waitFor(() => expect(MockRazorpay.instances).toHaveLength(2));
    expect(createCheckoutMock).toHaveBeenCalledTimes(2);
  });

  it('shows a neutral message when checkout creation fails and allows retry', async () => {
    getPacksMock.mockResolvedValue({ enabled: true, currency: 'INR', packs: PACKS });
    getBalanceMock.mockResolvedValue({ balance_units: 1000, balance_credits: '0.1' });
    createCheckoutMock.mockRejectedValueOnce(
      new ApiError('Too many open orders. Please try again later.', 429),
    );

    await renderOpenWithPacks();

    fireEvent.click(screen.getByRole('button', { name: /Buy Starter pack/i }));

    await waitFor(() =>
      expect(screen.getByText('Too many open orders. Please try again later.')).toBeTruthy(),
    );
    expect(MockRazorpay.instances).toHaveLength(0);
    const retryButton = screen.getByRole('button', { name: /Buy Starter pack/i });
    expect((retryButton as HTMLButtonElement).disabled).toBe(false);
  });

  it('handles checkout script load failure and allows retrying the load', async () => {
    getPacksMock.mockResolvedValue({ enabled: true, currency: 'INR', packs: PACKS });

    render(<BuyCreditsModal open onClose={() => {}} />);

    await waitFor(() => expect(checkoutScript()).not.toBeNull());
    const firstScript = checkoutScript();
    if (!firstScript) throw new Error('Checkout script was not inserted.');

    await act(async () => {
      firstScript.dispatchEvent(new Event('error'));
      await Promise.resolve();
    });

    await waitFor(() =>
      expect(screen.getByText('Could not load the payment form')).toBeTruthy(),
    );
    expect(checkoutScript()).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    await waitFor(() => {
      const retried = checkoutScript();
      expect(retried).not.toBeNull();
      expect(retried).not.toBe(firstScript);
    });
  });
});
