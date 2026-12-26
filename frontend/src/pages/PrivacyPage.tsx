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
  BACKUP_RETENTION_DAYS,
  EMAIL_VERIFICATION_TOKEN_TTL_HOURS,
  LOG_MAX_FILES,
  LOG_MAX_FILE_MB,
  OPERATOR_ROLE,
  PASSWORD_RESET_TOKEN_TTL_HOURS,
  SESSION_ABSOLUTE_MAX_DAYS,
  SESSION_INACTIVITY_DAYS,
  accountDeletionSummary,
  authTokenPurgeStatement,
  processorList,
  uploadOrphanCleanupStatement,
} from '../legal/facts';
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
      <LegalSummary>
        <p>
          {product} collects the account, document, conversation, credit, payment and
          technical data needed to run the service. It shares data with the providers that
          help deliver it: {processorList()}.
        </p>
        <p>
          You can delete your account in Settings under Account. {accountDeletionSummary()}{' '}
          Some records may remain afterwards as described under &ldquo;What account deletion
          does not remove&rdquo; below.
        </p>
        <p>
          Data may be processed outside India. The service is for people aged {MINIMUM_AGE} or
          over. Questions or requests can be sent to the operator, who aims to respond{' '}
          {SUPPORT_RESPONSE_TIME}.
        </p>
      </LegalSummary>

      <LegalSection id="overview" title="Overview">
        <p>
          {product} is operated by {operator.name}, {OPERATOR_ROLE} (the operator). This
          policy explains what personal data the service collects, why it is collected, who
          receives it, where it may be processed, how long it is kept and the choices available
          to you.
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
          <li>
            Account record: username, email address, email verification status and timestamps,
            and account timestamps. Role information (user or admin) is also stored.
          </li>
          <li>
            Passwords are stored only as an Argon2id hash. The plain password is not
            stored.
          </li>
          <li>
            Hashed tokens issued for email verification (valid for{' '}
            {EMAIL_VERIFICATION_TOKEN_TTL_HOURS} hours) and password reset (valid for{' '}
            {PASSWORD_RESET_TOKEN_TTL_HOURS} hour). {authTokenPurgeStatement()}
          </li>
          <li>
            Login session records: a hash of the session token, creation and expiry
            times, and whether the session was signed out (revoked).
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
            processing and deleted once processing finishes.{' '}
            {uploadOrphanCleanupStatement()}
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
          <li>
            Your credit balance and ledger entries (such as grants, purchases, usage charges,
            reversals, refunds and adjustments).
          </li>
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
            Request and error logs from the API server and its containers. These may
            include IP addresses, request method and path, status codes, request IDs,
            timings, account or document IDs, error details and short hashes used in
            place of an email address or rejected search query.
          </li>
          <li>
            Rate-limit counters stored in Redis, keyed by IP address, account ID or a
            hash of an email address. These expire automatically over their rate-limit
            window.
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
          described below and handle it under their own terms and privacy policies; some
          model providers may log or use prompts as described under OpenRouter and
          underlying model vendors.
        </p>
      </LegalSection>

      <LegalSection id="third-parties" title="Third parties that receive data">
        <p>
          Data is shared with the providers needed to run the service and disclosed where
          required by law:
        </p>

        <h3>OpenRouter and underlying model vendors</h3>
        <p>
          To generate answers, the backend sends requests to OpenRouter at{' '}
          <code>openrouter.ai</code>. These requests contain the system prompt, the
          conversation history, relevant excerpts retrieved from your documents and tool
          results. OpenRouter routes the request to the provider of the configured model,
          so the underlying model vendor also receives that content. The app does not add
          your email address or account ID to these requests. OpenRouter returns the
          generated answer and token usage information.
        </p>
        <p>
          OpenRouter and the underlying model vendors are independent third parties. They
          set their own retention, logging and model-training terms, and the operator does
          not control those practices. Some providers, particularly free or promotional
          model tiers, may log or use prompts and other content sent to them, and their
          terms can vary by model and provider. Do not upload or send content you are not
          comfortable sending to third-party AI providers.
        </p>

        <h3>Cohere</h3>
        <p>
          Cohere is used for embeddings. When a document is indexed, its chunk text is
          sent to Cohere to generate vectors. When you ask a question, the search query
          text is sent to Cohere to generate a query embedding. No email address or
          account ID is added to these calls. Cohere returns the numerical vectors and
          handles the data under its own terms and privacy policy.
        </p>

        <h3>Tavily</h3>
        <p>
          When the agent decides to search the web, the search query it writes is sent to
          Tavily. Tavily returns search result titles, URLs and page snippets, which are
          passed back to the model and may be shown as sources. Web search is only used
          when the operator configures a Tavily API key. The app rejects some queries
          that look like identifiers, tokens or overlong text before sending them, but
          ordinary query text can still contain personal information. Tavily handles the
          data under its own terms and privacy policy.
        </p>

        <h3>Email provider</h3>
        <p>
          Verification and password-reset emails are sent through the SMTP server
          configured by the operator. That provider receives the recipient email address,
          the subject and the message, which includes the verification or reset link
          containing a token. Email sending failures are logged with a short hash of the
          recipient address rather than the full address. The email provider handles the
          data under its own terms and privacy policy.
        </p>

        <h3>Cloudflare</h3>
        <p>
          The static frontend is hosted on Cloudflare (Workers static assets and
          DNS), which also provides DNS for the service domains. Cloudflare may handle
          standard web request data for the frontend, such as IP address, browser and
          request headers, under its own terms and policies. The API hostname is
          configured as DNS-only in the deployment guide, so API traffic goes to the AWS
          server after DNS resolution. The static frontend does not hold account data.
        </p>

        <h3>Cloud hosting provider</h3>
        <p>
          The API, PostgreSQL database, Redis, application logs, temporary uploads and
          backups run on a cloud server hosted on Amazon Web Services (AWS). AWS hosts
          that infrastructure and the data stored on it and may process infrastructure
          logs under its own terms and policies.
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
          payment and handle refunds or disputes. Razorpay may also set its own cookies or
          similar storage when its checkout is opened, under its own policies; the
          operator does not control those technologies. Razorpay handles the data under
          its own terms and privacy policy.
        </p>
        <p>
          The operator does not sell personal data. The service itself includes no
          advertising or analytics trackers.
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
          Data may be processed outside India. The AWS server hosting the service and the
          AI, embedding, search, email and payment providers listed above may store or
          process data in countries other than India, where privacy and data-protection
          laws may differ. The operator does not control where those providers process
          data.
        </p>
        <p>
          Account data is kept while your account is open, except for copies in backups,
          logs and records described below. You can delete individual documents and
          conversations in the app; deleting a document cascades to its chunks and
          deleting a conversation deletes its messages and its agent checkpoint thread.
        </p>

        <h3>What account deletion removes</h3>
        <p>
          You can delete your account in Settings under Account, confirmed with your
          current password. {accountDeletionSummary()} The backend deletes the agent
          checkpoint thread for each of your conversations before deleting your user
          record, and foreign-key cascades remove the remaining records. The session
          cookie is cleared, and the app clears the locally stored active conversation ID.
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
            which may contain your account ID, credit units, a reference, usage
            metadata and a timestamp for a charge that could not be settled immediately,
            until the operator clears or replays it.
          </li>
          <li>
            Server and container logs, which are rotated (by default up to {LOG_MAX_FILES}{' '}
            files of {LOG_MAX_FILE_MB} MB per service) and may contain your account ID,
            document IDs and technical request data, including the deletion event itself.
          </li>
          <li>
            Rate-limit counters in Redis, which are not linked to your profile and expire
            automatically.
          </li>
          <li>
            Backups: the deployment guide sets up nightly database dumps and keeps the
            newest {BACKUP_RETENTION_DAYS} on the server, so deleted data can remain in a
            backup until it is rotated out (about {BACKUP_RETENTION_DAYS} days if nightly
            backups run normally). The operator may also keep copies of backups off the
            server; those copies are kept until the operator deletes them.
          </li>
          <li>
            Copies held by third parties under their own policies, such as payment
            records held by Razorpay or email delivery records held by the email provider.
            The operator may request deletion where a provider supports it but does not
            control those systems.
          </li>
        </ul>
      </LegalSection>

      <LegalSection id="cookies" title="Cookies and local storage">
        <p>
          The app sets one cookie: <code>memora_session</code>. It holds your session
          token, is <code>HttpOnly</code> and <code>SameSite=Lax</code>, is scoped to the
          API domain, and is marked <code>Secure</code> when the deployment enables it
          (production requires it over HTTPS). The backend stores only a hash of the
          token. The cookie is set for up to {SESSION_ABSOLUTE_MAX_DAYS} days; sessions
          expire after {SESSION_INACTIVITY_DAYS} days without activity and have an
          absolute limit of {SESSION_ABSOLUTE_MAX_DAYS} days.
        </p>
        <p>
          The app also stores three preferences in your browser&apos;s local storage:{' '}
          <code>memora.theme</code> (dark or light theme),{' '}
          <code>memora.sidebarCollapsed</code> (sidebar layout) and{' '}
          <code>memora.activeSessionId</code> (the last open conversation). Theme and
          sidebar preferences stay on your device until you clear browser storage. The
          active conversation ID is cleared when you sign in, sign out, delete your
          account, or your session ends. The operator does not use analytics or
          advertising cookies. Razorpay Checkout may set its own cookies or similar
          storage when it is opened, as noted above.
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
          object to certain processing. You can also ask for a copy of data you provided;
          there is no self-service export tool, so the operator will handle such requests
          manually where applicable. You can delete your account directly in Settings
          under Account, or contact <SupportEmail /> for a request.
        </p>
        <p>
          The operator may ask you to verify your identity, for example by writing from
          the account email address, before acting on a request. Some records may be kept
          where the law requires it or where the data does not identify you. If you are in
          India or another jurisdiction, applicable data-protection law may give you
          additional rights; the operator will handle requests in line with applicable
          law.
        </p>
      </LegalSection>

      <LegalSection id="children" title="Children">
        <p>
          {product} is not intended for anyone under {MINIMUM_AGE}. The operator does not
          knowingly collect personal data from children under {MINIMUM_AGE}. If you
          believe a child has created an account or provided personal data, contact{' '}
          <SupportEmail /> and the operator will review the account and delete it and its
          associated data where appropriate.
        </p>
      </LegalSection>

      <LegalSection id="changes" title="Changes to this policy">
        <p>
          The operator may update this policy when the service or its data practices
          change. The current version is always on this page with its &quot;Last
          updated&quot; date. If a change is material, the operator may notify account
          holders by email or an in-app notice where practical. Continued use after an
          update means you accept the updated policy. If you do not agree with an update,
          stop using the service and delete your account.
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
          The operator aims to respond {SUPPORT_RESPONSE_TIME}. You can also use this
          contact for privacy grievances or complaints under applicable law. See also the{' '}
          <Link to="/contact">Contact page</Link>,{' '}
          <Link to="/terms">Terms of Service</Link> and{' '}
          <Link to="/refund-policy">Cancellation and Refund Policy</Link>.
        </p>
      </LegalSection>
    </LegalLayout>
  );
}
