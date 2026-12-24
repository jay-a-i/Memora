import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ContactPage } from '../src/pages/ContactPage';

vi.mock('../src/config', () => ({
  operator: {
    productName: 'Memora',
    name: '[SET VITE_OPERATOR_NAME]',
    supportEmail: '[SET VITE_SUPPORT_EMAIL]',
    address: '[SET VITE_OPERATOR_ADDRESS]',
    phone: '',
    jurisdictionCity: '[SET VITE_JURISDICTION_CITY]',
    hostingRegion: null,
    hasSupportEmail: false,
    hasPhone: false,
  },
}));

afterEach(() => {
  cleanup();
});

describe('ContactPage with missing operator config', () => {
  it('shows clearly marked placeholders and never renders undefined', () => {
    render(
      <MemoryRouter>
        <ContactPage />
      </MemoryRouter>,
    );

    const text = document.body.textContent ?? '';
    expect(text).toContain('[SET VITE_OPERATOR_NAME]');
    expect(text).toContain('[SET VITE_SUPPORT_EMAIL]');
    expect(text).toContain('[SET VITE_OPERATOR_ADDRESS]');
    expect(text).not.toContain('undefined');
    expect(screen.queryByRole('link', { name: '[SET VITE_SUPPORT_EMAIL]' })).toBeNull();
  });
});
