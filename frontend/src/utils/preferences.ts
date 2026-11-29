/**
 * Persisted interface preferences.
 *
 * localStorage can throw (private browsing, disabled storage), so every read
 * falls back to a default and every write is best-effort. Keys are shared with
 * the boot script in index.html, which applies the theme before first paint.
 */

export type Theme = 'dark' | 'light';

const THEME_KEY = 'memora.theme';
const SIDEBAR_KEY = 'memora.sidebarCollapsed';

export function readTheme(): Theme {
  try {
    return window.localStorage.getItem(THEME_KEY) === 'light' ? 'light' : 'dark';
  } catch {
    return 'dark';
  }
}

export function writeTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_KEY, theme);
  } catch {
    // A preference that cannot be persisted still applies to this tab.
  }
}

export function readSidebarCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_KEY) === 'true';
  } catch {
    return false;
  }
}

export function writeSidebarCollapsed(collapsed: boolean): void {
  try {
    window.localStorage.setItem(SIDEBAR_KEY, collapsed ? 'true' : 'false');
  } catch {
    // Ignore storage failures; the state still works for this session.
  }
}
