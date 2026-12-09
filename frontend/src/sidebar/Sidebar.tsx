import { useRef, useState } from 'react';
import { Button } from '../components/ui/Button';
import {
  IconChat,
  IconChevron,
  IconClose,
  IconCompose,
  IconDocument,
  IconUpload,
} from '../components/ui/Icon';
import { Notice } from '../components/ui/Notice';
import { Modal } from '../components/ui/Modal';
import { DocumentItem } from '../documents/DocumentItem';
import { DocumentSkeleton, EmptyState } from '../components/ui/Skeleton';
import { SessionList } from './SessionList';
import { UploadDocument } from '../documents/UploadDocument';
import { ProfileMenu } from './ProfileMenu';
import { ACCEPTED_UPLOAD_ATTRIBUTE } from '../config';
import type { ChatSessionDto, DocumentDto } from '../types/api';
import type { ApiError } from '../api/client';
import type { UploadRejection } from '../hooks/useDocuments';

/**
 * Application sidebar.
 *
 * Expanded, it follows the workspace order: brand, upload, uploaded files,
 * new chat, conversation history, then the pinned account button. Collapsed to
 * a rail on desktop, the same actions remain available as icons with native
 * tooltips. Both variants stay mounted and cross-fade while the shell animates
 * its width, so opening and closing never produces a blank panel.
 */

interface SidebarProps {
  sessions: ChatSessionDto[];
  activeSessionId: string | null;
  sessionsLoading: boolean;
  sessionsError: ApiError | null;
  onSelectSession: (id: string) => void;
  /** Runs after the delete is confirmed in the dialog. */
  onDeleteSession: (session: ChatSessionDto) => Promise<void>;
  /** Optimistically renames a conversation; resolves false on failure. */
  onRenameSession: (id: string, title: string) => Promise<boolean>;
  onNewChat: () => void;
  onRetrySessions: () => void;

  documents: DocumentDto[];
  documentsLoading: boolean;
  documentsError: ApiError | null;
  uploadRejection: UploadRejection | null;
  uploading: boolean;
  onUpload: (file: File) => Promise<boolean>;
  onDeleteDocument: (document: DocumentDto) => Promise<void>;
  onDismissRejection: () => void;
  onRetryDocuments: () => void;

  onOpenSettings: () => void;

  /** True when rendered as the narrow desktop rail. */
  collapsed?: boolean;
  /** Expands the desktop sidebar from a rail action. */
  onExpand?: () => void;

  /** True when rendered as a drawer; the close button is only shown then. */
  onClose?: () => void;
}

