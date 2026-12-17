import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '../../api/client';
import { createCheckout, getBalance, getPacks, verifyCheckout } from '../../api/billing';
import type { CheckoutResponseDto, CreditPackDto } from '../../types/api';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import { Notice } from '../ui/Notice';
import { Skeleton } from '../ui/Skeleton';
import {
  loadRazorpayCheckout,
  type RazorpayCheckoutConstructor,
  type RazorpayHandlerResponse,
} from './razorpayCheckout';

/** Polling cadence after the server reports the payment as pending. */
export const PENDING_POLL_INTERVAL_MS = 2_000;
/** 14 waits x 2s = ~28s, plus the immediate check: about 30 seconds total. */
export const PENDING_POLL_ATTEMPTS = 15;

type PacksPhase = 'idle' | 'loading' | 'ready' | 'error';
type ScriptPhase = 'idle' | 'loading' | 'ready' | 'error';
type FlowTone = 'success' | 'info' | 'warning' | 'error';

type FlowState =
  | { kind: 'idle' }
  | {
      kind: 'creating' | 'awaiting' | 'verifying' | 'pending';
      packId: string;
    };

interface FlowMessage {
  tone: FlowTone;
  title: string;
  message: string;
}

interface BuyCreditsModalProps {
  open: boolean;
  onClose: () => void;
  /** Re-reads the server balance after a confirmed purchase. */
  onCreditsChanged?: () => void | Promise<void>;
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function actionLabel(flow: FlowState, packId: string): string {
  if (flow.kind === 'idle' || flow.packId !== packId) return 'Buy';
  switch (flow.kind) {
    case 'creating':
      return 'Starting...';
    case 'awaiting':
      return 'Opening...';
    case 'verifying':
      return 'Verifying...';
    case 'pending':
      return 'Confirming...';
  }
}

/**
 * Buy credits dialog.
 *
 * Razorpay Checkout is loaded lazily only while this dialog is open. The
 * client callback is never trusted to grant or display credits: every success
 * is confirmed by the server, and the workspace balance is re-read afterwards.
 * When payments are disabled the component renders nothing at all.
 */
export function BuyCreditsModal({
  open,
  onClose,
  onCreditsChanged,
}: BuyCreditsModalProps) {
  const [packsPhase, setPacksPhase] = useState<PacksPhase>('idle');
  const [enabled, setEnabled] = useState(false);
  const [packs, setPacks] = useState<CreditPackDto[]>([]);
  const [reloadToken, setReloadToken] = useState(0);
  const [scriptPhase, setScriptPhase] = useState<ScriptPhase>('idle');
  const [flow, setFlow] = useState<FlowState>({ kind: 'idle' });
  const [flowMessage, setFlowMessage] = useState<FlowMessage | null>(null);

  const aliveRef = useRef(false);
  const flowIdRef = useRef(0);

  useEffect(() => {
    if (!open) {
      aliveRef.current = false;
      flowIdRef.current += 1;
      return;
    }

    aliveRef.current = true;
    flowIdRef.current += 1;
    let cancelled = false;

    setPacksPhase('loading');
    setEnabled(false);
    setPacks([]);
    setScriptPhase('idle');
    setFlow({ kind: 'idle' });
    setFlowMessage(null);

    getPacks()
      .then((result) => {
        if (cancelled || !aliveRef.current) return;
        setEnabled(result.enabled);
        setPacks(result.enabled ? result.packs : []);
        setPacksPhase('ready');
      })
      .catch(() => {
        if (cancelled || !aliveRef.current) return;
        setPacksPhase('error');
      });

    return () => {
      cancelled = true;
      aliveRef.current = false;
      flowIdRef.current += 1;
    };
  }, [open, reloadToken]);

  const startScriptLoad = useCallback(() => {
    setScriptPhase('loading');
    loadRazorpayCheckout()
      .then(() => {
        if (aliveRef.current) setScriptPhase('ready');
      })
      .catch(() => {
        if (aliveRef.current) setScriptPhase('error');
      });
  }, []);

  useEffect(() => {
    if (!open || packsPhase !== 'ready' || !enabled) return;
    if (scriptPhase !== 'idle') return;
    startScriptLoad();
  }, [open, packsPhase, enabled, scriptPhase, startScriptLoad]);

  async function notifyCreditsChanged(): Promise<void> {
    try {
      await onCreditsChanged?.();
    } catch {
      // The balance refresh is best-effort; the server balance stays canonical.
    }
  }

  async function pollForCredit(
    baselineUnits: number | null,
    flowId: number,
  ): Promise<boolean> {
    for (let attempt = 0; attempt < PENDING_POLL_ATTEMPTS; attempt += 1) {
      if (attempt > 0) {
        await wait(PENDING_POLL_INTERVAL_MS);
        if (!aliveRef.current || flowIdRef.current !== flowId) return false;
      }
      try {
        const balance = await getBalance();
        if (!aliveRef.current || flowIdRef.current !== flowId) return false;
        if (baselineUnits === null || balance.balance_units > baselineUnits) {
          return true;
        }
      } catch {
        // Transient failure: keep polling until the window expires.
      }
    }
    return false;
  }

  async function beginPurchase(pack: CreditPackDto) {
    if (flow.kind !== 'idle') return;

    const flowId = ++flowIdRef.current;
    setFlowMessage(null);
    setFlow({ kind: 'creating', packId: pack.id });

    let Checkout: RazorpayCheckoutConstructor;
    try {
      Checkout = window.Razorpay ?? (await loadRazorpayCheckout());
      if (aliveRef.current && flowIdRef.current === flowId) {
        setScriptPhase('ready');
      }
    } catch {
      if (!aliveRef.current || flowIdRef.current !== flowId) return;
      setScriptPhase('error');
      setFlow({ kind: 'idle' });
      setFlowMessage({
        tone: 'error',
        title: 'Checkout unavailable',
        message:
          "We couldn't load the payment form. Check your connection and try again.",
      });
      return;
    }

    if (!aliveRef.current || flowIdRef.current !== flowId) return;

    // Capture the pre-purchase balance in parallel with order creation. A
    // failure here only weakens the pending poll comparison; it never blocks
    // checkout.
    const baselinePromise = Promise.resolve()
      .then(() => getBalance())
      .then((balance) => balance.balance_units)
      .catch(() => null);

    let order: CheckoutResponseDto;
    try {
      order = await createCheckout(pack.id);
    } catch (cause) {
      if (!aliveRef.current || flowIdRef.current !== flowId) return;
      setFlow({ kind: 'idle' });
      setFlowMessage({
        tone: 'error',
        title: 'Checkout not started',
        message:
          cause instanceof ApiError
            ? cause.message
            : "We couldn't start checkout. Please try again.",
      });
      return;
    }

    const baselineUnits = await baselinePromise;
    if (!aliveRef.current || flowIdRef.current !== flowId) return;

    setFlow({ kind: 'awaiting', packId: pack.id });

    let handled = false;

    function finishWithError(message: string) {
      if (!aliveRef.current || flowIdRef.current !== flowId) return;
      setFlow({ kind: 'idle' });
      setFlowMessage({ tone: 'error', title: 'Payment not confirmed', message });
    }

    async function handleRazorpaySuccess(response: RazorpayHandlerResponse) {
      if (handled) return;
      handled = true;
      if (!aliveRef.current || flowIdRef.current !== flowId) return;
      setFlow({ kind: 'verifying', packId: pack.id });

      let result;
      try {
        result = await verifyCheckout({
          order_id: order.order_id,
          provider_payment_id: response.razorpay_payment_id,
          signature: response.razorpay_signature,
        });
      } catch {
        finishWithError(
          "We couldn't confirm your payment. If you completed a payment, credits will be added once it is confirmed. Please try again.",
        );
        return;
      }

      if (!aliveRef.current || flowIdRef.current !== flowId) return;

      if (result.status === 'paid') {
        await notifyCreditsChanged();
        if (!aliveRef.current || flowIdRef.current !== flowId) return;
        setFlow({ kind: 'idle' });
        setFlowMessage({
          tone: 'success',
          title: 'Payment successful',
          message: 'Your credits have been added. Your balance has been refreshed.',
        });
        return;
      }

      // Pending: the webhook finishes fulfilment. Poll the server balance; the
      // checkout callback alone never adds or displays credits.
      setFlow({ kind: 'pending', packId: pack.id });
      const confirmed = await pollForCredit(baselineUnits, flowId);
      if (!aliveRef.current || flowIdRef.current !== flowId) return;
      await notifyCreditsChanged();
      if (!aliveRef.current || flowIdRef.current !== flowId) return;

      setFlow({ kind: 'idle' });
      if (confirmed) {
        setFlowMessage({
          tone: 'success',
          title: 'Payment successful',
          message: 'Your credits have been added. Your balance has been refreshed.',
        });
      } else {
        setFlowMessage({
          tone: 'info',
          title: 'Payment received',
          message:
            "Payment received, credits are being added. This is taking longer than expected — your balance will update once it is confirmed.",
        });
      }
    }

    try {
      const instance = new Checkout({
        key: order.key_id,
        amount: order.amount_paise,
        currency: order.currency,
        order_id: order.provider_order_id,
        name: 'Memora',
        description: `${order.pack_name} credits`,
        prefill: { email: order.prefill_email },
        handler: (response) => {
          void handleRazorpaySuccess(response);
        },
        modal: {
          ondismiss: () => {
            if (handled) return;
            handled = true;
            if (!aliveRef.current || flowIdRef.current !== flowId) return;
            setFlow({ kind: 'idle' });
            setFlowMessage({
              tone: 'info',
              title: 'Checkout closed',
              message:
                'No payment was confirmed. You can try again whenever you are ready.',
            });
          },
        },
      });
      instance.open();
    } catch {
      if (!aliveRef.current || flowIdRef.current !== flowId) return;
      setFlow({ kind: 'idle' });
      setFlowMessage({
        tone: 'error',
        title: 'Checkout unavailable',
        message: "We couldn't open checkout. Please try again.",
      });
    }
  }

  if (!open) return null;
  if (packsPhase === 'ready' && !enabled) return null;

  const busy = flow.kind !== 'idle';

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Buy credits"
      description="Add credits to your balance. Prices are in INR; credits are applied after payment is confirmed."
    >
      <div className="space-y-4">
        {flow.kind === 'verifying' && (
          <p role="status" aria-live="polite" className="text-xs text-ink-soft">
            Verifying your payment...
          </p>
        )}

        {flow.kind === 'pending' && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-xl border border-line bg-surface-raised px-3.5 py-3"
          >
            <p className="text-xs font-semibold text-ink">Payment pending</p>
            <p className="mt-1 text-xs leading-relaxed text-ink-soft">
              Payment received, credits are being added.
            </p>
          </div>
        )}

