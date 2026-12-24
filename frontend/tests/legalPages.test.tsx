import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { App } from '../src/App';
import { useAuth, type AuthContextValue } from '../src/auth/AuthContext';
import { resolveOperatorConfig } from '../src/config';
import { ForgotPasswordPage } from '../src/pages/ForgotPasswordPage';
import { LoginPage } from '../src/pages/LoginPage';
import { ResetPasswordPage } from '../src/pages/ResetPasswordPage';
import { SignupPage } from '../src/pages/SignupPage';

vi.mock('../src/auth/AuthContext', () => ({
  useAuth: vi.fn(),
}));

const useAuthMock = vi.mocked(useAuth);

function mockAuth(overrides: Partial<AuthContextValue> = {}): AuthContextValue {
  const value: AuthContextValue = {
    status: 'unauthenticated',
    user: null,
    authError: null,
    login: vi.fn().mockResolvedValue(undefined),
    signup: vi.fn().mockResolvedValue(undefined),
    logout: vi.fn().mockResolvedValue(undefined),
    logoutAll: vi.fn().mockResolvedValue(undefined),
    deleteAccount: vi.fn().mockResolvedValue(undefined),
    resendVerification: vi.fn().mockResolvedValue(''),
    verifyEmail: vi.fn().mockResolvedValue(''),
    refreshUser: vi.fn().mockResolvedValue(undefined),
    retryAuth: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
  useAuthMock.mockReturnValue(value);
  return value;
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const LEGAL_ROUTES = [
  {
    path: '/terms',
    heading: 'Terms of Service',
    title: 'Terms of Service — Memora',
    description:
      'The terms for using Memora, including accounts, credits and acceptable use.',
  },
  {
    path: '/privacy',
    heading: 'Privacy Policy',
    title: 'Privacy Policy — Memora',
    description:
      'How Memora handles your account data, documents, conversations and payments.',
  },
  {
    path: '/refund-policy',
    heading: 'Cancellation and Refund Policy',
    title: 'Cancellation and Refund Policy — Memora',
    description: 'How credit purchases, cancellations and refunds work for Memora.',
  },
  {
    path: '/contact',
    heading: 'Contact',
    title: 'Contact — Memora',
    description:
      'How to reach the operator of Memora for support, privacy or billing questions.',
  },
] as const;

const FOOTER_LINKS = [
  { name: 'Terms', href: '/terms' },
  { name: 'Privacy', href: '/privacy' },
  { name: 'Refund policy', href: '/refund-policy' },
  { name: 'Contact', href: '/contact' },
  { name: 'Pricing', href: '/pricing' },
] as const;

describe('public legal routes', () => {
  it.each(LEGAL_ROUTES)(
    'renders $path logged out with heading, title, meta description and footer',
    async ({ path, heading, title, description }) => {
      mockAuth();

      render(
        <MemoryRouter initialEntries={[path]}>
          <App />
        </MemoryRouter>,
      );

      expect(
        await screen.findByRole('heading', { level: 1, name: heading }),
      ).toBeTruthy();
      await waitFor(() => expect(document.title).toBe(title));
      expect(
        document.querySelector('meta[name="description"]')?.getAttribute('content'),
      ).toBe(description);

      const footerNav = screen.getByRole('navigation', { name: 'Legal and pricing' });
      for (const link of FOOTER_LINKS) {
        expect(within(footerNav).getByRole('link', { name: link.name }).getAttribute('href')).toBe(
          link.href,
        );
      }
    },
  );
});

describe('auth page footers', () => {
  it.each([
    ['LoginPage', LoginPage, 'Welcome back'],
    ['SignupPage', SignupPage, 'Create your account'],
    ['ForgotPasswordPage', ForgotPasswordPage, 'Reset your password'],
    ['ResetPasswordPage', ResetPasswordPage, 'Reset your password'],
  ])('shows legal and pricing links on %s', (_name, Page, heading) => {
    mockAuth();

    render(
      <MemoryRouter>
        <Page />
      </MemoryRouter>,
    );

    expect(screen.getByRole('heading', { level: 1, name: heading })).toBeTruthy();
    const footerNav = screen.getByRole('navigation', { name: 'Legal and pricing' });
    for (const link of FOOTER_LINKS) {
      expect(within(footerNav).getByRole('link', { name: link.name }).getAttribute('href')).toBe(
        link.href,
      );
    }
  });
});

describe('signup consent', () => {
  function fillForm() {
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'jdoe' } });
    fireEvent.change(screen.getByLabelText('Email'), {
      target: { value: 'jdoe@example.com' },
    });
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'correct horse battery' },
    });
    fireEvent.change(screen.getByLabelText('Confirm password'), {
      target: { value: 'correct horse battery' },
    });
  }

  it('links the consent text to the Terms and Privacy Policy and gates submit on agreement', async () => {
    const { signup } = mockAuth();

    render(
      <MemoryRouter>
        <SignupPage />
      </MemoryRouter>,
    );

    const checkbox = screen.getByRole('checkbox');
    const consentLabel = checkbox.closest('label');
    expect(consentLabel).not.toBeNull();
    const consent = within(consentLabel as HTMLLabelElement);
    expect(consent.getByRole('link', { name: 'Terms' }).getAttribute('href')).toBe('/terms');
    expect(consent.getByRole('link', { name: 'Privacy Policy' }).getAttribute('href')).toBe(
      '/privacy',
    );

    fillForm();
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));

    expect(
      screen.getByRole('alert').textContent,
    ).toBe('Please agree to the Terms and the Privacy Policy to continue.');
    expect(signup).not.toHaveBeenCalled();

    fireEvent.click(checkbox);
    expect((checkbox as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));

    await waitFor(() => {
      expect(signup).toHaveBeenCalledWith('jdoe', 'jdoe@example.com', 'correct horse battery');
    });
  });
});

