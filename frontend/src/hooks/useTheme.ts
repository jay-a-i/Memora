import { useCallback, useEffect, useState } from 'react';
import { readTheme, writeTheme, type Theme } from '../utils/preferences';

/**
 * Dark/light theme state.
 *
 * The theme is written to <html data-theme> so CSS variables cascade to every
 * component. Dark is the default; the operating system preference is
 * deliberately ignored unless the user has chosen light.
 */
export function useTheme(): {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
} {
  const [theme, setTheme] = useState<Theme>(() => readTheme());

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    writeTheme(theme);
  }, [theme]);

  const toggleTheme = useCallback(() => {
    setTheme((current) => (current === 'dark' ? 'light' : 'dark'));
  }, []);

  return { theme, setTheme, toggleTheme };
}
