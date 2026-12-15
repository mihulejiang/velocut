import { useLayoutEffect, useRef, useState } from 'react';
import { ArrowUp, Check, MessageSquarePlus, RotateCcw, X } from 'lucide-react';
import { fmtTime } from '../api';
import { isPendingReview } from '../review';
import type { GateRecord } from '../types';
import { formatSuggestions, useSuggestions, type Suggestion } from '../suggestions';
import { cn, HoverInfo, SecondaryButton, StatusPill, StudioDialog } from './ui';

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
  activeNote,
  approveLabel = '批准此版',
  rejectLabel = '退回修改',
  reviewDisabled = false,
  approveDisabled = false,
  approveDisabledTitle,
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
  onSeek?: (sec: number, id: string) => void;
  activeNote?: { id: string } | null;
  approveLabel?: string;
  rejectLabel?: string;
  reviewDisabled?: boolean;
  approveDisabled?: boolean;
  approveDisabledTitle?: string;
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
  const [confirmApproveOpen, setConfirmApproveOpen] = useState(false);
  const live = pinned ?? anchor;
  const currentCard = useRef<HTMLLIElement>(null);
  useLayoutEffect(() => {
    currentCard.current?.scrollIntoView({ block: 'nearest' });
  }, [activeNote]);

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

  const runGate = async (kind: 'approve' | 'reject', skipConfirm = false) => {
    if (reviewDisabled || (kind === 'approve' && approveDisabled)) return;
    if (kind === 'approve' && !skipConfirm && items.length > 0) {
      setConfirmApproveOpen(true);
      return;
    }
    setBusy(true);
    try {
      const comment = items.length ? formatSuggestions(items) : defaultApproveComment;
      if (kind === 'approve') await onApprove(comment);
      else await onReject(comment);
      clear();
    } catch {
      // Caller displays toast; preserve user's suggestions on failure.
    } finally {
      setBusy(false);
    }
  };

  const anchorText = (s: SuggestionAnchor | Suggestion | null | undefined) =>
    [s?.time_sec !== undefined ? fmtTime(s.time_sec) : '', s?.shot_id || ''].filter(Boolean).join(' · ');

  const submitted = gate?.comment && gate.status !== 'pending' ? gate : null;
  const approvePrimary = !anchor && isPendingReview(gate?.status) && !items.length && !reviewDisabled && !approveDisabled;

  return (
    <section
      aria-label="剪辑建议"
      className={cn(
        'flex min-h-0 flex-col overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]',
        className
      )}
    >
      <header className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-3">
        <span className="inline-flex items-center gap-2 text-sm font-medium text-[var(--text-primary)]">
          <MessageSquarePlus className="size-4 text-[var(--text-secondary)]" />
          剪辑建议
          {items.length > 0 && (
            <span
              className="grid h-4 min-w-4 place-items-center rounded-full bg-[var(--surface-3)] px-1 tabular-nums text-micro font-medium"
            >
              {items.length}
            </span>
          )}
        </span>
        {submitted && (
          <HoverInfo
            align="end"
            title={`上次提交${submitted.version ? ` · ${submitted.version}` : ''}`}
            rows={[['内容', <span className="whitespace-pre-wrap">{submitted.comment}</span>]]}
          >
            <StatusPill className="cursor-default" status={submitted.status} label={`${gateLabel} · ${submitted.status === 'approved' ? '已通过' : '待修改'}`} />
          </HoverInfo>
        )}
      </header>

      <ol
        className={cn('studio-scroll min-h-0 flex-1 space-y-2 overflow-y-auto px-3', items.length && 'py-2')}
        style={anchor ? { containerType: 'size' } : undefined}
      >
        {items.length === 0 && (
          <li className={cn('flex h-full flex-col items-center justify-center gap-1.5 text-center', !anchor && 'min-h-24')}>
            <span className="grid size-8 place-items-center rounded-full bg-[var(--surface-2)] [@container(height<96px)]:hidden">
              <MessageSquarePlus className="size-4 text-[var(--text-muted)]" />
            </span>
            <span className="text-xs text-[var(--text-secondary)]">边看边写想改的地方</span>
            <span className="text-xs leading-relaxed text-[var(--text-muted)] [@container(height<96px)]:hidden">
              {anchor ? '每条会自动记下当时的时间点和镜头' : '写完后统一退回修改或通过'}
            </span>
          </li>
        )}
        {items.map((s) => (
          <li
            key={s.id}
            ref={activeNote?.id === s.id ? currentCard : null}
            aria-current={activeNote?.id === s.id ? 'true' : undefined}
            onClick={(e) => {
              if (s.time_sec !== undefined && !(e.target as Element).closest('button')) onSeek?.(s.time_sec, s.id);
            }}
            className={cn(
              'group relative rounded-lg border px-2.5 py-1.5',
              onSeek && s.time_sec !== undefined && 'cursor-pointer',
              activeNote?.id === s.id
                ? 'border-(--accent-orange)/60 bg-(--accent-orange)/[0.06]'
                : 'border-transparent bg-[var(--surface-0)] hover:border-[var(--border-default)]'
            )}
          >
            {(s.time_sec !== undefined || s.shot_id) && (
              <div className="mb-1 flex items-center gap-1.5">
                {s.time_sec !== undefined && (
                  <button
                    type="button"
                    disabled={!onSeek}
                    onClick={() => onSeek?.(s.time_sec!, s.id)}
                    aria-label={`跳到 ${fmtTime(s.time_sec)} · ${s.text}`}
                    title="跳到这里"
                    className="rounded-md bg-(--accent-orange)/15 px-1.5 py-px tabular-nums text-xs font-medium text-(--accent-orange-text) enabled:hover:bg-(--accent-orange)/25 enabled:cursor-pointer"
                  >
                    {fmtTime(s.time_sec)}
                  </button>
                )}
                {s.shot_id && (
                  <span className="rounded-md bg-[var(--surface-2)] px-1.5 py-px text-xs tabular-nums text-[var(--text-secondary)]">{s.shot_id}</span>
                )}
              </div>
            )}
            <p className="whitespace-pre-wrap break-words pe-5 text-meta text-[var(--text-primary)]">{s.text}</p>
            <button
              type="button"
              onClick={() => remove(s.id)}
              aria-label="删除这条建议"
              className="absolute end-1.5 top-1.5 z-10 rounded-md p-1 text-[var(--text-muted)] opacity-0 hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)] group-hover:opacity-100 focus-visible:opacity-100 cursor-pointer"
            >
              <X className="size-3" />
            </button>
          </li>
        ))}
      </ol>

      <div className="shrink-0 space-y-2 px-3 pb-2">
        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-0)] transition-colors focus-within:border-(--accent-orange)/60">
          {anchor && (
            <div className="flex items-center gap-1 px-3 pt-1.5 text-xs">
              {usePin && anchorText(live) ? (
                <span className="inline-flex items-center gap-0.5 rounded-md bg-(--accent-orange)/12 py-px ps-1.5 pe-0.5 tabular-nums text-(--accent-orange-text)">
                  {anchorText(live)}
                  {pinned && (
                    <button
                      type="button"
                      onClick={() => setPinned(anchor ?? null)}
                      aria-label="改为当前播放位置"
                      title="改为当前播放位置"
                      className="press rounded p-0.5 hover:bg-(--accent-orange)/20 cursor-pointer"
                    >
                      <RotateCcw className="size-2.5" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setUsePin(false)}
                    aria-label="不关联时间点"
                    title="不关联时间点"
                    className="press rounded p-0.5 hover:bg-(--accent-orange)/20 cursor-pointer"
                  >
                    <X className="size-2.5" />
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => setUsePin(true)}
                  className="rounded-md px-1 text-[var(--text-muted)] hover:text-(--accent-orange-text) cursor-pointer"
                >
                  + 关联当前时间点
                </button>
              )}
            </div>
          )}
          <div className="flex items-end gap-2 px-2 py-1.5 ps-3">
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
              placeholder="想怎么改？如：这段转场再慢一点"
              className="block min-h-8 min-w-0 flex-1 resize-none bg-transparent text-meta text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none [@media(max-height:760px)]:h-8"
            />
            <button
              type="button"
              onClick={submitNote}
              disabled={!text.trim()}
              aria-label="添加建议（Enter）"
              title="添加（Enter），Shift+Enter 换行"
              className="press grid size-7 shrink-0 place-items-center rounded-full bg-(--text-primary) text-[var(--surface-0)] enabled:cursor-pointer disabled:bg-[var(--surface-2)] disabled:text-[var(--text-muted)]"
            >
              <ArrowUp className="size-3.5" />
            </button>
          </div>
        </div>

        <div className="grid grid-cols-[auto_1fr] gap-2">
          <button
            type="button"
            disabled={busy || reviewDisabled || approveDisabled}
            title={reviewDisabled || approveDisabled ? approveDisabledTitle : undefined}
            onClick={() => runGate('approve')}
            className={cn(
              'press inline-flex h-8 items-center justify-center gap-1 rounded-lg border px-3 text-meta font-medium disabled:opacity-40 enabled:cursor-pointer',
              approvePrimary
                ? 'border-transparent bg-(--accent-orange) text-(--on-accent-orange) enabled:hover:bg-(--accent-orange-bright)'
                : 'border-[var(--border-default)] text-[var(--text-secondary)] enabled:hover:border-(--accent-emerald)/50 enabled:hover:text-(--accent-emerald-text)'
            )}
          >
            <Check className="size-3.5" />
            {approveLabel}
          </button>
          <button
            type="button"
            disabled={busy || reviewDisabled || items.length === 0}
            title={reviewDisabled ? approveDisabledTitle : undefined}
            onClick={() => runGate('reject')}
            className="press h-8 rounded-lg bg-(--accent-orange) text-meta font-medium tabular-nums text-[var(--on-accent-orange)] enabled:hover:bg-(--accent-orange-bright) enabled:cursor-pointer disabled:bg-[var(--surface-2)] disabled:text-[var(--text-muted)]"
          >
            {rejectLabel}
            {items.length > 0 ? ` · ${items.length} 条` : ''}
          </button>
        </div>
      </div>

      <StudioDialog
        open={confirmApproveOpen}
        preventClose={busy}
        onClose={() => setConfirmApproveOpen(false)}
        title={`确认直接「${approveLabel}」？`}
        subtitle={`当前仍有 ${items.length} 条未退回的剪辑建议`}
      >
        <div className="space-y-4 w-[min(420px,82vw)] text-meta">
          <p className="leading-relaxed text-[var(--text-secondary)]">
            直接通过将把这 {items.length} 条建议作为通过备注记录并放行下一阶段，不会退回修改。若希望 AI 先按建议修改，请点击「取消」后使用「{rejectLabel}」。
          </p>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              data-dialog-autofocus
              disabled={busy}
              onClick={() => setConfirmApproveOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-meta font-medium disabled:opacity-50 cursor-pointer"
            >
              取消
            </button>
            <SecondaryButton
              type="button"
              disabled={busy}
              onClick={async () => {
                setConfirmApproveOpen(false);
                await runGate('approve', true);
              }}
            >
              仍然{approveLabel}
            </SecondaryButton>
          </div>
        </div>
      </StudioDialog>
    </section>
  );
}
