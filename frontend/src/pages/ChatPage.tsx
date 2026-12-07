import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Sidebar } from '../sidebar/Sidebar';
import { MessageList } from '../components/chat/MessageList';
import { MessageComposer } from '../components/chat/MessageComposer';
import { ToolActivity } from '../components/chat/ToolActivity';
import { Button } from '../components/ui/Button';
import { Notice } from '../components/ui/Notice';
import { IconCheck, IconClose, IconEdit, IconMenu, IconSidebar } from '../components/ui/Icon';
import { ApiError } from '../api/client';
import { useChat } from '../hooks/useChat';
import { useSessions } from '../hooks/useSessions';
import { useDocuments } from '../hooks/useDocuments';
import { useTheme } from '../hooks/useTheme';
import { SettingsModal } from '../components/settings/SettingsModal';
import { readSidebarCollapsed, writeSidebarCollapsed } from '../utils/preferences';
import { renameSession } from '../api/chat';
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

  const { createSession, refresh: refreshSessions } = sessions;
  const { initialised, sessions: sessionList, restoreLastSession, rememberSession } = sessions;

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(() => readSidebarCollapsed());
  const [renameMode, setRenameMode] = useState(false);
  const [renameDraft, setRenameDraft] = useState('');
  const [renamePending, setRenamePending] = useState(false);
  const [renameError, setRenameError] = useState<string | null>(null);
  const [localTitle, setLocalTitle] = useState<string | null>(null);

  useEffect(() => {
    writeSidebarCollapsed(collapsed);
  }, [collapsed]);

  // A rename belongs to one conversation; clear it when navigation changes
  // sessions so the next title is never overwritten by an optimistic value.
  useEffect(() => {
    setRenameMode(false);
    setRenameDraft('');
    setRenamePending(false);
    setRenameError(null);
    setLocalTitle(null);
  }, [sessionId]);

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
  });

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
    localTitle ?? sessions.sessions.find((s) => s.id === sessionId)?.title ?? 'New chat';

  function startRename() {
    setRenameDraft(activeTitle);
    setRenameError(null);
    setRenameMode(true);
  }

  function cancelRename() {
    setRenameMode(false);
    setRenameDraft('');
    setRenameError(null);
  }

  async function commitRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!sessionId || renamePending) return;

    const title = renameDraft.trim();
    if (!title) {
      setRenameError('Enter a title for this conversation.');
      return;
    }
    if (title === activeTitle) {
      cancelRename();
      return;
    }

    const previousTitle = localTitle;
    setRenamePending(true);
    setRenameError(null);
    setLocalTitle(title);
    try {
      await renameSession(sessionId, { title });
      void sessions.refresh();
      setRenameMode(false);
      setRenameDraft('');
    } catch (cause) {
      setLocalTitle(previousTitle);
      setRenameError(
        cause instanceof ApiError ? cause.message : 'Could not rename this conversation.',
      );
    } finally {
      setRenamePending(false);
    }
  }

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

          <Button
            variant="ghost"
            size="sm"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={!collapsed}
            aria-controls="desktop-sidebar"
            className="hidden md:inline-flex"
            icon={<IconSidebar className="h-4 w-4" />}
          />

          {renameMode ? (
            <form
              onSubmit={commitRename}
              className="flex min-w-0 flex-1 items-center gap-1"
            >
              <input
                value={renameDraft}
                onChange={(event) => setRenameDraft(event.target.value)}
                aria-label="Conversation title"
                maxLength={255}
                autoFocus
                onFocus={(event) => event.currentTarget.select()}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') {
                    event.preventDefault();
                    cancelRename();
                  }
                }}
                className="min-w-0 flex-1 rounded-md border border-line bg-surface px-2 py-1 text-sm font-medium text-ink outline-none focus:border-ink-muted"
              />
              <Button
                type="submit"
                variant="ghost"
                size="sm"
                disabled={renamePending}
                aria-label="Save conversation title"
                className="h-7 w-7 p-0"
                icon={<IconCheck className="h-3.5 w-3.5" />}
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={cancelRename}
                disabled={renamePending}
                aria-label="Cancel renaming"
                className="h-7 w-7 p-0"
                icon={<IconClose className="h-3.5 w-3.5" />}
              />
            </form>
          ) : (
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <h1 className="min-w-0 flex-1 truncate px-1 text-sm font-medium text-ink">
                {activeTitle}
              </h1>
              <Button
                variant="ghost"
                size="sm"
                onClick={startRename}
                aria-label="Rename conversation"
                title="Rename conversation"
                className="h-7 w-7 shrink-0 p-0 text-ink-muted"
                icon={<IconEdit className="h-3.5 w-3.5" />}
              />
            </div>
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

        {renameError && (
          <div
            role="alert"
            className="flex shrink-0 items-center justify-between gap-2 border-b border-danger-border bg-danger-surface px-3 py-1.5 text-[11px] text-danger"
          >
            <span>{renameError}</span>
            <button
              type="button"
              onClick={() => setRenameError(null)}
              className="rounded px-1 font-medium underline underline-offset-2"
            >
              Dismiss
            </button>
          </div>
        )}

        {chat.historyError && (
          <div className="px-3 pt-3 sm:px-5">
            <Notice title="Could not load this conversation" onRetry={() => void chat.reload()}>
              {chat.historyError.message}
            </Notice>
          </div>
        )}

        {chat.error && (
          <div className="px-3 pt-3 sm:px-5">
            <Notice
              title={
                chat.error.isNetworkError
                  ? 'Unable to connect'
                  : chat.error.isAuthError
                    ? 'Sign in again'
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
          activitySlot={
            chat.activeTools.length > 0 || chat.completedTools.length > 0 ? (
              <ToolActivity
                active={chat.activeTools}
                completed={chat.completedTools}
                streaming={chat.sending}
              />
            ) : null
          }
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
    </div>
  );
}
