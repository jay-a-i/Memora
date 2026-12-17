/**
 * Lazy loader and minimal type surface for Razorpay Checkout.
 *
 * The checkout script is third-party code loaded from Razorpay's CDN. It is
 * only requested when the Buy credits dialog opens, never on page load, and a
 * failed load removes the script tag so a retry can request a fresh copy.
 */

export const RAZORPAY_CHECKOUT_SCRIPT_URL = 'https://checkout.razorpay.com/v1/checkout.js';

const SCRIPT_ATTRIBUTE = 'data-memora-razorpay-checkout';

export interface RazorpayHandlerResponse {
  razorpay_payment_id: string;
  razorpay_order_id?: string;
  razorpay_signature: string;
}

export interface RazorpayCheckoutOptions {
  key: string;
  amount: number;
  currency: string;
  order_id: string;
  name?: string;
  description?: string;
  prefill?: { email?: string };
  handler: (response: RazorpayHandlerResponse) => void;
  modal?: { ondismiss?: () => void };
}

export interface RazorpayCheckoutInstance {
  open: () => void;
}

export type RazorpayCheckoutConstructor = new (
  options: RazorpayCheckoutOptions,
) => RazorpayCheckoutInstance;

declare global {
  interface Window {
    Razorpay?: RazorpayCheckoutConstructor;
  }
}

export function loadRazorpayCheckout(): Promise<RazorpayCheckoutConstructor> {
  if (typeof window === 'undefined') {
    return Promise.reject(new Error('Razorpay Checkout requires a browser.'));
  }
  if (window.Razorpay) return Promise.resolve(window.Razorpay);

  return new Promise((resolve, reject) => {
    let script = document.querySelector<HTMLScriptElement>(`script[${SCRIPT_ATTRIBUTE}]`);
    if (script?.dataset.loaded === 'true') {
      // A previous tag loaded without defining the global; replace it.
      script.remove();
      script = null;
    }
    if (!script) {
      script = document.createElement('script');
      script.src = RAZORPAY_CHECKOUT_SCRIPT_URL;
      script.async = true;
      script.setAttribute(SCRIPT_ATTRIBUTE, 'true');
      document.head.appendChild(script);
    }

    const element = script;

    const cleanup = () => {
      element.removeEventListener('load', handleLoad);
      element.removeEventListener('error', handleError);
    };

    function handleLoad() {
      cleanup();
      if (window.Razorpay) {
        element.dataset.loaded = 'true';
        resolve(window.Razorpay);
      } else {
        element.remove();
        reject(new Error('Razorpay Checkout did not initialise.'));
      }
    }

    function handleError() {
      cleanup();
      element.remove();
      reject(new Error('Could not load Razorpay Checkout.'));
    }

    element.addEventListener('load', handleLoad);
    element.addEventListener('error', handleError);
  });
}
