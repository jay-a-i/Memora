import { useEffect, useState } from 'react';
import { IconSearch, IconSpinner } from '../ui/Icon';
import type { ToolActivity as ToolActivityType } from '../../hooks/useChat';

/**
 * Tool activity indicator.
 *
 * Shows "Thinking..." while the assistant is preparing with no tool running,
 * then lists each tool as it starts and finishes. Once the turn ends the
 * block collapses to a single summary line that can be reopened.
 *
 * Everything lives in one slot above the assistant message so nothing jumps
 * between the message bubble and the area above it.
 */

const TOOL_LABELS: Record<string, string> = {
  hybrid_search: 'Searching knowledge base',
  doc_inspector: 'Inspecting document',
  web_search: 'Searching the web',
  metadata_filter: 'Filtering documents',
};

function labelFor(name: string, status: string): string {
  const known = TOOL_LABELS[name];
  if (known) return `${known}...`;

  if (status) return status.endsWith('...') ? status : `${status}...`;
  return `${name.replace(/[_-]+/g, ' ')}...`;
}

interface ToolActivityProps {
  active: ToolActivityType[];
  completed: ToolActivityType[];
  /** True until the turn finishes, so the list stays visible while working. */
  streaming: boolean;
}

export function ToolActivity({ active, completed, streaming }: ToolActivityProps) {
  const [expanded, setExpanded] = useState(false);

  // Reveal the list whenever a tool starts, so activity is never missed.
  useEffect(() => {
    if (active.length > 0) setExpanded(true);
  }, [active.length]);

  // Once the turn ends, collapse to the summary. The user can reopen it.
  useEffect(() => {
    if (!streaming) setExpanded(false);
  }, [streaming]);

  if (active.length === 0 && completed.length === 0) {
    // No tool activity at all: show "Thinking..." while streaming only.
    if (!streaming) return null;

    return (
      <div className="mb-2.5 flex items-center gap-2 text-xs" role="status" aria-live="polite">
        <IconSpinner className="h-3 w-3 text-ink-muted animate-[spin_1s_linear_infinite]" />
        <span className="text-ink-soft">Thinking…</span>
      </div>
    );
  }

  // Collapsed summary, shown only once the turn has finished.
  if (!streaming && !expanded) {
    const count = completed.length;
    return (
      <button
        type="button"
        onClick={() => setExpanded(true)}
        aria-expanded={false}
        className="mb-2.5 self-start text-[11px] font-medium text-ink-muted transition-colors hover:text-ink"
      >
        {count === 1 ? '1 tool used' : `${count} tools used`}
      </button>
    );
  }

  /*
   * Active entries take precedence over completed ones so a tool that runs
   * more than once appears as a single, currently-running row.
   */
  const entries = [
    ...active,
    ...completed.filter((done) => !active.some((run) => run.name === done.name)),
  ];

  return (
    <div className="mb-2.5 flex flex-col gap-1.5" role="status" aria-live="polite">
      {entries.map((tool) => {
        const running = active.some((t) => t.name === tool.name);
        return (
          <div
            key={tool.name}
            className="flex items-center gap-2.5 rounded-lg border border-transparent bg-surface-raised px-3 py-1.5 hover:border-line transition-colors"
          >
            {running ? (
              <IconSpinner className="h-3 w-3 shrink-0 text-ink-muted animate-[spin_1s_linear_infinite]" />
            ) : (
              <IconSearch className="h-3 w-3 shrink-0 text-ink-muted" />
            )}
            <span
              className={
                running
                  ? 'font-medium text-ink'
                  : 'text-ink-muted line-through decoration-line'
              }
            >
              {labelFor(tool.name, tool.status)}
            </span>
          </div>
        );
      })}

      {!streaming && (
        <button
          type="button"
          onClick={() => setExpanded(false)}
          aria-expanded={true}
          className="self-start text-[11px] font-medium text-ink-muted transition-colors hover:text-ink"
        >
          Hide tool activity
        </button>
      )}
    </div>
  );
}
