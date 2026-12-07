import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from 'react';
import { createPortal } from 'react-dom';
import {
  IconCheck,
  IconClose,
  IconEdit,
  IconEllipsis,
  IconTrash,
} from '../components/ui/Icon';
import type { ChatSessionDto } from '../types/api';

/**
 * One row in the session list.
 *
 * The active session is distinguished by a raised surface, a subtle left rule
 * and full-strength text; inactive rows are muted. The overflow menu is always
 * visible (not hover-only) and is rendered in a portal so it is never clipped
 * by the sidebar's scroll container. Rename edits the title directly in the
 * row.
 */

interface SessionItemProps {
  session: ChatSessionDto;
  active: boolean;
  onSelect: (id: string) => void;
  onDelete: (session: ChatSessionDto) => void;
  onRename: (id: string, title: string) => Promise<boolean>;
}

/** "New Chat" is the backend's placeholder title; the first question is better. */
function isPlaceholderTitle(title: string): boolean {
  return title.trim().toLowerCase() === 'new chat';
}

function relativeTime(iso: string | null): string {
  if (!iso) return '';
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';

  const seconds = Math.round((Date.now() - then) / 1000);
  if (seconds < 60) return 'just now';

  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;

  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;

  const days = Math.round(hours / 24);
  if (days < 7) return `${days}d ago`;

  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

interface MenuPosition {
  top: number;
  left: number;
}

export function SessionItem({
  session,
  active,
  onSelect,
  onDelete,
  onRename,
}: SessionItemProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPosition, setMenuPosition] = useState<MenuPosition | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const errorId = useId();

  const label = isPlaceholderTitle(session.title)
    ? 'Untitled conversation'
    : session.title;

  function openMenu() {
    const button = menuButtonRef.current;
    if (!button) return;

    const rect = button.getBoundingClientRect();
    const width = 160;
    const estimatedHeight = 84;
    const left = Math.min(
      Math.max(8, rect.right - width),
      Math.max(8, window.innerWidth - width - 8),
    );
    const top =
      rect.bottom + estimatedHeight + 8 <= window.innerHeight
        ? rect.bottom + 4
        : Math.max(8, rect.top - estimatedHeight - 4);

    setMenuPosition({ top, left });
    setMenuOpen(true);
  }

  function closeMenu(restoreFocus = false) {
    setMenuOpen(false);
    if (restoreFocus) {
      requestAnimationFrame(() => menuButtonRef.current?.focus());
    }
  }

  function startRename() {
    setMenuOpen(false);
    setDraft(session.title);
    setError(null);
    setRenaming(true);
  }

  function cancelRename() {
    if (pending) return;
    setRenaming(false);
    setDraft('');
    setError(null);
    requestAnimationFrame(() => menuButtonRef.current?.focus());
  }

  async function commitRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    const title = draft.trim();
    if (!title) {
      setError('Enter a title for this conversation.');
      return;
    }

    if (title === session.title) {
      setRenaming(false);
      setDraft('');
      setError(null);
      return;
    }

    setPending(true);
    setError(null);
    const renamed = await onRename(session.id, title);
    setPending(false);

    if (renamed) {
      setRenaming(false);
      setDraft('');
      requestAnimationFrame(() => menuButtonRef.current?.focus());
    } else {
      setError('Could not rename this conversation.');
    }
  }

  // Focus the input as soon as the inline editor appears.
  useEffect(() => {
    if (!renaming) return;
    const frame = requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    });
    return () => cancelAnimationFrame(frame);
  }, [renaming]);

  // Outside click, Escape, scroll and resize close the portal menu.
  useEffect(() => {
    if (!menuOpen) return;

    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node;
      if (menuRef.current?.contains(target)) return;
      if (menuButtonRef.current?.contains(target)) return;
      closeMenu();
    }

    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeMenu(true);
      }
    }

    function onViewportChange() {
      closeMenu();
    }

    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('scroll', onViewportChange, true);
    window.addEventListener('resize', onViewportChange);

    const frame = requestAnimationFrame(() => {
      menuRef.current
        ?.querySelector<HTMLElement>('[role="menuitem"]')
        ?.focus();
    });

    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scroll', onViewportChange, true);
      window.removeEventListener('resize', onViewportChange);
    };
  }, [menuOpen]);

  function onMenuKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const items = Array.from(
      menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [],
    );
    if (items.length === 0) return;

    const currentIndex = items.indexOf(document.activeElement as HTMLElement);

    if (event.key === 'ArrowDown') {
      event.preventDefault();
      const nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % items.length;
      items[nextIndex].focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      const previousIndex =
        currentIndex < 0 ? items.length - 1 : (currentIndex - 1 + items.length) % items.length;
      items[previousIndex].focus();
    } else if (event.key === 'Home') {
      event.preventDefault();
      items[0].focus();
    } else if (event.key === 'End') {
      event.preventDefault();
      items[items.length - 1].focus();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      closeMenu(true);
    } else if (event.key === 'Tab') {
      closeMenu();
    }
  }

  return (
    <div
      className={`group relative flex items-center rounded-lg transition-colors ${
        active ? 'bg-surface-hover' : 'hover:bg-surface-raised'
      }`}
    >
      {active && (
        <span
          aria-hidden="true"
          className="absolute inset-y-2 left-0 w-[2px] rounded-full bg-ink-muted"
        />
      )}

      {renaming ? (
        <form
          onSubmit={commitRename}
          className="flex min-w-0 flex-1 flex-col gap-1 py-1.5 pl-3 pr-2"
        >
          <div className="flex items-center gap-1">
            <input
              ref={inputRef}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              aria-label="Conversation title"
              aria-invalid={error !== null}
              aria-describedby={error ? errorId : undefined}
              maxLength={255}
              disabled={pending}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.preventDefault();
                  cancelRename();
                }
              }}
              className="min-w-0 flex-1 rounded-md border border-line bg-app px-2 py-1 text-[13px] text-ink outline-none focus:border-ink-muted"
            />
            <button
              type="submit"
              disabled={pending}
              aria-label="Save conversation title"
              className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
            >
              <IconCheck className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={cancelRename}
              disabled={pending}
              aria-label="Cancel renaming"
              className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
            >
              <IconClose className="h-3.5 w-3.5" />
            </button>
          </div>
          {error && (
            <p id={errorId} className="text-[10px] leading-tight text-danger">
              {error}
            </p>
          )}
        </form>
      ) : (
        <>
          <button
            type="button"
            onClick={() => onSelect(session.id)}
            aria-current={active ? 'page' : undefined}
            className="flex min-w-0 flex-1 flex-col items-start gap-0.5 rounded-lg py-2 pl-3 pr-9 text-left"
          >
            <span
              className={`w-full truncate text-[13px] leading-tight ${
                active ? 'font-medium text-ink' : 'text-ink-soft'
              }`}
            >
              {label}
            </span>
            <span className="tabular-nums text-[11px] text-ink-muted">
              {relativeTime(session.updated_at)}
            </span>
          </button>

          <button
            ref={menuButtonRef}
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              if (menuOpen) closeMenu();
              else openMenu();
            }}
            aria-label={`Conversation options: ${label}`}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            className="absolute right-1 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
          >
            <IconEllipsis className="h-4 w-4" />
          </button>
        </>
      )}

      {menuOpen &&
        menuPosition &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label={`Conversation options: ${label}`}
            style={{ top: menuPosition.top, left: menuPosition.left }}
            onKeyDown={onMenuKeyDown}
            className="fixed z-50 w-40 rounded-lg border border-line bg-surface p-1 shadow-[0_12px_32px_-12px_rgb(0_0_0/0.6)]"
          >
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={startRename}
              className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
            >
              <IconEdit className="h-3.5 w-3.5" />
              Rename
            </button>
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={() => {
                closeMenu();
                onDelete(session);
              }}
              className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs text-danger transition-colors hover:bg-danger-surface"
            >
              <IconTrash className="h-3.5 w-3.5" />
              Delete
            </button>
          </div>,
          document.body,
        )}
    </div>
  );
}
