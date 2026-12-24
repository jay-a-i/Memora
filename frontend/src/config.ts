/**
 * Runtime configuration.
 *
 * All environment access is funnelled through this module so the rest of the
 * app never touches import.meta.env directly.
 */

type EnvSource = Record<string, unknown>;

function readEnv(env: EnvSource, key: string): string {
  const value = env[key];
  return typeof value === 'string' ? value.trim() : '';
}

const CONFIGURED_BASE_URL = readEnv(import.meta.env, 'VITE_API_BASE_URL');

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

/**
 * Build-time operator details for the public legal and contact pages.
 *
 * These are intentionally read at build time (Vite slices import.meta.env into
 * the bundle). No personal details are committed to the repository: the real
 * values belong in the deployment build environment.
 */
export const REQUIRED_OPERATOR_ENV_KEYS = [
  'VITE_OPERATOR_NAME',
  'VITE_SUPPORT_EMAIL',
  'VITE_OPERATOR_ADDRESS',
  'VITE_JURISDICTION_CITY',
] as const;

export interface OperatorConfig {
  /** Public product name; defaults to "Memora". */
  productName: string;
  /** Operator's name or clearly marked placeholder when not configured. */
  name: string;
  /** Support email address or clearly marked placeholder. */
  supportEmail: string;
  /** Postal address or clearly marked placeholder. */
  address: string;
  /** Optional phone number; empty string when not configured. */
  phone: string;
  /** City whose courts have jurisdiction under the Terms, or placeholder. */
  jurisdictionCity: string;
  /** Hosting region shown in the Privacy Policy, or null when not configured. */
  hostingRegion: string | null;
  /** True when supportEmail is a configured value rather than a placeholder. */
  hasSupportEmail: boolean;
  /** True when phone has been configured. */
  hasPhone: boolean;
}

export function resolveOperatorConfig(env: EnvSource): OperatorConfig {
  const productName = readEnv(env, 'VITE_PRODUCT_NAME') || 'Memora';
  const name = readEnv(env, 'VITE_OPERATOR_NAME');
  const supportEmail = readEnv(env, 'VITE_SUPPORT_EMAIL');
  const address = readEnv(env, 'VITE_OPERATOR_ADDRESS');
  const phone = readEnv(env, 'VITE_OPERATOR_PHONE');
  const jurisdictionCity = readEnv(env, 'VITE_JURISDICTION_CITY');
  const hostingRegion = readEnv(env, 'VITE_HOSTING_REGION');

  return {
    productName,
    name: name || '[SET VITE_OPERATOR_NAME]',
    supportEmail: supportEmail || '[SET VITE_SUPPORT_EMAIL]',
    address: address || '[SET VITE_OPERATOR_ADDRESS]',
    phone,
    jurisdictionCity: jurisdictionCity || '[SET VITE_JURISDICTION_CITY]',
    hostingRegion: hostingRegion || null,
    hasSupportEmail: supportEmail.length > 0,
    hasPhone: phone.length > 0,
  };
}

export const operator = resolveOperatorConfig(import.meta.env);

/** Mirrors settings.ALLOWED_EXTENSIONS so the client can reject early. */
export const ALLOWED_EXTENSIONS = ['.pdf', '.txt', '.md', '.docx'] as const;

/** Mirrors settings.MAX_UPLOAD_BYTES (25 MB). */
export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;

/** Mirrors ChatMessageInputSchema.content max_length in the backend. */
export const MAX_MESSAGE_CHARS = 20_000;

export const ACCEPTED_UPLOAD_ATTRIBUTE = ALLOWED_EXTENSIONS.join(',');
