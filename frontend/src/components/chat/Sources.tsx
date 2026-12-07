import { useId, useState } from 'react';
import {
  IconChevron,
  IconDocument,
  IconExternalLink,
  IconGlobe,
} from '../ui/Icon';
import type { RetrievalSource } from '../../types/api';

/**
 * Compact citations attached to one assistant answer.
 *
 * Internal chunks are grouped by document so one file does not appear as
 * several unrelated sources. Web results keep their real title and URL and
 * open in a new tab. Snippets are rendered as plain text, never as HTML.
 */

interface SourcesProps {
  sources?: RetrievalSource[];
}

interface DocumentGroup {
  kind: 'document';
  key: string;
  label: string;
  filename?: string;
  documentId?: string;
  chunks: RetrievalSource[];
}

interface WebGroup {
  kind: 'web';
  key: string;
  label: string;
  title: string;
  url: string;
  snippet?: string;
}

type SourceGroup = DocumentGroup | WebGroup;

function safeHttpUrl(value?: string): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (url.protocol === 'http:' || url.protocol === 'https:') return url.toString();
  } catch {
    // Invalid URL: render as text rather than as a link.
  }
  return null;
}

function hostname(value: string): string {
  try {
    return new URL(value).hostname;
  } catch {
    return '';
  }
}

/** Stable identity for deduplication and React keys. */
function sourceKey(source: RetrievalSource, index: number): string {
  if (source.kind === 'web' || source.url) {
    return `web:${source.url ?? source.label}`;
  }
  if (source.document_id) {
    return `document:${source.document_id}:${source.chunk ?? index}`;
  }
  return `document:${source.label}:${source.chunk ?? index}`;
}

function groupSources(sources: RetrievalSource[]): SourceGroup[] {
  const groups: SourceGroup[] = [];
  const byKey = new Map<string, SourceGroup>();
  const seen = new Set<string>();

  sources.forEach((source, index) => {
    const key = sourceKey(source, index);
    if (seen.has(key)) return;
    seen.add(key);

    if (source.kind === 'web' || source.url) {
      const url = safeHttpUrl(source.url);
      if (!url) return;

      const group: WebGroup = {
        kind: 'web',
        key: `web:${url}`,
        label: source.title ?? source.label,
        title: source.title ?? source.label,
        url,
        snippet: source.snippet,
      };
      groups.push(group);
      byKey.set(group.key, group);
      return;
    }

    const documentKey = source.document_id ?? source.filename ?? source.label;
    const groupKey = `document:${documentKey}`;
    let group = byKey.get(groupKey) as DocumentGroup | undefined;

    if (!group) {
      group = {
        kind: 'document',
        key: groupKey,
        label: source.filename ?? source.label,
        filename: source.filename,
        documentId: source.document_id,
        chunks: [],
      };
      groups.push(group);
      byKey.set(groupKey, group);
    }

    group.chunks.push(source);
  });

  return groups;
}

function countLabel(groups: SourceGroup[]): string {
  const documents = groups.filter((group) => group.kind === 'document').length;
  const web = groups.filter((group) => group.kind === 'web').length;

  if (documents > 0 && web > 0) return `${groups.length} sources`;
  if (documents > 0) return `${documents} document${documents === 1 ? '' : 's'}`;
  return `${web} web source${web === 1 ? '' : 's'}`;
}

interface SnippetProps {
  text: string;
  expanded: boolean;
  onToggle: () => void;
}

function Snippet({ text, expanded, onToggle }: SnippetProps) {
  const isLong = text.length > 240;

  return (
    <div className="mt-1">
      <p
        className={`whitespace-pre-wrap break-words text-[11px] leading-relaxed text-ink-soft ${
          isLong && !expanded ? 'line-clamp-3' : ''
        }`}
      >
        {text}
      </p>
      {isLong && (
        <button
          type="button"
          onClick={onToggle}
          className="mt-0.5 text-[10px] font-medium text-ink-muted transition-colors hover:text-ink"
        >
          {expanded ? 'Show less' : 'Show more'}
        </button>
      )}
    </div>
  );
}

interface DocumentSourceProps {
  group: DocumentGroup;
  expandedSnippets: Set<string>;
  onToggleSnippet: (key: string) => void;
}

