import type { Theme } from '../../utils/preferences';
import { IconCheck, IconMoon, IconSun } from '../ui/Icon';

interface ThemeSettingsProps {
  theme: Theme;
  onChange: (theme: Theme) => void;
}

const OPTIONS: Array<{
  value: Theme;
  label: string;
  description: string;
  icon: typeof IconMoon;
}> = [
  {
    value: 'dark',
    label: 'Dark',
    description: 'Low-light workspace with a charcoal palette.',
    icon: IconMoon,
  },
  {
    value: 'light',
    label: 'Light',
    description: 'Bright workspace with soft neutral surfaces.',
    icon: IconSun,
  },
];

export function ThemeSettings({ theme, onChange }: ThemeSettingsProps) {
  return (
    <div>
      <h3 className="text-sm font-semibold text-ink">Appearance</h3>
      <p className="mt-1 text-xs leading-relaxed text-ink-soft">
        Choose how Memora looks on this device. The preference is remembered across
        refreshes.
      </p>

      <div role="radiogroup" aria-label="Theme" className="mt-5 grid gap-3 sm:grid-cols-2">
        {OPTIONS.map((option) => {
          const selected = theme === option.value;
          const Icon = option.icon;

          return (
            <button
              key={option.value}
              type="button"
              role="radio"
              aria-checked={selected}
              onClick={() => onChange(option.value)}
              className={`rounded-xl border p-3 text-left transition-colors ${
                selected
                  ? 'border-ink bg-surface-hover'
                  : 'border-line bg-surface hover:bg-surface-hover'
              }`}
            >
              <span className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-2 text-sm font-medium text-ink">
                  <Icon className="h-4 w-4" />
                  {option.label}
                </span>
                <span
                  className={`flex h-4 w-4 items-center justify-center rounded-full border ${
                    selected ? 'border-ink bg-ink text-app' : 'border-line text-transparent'
                  }`}
                >
                  <IconCheck className="h-2.5 w-2.5" strokeWidth={2.2} />
                </span>
              </span>

              <span className="mt-3 block rounded-lg border border-line bg-app p-2">
                <span className="block h-1.5 w-10 rounded-full bg-ink/70" />
                <span className="mt-1.5 block h-1 w-16 rounded-full bg-ink/25" />
                <span className="mt-1.5 block h-1 w-12 rounded-full bg-ink/25" />
              </span>

              <span className="mt-3 block text-[11px] leading-relaxed text-ink-muted">
                {option.description}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
