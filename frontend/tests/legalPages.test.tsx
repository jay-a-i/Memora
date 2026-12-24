import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { App } from '../src/App';
import { useAuth, type AuthContextValue } from '../src/auth/AuthContext';
import { resolveOperatorConfig } from '../src/config';
import {
  OPERATOR_ROLE,
  PAYMENT_ID_SOURCE_TEXT,
  creditExpiryStatement,
  liabilityCapPhrase,
  processorList,
  refundWindowPhrase,
} from '../src/legal/facts';
import { MINIMUM_AGE, SUPPORT_RESPONSE_TIME } from '../src/legal/policy';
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
        await screen.findByRole('heading', { level: 1, name: heading }, { timeout: 3000 }),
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
    expect(screen.getAllByText(/Amazon Web Services \(AWS\)/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Cloudflare \(Workers static assets and\s+DNS\)/)).toBeTruthy();
    expect(screen.queryByText(/Data is stored on servers in/)).toBeNull();
    expect(document.body.textContent).not.toMatch(/Oracle|Cloudflare Pages/);
  });
});

function normalizedBodyText(): string {
  return (document.body.textContent ?? '').replace(/\s+/g, ' ');
}

describe('plain-language legal summaries', () => {
  it('shows a Privacy Policy summary built from shared facts at the top of the page', async () => {
    mockAuth();

    render(
      <MemoryRouter initialEntries={['/privacy']}>
        <App />
      </MemoryRouter>,
    );

    await screen.findByRole('heading', { level: 1, name: 'Privacy Policy' }, { timeout: 3000 });
    const summary = screen.getByRole('complementary', { name: 'In short' });
    const text = (summary.textContent ?? '').replace(/\s+/g, ' ');

    expect(text).toContain(processorList());
    expect(text).toContain(String(MINIMUM_AGE));
    expect(text).toContain(SUPPORT_RESPONSE_TIME);
    expect(text).toMatch(/delete your account/i);
    expect(text).toMatch(/may remain/i);
    expect(text).toMatch(/processed outside India/);

    const overview = document.getElementById('overview');
    expect(overview).not.toBeNull();
    expect(
      summary.compareDocumentPosition(overview as Node) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('shows a Terms summary built from the same credit, age and liability facts', async () => {
    mockAuth();

    render(
      <MemoryRouter initialEntries={['/terms']}>
        <App />
      </MemoryRouter>,
    );

    await screen.findByRole('heading', { level: 1, name: 'Terms of Service' }, { timeout: 3000 });
    const summary = screen.getByRole('complementary', { name: 'In short' });
    const text = (summary.textContent ?? '').replace(/\s+/g, ' ');

    expect(text).toContain(String(MINIMUM_AGE));
    expect(text).toContain(creditExpiryStatement());
    expect(text).toContain(refundWindowPhrase());
    expect(text).toContain(liabilityCapPhrase());
    expect(text).toContain(SUPPORT_RESPONSE_TIME);
    expect(text).toMatch(/not money or stored value/i);
    expect(text).toMatch(/AI answers can be wrong/i);
    expect(text).toMatch(/without any uptime or data-recovery guarantee/i);

    const firstSection = document.getElementById('the-service');
    expect(firstSection).not.toBeNull();
    expect(
      summary.compareDocumentPosition(firstSection as Node) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});

describe('privacy AI provider and cross-border disclosures', () => {
  it('hedges model vendor retention and training terms and states data may leave India', async () => {
    mockAuth();

    render(
      <MemoryRouter initialEntries={['/privacy']}>
        <App />
      </MemoryRouter>,
    );

    await screen.findByRole('heading', { level: 1, name: 'Privacy Policy' });
    const text = normalizedBodyText();

    expect(text).toMatch(
      /OpenRouter and the underlying model vendors are independent third parties\./,
    );
    expect(text).toMatch(/set their own retention, logging and model-training terms/);
    expect(text).toMatch(/operator does not control those practices/);
    expect(text).toMatch(/particularly free or promotional model tiers, may log or use prompts/);
    expect(text).toMatch(
      /Do not upload or send content you are not comfortable sending to third-party AI providers\./,
    );
    expect(text).toMatch(/Data may be processed outside India\./);
    expect(text).not.toMatch(/Digital Personal Data Protection Act/);
    expect(text).not.toMatch(/deleted hourly/);
    expect(text).not.toMatch(/Oracle|Cloudflare Pages/);
  });
});

describe('legal page consistency', () => {
  it('uses the shared operator wording and policy facts across the legal pages', async () => {
    mockAuth();

    const { unmount } = render(
      <MemoryRouter initialEntries={['/refund-policy']}>
        <App />
      </MemoryRouter>,
    );
    await screen.findByRole('heading', {
      level: 1,
      name: 'Cancellation and Refund Policy',
    });
    const refundText = normalizedBodyText();
    expect(refundText).toContain(OPERATOR_ROLE);
    expect(refundText).toContain(refundWindowPhrase());
    expect(refundText).toContain(creditExpiryStatement());
    expect(refundText).toContain(SUPPORT_RESPONSE_TIME);
    unmount();

    render(
      <MemoryRouter initialEntries={['/contact']}>
        <App />
      </MemoryRouter>,
    );
    await screen.findByRole('heading', { level: 1, name: 'Contact' });
    const contactText = normalizedBodyText();
    expect(contactText).toContain(OPERATOR_ROLE);
    expect(contactText).toContain(SUPPORT_RESPONSE_TIME);
    cleanup();

    render(
      <MemoryRouter initialEntries={['/terms']}>
        <App />
      </MemoryRouter>,
    );
    await screen.findByRole('heading', { level: 1, name: 'Terms of Service' });
    const termsText = normalizedBodyText();
    expect(termsText).toContain(OPERATOR_ROLE);
    expect(termsText).toContain(String(MINIMUM_AGE));
    expect(termsText).toContain(refundWindowPhrase());
    expect(termsText).toContain(creditExpiryStatement());
    expect(termsText).toContain(liabilityCapPhrase());
    expect(termsText).toContain(SUPPORT_RESPONSE_TIME);
    cleanup();
  });

  it('tells users where to find the Payment ID on the Refund and Contact pages', async () => {
    mockAuth();

    const { unmount } = render(
      <MemoryRouter initialEntries={['/refund-policy']}>
        <App />
      </MemoryRouter>,
    );
    await screen.findByRole('heading', {
      level: 1,
      name: 'Cancellation and Refund Policy',
    });
    const refundText = normalizedBodyText();
    expect(refundText).toContain(PAYMENT_ID_SOURCE_TEXT);
    expect(refundText).toContain('billing history');
    expect(refundText).toContain('pay_');
    expect(refundText).toMatch(/date and amount are the fallback/i);
    unmount();

    render(
      <MemoryRouter initialEntries={['/contact']}>
        <App />
      </MemoryRouter>,
    );
    await screen.findByRole('heading', { level: 1, name: 'Contact' });
    const contactText = normalizedBodyText();
    expect(contactText).toContain(PAYMENT_ID_SOURCE_TEXT);
    expect(contactText).toContain('billing history');
    expect(contactText).toContain('pay_');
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
