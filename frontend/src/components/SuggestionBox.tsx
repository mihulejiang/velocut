import React, { useState } from 'react';
import { Check, CornerDownLeft, MessageSquarePlus, RotateCcw, X } from 'lucide-react';
import { fmtTime } from '../api';
import type { GateRecord } from '../types';
import { formatSuggestions, useSuggestions, type Suggestion } from '../suggestions';
import { cn, StatusPill } from './ui';

export interface SuggestionAnchor {
  time_sec?: number;
  shot_id?: string;
  version?: string;
}

/**
 * The single place to write edit suggestions. Every review surface renders this
 * box over the same per-episode list, and its gate buttons submit the whole list
 * as that gate's comment.
 */
export function SuggestionBox({
  episodeName,
  gateLabel,
  gate,
  anchor,
  onSeek,
  approveLabel = '批准此版',
  rejectLabel = '退回修改',
  defaultApproveComment,
  onApprove,
  onReject,
  className,
}: {
  episodeName: string;
  gateLabel: string;
  gate?: GateRecord;
  /** Where the viewer is now; each new note is pinned to it. Omit where there is no playhead. */
  anchor?: SuggestionAnchor;
  onSeek?: (sec: number) => void;
  approveLabel?: string;
  rejectLabel?: string;
  defaultApproveComment: string;
  onApprove: (comment: string) => Promise<void> | void;
  onReject: (comment: string) => Promise<void> | void;
  className?: string;
}) {
  const { items, add, remove, clear } = useSuggestions(episodeName);
  const [text, setText] = useState('');
  // The playhead keeps moving while you type, so pin the note to where you started writing.
  const [pinned, setPinned] = useState<SuggestionAnchor | null>(null);
  const [usePin, setUsePin] = useState(true);
  const [busy, setBusy] = useState(false);
  const live = pinned ?? anchor;

  const submitNote = () => {
    const t = text.trim();
    if (!t) return;
    add({
      text: t,
      ...(usePin && live?.time_sec !== undefined ? { time_sec: live.time_sec } : {}),
      ...(usePin && live?.shot_id ? { shot_id: live.shot_id } : {}),
      ...(live?.version ? { version: live.version } : {}),
    });
    setText('');
    setPinned(null);
    setUsePin(true);
  };

  const runGate = async (kind: 'approve' | 'reject') => {
    setBusy(true);
    try {
      const comment = items.length ? formatSuggestions(items) : defaultApproveComment;
      if (kind === 'approve') await onApprove(comment);
      else await onReject(comment);
      clear();
    } finally {
      setBusy(false);
    }
  };

  const anchorText = (s: SuggestionAnchor | Suggestion | null | undefined) =>
    [s?.time_sec !== undefined ? fmtTime(s.time_sec) : '', s?.shot_id || ''].filter(Boolean).join(' · ');

  const submitted = gate?.comment && gate.status !== 'pending' ? gate : null;

  return (
    <section
      aria-label="剪辑建议"
      className={cn(
        'flex min-h-0 flex-col rounded-2xl border border-(--accent-orange)/35 bg-(--accent-orange)/[0.05] shadow-[inset_3px_0_0_0_var(--accent-orange)]',
        className
      )}
    >
      <header className="flex items-center justify-between gap-2 px-3.5 pt-3 pb-2">
        <span className="inline-flex items-center gap-1.5 text-sm font-medium text-[var(--text-primary)]">
          <MessageSquarePlus className="size-4 text-(--accent-orange-text)" />
          剪辑建议
          {items.length > 0 && (
            <span key={items.length} className="anim-pop tabular-nums rounded-full bg-(--accent-orange)/20 px-1.5 text-xs text-(--accent-orange-text)">
              {items.length}
            </span>
          )}
        </span>
        {gate && (gate.status === 'approved' || gate.status === 'revision_requested') && (
          <span className="inline-flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
            {gateLabel}
            <StatusPill status={gate.status} />
          </span>
        )}
      </header>

      <ol className="studio-scroll min-h-0 flex-1 space-y-1.5 overflow-y-auto px-3.5">
        {items.length === 0 && (
          <li className="py-2 text-xs leading-relaxed text-[var(--text-muted)]">
            {anchor
              ? '边看边写，每条建议会自动记下当时的时间点和镜头；写完后统一退回修改或批准。'
              : '把想改的地方写在这里，写完后统一退回修改或批准。'}
          </li>
        )}
        {items.map((s) => (
          <li
            key={s.id}
            className="anim-enter group flex items-start gap-2 rounded-lg bg-[var(--surface-0)]/70 px-2.5 py-2 text-xs transition-colors duration-150 hover:bg-[var(--surface-0)]"
          >
            <div className="min-w-0 flex-1">
              {anchorText(s) && (
                <button
                  type="button"
                  disabled={s.time_sec === undefined || !onSeek}
                  onClick={() => s.time_sec !== undefined && onSeek?.(s.time_sec)}
                  className="mb-0.5 inline-flex tabular-nums text-micro text-(--accent-orange-text) enabled:hover:underline enabled:cursor-pointer"
                >
                  {anchorText(s)}
                </button>
              )}
              <p className="whitespace-pre-wrap break-words leading-relaxed text-[var(--text-primary)]">{s.text}</p>
            </div>
            <button
              type="button"
              onClick={() => remove(s.id)}
              aria-label="删除这条建议"
              className="shrink-0 rounded-md p-0.5 text-[var(--text-muted)] opacity-0 transition hover:text-[var(--text-primary)] group-hover:opacity-100 focus-visible:opacity-100 cursor-pointer"
            >
              <X className="size-3.5" />
            </button>
          </li>
        ))}
      </ol>

      <div className="space-y-2 px-3.5 pt-2 pb-3">
        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-0)] transition-[border-color,box-shadow] duration-200 focus-within:border-(--accent-orange)/60 focus-within:shadow-[0_0_0_3px_color-mix(in_oklab,var(--accent-orange)_15%,transparent)]">
          {anchor && !usePin && (
            <div className="px-2.5 pt-2 text-micro">
              <button
                type="button"
                onClick={() => setUsePin(true)}
                className="text-[var(--text-muted)] hover:text-(--accent-orange-text) cursor-pointer"
              >
                + 关联当前时间点
              </button>
            </div>
          )}
          {anchor && usePin && anchorText(live) && (
            <div className="flex items-center gap-1 px-2.5 pt-2 text-micro text-(--accent-orange-text)">
              <span className="tabular-nums">@ {anchorText(live)}</span>
              {pinned && (
                <button
                  type="button"
                  onClick={() => setPinned(anchor ?? null)}
                  aria-label="改为当前播放位置"
                  title="改为当前播放位置"
                  className="rounded p-0.5 hover:bg-(--accent-orange)/15 cursor-pointer"
                >
                  <RotateCcw className="size-3" />
                </button>
              )}
              <button
                type="button"
                onClick={() => setUsePin(false)}
                aria-label="不关联时间点"
                title="不关联时间点"
                className="rounded p-0.5 hover:bg-(--accent-orange)/15 cursor-pointer"
              >
                <X className="size-3" />
              </button>
            </div>
          )}
          <textarea
            rows={2}
            value={text}
            onFocus={() => {
              if (!pinned && anchor) setPinned(anchor);
            }}
            onChange={(e) => {
              if (!pinned && anchor) setPinned(anchor);
              setText(e.target.value);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                submitNote();
              }
            }}
            placeholder="写下想怎么改，如：这段转场再慢一点"
            className="block w-full resize-none bg-transparent px-2.5 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <div className="flex items-center justify-between px-2.5 pb-1.5 text-micro text-[var(--text-muted)]">
            <span>Enter 添加 · Shift+Enter 换行</span>
            <button
              type="button"
              onClick={submitNote}
              disabled={!text.trim()}
              className="press inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-(--accent-orange-text) enabled:hover:bg-(--accent-orange)/15 disabled:opacity-40 enabled:cursor-pointer"
            >
              <CornerDownLeft className="size-3" />
              添加
            </button>
          </div>
        </div>

        <div className="flex gap-2">
          <button
            type="button"
            disabled={busy || items.length === 0}
            onClick={() => runGate('reject')}
            className="press flex-1 rounded-lg bg-(--accent-orange) py-1.5 text-xs font-medium text-white enabled:hover:brightness-110 disabled:opacity-40 enabled:cursor-pointer"
          >
            {rejectLabel}
            {items.length > 0 ? `（${items.length} 条）` : ''}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => runGate('approve')}
            className="press inline-flex items-center gap-1 rounded-lg border border-(--accent-emerald)/40 bg-(--accent-emerald)/10 px-3 py-1.5 text-xs font-medium text-(--accent-emerald-text) enabled:hover:bg-(--accent-emerald)/20 disabled:opacity-40 enabled:cursor-pointer"
          >
            <Check className="size-3.5" />
            {approveLabel}
          </button>
        </div>

        {submitted && (
          <details className="text-micro text-[var(--text-muted)]">
            <summary className="cursor-pointer select-none hover:text-[var(--text-secondary)]">
              上次提交{submitted.version ? ` · ${submitted.version}` : ''}
            </summary>
            <p className="mt-1 whitespace-pre-wrap leading-relaxed text-[var(--text-secondary)]">{submitted.comment}</p>
          </details>
        )}
      </div>
    </section>
  );
}
