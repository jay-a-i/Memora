import { Link } from 'react-router-dom';
import {
  LegalLayout,
  LegalSection,
  LegalSummary,
  type LegalTocItem,
} from '../components/legal/LegalLayout';
import { SupportEmail } from '../components/legal/SupportEmail';
import { operator } from '../config';
import {
  OPERATOR_ROLE,
  creditExpiryStatement,
  liabilityCapPhrase,
  refundWindowPhrase,
} from '../legal/facts';
import { MINIMUM_AGE, SUPPORT_RESPONSE_TIME } from '../legal/policy';

const TOC: readonly LegalTocItem[] = [
  { id: 'the-service', label: 'The service' },
  { id: 'eligibility', label: 'Eligibility' },
  { id: 'accounts', label: 'Accounts and security' },
  { id: 'credits', label: 'Credits' },
  { id: 'acceptable-use', label: 'Acceptable use' },
  { id: 'your-content', label: 'Your content and licence' },
  { id: 'ai-output', label: 'AI answers' },
  { id: 'third-party-services', label: 'Third-party services' },
  { id: 'availability', label: 'Availability' },
  { id: 'suspension', label: 'Suspension and termination' },
  { id: 'liability', label: 'Liability and warranties' },
  { id: 'changes', label: 'Changes to these Terms' },
  { id: 'governing-law', label: 'Governing law' },
  { id: 'contact', label: 'Contact' },
];

