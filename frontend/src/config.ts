/**
 * Runtime configuration.
 *
 * All environment access is funnelled through this module so the rest of the
 * app never touches import.meta.env directly.
 */

const CONFIGURED_BASE_URL = import.meta.env.VITE_API_BASE_URL?.trim();

/*
 * A production bundle must not silently point at the developer's localhost.
 * `vite.config.ts` also fails the build, but this guard covers a bundle built
 * by another tool or a misconfigured deployment that bypassed it.
 */
if (!CONFIGURED_BASE_URL && import.meta.env.PROD) {
  throw new Error(
    'VITE_API_BASE_URL is required for production builds. Set it to the public API root, for example https://api.example.com/api/v1.',
  );
}

const BASE_URL = CONFIGURED_BASE_URL || 'http://localhost:8000/api/v1';

export const config = {
  baseUrl: BASE_URL.replace(/\/+$/, ''),
};

/** Mirrors settings.ALLOWED_EXTENSIONS so the client can reject early. */
export const ALLOWED_EXTENSIONS = ['.pdf', '.txt', '.md', '.docx'] as const;

/** Mirrors settings.MAX_UPLOAD_BYTES (25 MB). */
export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;

/** Mirrors ChatMessageInputSchema.content max_length in the backend. */
export const MAX_MESSAGE_CHARS = 20_000;

export const ACCEPTED_UPLOAD_ATTRIBUTE = ALLOWED_EXTENSIONS.join(',');