describe('privacy hosting facts', () => {
  it('names AWS and Cloudflare Workers and omits a hosting region when none is configured', async () => {
    mockAuth();

    render(
      <MemoryRouter initialEntries={['/privacy']}>
        <App />
      </MemoryRouter>,
    );

    await screen.findByRole('heading', { level: 1, name: 'Privacy Policy' });
    expect(screen.getByText(/Amazon Web Services \(AWS\)/)).toBeTruthy();
    expect(screen.getByText(/Workers static assets and\s+DNS/)).toBeTruthy();
    expect(screen.queryByText(/Data is stored on servers in/)).toBeNull();
    expect(document.body.textContent).not.toMatch(/Oracle|Cloudflare Pages/);
  });
});

describe('operator config', () => {
  it('shows clearly marked placeholders instead of undefined when values are missing', () => {
    const resolved = resolveOperatorConfig({});

    expect(resolved.productName).toBe('Memora');
    expect(resolved.name).toBe('[SET VITE_OPERATOR_NAME]');
    expect(resolved.supportEmail).toBe('[SET VITE_SUPPORT_EMAIL]');
    expect(resolved.address).toBe('[SET VITE_OPERATOR_ADDRESS]');
    expect(resolved.phone).toBe('');
    expect(resolved.jurisdictionCity).toBe('[SET VITE_JURISDICTION_CITY]');
    expect(resolved.hostingRegion).toBeNull();
    expect(resolved.hasSupportEmail).toBe(false);
    expect(resolved.hasPhone).toBe(false);
    expect(JSON.stringify(resolved)).not.toContain('undefined');
  });

  it('trims configured values and keeps optional values optional', () => {
    const resolved = resolveOperatorConfig({
      VITE_PRODUCT_NAME: '  Memora Notes  ',
      VITE_OPERATOR_NAME: '  A. Operator  ',
      VITE_SUPPORT_EMAIL: '  support@example.com ',
      VITE_OPERATOR_ADDRESS: '  1 Example Road, Example City  ',
      VITE_OPERATOR_PHONE: '  +91 00000 00000 ',
      VITE_JURISDICTION_CITY: '  Bengaluru  ',
      VITE_HOSTING_REGION: '  Asia Pacific (Sydney)  ',
    });

    expect(resolved.productName).toBe('Memora Notes');
    expect(resolved.name).toBe('A. Operator');
    expect(resolved.supportEmail).toBe('support@example.com');
    expect(resolved.address).toBe('1 Example Road, Example City');
    expect(resolved.phone).toBe('+91 00000 00000');
    expect(resolved.jurisdictionCity).toBe('Bengaluru');
    expect(resolved.hostingRegion).toBe('Asia Pacific (Sydney)');
    expect(resolved.hasSupportEmail).toBe(true);
    expect(resolved.hasPhone).toBe(true);
  });

  it('omits the hosting region when its env value is blank', () => {
    expect(resolveOperatorConfig({ VITE_HOSTING_REGION: '   ' }).hostingRegion).toBeNull();
  });
});