        {flowMessage && flowMessage.tone === 'success' && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-xl border border-line bg-surface px-3.5 py-3"
          >
            <p className="text-xs font-semibold text-ink">{flowMessage.title}</p>
            <p className="mt-1 text-xs leading-relaxed text-ink-soft">
              {flowMessage.message}
            </p>
          </div>
        )}

        {flowMessage && flowMessage.tone !== 'success' && (
          <Notice
            tone={flowMessage.tone}
            title={flowMessage.title}
            onDismiss={() => setFlowMessage(null)}
          >
            {flowMessage.message}
          </Notice>
        )}

        {scriptPhase === 'error' && (
          <Notice
            title="Could not load the payment form"
            retryLabel="Try again"
            onRetry={() => setScriptPhase('idle')}
          >
            Check your connection and try again. Checkout was not opened.
          </Notice>
        )}

        {(packsPhase === 'idle' || packsPhase === 'loading') && (
          <div role="status" aria-label="Loading credit packs" className="space-y-2">
            <span className="sr-only">Loading credit packs...</span>
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
          </div>
        )}

        {packsPhase === 'error' && (
          <Notice
            title="Could not load credit packs"
            onRetry={() => setReloadToken((value) => value + 1)}
          >
            Check your connection and try again.
          </Notice>
        )}

        {packsPhase === 'ready' && packs.length === 0 && (
          <p className="text-xs leading-relaxed text-ink-soft">
            No credit packs are available right now.
          </p>
        )}

        {packsPhase === 'ready' && packs.length > 0 && (
          <ul className="space-y-2" aria-label="Credit packs">
            {packs.map((pack) => (
              <li
                key={pack.id}
                className="flex items-center justify-between gap-3 rounded-xl border border-line bg-surface-raised px-3.5 py-3"
              >
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-ink">{pack.name}</p>
                  <p className="text-xs text-ink-soft">{pack.credits} credits</p>
                </div>
                <div className="flex shrink-0 items-center gap-3">
                  <span className="tabular-nums text-sm font-semibold text-ink">
                    {pack.price_display}
                  </span>
                  <Button
                    variant="solid"
                    size="sm"
                    disabled={busy}
                    onClick={() => void beginPurchase(pack)}
                    aria-label={`Buy ${pack.name} pack for ${pack.price_display}`}
                  >
                    {actionLabel(flow, pack.id)}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}

        <p className="text-[11px] leading-relaxed text-ink-muted">
          Payments are processed securely by our payment provider. Credits are
          added to your balance only after the server confirms the payment.
        </p>
      </div>
    </Modal>
  );
}
