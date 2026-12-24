import { createLogger, defineConfig, loadEnv } from 'vite';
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

    // Public legal/contact pages show clearly marked placeholders when these
    // are missing, so a miss is visible in one warning without failing the build.
    const requiredOperatorKeys: ReadonlyArray<readonly [key: string, label: string]> = [
      ['VITE_OPERATOR_NAME', 'operator name'],
      ['VITE_SUPPORT_EMAIL', 'support email'],
      ['VITE_OPERATOR_ADDRESS', 'operator address'],
      ['VITE_JURISDICTION_CITY', 'jurisdiction city'],
    ];
    const missingOperatorKeys = requiredOperatorKeys.filter(
      ([key]) => !env[key]?.trim(),
    );
    if (missingOperatorKeys.length > 0) {
      createLogger().warn(
        `[legal] Missing operator build variables: ${missingOperatorKeys
          .map(([key, label]) => `${key} (${label})`)
          .join(', ')}. The public legal and contact pages will display clearly marked placeholders until these build-time variables are set; redeploy after setting them.`,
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
