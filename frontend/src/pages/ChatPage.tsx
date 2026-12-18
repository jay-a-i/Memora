import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { Sidebar } from '../sidebar/Sidebar';
import { MessageList } from '../components/chat/MessageList';
import { MessageComposer } from '../components/chat/MessageComposer';
import { BuyCreditsModal } from '../components/billing/BuyCreditsModal';
import { Button } from '../components/ui/Button';
import { Notice } from '../components/ui/Notice';
import { IconMenu, IconSidebar } from '../components/ui/Icon';
import { getPacks } from '../api/billing';
import { useChat } from '../hooks/useChat';
import { useCredits } from '../hooks/useCredits';
import { useSessions } from '../hooks/useSessions';
import { useDocuments } from '../hooks/useDocuments';
import { useTheme } from '../hooks/useTheme';
import { SettingsModal } from '../components/settings/SettingsModal';
import { EmailVerificationNotice } from '../components/auth/EmailVerificationNotice';
import { readSidebarCollapsed, writeSidebarCollapsed } from '../utils/preferences';
import type { ChatSessionDto, DocumentDto } from '../types/api';

/**
 * The conversation workspace.
 *
 * Owns the shell layout, routing between sessions, the collapsible desktop
 * sidebar and the mobile drawer. Conversation and document state live in
 * hooks so this component stays a composition of parts.
 */

