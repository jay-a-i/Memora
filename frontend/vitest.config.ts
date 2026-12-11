import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

/**
 * Focused hook tests only. They run in jsdom because the polling hook owns
 * timers and React state; no application component is rendered, so the
 * production Vite config stays untouched.
 */
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    include: ['tests/**/*.test.{ts,tsx}'],
    restoreMocks: true,
  },
});
