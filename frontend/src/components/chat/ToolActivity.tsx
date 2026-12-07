import { useEffect, useId, useState } from 'react';
import { IconCheck, IconChevron, IconSpinner, IconStop, IconWarning } from '../ui/Icon';
import type { ToolActivity as ToolActivityType } from '../../hooks/useChat';

/**
 * Compact tool activity for one assistant answer.
 *
 * While a tool runs, a single understated status line sits directly above the
 * answer. Once the turn finishes it collapses to a small clickable summary.
 * Details are available on demand and are never rendered as large cards.
 */

const RUNNING_LABELS: Record<string, string> = {
  hybrid_search: 'Searching your documents…',
  doc_inspector: 'Inspecting a document…',
  web_search: 'Searching the web…',
  metadata_filter: 'Checking your documents…',
};

const DONE_LABELS: Record<string, string> = {
  hybrid_search: 'Searched your documents',
  doc_inspector: 'Inspected a document',
  web_search: 'Searched the web',
  metadata_filter: 'Checked your documents',
};

const FAILED_LABELS: Record<string, string> = {
  hybrid_search: 'Document search failed',
  doc_inspector: 'Document inspection failed',
  web_search: 'Web search failed',
  metadata_filter: 'Document check failed',
};

function humanize(name: string): string {
  return name.replace(/[_-]+/g, ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function runningLabel(name: string): string {
  return RUNNING_LABELS[name] ?? `${humanize(name)}…`;
}

function doneLabel(name: string): string {
  return DONE_LABELS[name] ?? humanize(name);
}

function failedLabel(name: string): string {
  return FAILED_LABELS[name] ?? `${humanize(name)} failed`;
}

function summaryFor(activities: ToolActivityType[]): string {
  if (activities.length === 0) return '';

  const failed = activities.filter((activity) => activity.state === 'failed').length;
  const stopped = activities.filter((activity) => activity.state === 'stopped').length;
  const names = new Set(activities.map((activity) => activity.name));

  let summary: string;
  if (activities.length === 1) {
    summary = doneLabel(activities[0].name);
  } else if (names.size === 1) {
    summary = `${doneLabel(activities[0].name)} (${activities.length})`;
  } else {
    summary = `Used ${activities.length} tools`;
  }

  if (failed > 0) summary += ` · ${failed} failed`;
  if (stopped > 0) summary += ` · ${stopped} stopped`;
  return summary;
}

function activityText(activity: ToolActivityType): string {
  switch (activity.state) {
    case 'running':
      return activity.status || runningLabel(activity.name);
    case 'failed':
      return failedLabel(activity.name);
    case 'stopped':
      return `${doneLabel(activity.name)} · stopped`;
    default:
      return doneLabel(activity.name);
  }
}

function ActivityIcon({ state }: { state: ToolActivityType['state'] }) {
  if (state === 'running') {
    return <IconSpinner className="mt-0.5 h-3 w-3 animate-spin text-ink-muted" />;
  }
  if (state === 'failed') {
    return <IconWarning className="mt-0.5 h-3 w-3 text-ink-muted" />;
  }
  if (state === 'stopped') {
    return <IconStop className="mt-0.5 h-2.5 w-2.5 text-ink-muted" />;
  }
  return <IconCheck className="mt-0.5 h-3 w-3 text-ink-muted" />;
}

interface ToolActivityProps {
  activities?: ToolActivityType[];
  /** True until the turn finishes, so the status line stays visible. */
  streaming: boolean;
  /** Show "Thinking…" when the answer has not started yet. */
  showThinking?: boolean;
}

export function ToolActivity({
  activities = [],
  streaming,
  showThinking = false,
}: ToolActivityProps) {
  const [expanded, setExpanded] = useState(false);
  const panelId = useId();

  // The detailed list is for inspection, not the default state. Collapse it
  // when the turn ends; the user can reopen the summary.
  useEffect(() => {
    if (!streaming) setExpanded(false);
  }, [streaming]);

  if (activities.length === 0) {
    if (!streaming || !showThinking) return null;

    return (
      <div
        className="mb-2 flex items-center gap-2 text-[11px] text-ink-muted"
        role="status"
        aria-live="polite"
      >
        <IconSpinner className="h-3 w-3 animate-spin" />
        <span>Thinking…</span>
      </div>
    );
  }

  const running = activities.filter((activity) => activity.state === 'running');
  const finished = activities.filter((activity) => activity.state !== 'running');
  const isRunning = streaming && running.length > 0;
  const hasFailure = activities.some((activity) => activity.state === 'failed');
  const current = running[running.length - 1];
  const summary = summaryFor(finished.length > 0 ? finished : activities);

  const statusText = isRunning
    ? running.length === 1
      ? current.status || runningLabel(current.name)
      : `Using ${running.length} tools…`
    : summary;

  return (
    <div className="mb-2">
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        aria-expanded={expanded}
        aria-controls={panelId}
        className="group inline-flex max-w-full items-center gap-2 rounded-md py-0.5 text-left text-[11px] text-ink-muted transition-colors hover:text-ink"
      >
        {isRunning ? (
          <IconSpinner className="h-3 w-3 shrink-0 animate-spin" />
        ) : hasFailure ? (
          <IconWarning className="h-3 w-3 shrink-0" />
        ) : (
          <IconCheck className="h-3 w-3 shrink-0" />
        )}
        <span className="truncate" role={isRunning ? 'status' : undefined} aria-live="polite">
          {statusText}
        </span>
        <IconChevron
          className={`h-3 w-3 shrink-0 transition-transform duration-150 ${
            expanded ? 'rotate-90' : ''
          }`}
        />
      </button>

      {expanded && (
        <ul
          id={panelId}
          className="mt-1.5 space-y-1 border-l border-line pl-3 text-[11px] leading-relaxed text-ink-muted"
        >
          {activities.map((activity) => (
            <li key={activity.id} className="flex items-start gap-2">
              <ActivityIcon state={activity.state} />
              <span className="min-w-0 break-words">{activityText(activity)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