export function ChatPage() {
  // Present on /c/:sessionId, absent on "/". <Routes> keeps this component
  // mounted across the switch, so an in-flight stream survives navigation.
  const { sessionId } = useParams<{ sessionId?: string }>();
  const navigate = useNavigate();

  const sessions = useSessions();
  const documents = useDocuments();
  const { theme, setTheme } = useTheme();
  const credits = useCredits();

  const { createSession, refresh: refreshSessions } = sessions;
  const { initialised, sessions: sessionList, restoreLastSession, rememberSession } = sessions;

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [buyCreditsOpen, setBuyCreditsOpen] = useState(false);
  const [paymentsEnabled, setPaymentsEnabled] = useState(false);
  const [collapsed, setCollapsed] = useState(() => readSidebarCollapsed());

  useEffect(() => {
    writeSidebarCollapsed(collapsed);
  }, [collapsed]);

  // Credit purchases are optional: when disabled, the workspace shows no buy
  // affordances and behaves exactly as before payments existed.
  useEffect(() => {
    let cancelled = false;
    getPacks()
      .then((result) => {
        if (!cancelled) setPaymentsEnabled(result.enabled);
      })
      .catch(() => {
        // Availability is non-critical; chat continues normally.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  /**
   * Resolves the session to stream into, creating one on first send so an
   * abandoned empty session never lands in the sidebar.
   */
  const ensureSession = useCallback(async (): Promise<string> => {
    if (sessionId) return sessionId;
    const created = await createSession();
    void refreshSessions();
    navigate(`/c/${created.id}`, { replace: true });
    return created.id;
  }, [sessionId, createSession, refreshSessions, navigate]);

  const chat = useChat({
    sessionId: sessionId ?? null,
    ensureSession,
    onTurnComplete: () => {
      // Reordering the sidebar by recency is only correct after a turn lands.
      void refreshSessions();
    },
    onUsage: (usage) => credits.applyBalance(usage.balance),
  });

  // A 402 means the displayed balance is stale or the trial has run out.
  useEffect(() => {
    if (chat.error?.isInsufficientCredits) void credits.refresh();
  }, [chat.error, credits.refresh]);

  /*
   * Restore the last conversation on a cold load. The id is also in the URL,
   * so this only applies when the app is opened at the root path.
   */
  const [restored, setRestored] = useState(false);
  useEffect(() => {
    if (restored || sessionId || !initialised) return;
    setRestored(true);
    if (sessionList.length === 0) return;

    const last = restoreLastSession();
    const exists = last !== null && sessionList.some((s) => s.id === last);
    navigate(exists ? `/c/${last}` : `/c/${sessionList[0].id}`, { replace: true });
  }, [restored, sessionId, initialised, sessionList, restoreLastSession, navigate]);

  /*
   * Remember the active session so a reload returns to the same conversation.
   * Only written when a session is actually active -- clearing on "/" would
   * wipe the stored id before the restore effect above gets to read it.
   */
  useEffect(() => {
    if (sessionId) rememberSession(sessionId);
  }, [sessionId, rememberSession]);

  /*
   * Drawer behaviour: Escape closes it, focus moves into it on open and
   * returns to the trigger on close.
   */
  const drawerRef = useRef<HTMLDivElement>(null);
  const drawerTriggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!drawerOpen) return;

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        setDrawerOpen(false);
        return;
      }
      if (event.key !== 'Tab') return;

      // Keep Tab inside the drawer while it is open, matching the modal.
      const focusable = Array.from(
        drawerRef.current?.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ) ?? [],
      ).filter((el) => el.offsetParent !== null);
      if (focusable.length === 0) return;

      const first = focusable[0];
      const last = focusable[focusable.length - 1];

      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', onKeyDown);
    const raf = requestAnimationFrame(() => {
      drawerRef.current?.querySelector<HTMLElement>('button')?.focus();
    });

    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener('keydown', onKeyDown);
      drawerTriggerRef.current?.focus();
    };
  }, [drawerOpen]);

  // Crossing into the desktop layout makes the drawer redundant; close it so
  // it cannot reopen hidden after the viewport shrinks again.
  useEffect(() => {
    if (!drawerOpen) return;
    const desktop = window.matchMedia('(min-width: 768px)');
    const onChange = () => {
      if (desktop.matches) setDrawerOpen(false);
    };
    desktop.addEventListener('change', onChange);
    return () => desktop.removeEventListener('change', onChange);
  }, [drawerOpen]);

  function handleNewChat() {
    setDrawerOpen(false);
    navigate('/');
  }

  function openSettings() {
    setDrawerOpen(false);
    setSettingsOpen(true);
  }

  async function handleDeleteSession(session: ChatSessionDto) {
    const removed = await sessions.removeSession(session.id);
    // Navigate only after the backend confirms the delete. On failure the row
    // stays in place and removeSession surfaces the reason.
    if (removed && session.id === sessionId) navigate('/', { replace: true });
  }

  async function handleDeleteDocument(document: DocumentDto) {
    await documents.remove(document.id);
  }

  const activeTitle =
    sessions.sessions.find((s) => s.id === sessionId)?.title ?? 'New chat';

  const retryable =
    chat.error !== null && !chat.error.isClientRejection && !chat.error.isConflict;

  const disabledHint = chat.preparing
    ? 'Starting your conversation…'
    : chat.loadingHistory
      ? 'Loading your conversation…'
      : 'Finish the current response first';

  return (
    <div className="flex h-full w-full overflow-hidden bg-app">
      {/* Collapsible static sidebar from the md breakpoint up. */}
      <aside
        id="desktop-sidebar"
        className={`hidden shrink-0 overflow-hidden transition-[width] duration-200 ease-out md:block ${
          collapsed ? 'w-16' : 'w-[264px]'
        }`}
      >
        <div className="h-full border-r border-line">
          <Sidebar
            sessions={sessions.sessions}
            activeSessionId={sessionId ?? null}
            sessionsLoading={sessions.loading}
            sessionsError={sessions.error}
            onSelectSession={(id) => navigate(`/c/${id}`)}
            onDeleteSession={handleDeleteSession}
            onRenameSession={sessions.renameSession}
            onNewChat={handleNewChat}
            onRetrySessions={() => void sessions.refresh()}
            documents={documents.documents}
            documentsLoading={documents.loading}
            documentsError={documents.error}
            uploadRejection={documents.rejection}
            uploading={documents.uploading}
            onUpload={documents.upload}
            onDeleteDocument={handleDeleteDocument}
            onDismissRejection={documents.dismissRejection}
            onRetryDocuments={() => void documents.refresh()}
            onOpenSettings={openSettings}
            collapsed={collapsed}
            onExpand={() => setCollapsed(false)}
          />
        </div>
      </aside>

      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-1.5 border-b border-line bg-app/80 px-2 backdrop-blur-sm sm:px-3">
          <Button
            ref={drawerTriggerRef}
            variant="ghost"
            size="sm"
            onClick={() => setDrawerOpen(true)}
            aria-label="Open navigation"
            aria-expanded={drawerOpen}
            className="md:hidden"
            icon={<IconMenu className="h-4 w-4" />}
          />

          <span className="hidden md:inline-flex">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setCollapsed((value) => !value)}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              aria-expanded={!collapsed}
              aria-controls="desktop-sidebar"
              icon={<IconSidebar className="h-4 w-4" />}
            />
          </span>

          <div className="flex min-w-0 flex-1 items-center gap-2">
            <h1 className="min-w-0 flex-1 truncate px-1 text-sm font-medium text-ink">
              {activeTitle}
            </h1>
          </div>

          {paymentsEnabled ? (
            <button
              type="button"
              onClick={() => setBuyCreditsOpen(true)}
              className="shrink-0 whitespace-nowrap rounded-full border border-line px-2 py-0.5 text-[11px] tabular-nums text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
              title="Buy credits"
              aria-label={
                credits.balance === null
                  ? 'Credit balance loading. Buy credits'
                  : `Credit balance: ${credits.balance} credits. Buy credits`
              }
            >
              {credits.balance ?? '—'} credits
            </button>
          ) : (
            <span
              className="shrink-0 whitespace-nowrap rounded-full border border-line px-2 py-0.5 text-[11px] tabular-nums text-ink-soft"
              title="Credit balance"
              aria-label={
                credits.balance === null
                  ? 'Credit balance loading'
                  : `Credit balance: ${credits.balance} credits`
              }
            >
              {credits.balance ?? '—'} credits
            </span>
          )}

          {(chat.sending || chat.preparing) && (
            <span
              className="shrink-0 pr-1 text-[11px] text-ink-muted"
              role="status"
              aria-live="polite"
            >
              {chat.preparing ? 'Starting' : 'Responding'}
            </span>
          )}
        </header>

        <EmailVerificationNotice required={chat.error?.isEmailNotVerified ?? false} />

        {chat.historyError && (
          <div className="px-3 pt-3 sm:px-5">
            <Notice title="Could not load this conversation" onRetry={() => void chat.reload()}>
              {chat.historyError.message}
            </Notice>
          </div>
        )}

        {chat.error && !chat.error.isEmailNotVerified && (
          <div className="px-3 pt-3 sm:px-5">
            <Notice
              title={
                chat.error.isNetworkError
                  ? 'Unable to connect'
                  : chat.error.isAuthError
                    ? 'Sign in again'
                    : chat.error.isInsufficientCredits
                      ? 'Not enough credits'
                      : chat.error.isConflict
                        ? 'Turn still in progress'
                      : chat.error.isValidationError
                        ? 'Invalid request'
                        : 'Request failed'
              }
              onRetry={retryable ? () => void chat.retry() : undefined}
              onDismiss={chat.clearError}
              retryLabel={chat.needsResume ? 'Resume' : 'Retry'}
            >
              {chat.error.message}
              {chat.interrupted && chat.hasPartialAnswer && ' Your partial response was kept.'}
              {chat.error.isInsufficientCredits && paymentsEnabled && (
                <div className="mt-2">
                  <Button
                    variant="solid"
                    size="sm"
                    onClick={() => setBuyCreditsOpen(true)}
                  >
                    Buy credits
                  </Button>
                </div>
              )}
            </Notice>
          </div>
        )}

        {/* Shown when a turn is stopped or recovered from history, so the user
            always has an explicit way to continue it with the same turn_id.
            A conflict notice can coexist: it explains why a send was refused,
            while this notice offers the action that resolves it. */}
        {(!chat.error || chat.error.isConflict) && chat.needsResume && (
          <div className="px-3 pt-3 sm:px-5">
            <Notice
              tone="warning"
              title={chat.interrupted ? 'Response stopped' : 'Response not finished'}
              onRetry={() => void chat.retry()}
              retryLabel={chat.interrupted ? 'Resume' : 'Retry'}
            >
              {chat.interrupted
                ? chat.hasPartialAnswer
                  ? 'The previous response was stopped before it finished. The partial answer above was kept; resume it to complete this turn.'
                  : 'This turn was interrupted and no partial answer was saved. Resume it to generate the response with the same question.'
                : 'The last turn has no saved answer. Retry it before asking a new question.'}
            </Notice>
          </div>
        )}

        <MessageList
          conversationId={sessionId ?? null}
          messages={chat.messages}
          loading={chat.loadingHistory}
          hasSession={sessionId !== undefined}
          hasOlder={chat.nextBeforeSeq !== null}
          loadingOlder={chat.loadingOlder}
          olderError={chat.olderError?.message ?? null}
          onLoadOlder={() => void chat.loadOlder()}
          emptyAction={
            documents.documents.length === 0 ? (
              <p className="text-[11px] text-ink-muted">
                Add a document from the sidebar to get started.
              </p>
            ) : undefined
          }
        />

        <MessageComposer
          streaming={chat.sending}
          disabled={chat.loadingHistory || chat.needsResume || chat.preparing}
          disabledHint={disabledHint}
          draft={chat.draft}
          onDraftConsumed={chat.clearDraft}
          onSend={(question) => void chat.sendMessage(question)}
          onStop={chat.stop}
        />

        <footer className="flex shrink-0 items-center justify-center gap-3 border-t border-line px-3 py-1.5 text-[11px] text-ink-muted">
          <Link to="/pricing" className="underline-offset-2 hover:text-ink hover:underline">
            Pricing
          </Link>
          <Link
            to="/refund-policy"
            className="underline-offset-2 hover:text-ink hover:underline"
          >
            Refund policy
          </Link>
        </footer>
      </main>

      {/* Drawer navigation below the md breakpoint. */}
      {drawerOpen && (
        <div className="fixed inset-0 z-40 md:hidden">
          <div
            className="absolute inset-0 bg-[var(--overlay)]"
            onClick={() => setDrawerOpen(false)}
            aria-hidden="true"
          />
          <div
            ref={drawerRef}
            role="dialog"
            aria-modal="true"
            aria-label="Navigation"
            className="absolute inset-y-0 left-0 w-[85%] max-w-[300px] animate-drawer-in shadow-[0_0_48px_-12px_rgb(0_0_0/0.6)]"
          >
            <Sidebar
              sessions={sessions.sessions}
              activeSessionId={sessionId ?? null}
              sessionsLoading={sessions.loading}
              sessionsError={sessions.error}
              onSelectSession={(id) => navigate(`/c/${id}`)}
              onDeleteSession={handleDeleteSession}
              onRenameSession={sessions.renameSession}
              onNewChat={handleNewChat}
              onRetrySessions={() => void sessions.refresh()}
              documents={documents.documents}
              documentsLoading={documents.loading}
              documentsError={documents.error}
              uploadRejection={documents.rejection}
              uploading={documents.uploading}
              onUpload={documents.upload}
              onDeleteDocument={handleDeleteDocument}
              onDismissRejection={documents.dismissRejection}
              onRetryDocuments={() => void documents.refresh()}
              onOpenSettings={openSettings}
              onClose={() => setDrawerOpen(false)}
            />
          </div>
        </div>
      )}

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        theme={theme}
        onThemeChange={setTheme}
      />

      {paymentsEnabled && (
        <BuyCreditsModal
          open={buyCreditsOpen}
          onClose={() => setBuyCreditsOpen(false)}
          onCreditsChanged={credits.refresh}
        />
      )}
    </div>
  );
}
