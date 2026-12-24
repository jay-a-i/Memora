import { Link } from 'react-router-dom';
import { LegalLayout, LegalSection, type LegalTocItem } from '../components/legal/LegalLayout';
import { SupportEmail } from '../components/legal/SupportEmail';
import { operator } from '../config';
import { MINIMUM_AGE, SUPPORT_RESPONSE_TIME } from '../legal/policy';

const TOC: readonly LegalTocItem[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'data-we-collect', label: 'Data collected' },
  { id: 'how-we-use-it', label: 'How data is used' },
  { id: 'third-parties', label: 'Third parties' },
  { id: 'storage-and-retention', label: 'Storage and retention' },
  { id: 'cookies', label: 'Cookies and local storage' },
  { id: 'security', label: 'Security' },
  { id: 'rights', label: 'Your rights' },
  { id: 'children', label: 'Children' },
  { id: 'changes', label: 'Changes to this policy' },
  { id: 'contact', label: 'Contact and grievance' },
];

export function PrivacyPage() {
  const product = operator.productName;

  return (
    <LegalLayout
      title="Privacy Policy"
      metaDescription={`How ${product} handles your account data, documents, conversations and payments.`}
      toc={TOC}
    >
      <LegalSection id="overview" title="Overview">
        <p>
          {product} is operated by {operator.name}, a solo individual (the operator).
          This policy explains what personal data the service collects, why it is
          collected, who receives it, how long it is kept and the choices available to
          you.
        </p>
        <p>
          The service is an AI assistant that answers questions from documents you upload
          and, when the agent chooses, from web search results. It also lets you buy
          credits for usage where payments are enabled.
        </p>
        <p>
          Questions about this policy or your data can be sent to <SupportEmail />.
        </p>
      </LegalSection>

      <LegalSection id="data-we-collect" title="Data collected">
        <h3>Account and session data</h3>
        <ul>
          <li>Username, email address and password.</li>
          <li>
            Passwords are stored only as an Argon2id hash. The plain password is not
            stored.
          </li>
          <li>
            Email verification status and timestamps, and hashed tokens issued for email
            verification (valid for 24 hours) and password reset (valid for 1 hour).
            Used or expired tokens are deleted hourly.
          </li>
          <li>
            Login session records: a hash of the session token, creation and expiry
            times, and whether the session was signed out.
          </li>
        </ul>

        <h3>Documents and search data</h3>
        <ul>
          <li>
            Uploaded files (PDF, TXT, MD or DOCX), their filenames, file types, processing
            status and error messages.
          </li>
          <li>
            Text extracted from your documents, split into chunks, together with
            metadata such as page or section details, and the numerical embeddings
            (vectors) generated for each chunk for search.
          </li>
          <li>
            A temporary copy of an uploaded file is written to server storage during
            processing and deleted once processing finishes. Leftover temporary files
            older than 24 hours are removed automatically.
          </li>
        </ul>

        <h3>Conversations and agent data</h3>
        <ul>
          <li>Chat session titles and timestamps.</li>
          <li>
            Messages you send and answers generated for you, including the sources or
            citations attached to an answer.
          </li>
          <li>
            Agent checkpoints: the conversation state stored by the agent runtime in
            PostgreSQL so a conversation can continue and be reloaded.
          </li>
        </ul>

        <h3>Credits, usage and payments</h3>
        <ul>
          <li>Your credit balance and ledger entries (grants, purchases, usage charges, refunds and adjustments).</li>
          <li>
            Usage records per turn: the model used, input and output token counts, whether
            an amount was estimated, tool charges such as web searches, and the total
            credit units charged. Document indexing also records embedding usage.
          </li>
          <li>
            If you buy credits: the order and pack, amount in paise, currency (INR),
            credits purchased, order status, the Razorpay order and payment IDs, refunded
            amount and timestamps. Card and other payment instrument details are entered
            in Razorpay Checkout and are not sent to or stored by the service.
          </li>
        </ul>

        <h3>Technical, security and log data</h3>
        <ul>
          <li>
            Request and error logs from the API server and its containers. These can
            include IP addresses, request method and path, status codes, request IDs,
            timings, account or document IDs, error details and short hashes used in
            place of an email address or rejected search query.
          </li>
          <li>
            Rate-limit counters stored in Redis, keyed by IP address, account ID or a
            hash of an email address. These are short-lived and expire automatically.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="how-we-use-it" title="How data is used">
        <ul>
          <li>To create and secure your account, sign you in, verify your email and reset your password.</li>
          <li>
            To process and index your documents and answer your questions with the AI
            assistant, including document search and web search when the agent uses it.
          </li>
          <li>
            To meter usage, keep your credit balance and ledger, process credit purchases
            and handle refunds or disputes.
          </li>
          <li>
            To send service emails such as verification and password-reset links, and to
            respond when you contact support.
          </li>
          <li>
            To protect the service and its users: rate limiting, abuse and fraud
            prevention, security monitoring, troubleshooting and enforcing the Terms of
            Service.
          </li>
          <li>To keep records and meet legal or accounting obligations that apply to the operator.</li>
        </ul>
        <p>
          The operator does not use your documents or conversations for advertising or to
          train AI models. Third-party providers process data to deliver their services as
          described below and handle it under their own terms and privacy policies.
        </p>
      </LegalSection>

      <LegalSection id="third-parties" title="Third parties that receive data">
        <p>Data is shared only as needed to run the service:</p>

        <h3>OpenRouter and underlying model vendors</h3>
        <p>
          To generate answers, the backend sends requests to OpenRouter at
          <code> openrouter.ai</code>. These requests contain the system prompt, the
          conversation history, relevant excerpts retrieved from your documents and tool
          results. OpenRouter routes the request to the provider of the configured model,
          so the underlying model vendor also receives that content. The app does not add
          your email address or account ID to these requests. OpenRouter returns the
          generated answer and token usage information.
        </p>

        <h3>Cohere</h3>
        <p>
          Cohere is used for embeddings. When a document is indexed, its chunk text is
          sent to Cohere to generate vectors. When you ask a question, the search query
          text is sent to Cohere to generate a query embedding. No email address or
          account ID is added to these calls. Cohere returns the numerical vectors.
        </p>

        <h3>Tavily</h3>
        <p>
          When the agent decides to search the web, the search query it writes is sent to
          Tavily. Tavily returns search result titles, URLs and page snippets, which are
          passed back to the model and may be shown as sources. Web search is only used
          when the operator configures a Tavily API key. The app rejects some queries
          that look like identifiers, tokens or overlong text before sending them, but
          ordinary query text can still contain personal information.
        </p>

        <h3>Email provider</h3>
        <p>
          Verification and password-reset emails are sent through the SMTP server
          configured by the operator. That provider receives the recipient email address,
          the subject and the message, which includes the verification or reset link
          containing a token. Email sending failures are logged with a short hash of the
          recipient address rather than the full address.
        </p>

        <h3>Cloudflare</h3>
        <p>
          The static frontend is hosted on Cloudflare (Workers static assets and
          DNS), which also provides DNS for the service domains. Cloudflare
          therefore handles standard web request data for the frontend, such as IP
          address, browser and request headers. The API hostname is set to DNS-only in
          the deployment guide, so API traffic goes to the cloud server directly after
          DNS resolution. The static frontend does not hold account data.
        </p>

        <h3>Cloud hosting provider</h3>
        <p>
          The API, PostgreSQL database, Redis, application logs, temporary uploads and
          backups run on a cloud server hosted on Amazon Web Services (AWS). AWS hosts
          that infrastructure and the data stored on it.
        </p>

        <h3>Razorpay</h3>
        <p>
          When payments are enabled and you open the Buy credits dialog, Razorpay
          Checkout is loaded from Razorpay&apos;s servers. The backend creates an order
          through the Razorpay API with the amount, currency (INR), a receipt and notes
          containing the internal order ID and pack ID. The checkout is opened with the
          order ID, amount, currency, product and pack name and your account email as a
          prefill value. You enter payment details in Razorpay&apos;s checkout, so those
          details go to Razorpay and not to the operator. The backend receives payment and
          webhook events with IDs, status, amount and signature data to confirm the
          payment and handle refunds or disputes. Razorpay may also set its own cookies
          when its checkout is opened.
        </p>
        <p>
          The operator does not sell personal data. No advertising or analytics providers
          are used.
        </p>
      </LegalSection>

      <LegalSection id="storage-and-retention" title="Where data is stored and how long it is kept">
        <p>
          Account data, documents, chunks, embeddings, chat messages, agent checkpoints,
          credit records and payment orders are stored in a PostgreSQL database on the
          operator&apos;s cloud server. Temporary uploads and logs are stored on that
          server. Redis holds short-lived rate-limit counters and is configured without
          disk persistence in the provided deployment.
        </p>
        {operator.hostingRegion !== null && (
          <p>Data is stored on servers in {operator.hostingRegion}.</p>
        )}
        <p>
          Data is kept while your account is open. You can delete individual documents and
          conversations in the app; deleting a document cascades to its chunks and
          deleting a conversation deletes its messages and its agent checkpoint thread.
        </p>

        <h3>What account deletion removes</h3>
        <p>
          You can delete your account in Settings under Account, confirmed with your
          current password. The backend first deletes the agent checkpoint thread for each
          of your conversations, then deletes your user record. Foreign-key cascades
          remove your profile, login sessions, verification and reset tokens, documents
          and chunks, chat sessions and messages, credit account and ledger and payment
          orders. The session cookie is cleared.
        </p>

        <h3>What account deletion does not remove</h3>
        <ul>
          <li>
            Payment event records that contain only the provider name, provider event ID,
            event type and received/processed timestamps. They have no link to your user
            account.
          </li>
          <li>
            The server&apos;s unsettled-usage log (<code>unsettled_usage.jsonl</code>),
            which may contain your account ID, credit units, a reference and usage
            metadata for a charge that could not be settled immediately, until the
            operator clears or replays it.
          </li>
          <li>
            Server and container logs, which are rotated (by default up to five files of
            10 MB per service) and may contain your account ID, document IDs and technical
            request data, including the deletion event itself.
          </li>
          <li>
            Rate-limit counters in Redis, which are not linked to your profile and expire
            automatically.
          </li>
          <li>
            Backups: the deployment guide sets up nightly database dumps and keeps the
            newest 14 on the server, so deleted data can remain in a backup until it is
            rotated out (about 14 days if nightly backups run normally). The operator may
            also keep copies of backups off the server; those copies are kept until the
            operator deletes them.
          </li>
          <li>
            Copies held by third parties under their own policies, such as payment
            records held by Razorpay or email delivery records held by the email provider.
            The operator can request deletion where a provider supports it but does not
            control those systems.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="cookies" title="Cookies and local storage">
        <p>
          The app sets one cookie: <code>memora_session</code>. It holds your session
          token, is <code>HttpOnly</code> and <code>SameSite=Lax</code>, is scoped to the
          API domain, and is marked <code>Secure</code> when the deployment enables it
          (as in production HTTPS). The backend stores only a hash of the token. The
          cookie is set for up to 30 days; sessions expire after 7 days without activity
          and have an absolute limit of 30 days.
        </p>
        <p>
          The app also stores three preferences in your browser&apos;s local storage:{' '}
          <code>memora.theme</code> (dark or light theme),{' '}
          <code>memora.sidebarCollapsed</code> (sidebar layout) and{' '}
          <code>memora.activeSessionId</code> (the last open conversation). These stay on
          your device until you clear browser storage. The operator does not use
          analytics or advertising cookies. Razorpay may set its own cookies when its
          checkout is opened, as noted above.
        </p>
      </LegalSection>

      <LegalSection id="security" title="Security">
        <p>
          Passwords are hashed with Argon2id. Session, verification and reset tokens are
          stored hashed. The session cookie is HttpOnly and SameSite=Lax and is sent over
          HTTPS in production. The API checks request origins, limits request rates and
          keeps provider API keys on the server. Database and Redis services are not
          exposed to the internet in the provided deployment.
        </p>
        <p>
          No system is completely secure. The operator cannot guarantee that unauthorised
          access, loss or misuse will never happen. If you believe your account has been
          compromised, change your password and contact <SupportEmail />.
        </p>
      </LegalSection>

      <LegalSection id="rights" title="Your rights">
        <p>
          You can ask the operator to give you access to the personal data held about
          you, correct inaccurate data, delete your account and data, or restrict or
          object to certain processing. You can ask for a copy of data you provided in a
          portable format. You can delete your account directly in Settings under
          Account, or contact <SupportEmail /> for a request.
        </p>
        <p>
          The operator may ask you to verify your identity, for example by writing from
          the account email address, before acting on a request. Some records may be kept
          where the law requires it or where the data does not identify you. If you are
          in India, the Digital Personal Data Protection Act, 2023 and the rules made
          under it may give you additional rights; the operator will handle requests in
          line with applicable law.
        </p>
      </LegalSection>

      <LegalSection id="children" title="Children">
        <p>
          {product} is not intended for anyone under {MINIMUM_AGE}. The operator does not
          knowingly collect personal data from children under {MINIMUM_AGE}. If you
          believe a child has created an account or provided personal data, contact{' '}
          <SupportEmail /> and the operator will delete the account and data.
        </p>
      </LegalSection>

      <LegalSection id="changes" title="Changes to this policy">
        <p>
          The operator may update this policy when the service or its data practices
          change. The current version is always on this page with its &quot;Last
          updated&quot; date. If a change is material, the operator will make reasonable
          efforts to notify account holders, for example by email or an in-app notice,
          before it takes effect. If you do not agree with an update, stop using the
          service and delete your account.
        </p>
      </LegalSection>

      <LegalSection id="contact" title="Contact and grievance">
        <p>
          For privacy questions, requests or complaints, contact the operator:
        </p>
        <ul>
          <li>Operator: {operator.name}</li>
          <li>
            Email: <SupportEmail />
          </li>
          <li>Postal address: {operator.address}</li>
          {operator.hasPhone && <li>Phone: {operator.phone}</li>}
        </ul>
        <p>
          The operator aims to respond {SUPPORT_RESPONSE_TIME}. If you are in India, you
          can use this contact for grievances under applicable data-protection law. See
          also the <Link to="/contact">Contact page</Link>,{' '}
          <Link to="/terms">Terms of Service</Link> and{' '}
          <Link to="/refund-policy">Cancellation and Refund Policy</Link>.
        </p>
      </LegalSection>
    </LegalLayout>
  );
}
