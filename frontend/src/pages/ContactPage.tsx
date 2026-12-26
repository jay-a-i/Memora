import { Link } from 'react-router-dom';
import { LegalLayout, LegalSection } from '../components/legal/LegalLayout';
import { SupportEmail } from '../components/legal/SupportEmail';
import { operator } from '../config';
import { OPERATOR_ROLE, PAYMENT_ID_SOURCE_TEXT } from '../legal/facts';
import { SUPPORT_RESPONSE_TIME } from '../legal/policy';

function OperatorValue({ value }: { value: string }) {
  if (value.startsWith('[SET ')) {
    return (
      <span className="rounded border border-dashed border-line bg-surface-raised px-1 font-mono text-[12px] text-ink">
        {value}
      </span>
    );
  }
  return <>{value}</>;
}

export function ContactPage() {
  const product = operator.productName;

  return (
    <LegalLayout
      title="Contact"
      metaDescription={`How to reach the operator of ${product} for support, privacy or billing questions.`}
    >
      <p>
        {product} is operated by {operator.name}, {OPERATOR_ROLE}. Use the details below
        for support, privacy requests, billing questions or legal notices.
      </p>

      <LegalSection id="contact-details" title="Contact details">
        <ul>
          <li>
            Operator: <OperatorValue value={operator.name} />
          </li>
          <li>
            Support email: <SupportEmail />
          </li>
          {operator.hasPhone && (
            <li>
              Phone: <OperatorValue value={operator.phone} />
            </li>
          )}
          <li>
            Postal address: <OperatorValue value={operator.address} />
          </li>
        </ul>
        <p>
          The operator aims to respond {SUPPORT_RESPONSE_TIME}. This is a target, not a
          guarantee; support is handled by one person, so replies can take longer during
          busy periods.
        </p>
      </LegalSection>

      <LegalSection id="billing-questions" title="What to include for billing questions">
        <ul>
          <li>Your account email address.</li>
          <li>
            The Payment ID for the purchase ({PAYMENT_ID_SOURCE_TEXT}). It usually starts
            with <code>pay_</code>.
          </li>
          <li>The pack you bought, the purchase date and the amount in INR.</li>
          <li>A short description of what happened, including any error message you saw.</li>
        </ul>
        <p>
          Do not send your password, full card number, CVV, UPI PIN or one-time password.
          The payment ID is enough to look up the payment. Refund eligibility and timing
          are explained in the{' '}
          <Link to="/refund-policy">Cancellation and Refund Policy</Link>.
        </p>
      </LegalSection>

      <LegalSection id="privacy-requests" title="Privacy and account requests">
        <p>
          You can delete your account in Settings under Account, which requires your
          current password. For access, correction or other privacy requests, email{' '}
          <SupportEmail /> from your account email address. The{' '}
          <Link to="/privacy">Privacy Policy</Link> explains what data is held and how
          deletion works. See also the <Link to="/terms">Terms of Service</Link>.
        </p>
      </LegalSection>
    </LegalLayout>
  );
}
