import { useCallback, useEffect, useState } from 'react';
import { fmtTime } from './api';

/**
 * One list of pending edit suggestions per episode, shared by every place that
 * reviews the cut (timeline page, shotlist gate, QA gate). Drafts live in
 * localStorage until a gate action submits them as that gate's comment.
 */
export interface Suggestion {
  id: string;
  text: string;
  /** Position in the cut the note refers to, when written while watching. */
  time_sec?: number;
  shot_id?: string;
  /** Export file that was on screen when the note was written. */
  version?: string;
  created_at: string;
}

const storageKey = (episode: string) => `velocut-suggestions:${episode}`;
const CHANGE_EVENT = 'velocut-suggestions-changed';

function readStored(episode: string): Suggestion[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(storageKey(episode)) || '[]');
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function useSuggestions(episode: string | null | undefined) {
  const [items, setItems] = useState<Suggestion[]>(() => (episode ? readStored(episode) : []));

  useEffect(() => {
    if (!episode) {
      setItems([]);
      return;
    }
    setItems(readStored(episode));
    const onLocal = (e: Event) => {
      if ((e as CustomEvent<string>).detail === episode) setItems(readStored(episode));
    };
    const onOtherTab = (e: StorageEvent) => {
      if (e.key === storageKey(episode)) setItems(readStored(episode));
    };
    window.addEventListener(CHANGE_EVENT, onLocal);
    window.addEventListener('storage', onOtherTab);
    return () => {
      window.removeEventListener(CHANGE_EVENT, onLocal);
      window.removeEventListener('storage', onOtherTab);
    };
  }, [episode]);

  const write = useCallback(
    (next: Suggestion[]) => {
      if (!episode) return;
      localStorage.setItem(storageKey(episode), JSON.stringify(next));
      window.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: episode }));
    },
    [episode]
  );

  const add = useCallback(
    (s: Omit<Suggestion, 'id' | 'created_at'>) => {
      if (!episode) return;
      const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
      write([...readStored(episode), { ...s, id, created_at: new Date().toISOString() }]);
    },
    [episode, write]
  );

  const remove = useCallback(
    (id: string) => {
      if (!episode) return;
      write(readStored(episode).filter((s) => s.id !== id));
    },
    [episode, write]
  );

  const clear = useCallback(() => write([]), [write]);

  return { items, add, remove, clear };
}

/** "[01:23.4 · C08] text" per line, the form a gate comment and the AI handoff carry. */
export function formatSuggestions(items: Suggestion[]): string {
  return items
    .map((s, i) => {
      const anchor = [s.time_sec !== undefined ? fmtTime(s.time_sec) : '', s.shot_id || ''].filter(Boolean).join(' · ');
      return `${i + 1}. ${anchor ? `[${anchor}] ` : ''}${s.text}`;
    })
    .join('\n');
}
