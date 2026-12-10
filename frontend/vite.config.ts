import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// Port 3000 matches the backend's default CORS_ORIGINS
// (backend/core/config.py: CORS_ORIGINS = ["http://localhost:3000"]).
// Vite's default of 5173 is not on that list, so the dev server would be
// blocked by the preflight on every /api/v1 request.
export default defineConfig(({ command, mode }) => {
  /*
   * The API root has no safe production default: a bundle pointing at
   * http://localhost:8000 would fail only after deployment. Fail `vite build`
   * instead of shipping a broken bundle. Development keeps the local fallback.
   */
  if (command === 'build') {
    const env = loadEnv(mode, '.', '');
    if (!env.VITE_API_BASE_URL?.trim()) {
      throw new Error(
        'VITE_API_BASE_URL is required for production builds. Set it to the public API root, for example https://api.example.com/api/v1.',
      );
    }
  }

  return {
    plugins: [react(), tailwindcss()],
    server: {
      port: 3000,
      strictPort: true,
    },
  };
});
