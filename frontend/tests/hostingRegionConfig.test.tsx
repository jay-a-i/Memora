import { cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { PrivacyPage } from '../src/pages/PrivacyPage';
import { TermsPage } from '../src/pages/TermsPage';

vi.mock('../src/config', () => ({
  operator: {
    productName: 'Memora',
    name: 'Asha Rao',
    supportEmail: 'support@example.com',
    address: '1 Example Road, Example City',
    phone: '',
    jurisdictionCity: 'Bengaluru',
    hostingRegion: 'Asia Pacific (Sydney)',
    hasSupportEmail: true,
    hasPhone: false,
  },
}));

afterEach(() => {
  cleanup();
});

describe('build-time hosting and jurisdiction values', () => {
  it('shows the configured hosting region in the Privacy Policy', () => {
    render(
      <MemoryRouter>
        <PrivacyPage />
      </MemoryRouter>,
    );

    expect(
      document.body.textContent,
    ).toContain('Data is stored on servers in Asia Pacific (Sydney).');
  });

  it('shows the configured jurisdiction city in the Terms', () => {
    render(
      <MemoryRouter>
        <TermsPage />
      </MemoryRouter>,
    );

    expect(document.body.textContent).toContain('Courts at Bengaluru have');
  });
});
