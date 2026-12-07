import { useId, useState } from 'react';
import { IconChevron, IconDocument } from '../ui/Icon';
import type { RetrievalSource } from '../../types/api';

/**
 * Document sources for one assistant answer.
 *
 * The compact bar appears as soon as the first source arrives and can be
 * expanded while the answer is still streaming. It never renders when the turn
 * produced no sources. Every value shown comes from the backend; missing
 * fields are omitted. Expanded entries include the retrieved snippet as plain
 * text, never as HTML.
 */

interface SourcesProps {
  sources?: RetrievalSource[];
}

/** Builds the secondary line: filename, chunk index and score if present. */
function describeSource(source: RetrievalSource): string {
  const parts: string[] = [];
  if (source.filename && source.filename !== source.label) parts.push(source.filename);
  if (source.chunk !== undefined) parts.push(`Chunk ${source.chunk}`);
  if (source.score !== undefined) parts.push(`Score ${source.score.toFixed(2)}`);
  return parts.join(' · ');
}

/** Stable identity for a source, used only for the list key. */
function sourceKey(source: RetrievalSource, index: number): string {
  if (source.document_id) {
    return `${source.document_id}:${source.chunk ?? index}`;
  }
  return `${source.label}:${source.chunk ?? index}`;
}

export function Sources({ sources }: SourcesProps) {
  const [expanded, setExpanded] = useState(false);
  const panelId = useId();

  if (!sources || sources.length === 0) return null;

  return (
    <section className="mt-6 border-t border-line pt-4">
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        aria-expanded={expanded}
        aria-controls={panelId}
        className="group flex w-full items-center gap-2.5 rounded-lg border border-line bg-surface px-3 py-2 text-left transition-colors hover:bg-surface-hover"
      >
        <IconDocument className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
        <span className="truncate text-xs font-semibold text-ink group-hover:text-ink">
          Document Sources
        </span>
        <span className="flex-none tabular-nums text-[11px] font-medium text-ink-muted">
          {sources.length}
        </span>
        <IconChevron
          className={`ml-auto h-3 w-3 shrink-0 text-ink-muted transition-transform duration-200 ${
            expanded ? 'rotate-90' : ''
          }`}
        />
      </button>

      {expanded && (
        <div
          id={panelId}
          className="mt-2.5 rounded-xl border border-line bg-surface p-3 scrollbar-thin max-h-64 overflow-y-auto pr-1"
        >
          <ol className="space-y-2">
            {sources.map((source, index) => {
              const detail = describeSource(source);
              return (
                <li
                  key={sourceKey(source, index)}
                  className="rounded-lg border border-transparent bg-surface-raised px-3 py-2.5 hover:border-line transition-colors"
                >
                  <div className="flex items-start gap-2.5">
                    <IconDocument className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    <div className="min-w-0 flex-1">
                      <p className="break-words text-sm font-medium text-ink">
                        {source.label}
                      </p>

                      {detail && (
                        <p className="mt-1 break-words text-[11px] text-ink-muted">
                          {detail}
                        </p>
                      )}

                      {source.snippet && (
                        <p className="mt-1.5 max-h-24 overflow-y-auto whitespace-pre-wrap break-words rounded border border-line/60 bg-app px-2 py-1.5 text-[11px] leading-relaxed text-ink-soft scrollbar-thin">
                          {source.snippet}
                        </p>
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </section>
  );
}
