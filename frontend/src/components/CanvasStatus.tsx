import { Check, RotateCcw } from 'lucide-react';
import { SecondaryButton, StatusPill } from './ui';

export function CanvasStatus({ status }: { status: string }) {
  if (status === 'completed') {
    return <Check role="img" aria-label="已完成" className="size-4 shrink-0 text-(--text-secondary)" />;
  }
  const label = status === 'returned' ? '需修改' : status === 'cancelled' ? '已中止' : undefined;
  return <StatusPill status={label ? 'idle' : status} label={label}
    className={status === 'waiting_gate' ? 'anim-pop text-xs' : 'text-xs'} />;
}

export function NodeFailure({ title, reason, onRetry }: {
  title: string;
  reason?: string;
  onRetry?: () => void;
}) {
  const message = reason?.trim().replace(/^失败[：:]\s*/, '') || '未提供失败原因';
  return (
    <div className="flex h-5 items-center gap-2">
      <span className="min-w-0 flex-1 truncate text-meta text-(--accent-rose-text)" title={message}>{message}</span>
      <SecondaryButton size="xs" className="nodrag nopan shrink-0" aria-label={`重试 ${title}`}
        disabled={!onRetry} onClick={event => { event.stopPropagation(); onRetry?.(); }}>
        <RotateCcw className="size-3.5" />重试
      </SecondaryButton>
    </div>
  );
}