function DocumentSource({ group, expandedSnippets, onToggleSnippet }: DocumentSourceProps) {
  const chunkCount = group.chunks.length;

  return (
    <div className="flex items-start gap-2">
      <IconDocument className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-muted" />
      <div className="min-w-0 flex-1">
        <p className="break-words text-xs font-medium text-ink">{group.label}</p>
        <p className="mt-0.5 text-[10px] text-ink-muted">
          {chunkCount === 1
            ? group.chunks[0].chunk !== undefined
              ? `Chunk ${group.chunks[0].chunk}`
              : '1 excerpt'
            : `${chunkCount} excerpts`}
        </p>

        {group.chunks.map((chunk, index) => {
          const snippet = chunk.snippet?.trim();
          if (!snippet) return null;

          const snippetKey = `${group.key}:${chunk.chunk ?? index}`;
          return (
            <div
              key={snippetKey}
              className={index > 0 ? 'mt-2 border-t border-line/40 pt-2' : 'mt-1.5'}
            >
              {chunkCount > 1 && (
                <p className="text-[10px] text-ink-muted">
                  Excerpt {index + 1}
                  {chunk.chunk !== undefined ? ` · Chunk ${chunk.chunk}` : ''}
                </p>
              )}
              <Snippet
                text={snippet}
                expanded={expandedSnippets.has(snippetKey)}
                onToggle={() => onToggleSnippet(snippetKey)}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}

interface WebSourceProps {
  group: WebGroup;
  expandedSnippets: Set<string>;
  onToggleSnippet: (key: string) => void;
}

function WebSource({ group, expandedSnippets, onToggleSnippet }: WebSourceProps) {
  const url = safeHttpUrl(group.url);
  const host = hostname(group.url);
  const snippet = group.snippet?.trim();

  return (
    <div className="flex items-start gap-2">
      <IconGlobe className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-muted" />
      <div className="min-w-0 flex-1">
        {url ? (
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-start gap-1 break-words text-xs font-medium text-ink underline decoration-line underline-offset-2 transition-colors hover:decoration-ink"
          >
            <span>{group.title}</span>
            <IconExternalLink className="mt-0.5 h-3 w-3 shrink-0 text-ink-muted" />
          </a>
        ) : (
          <p className="break-words text-xs font-medium text-ink">{group.title}</p>
        )}

        {host && <p className="mt-0.5 truncate text-[10px] text-ink-muted">{host}</p>}

        {snippet && (
          <Snippet
            text={snippet}
            expanded={expandedSnippets.has(group.key)}
            onToggle={() => onToggleSnippet(group.key)}
          />
        )}
      </div>
    </div>
  );
}

export function Sources({ sources }: SourcesProps) {
  const [expanded, setExpanded] = useState(false);
  const [expandedSnippets, setExpandedSnippets] = useState<Set<string>>(new Set());
  const panelId = useId();

  const groups = groupSources(sources ?? []);
  if (groups.length === 0) return null;

  const hasDocuments = groups.some((group) => group.kind === 'document');
  const SummaryIcon = hasDocuments ? IconDocument : IconGlobe;

  function toggleSnippet(key: string) {
    setExpandedSnippets((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  return (
    <section className="mt-4 border-t border-line/60 pt-3">
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        aria-expanded={expanded}
        aria-controls={panelId}
        className="group inline-flex max-w-full items-center gap-2 rounded-md py-0.5 text-left text-[11px] text-ink-muted transition-colors hover:text-ink"
      >
        <SummaryIcon className="h-3.5 w-3.5 shrink-0" />
        <span className="font-medium">Sources</span>
        <span className="text-ink-muted/60">·</span>
        <span className="truncate">{countLabel(groups)}</span>
        <IconChevron
          className={`h-3 w-3 shrink-0 transition-transform duration-150 ${
            expanded ? 'rotate-90' : ''
          }`}
        />
      </button>

      {expanded && (
        <div id={panelId} className="mt-2.5 space-y-3">
          {groups.map((group) =>
            group.kind === 'web' ? (
              <WebSource
                key={group.key}
                group={group}
                expandedSnippets={expandedSnippets}
                onToggleSnippet={toggleSnippet}
              />
            ) : (
              <DocumentSource
                key={group.key}
                group={group}
                expandedSnippets={expandedSnippets}
                onToggleSnippet={toggleSnippet}
              />
            ),
          )}
        </div>
      )}
    </section>
  );
}