export function TermsPage() {
  const product = operator.productName;

  return (
    <LegalLayout
      title="Terms of Service"
      metaDescription={`The terms for using ${product}, including accounts, credits and acceptable use.`}
      toc={TOC}
    >
      <LegalSummary>
        <p>
          {product} is an AI assistant operated by {operator.name}, {OPERATOR_ROLE}. You must
          be at least {MINIMUM_AGE} years old to use it.
        </p>
        <p>
          Credits are usage units, not money or stored value. {creditExpiryStatement()} Unused
          credits from a purchase may be refunded on request within {refundWindowPhrase()} of
          purchase as set out in the{' '}
          <Link to="/refund-policy">Cancellation and Refund Policy</Link>.
        </p>
        <p>
          AI answers can be wrong or incomplete, so check important facts and sources. The
          service is provided &ldquo;as is&rdquo; without any uptime or data-recovery
          guarantee. To the extent permitted by law, the operator&apos;s total liability is
          limited to {liabilityCapPhrase()}. Questions can be sent to the operator, who aims
          to respond {SUPPORT_RESPONSE_TIME}.
        </p>
      </LegalSummary>

      <LegalSection id="the-service" title="The service">
        <p>
          These Terms of Service are an agreement between you and {operator.name},{' '}
          {OPERATOR_ROLE} (the operator), for the use of {product}.
        </p>
        <p>
          {product} is an AI assistant that answers questions from documents you upload
          and, when the agent chooses, from web search results. It also keeps chat history
          and, where enabled, lets you buy credits for usage. By creating an account or
          using the service, you agree to these Terms and to the{' '}
          <Link to="/privacy">Privacy Policy</Link>. If you do not agree, do not use the
          service.
        </p>
      </LegalSection>

      <LegalSection id="eligibility" title="Eligibility">
        <p>
          You must be at least {MINIMUM_AGE} years old and legally able to enter into a
          binding agreement to use the service. You may not use the service if the law
          where you live does not allow it. You agree to provide accurate account
          information and to keep your email address up to date.
        </p>
      </LegalSection>

      <LegalSection id="accounts" title="Accounts and security">
        <ul>
          <li>
            You need an account and a verified email address to use chat and upload
            documents. Keep your password confidential and do not share your account.
          </li>
          <li>
            You are responsible for activity that happens under your account. Tell the
            operator promptly at <SupportEmail /> if you believe someone else has accessed
            your account.
          </li>
          <li>
            You can sign out of your current session at any time. Sessions expire after
            inactivity and have a maximum lifetime, as described in the{' '}
            <Link to="/privacy">Privacy Policy</Link>.
          </li>
          <li>
            You may delete your account in Settings under Account. Deletion is permanent
            and removes your account, documents, conversations and remaining credits as
            described in the Privacy Policy and the{' '}
            <Link to="/refund-policy">Cancellation and Refund Policy</Link>.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="credits" title="Credits">
        <ul>
          <li>
            Credits are units used to meter usage of the service. They are not money, do
            not earn interest, have no cash value and are not a stored-value instrument.
            Credits are personal to your account and cannot be transferred or sold.
          </li>
          <li>
            Usage is metered automatically. Charges are based on model input and output
            tokens for each model call, tool charges such as a web search, and the
            embedding cost of indexing an uploaded document. Amounts are calculated from
            the usage recorded for the turn or document and rounded up as configured.
          </li>
          <li>
            You can buy credit packs where payments are enabled. Prices are in Indian
            rupees (INR) and the current packs are shown on the{' '}
            <Link to="/pricing">Pricing page</Link>. Payment is handled by Razorpay.
            Credits are added only after the payment is confirmed by the server.
          </li>
          <li>
            The operator may change pack prices and the rates at which usage consumes
            credits. Changes will be posted on the Pricing page or notified in the service
            before they apply to new purchases or new usage.
          </li>
          <li>{creditExpiryStatement()}</li>
          <li>
            Unused credits from a purchase may be refunded on request within{' '}
            {refundWindowPhrase()} of purchase as set out in the{' '}
            <Link to="/refund-policy">Cancellation and Refund Policy</Link>. Used credits
            are not refundable, except that credits lost to a technical fault of the
            service can be restored after the operator reviews the usage record.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="acceptable-use" title="Acceptable use">
        <p>You agree not to use the service to:</p>
        <ul>
          <li>Break any law or regulation, infringe anyone&apos;s rights, or help someone else do so.</li>
          <li>
            Upload illegal, malicious, abusive or harmful content, including malware or
            content that violates another person&apos;s privacy.
          </li>
          <li>
            Upload someone else&apos;s confidential or personal data without the right or
            permission to do so.
          </li>
          <li>
            Upload or send content you are not comfortable sending to third-party AI
            providers, including the model vendors described in the Privacy Policy.
          </li>
          <li>
            Abuse the API or service: scrape or automate excessive requests, overload the
            service, bypass rate limits or usage limits, or interfere with its security or
            operation.
          </li>
          <li>
            Try to access another account or data, probe or breach the service, or reverse
            engineer its security controls.
          </li>
          <li>
            Try to extract the system prompt, hidden instructions or API keys, or prompt
            the model to ignore its safety rules or reveal hidden information.
          </li>
        </ul>
        <p>
          The operator may remove content or restrict access that violates these rules or
          puts the service, the operator or other users at risk.
        </p>
      </LegalSection>

      <LegalSection id="your-content" title="Your content and licence">
        <p>
          You keep ownership of the documents you upload and the messages you submit. You
          give the operator a limited, non-exclusive, worldwide, royalty-free licence to
          host, store, copy, process, transmit and display that content only to operate,
          secure and support the service, as described in the{' '}
          <Link to="/privacy">Privacy Policy</Link>. This includes sending content to the
          service providers that help run the service, such as OpenRouter and the model
          vendors it routes to, Cohere, Tavily when web search is used, the email
          provider, Razorpay when payments are enabled, Cloudflare (Workers static assets
          and DNS) and Amazon Web Services (AWS).
        </p>
        <p>
          You confirm that you have the rights and permissions needed to upload and
          process your content through the service. Do not upload another person&apos;s
          confidential or personal data unless you have the authority to do so. The
          licence above ends when the content is deleted, except for copies in backups,
          logs or records that the operator keeps as described in the Privacy Policy or
          where the law requires retention.
        </p>
      </LegalSection>

      <LegalSection id="ai-output" title="AI answers">
        <ul>
          <li>
            Answers are generated by AI models from your documents and, where used, web
            search results. They can be wrong, incomplete, out of date or may misunderstand
            your documents. Sources may be missing or may not support the answer.
          </li>
          <li>
            Check important facts and the cited sources before relying on an answer. The
            service does not provide legal, medical, financial, tax or other professional
            advice. Do not use it as a substitute for a qualified professional or for
            emergencies.
          </li>
          <li>
            You are responsible for how you use AI answers and for any decision you take
            based on them.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="third-party-services" title="Third-party services">
        <p>
          The service relies on third-party providers, including OpenRouter and the
          underlying model vendors (whose own terms may allow them to log or use prompts,
          particularly on free or promotional tiers), Cohere for embeddings, Tavily for
          web search when configured, the email provider, Razorpay for payments when
          enabled, Cloudflare (Workers static assets and DNS) for the frontend and DNS, and
          Amazon Web Services (AWS) for cloud hosting. Their services may change, be
          unavailable or have their own terms and privacy policies. The operator does not
          control third-party websites returned by web search, and links shown as sources
          are not endorsements.
        </p>
      </LegalSection>

      <LegalSection id="availability" title="Availability">
        <p>
          The service is provided on a best-effort basis. The operator does not promise any
          level of availability or uptime and does not offer a service-level agreement.
          The service may be interrupted, changed or unavailable for maintenance, updates,
          provider outages, security incidents or capacity limits. The operator may add,
          change or remove features. The operator does not promise that deleted or lost
          data can be recovered. Keep your own copies of documents that are important to
          you; the service is not a backup or archival service.
        </p>
      </LegalSection>

      <LegalSection id="suspension" title="Suspension and termination">
        <p>
          You may stop using the service at any time and delete your account. The operator
          may suspend or terminate your account or access to the service if you breach
          these Terms, if your use poses a security, fraud or legal risk, if required by
          law, or if the service is being discontinued. Where reasonable, the operator will
          give notice of a suspension or termination. If the operator discontinues the
          service, any unused-credit requests will follow the{' '}
          <Link to="/refund-policy">Cancellation and Refund Policy</Link>.
        </p>
        <p>
          If your account is suspended or terminated for a breach, you may lose access to
          your content and remaining credits, to the extent permitted by law. Sections
          about content, AI answers, liability, governing law and any other terms that by
          their nature should survive termination will continue to apply.
        </p>
      </LegalSection>

      <LegalSection id="liability" title="Liability and warranties">
        <p>
          To the maximum extent permitted by law, the service is provided &quot;as is&quot;
          and &quot;as available&quot;, without warranties of any kind, whether express
          or implied, including implied warranties of merchantability, fitness for a
          particular purpose, accuracy and non-infringement. The operator does not warrant
          that the service will be uninterrupted, timely, secure or error-free, or that
          answers, documents or search results will be accurate or complete.
        </p>
        <p>
          To the maximum extent permitted by law, the operator is not liable for indirect,
          incidental, special, consequential or punitive damages, or for loss of profits,
          revenue, data, goodwill or business opportunity, even if the operator was
          advised of the possibility.
        </p>
        <p>
          To the maximum extent permitted by law, the operator&apos;s total liability for
          all claims relating to the service is limited to {liabilityCapPhrase()}.
        </p>
        <p>
          Nothing in these Terms excludes or limits liability that cannot be excluded or
          limited under applicable law, or any rights you have that cannot be waived by
          agreement.
        </p>
      </LegalSection>

      <LegalSection id="changes" title="Changes to these Terms">
        <p>
          The operator may update these Terms when the service or the law changes. The
          current version is posted here with its &quot;Last updated&quot; date. If a
          change is material, the operator may give notice in the service or by email
          where practical before it takes effect. Continued use after an update means you
          accept the updated Terms. If you do not agree, stop using the service and delete
          your account.
        </p>
      </LegalSection>

      <LegalSection id="governing-law" title="Governing law">
        <p>
          These Terms are governed by the laws of India. Courts at {operator.jurisdictionCity}{' '}
          have exclusive jurisdiction over disputes arising from these Terms or the service,
          subject to any mandatory rights you have under applicable law.
        </p>
      </LegalSection>

      <LegalSection id="contact" title="Contact">
        <p>
          Questions about these Terms can be sent to <SupportEmail /> or through the{' '}
          <Link to="/contact">Contact page</Link>. The operator is {operator.name},{' '}
          {OPERATOR_ROLE}. The operator aims to respond {SUPPORT_RESPONSE_TIME}.
        </p>
      </LegalSection>
    </LegalLayout>
  );
}
