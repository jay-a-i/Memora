import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import { useAuth } from '../auth/AuthContext';
import { ApiError } from '../api/client';
import { FormError } from '../components/ui/FormError';
import { IconChevron, IconLogout, IconSettings } from '../components/ui/Icon';

interface ProfileMenuProps {
  collapsed: boolean;
  onOpenSettings: () => void;
}

interface MenuPosition {
  left: number;
  bottom: number;
  width: number;
}

const MENU_WIDTH = 224;

/**
 * Profile button pinned to the bottom of the sidebar.
 *
 * The menu is rendered into a portal with fixed coordinates so it can never be
 * clipped by the sidebar's overflow container, including in the collapsed rail.
 */
export function ProfileMenu({ collapsed, onOpenSettings }: ProfileMenuProps) {
  const { user, logout } = useAuth();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState<MenuPosition | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const username = user?.username ?? '';
  const initial = username.trim().charAt(0).toUpperCase() || '?';

  function openMenu() {
    const rect = triggerRef.current?.getBoundingClientRect();
    if (!rect) return;

    const left = Math.max(8, Math.min(rect.left, window.innerWidth - MENU_WIDTH - 8));
    setPosition({
      left,
      bottom: Math.max(8, window.innerHeight - rect.top + 8),
      width: MENU_WIDTH,
    });
    setOpen(true);
  }

  useEffect(() => {
    if (!open) return;

    const close = () => setOpen(false);
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (menuRef.current?.contains(target) || triggerRef.current?.contains(target)) return;
      close();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        close();
        triggerRef.current?.focus();
        return;
      }

      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;

      const items = Array.from(
        menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([disabled])') ?? [],
      );
      if (items.length === 0) return;

      event.preventDefault();
      const current = items.indexOf(document.activeElement as HTMLElement);
      const delta = event.key === 'ArrowDown' ? 1 : -1;
      const next = (current + delta + items.length) % items.length;
      items[next].focus();
    };

    const raf = requestAnimationFrame(() => {
      menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    });

    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', close, true);

    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener('pointerdown', onPointerDown, true);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', close, true);
    };
  }, [open]);

  async function handleLogout() {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await logout();
    } catch (cause) {
      setError(
        cause instanceof ApiError ? cause.message : 'Could not sign out. Please try again.',
      );
      setPending(false);
    }
  }

  const triggerClass = collapsed
    ? 'flex h-9 w-9 items-center justify-center rounded-full bg-surface-raised text-xs font-semibold text-ink transition-colors hover:bg-surface-hover'
    : 'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-surface-hover';

  const style: CSSProperties | undefined = position
    ? { position: 'fixed', left: position.left, bottom: position.bottom, width: position.width }
    : undefined;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => (open ? setOpen(false) : openMenu())}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={collapsed ? 'Account menu' : undefined}
        title={collapsed ? 'Account' : undefined}
        className={triggerClass}
      >
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-surface-raised text-[11px] font-semibold text-ink">
          {initial}
        </span>

        {!collapsed && (
          <>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-xs font-medium text-ink">{username}</span>
              <span className="block text-[10px] text-ink-muted">Account</span>
            </span>
            <IconChevron className="h-3 w-3 shrink-0 -rotate-90 text-ink-muted" />
          </>
        )}
      </button>

      {open &&
        position &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label="Account"
            style={style}
            className="z-[60] overflow-hidden rounded-xl border border-line bg-surface p-1 shadow-[0_18px_48px_-16px_rgb(0_0_0/0.55)]"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onOpenSettings();
              }}
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
            >
              <IconSettings className="h-4 w-4" />
              Settings
            </button>

            <button
              type="button"
              role="menuitem"
              onClick={handleLogout}
              disabled={pending}
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-60"
            >
              <IconLogout className="h-4 w-4" />
              {pending ? 'Signing out...' : 'Log out'}
            </button>

            {error && (
              <div className="px-1 pb-1 pt-1.5">
                <FormError>{error}</FormError>
              </div>
            )}
          </div>,
          document.body,
        )}
    </>
  );
}
