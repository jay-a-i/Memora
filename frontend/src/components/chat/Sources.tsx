import { useState } from 'react';
import { IconChevron, IconDocument } from '../ui/Icon';
import type { RetrievalSource } from '../../types/api';

/**
 * Source list rendered beneath an assistant answer.
 *
 * Populated from accumulated `sources` events (live) or from the sources
 * persisted with the assistant message (after a reload). Every value shown
 * comes from the backend; an answer with no sources simply has no section.
 */

interface SourcesProps {
  sources?: RetrievalSource[];
}

/** Builds the secondary line: filename, chunk index and score if present. */
function describeSource(source: RetrievalSource): string {
  const parts: string[] = [];
  if (source.filename) parts.push(source.filename);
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

  if (!sources || sources.length === 0) return null;

  return (
    <section className="mt-5 border-t border-line pt-3.5">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        className="group flex w-full items-center gap-1.5 text-left text-xs font-medium text-ink-soft transition-colors hover:text-ink"
      >
        <IconChevron
          className={`h-3 w-3 transition-transform duration-150 ${expanded ? 'rotate-90' : ''}`}
        />
        <span>Sources</span>
        <span className="tabular-nums text-ink-muted">{sources.length}</span>
      </button>

      {expanded && (
        <ol className="mt-2.5 space-y-2">
          {sources.map((source, index) => {
            const detail = describeSource(source);
            return (
              <li
                key={sourceKey(source, index)}
                className="rounded-xl border border-line bg-surface px-3 py-2"
              >
                <div className="flex items-start gap-2">
                  <IconDocument className="mt-0.5 h-3.5 w-3.5 text-ink-muted" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium text-ink">{source.label}</p>

                    {detail && (
                      <p className="mt-0.5 truncate text-[11px] text-ink-muted">{detail}</p>
                    )}

                    {source.snippet && (
                      <p className="mt-1.5 line-clamp-3 text-xs leading-relaxed text-ink-soft">
                        {source.snippet}
                      </p>
                    )}
                  </div>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
