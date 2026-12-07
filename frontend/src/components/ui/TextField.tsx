import { useId, type InputHTMLAttributes } from 'react';

interface TextFieldProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  hint?: string;
}

/** Labelled text input with the shared form spacing and focus treatment. */
export function TextField({ label, hint, id, className = '', ...rest }: TextFieldProps) {
  const generated = useId();
  const inputId = id ?? generated;

  return (
    <div className="space-y-1.5">
      <label htmlFor={inputId} className="block text-xs font-medium text-ink-soft">
        {label}
      </label>
      <input
        id={inputId}
        className={`h-10 w-full rounded-lg border border-line bg-app px-3 text-sm text-ink placeholder:text-ink-muted disabled:cursor-not-allowed disabled:opacity-60 ${className}`}
        {...rest}
      />
      {hint && <p className="text-[11px] leading-relaxed text-ink-muted">{hint}</p>}
    </div>
  );
}
