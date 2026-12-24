import { Link } from 'react-router-dom';
import { LegalLayout, LegalSection, type LegalTocItem } from '../components/legal/LegalLayout';
import { SupportEmail } from '../components/legal/SupportEmail';
import { operator } from '../config';
import {
  CREDIT_EXPIRY_DAYS,
  REFUND_TIMELINE,
  SUPPORT_RESPONSE_TIME,
  UNUSED_CREDIT_REFUND_WINDOW_DAYS,
} from '../legal/policy';

const TOC: readonly LegalTocItem[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'how-purchases-work', label: 'How purchases work' },
  { id: 'failed-or-duplicate', label: 'Failed or duplicate payments' },
  { id: 'unused-credits', label: 'Refunds for unused credits' },
  { id: 'used-credits', label: 'Used credits and technical faults' },
  { id: 'how-to-request', label: 'How to request a refund' },
  { id: 'refund-timeline', label: 'Refund timeline and method' },
  { id: 'cancellation', label: 'Cancellation and account deletion' },
];

export function RefundPolicyPage() {
  const product = operator.productName;

  return (
    <LegalLayout
      title="Cancellation and Refund Policy"
      metaDescription={`How credit purchases, cancellations and refunds work for ${product}.`}
      toc={TOC}
    >
      <LegalSection id="overview" title="Overview">
        <p>
          {product} sells one-time credit packs; there is no subscription. This policy
          explains how purchases work, when unused credits can be refunded, how to ask for
          a refund and what happens to remaining credits if you delete your account.
        </p>
        <p>
          This policy forms part of the <Link to="/terms">Terms of Service</Link> for{' '}
          {product}, operated by {operator.name} (the operator).
        </p>
      </LegalSection>

      <LegalSection id="how-purchases-work" title="How purchases work">
        <ul>
          <li>
            You buy credits from the <Link to="/pricing">Pricing page</Link> or the Buy
            credits dialog when payments are enabled. Current packs and prices are shown
            there in Indian rupees (INR).
          </li>
          <li>
            Payment is handled by Razorpay. The backend creates an order for the pack and
            opens Razorpay Checkout. Your card or other payment details are entered in
            Razorpay and are not sent to the service.
          </li>
          <li>
            Credits are added to your balance only after the server confirms the payment.
            If you close the checkout without paying, no credits are added.
          </li>
          <li>
            If the payment was debited but the credits have not appeared after the
            checkout confirms payment, refresh your balance. If they are still missing,
            contact <SupportEmail /> with your account email and payment ID.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="failed-or-duplicate" title="Failed or duplicate payments">
        <ul>
          <li>
            If a payment fails, the order is not fulfilled and no credits are added. Any
            amount debited by a failed attempt is normally reversed by your bank or
            Razorpay. If it is not reversed, contact <SupportEmail /> with the payment ID
            and the operator will check the order.
          </li>
          <li>
            If you are charged twice for the same purchase, or charged when the checkout
            showed a failure, contact <SupportEmail />. After checking the payment records,
            the operator will refund the duplicate or incorrect charge to the original
            payment method.
          </li>
          <li>
            Do not send your password, full card number, CVV, UPI PIN or one-time
            password. The payment ID from Razorpay is enough to look up the payment.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="unused-credits" title="Refunds for unused credits">
        <ul>
          <li>
            Unused credits from a purchase can be refunded on request if the request is
            made within {UNUSED_CREDIT_REFUND_WINDOW_DAYS} days of that purchase.
          </li>
          <li>
            Credits that have already been used are not refundable. Credits granted free
            of charge or as a promotion have no cash value and are not refundable.
          </li>
          <li>
            If a refund of unused credits is approved, the corresponding credits are
            removed from your balance and the amount is sent back to the original payment
            method.
          </li>
          <li>
            {CREDIT_EXPIRY_DAYS === null
              ? 'Credits do not expire while your account remains open.'
              : `Credits expire ${CREDIT_EXPIRY_DAYS} days after they are added to your balance, unless stated otherwise when they are granted.`}
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="used-credits" title="Used credits and technical faults">
        <p>
          Credits spent on completed usage are not refundable. If a technical fault of the
          service causes credits to be used without a working answer, or deducts credits
          by mistake, contact <SupportEmail /> with the approximate time and details of
          the request. The operator will review the credit ledger and usage records and
          can restore the affected credits to your balance when the fault is confirmed.
        </p>
      </LegalSection>

      <LegalSection id="how-to-request" title="How to request a refund">
        <p>
          Email <SupportEmail /> from the email address on your account. Include:
        </p>
        <ul>
          <li>Your account email address.</li>
          <li>
            The Razorpay payment ID for the purchase (it usually starts with{' '}
            <code>pay_</code> and appears in your payment confirmation or receipt).
          </li>
          <li>
            The pack you bought, the purchase date and the amount, and a short description
            of the issue.
          </li>
        </ul>
        <p>
          The operator may ask for more details to locate the payment. The operator aims
          to respond {SUPPORT_RESPONSE_TIME}.
        </p>
      </LegalSection>

      <LegalSection id="refund-timeline" title="Refund timeline and method">
        <p>
          Approved refunds are sent to the original payment method through Razorpay. They
          are {REFUND_TIMELINE}. This is an expectation, not a guarantee; the exact time
          depends on Razorpay and your bank. The operator cannot refund to a different
          card, wallet or bank account.
        </p>
      </LegalSection>

      <LegalSection id="cancellation" title="Cancellation and account deletion">
        <ul>
          <li>
            There is no subscription or recurring payment, so there is nothing to cancel.
            To stop using the service, stop using it and delete your account in Settings
            under Account.
          </li>
          <li>
            Deleting your account is permanent. Any remaining credits are deleted with the
            account and cannot be used, transferred or restored. They are not refunded
            automatically.
          </li>
          <li>
            If you have unused credits from a purchase within the refund window, ask for
            the refund before deleting your account. Account deletion removes the
            associated payment order records from the live database, so it may not be
            possible to process a refund request afterwards.
          </li>
        </ul>
      </LegalSection>
    </LegalLayout>
  );
}
