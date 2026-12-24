import { useEffect, useState } from 'react';
import type { Theme } from '../../utils/preferences';
import { Modal } from '../ui/Modal';
import { IconDocument, IconSun, IconUser } from '../ui/Icon';
import { BillingHistory } from '../billing/BillingHistory';
import { AccountSettings } from './AccountSettings';
import { ThemeSettings } from './ThemeSettings';

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  theme: Theme;
  onThemeChange: (theme: Theme) => void;
}

type Section = 'themes' | 'billing' | 'account';

const SECTIONS: Array<{ id: Section; label: string; icon: typeof IconUser }> = [
  { id: 'themes', label: 'Themes', icon: IconSun },
  { id: 'billing', label: 'Billing', icon: IconDocument },
  { id: 'account', label: 'Account', icon: IconUser },
];

export function SettingsModal({ open, onClose, theme, onThemeChange }: SettingsModalProps) {
  const [section, setSection] = useState<Section>('themes');

  useEffect(() => {
    if (open) setSection('themes');
  }, [open]);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Settings"
      size="wide"
      bodyClassName="p-0"
    >
      <div className="flex min-h-[380px] flex-col sm:flex-row">
        <nav
          aria-label="Settings sections"
          className="flex shrink-0 gap-1 border-b border-line p-2 sm:w-48 sm:flex-col sm:border-b-0 sm:border-r sm:p-3"
        >
          {SECTIONS.map((item) => {
            const Icon = item.icon;
            const active = section === item.id;

            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                aria-current={active ? 'page' : undefined}
                className={`flex items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-surface-hover text-ink'
                    : 'text-ink-soft hover:bg-surface-hover hover:text-ink'
                }`}
              >
                <Icon className="h-4 w-4" />
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="min-w-0 flex-1 p-5 sm:p-6">
          {section === 'themes' && (
            <ThemeSettings theme={theme} onChange={onThemeChange} />
          )}
          {section === 'billing' && <BillingHistory />}
          {section === 'account' && <AccountSettings />}
        </div>
      </div>
    </Modal>
  );
}
