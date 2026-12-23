import { useEffect } from 'react';

/**
 * Sets the document title and meta description for the current page and
 * restores the previous values when the page unmounts.
 */
export function usePageMeta(title: string, description: string): void {
  useEffect(() => {
    const previousTitle = document.title;
    const existing = document.querySelector<HTMLMetaElement>('meta[name="description"]');
    const created = existing === null;
    const meta = existing ?? document.createElement('meta');
    const previousDescription = existing?.getAttribute('content') ?? null;

    document.title = title;
    if (created) {
      meta.setAttribute('name', 'description');
      document.head.appendChild(meta);
    }
    meta.setAttribute('content', description);

    return () => {
      document.title = previousTitle;
      if (created) {
        meta.remove();
      } else if (previousDescription !== null) {
        meta.setAttribute('content', previousDescription);
      } else {
        meta.removeAttribute('content');
      }
    };
  }, [title, description]);
}
