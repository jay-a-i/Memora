/**
 * Authentication endpoints.
 *
 * Mirrors backend/api/v1/endpoints/auth.py. Session state lives entirely in
 * the backend's HttpOnly cookie; these functions never persist a token.
 */

import { http } from './client';
import type { UserMetadataDto, UserResponseDto, VerificationResponseDto } from '../types/api';

/** GET /auth/me -> the current user, or 401 when the session is invalid. */
export function getCurrentUser(): Promise<UserMetadataDto> {
  return http.get<UserMetadataDto>('/auth/me');
}

/** POST /auth/login -> sets the session cookie and returns the user. */
export function login(usernameOrEmail: string, password: string): Promise<UserResponseDto> {
  return http.post<UserResponseDto>('/auth/login', { username_or_email: usernameOrEmail, password });
}

/** POST /auth/signup -> creates the user, signs them in, sends verification. */
export function signup(username: string, email: string, password: string): Promise<UserResponseDto> {
  return http.post<UserResponseDto>('/auth/signup', { username, email, password });
}

/** POST /auth/logout -> revokes only the current session. */
export function logout(): Promise<void> {
  return http.post<void>('/auth/logout', {});
}

/** POST /auth/logout-all -> revokes every live session for the user. */
export function logoutAll(): Promise<void> {
  return http.post<void>('/auth/logout-all', {});
}

/** POST /auth/resend-verification -> sends a fresh verification link. */
export function resendVerification(): Promise<VerificationResponseDto> {
  return http.post<VerificationResponseDto>('/auth/resend-verification', {});
}

/** POST /auth/forgot-password -> requests a reset link. The response is generic. */
export function forgotPassword(email: string): Promise<VerificationResponseDto> {
  return http.post<VerificationResponseDto>('/auth/forgot-password', { email });
}

/** POST /auth/reset-password -> consumes the emailed token and sets a new password. */
export function resetPassword(
  token: string,
  newPassword: string,
  confirmPassword: string,
): Promise<VerificationResponseDto> {
  return http.post<VerificationResponseDto>('/auth/reset-password', {
    token,
    new_password: newPassword,
    confirm_password: confirmPassword,
  });
}

/** POST /auth/verify-email -> consumes the token from the emailed link. */
export function verifyEmail(token: string): Promise<VerificationResponseDto> {
  return http.post<VerificationResponseDto>('/auth/verify-email', { token });
}

/**
 * DELETE /auth/account -> permanently deletes the account and all owned data.
 *
 * The backend verifies the current password in the request body. A wrong
 * password returns 403; 401 still means the session expired, so the global
 * unauthorized handler must run for this path.
 */
export function deleteAccount(password: string): Promise<void> {
  return http.delete<void>('/auth/account', { password });
}