export function Sidebar(props: SidebarProps) {
  const {
    sessions,
    activeSessionId,
    sessionsLoading,
    sessionsError,
    onSelectSession,
    onDeleteSession,
    onRenameSession,
    onNewChat,
    onRetrySessions,
    documents,
    documentsLoading,
    documentsError,
    uploadRejection,
    uploading,
    onUpload,
    onDeleteDocument,
    onDismissRejection,
    onRetryDocuments,
    onOpenSettings,
    collapsed = false,
    onExpand,
    onClose,
  } = props;

  const [sessionPendingDelete, setSessionPendingDelete] = useState<ChatSessionDto | null>(null);
  const [documentPendingDelete, setDocumentPendingDelete] = useState<DocumentDto | null>(null);
  const [filesOpen, setFilesOpen] = useState(true);
  const railInputRef = useRef<HTMLInputElement>(null);

  async function confirmSessionDelete() {
    if (!sessionPendingDelete) return;
    const target = sessionPendingDelete;
    setSessionPendingDelete(null);
    await onDeleteSession(target);
  }

  async function confirmDocumentDelete() {
    if (!documentPendingDelete) return;
    const target = documentPendingDelete;
    setDocumentPendingDelete(null);
    await onDeleteDocument(target);
  }

  async function handleRailFile(files: FileList | null) {
    const file = files?.[0];
    if (!file) return;
    await onUpload(file);
  }

  return (
    <div className="relative h-full w-full bg-sidebar md:w-[264px]">
      {/* Expanded layout */}
      <div
        inert={collapsed || undefined}
        aria-hidden={collapsed || undefined}
        className={`absolute inset-y-0 left-0 flex w-full flex-col bg-sidebar transition-opacity duration-150 ${
          collapsed ? 'pointer-events-none opacity-0' : 'opacity-100'
        }`}
      >
        <header className="flex items-center justify-between px-4 pb-2 pt-4">
          <span className="text-[15px] font-semibold tracking-tight text-ink">Memora</span>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label="Close navigation"
              className="-mr-1 rounded-lg p-1 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
            >
              <IconClose className="h-4 w-4" />
            </button>
          )}
        </header>

        {/* Upload sits directly under the brand, as the primary first action. */}
        <UploadDocument onUpload={onUpload} uploading={uploading} />

        <section aria-label="Uploaded files" className="mt-1 shrink-0 border-t border-line">
          <button
            type="button"
            onClick={() => setFilesOpen((value) => !value)}
            aria-expanded={filesOpen}
            className="flex w-full items-center justify-between px-4 py-2.5 text-left transition-colors hover:bg-surface-raised"
          >
            <span className="text-[10px] font-semibold uppercase tracking-[0.09em] text-ink-muted">
              Uploaded Files
            </span>
            <span className="flex items-center gap-2">
              {documents.length > 0 && (
                <span className="tabular-nums text-[10px] text-ink-muted">
                  {documents.length}
                </span>
              )}
              <IconChevron
                className={`h-3 w-3 text-ink-muted transition-transform ${
                  filesOpen ? 'rotate-90' : ''
                }`}
              />
            </span>
          </button>

          {documentsError && (
            <div className="px-3 pb-2">
              <Notice
                title={
                  documentsError.isAuthError
                    ? 'Session expired'
                    : documentsError.isNetworkError || documentsError.status >= 500
                      ? 'Documents are temporarily unavailable'
                      : 'Unable to load documents'
                }
                onRetry={documentsError.isAuthError ? undefined : onRetryDocuments}
              >
                {documentsError.message}
                {(documentsError.isNetworkError ||
                  documentsError.status === 429 ||
                  documentsError.status >= 500) && (
                  <span className="mt-1 block text-ink-muted">
                    Retrying automatically. Your existing list is unchanged.
                  </span>
                )}
              </Notice>
            </div>
          )}

          {uploadRejection && (
            <div className="px-3 pb-2">
              <Notice tone="warning" title="Upload could not complete" onDismiss={onDismissRejection}>
                <span className="font-medium text-ink">{uploadRejection.filename}</span>
                <span className="mt-0.5 block">{uploadRejection.reason}</span>
              </Notice>
            </div>
          )}

          {filesOpen && (
            <div className="scrollbar-thin max-h-[26vh] min-h-0 overflow-y-auto">
              {documentsLoading ? (
                <div className="space-y-1 px-3 pb-2">
                  <DocumentSkeleton />
                  <DocumentSkeleton />
                </div>
              ) : documents.length === 0 ? (
                documentsError ? (
                  <p className="px-4 pb-3 text-xs leading-relaxed text-ink-muted">
                    The document list could not be loaded. Use “Try again” above;
                    this is not an empty library.
                  </p>
                ) : (
                  <EmptyState
                    title="No documents yet"
                    description="Upload a file and Memora will index it so you can ask questions about it."
                  />
                )
              ) : (
                <ul role="list" className="space-y-0.5 px-2 pb-2">
                  {documents.map((document) => (
                    <li key={document.id}>
                      <DocumentItem document={document} onDelete={setDocumentPendingDelete} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </section>

        <div className="border-t border-line px-3 py-2.5">
          <Button
            variant="subtle"
            onClick={onNewChat}
            icon={<IconCompose className="h-4 w-4" />}
            className="w-full justify-start"
          >
            New Chat
          </Button>
        </div>

        {/* The conversation list owns the remaining height and scrolls alone. */}
        <nav
          aria-label="Conversations"
          className="scrollbar-thin min-h-0 flex-1 overflow-y-auto border-t border-line pt-1"
        >
          <h2 className="px-4 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-[0.09em] text-ink-muted">
            Conversations
          </h2>

          {sessionsError && (
            <div className="px-3 pb-2">
              <Notice
                title={
                  sessionsError.isAuthError ? 'Please sign in again' : 'Unable to load conversations'
                }
                onRetry={onRetrySessions}
              >
                {sessionsError.message}
              </Notice>
            </div>
          )}

          <SessionList
            sessions={sessions}
            activeId={activeSessionId}
            loading={sessionsLoading}
            onSelect={(id) => {
              onSelectSession(id);
              onClose?.();
            }}
            onDelete={setSessionPendingDelete}
            onRename={onRenameSession}
            onNewChat={onNewChat}
          />
        </nav>

        {/* Pinned account control with the Settings / Log out menu. */}
        <div className="shrink-0 border-t border-line p-2">
          <ProfileMenu collapsed={false} onOpenSettings={onOpenSettings} />
        </div>
      </div>

      {/* Desktop rail */}
      <div
        inert={!collapsed || undefined}
        aria-hidden={!collapsed || undefined}
        className={`absolute inset-y-0 left-0 flex w-16 flex-col items-center bg-sidebar py-3 transition-opacity duration-150 ${
          collapsed ? 'opacity-100' : 'pointer-events-none opacity-0'
        }`}
      >
        <span
          title="Memora"
          className="flex h-8 w-8 items-center justify-center rounded-lg bg-surface-raised text-xs font-semibold text-ink"
        >
          M
        </span>

        <div className="mt-4 flex flex-col gap-1">
          <input
            ref={railInputRef}
            type="file"
            accept={ACCEPTED_UPLOAD_ATTRIBUTE}
            onChange={(event) => {
              void handleRailFile(event.target.files);
              event.target.value = '';
            }}
            disabled={uploading}
            className="sr-only"
            aria-label="Choose a document to upload"
          />

          <button
            type="button"
            title={uploading ? 'Uploading…' : 'Upload documents'}
            aria-label="Upload documents"
            onClick={() => railInputRef.current?.click()}
            disabled={uploading}
            className="flex h-9 w-9 items-center justify-center rounded-lg text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-60"
          >
            <IconUpload className="h-4 w-4" />
          </button>

          <button
            type="button"
            title={`Uploaded files${documents.length ? ` (${documents.length})` : ''}`}
            aria-label="Show uploaded files"
            onClick={onExpand}
            className="relative flex h-9 w-9 items-center justify-center rounded-lg text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
          >
            <IconDocument className="h-4 w-4" />
            {documents.length > 0 && (
              <span className="absolute right-0.5 top-0.5 h-1.5 w-1.5 rounded-full bg-ink-muted" />
            )}
          </button>

          <button
            type="button"
            title="New chat"
            aria-label="New chat"
            onClick={onNewChat}
            className="flex h-9 w-9 items-center justify-center rounded-lg text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
          >
            <IconCompose className="h-4 w-4" />
          </button>

          <button
            type="button"
            title="Show conversations"
            aria-label="Show conversations"
            onClick={onExpand}
            className="flex h-9 w-9 items-center justify-center rounded-lg text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
          >
            <IconChat className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-auto pt-2">
          <ProfileMenu collapsed onOpenSettings={onOpenSettings} />
        </div>
      </div>

      <Modal
        open={sessionPendingDelete !== null}
        onClose={() => setSessionPendingDelete(null)}
        title="Delete conversation?"
        description={
          sessionPendingDelete
            ? `"${sessionPendingDelete.title}" and all of its messages will be removed. This cannot be undone.`
            : undefined
        }
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setSessionPendingDelete(null)}>
            Cancel
          </Button>
          <Button variant="solid" onClick={confirmSessionDelete}>
            Delete
          </Button>
        </div>
      </Modal>

      <Modal
        open={documentPendingDelete !== null}
        onClose={() => setDocumentPendingDelete(null)}
        title="Delete document?"
        description={
          documentPendingDelete
            ? `"${documentPendingDelete.filename}" and its indexed chunks will be removed.`
            : undefined
        }
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setDocumentPendingDelete(null)}>
            Cancel
          </Button>
          <Button variant="solid" onClick={confirmDocumentDelete}>
            Delete
          </Button>
        </div>
      </Modal>
    </div>
  );
}
