import React, { useEffect, useRef } from 'react';
import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
import { X } from 'lucide-react';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function StatusPill({
  status,
  label,
  className,
}: {
  status: string;
  label?: string;
  className?: string;
}) {
  const map: Record<string, { text: string; cls: string; dot: string }> = {
    completed: {
      text: '已完成',
      cls: 'bg-emerald-500/12 text-emerald-400 border-emerald-500/25',
      dot: 'bg-emerald-400',
    },
    approved: {
      text: '已批准',
      cls: 'bg-emerald-500/12 text-emerald-400 border-emerald-500/25',
      dot: 'bg-emerald-400',
    },
    running: {
      text: '执行中',
      cls: 'bg-sky-500/15 text-sky-300 border-sky-400/35',
      dot: 'bg-sky-400 animate-pulse',
    },
    waiting_gate: {
      text: '待审批',
      cls: 'bg-amber-500/15 text-amber-300 border-amber-400/35',
      dot: 'bg-amber-400 animate-pulse',
    },
    pending: {
      text: '待审批',
      cls: 'bg-amber-500/15 text-amber-300 border-amber-400/35',
      dot: 'bg-amber-400',
    },
    revision_requested: {
      text: '需修改',
      cls: 'bg-rose-500/15 text-rose-300 border-rose-400/35',
      dot: 'bg-rose-400',
    },
    failed: {
      text: '失败',
      cls: 'bg-rose-500/15 text-rose-300 border-rose-400/35',
      dot: 'bg-rose-400',
    },
    idle: {
      text: '待命',
      cls: 'bg-zinc-500/10 text-zinc-400 border-zinc-500/20',
      dot: 'bg-zinc-500',
    },
  };
  const info = map[status] || map.idle;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap',
        info.cls,
        className
      )}
    >
      <span className={cn('size-1.5 rounded-full shrink-0', info.dot)} aria-hidden="true" />
      <span>{label || info.text}</span>
    </span>
  );
}

/**
 * Native <dialog closedby="any"> wrapper with Safari bounding-box fallback (modern-web-guidance: light-dismiss-a-dialog)
 */
export function StudioDialog({
  open,
  onClose,
  title,
  subtitle,
  children,
  className,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  className?: string;
}) {
  const ref = useRef<HTMLDialogElement | null>(null);
  const titleId = `dlg-${title.replace(/\s+/g, '-')}`;

  useEffect(() => {
    const dlg = ref.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      dlg.showModal();
    } else if (!open && dlg.open) {
      dlg.close();
    }
  }, [open]);

  useEffect(() => {
    const dlg = ref.current;
    if (!dlg) return;
    const handleClose = () => onClose();
    dlg.addEventListener('close', handleClose);

    // Mandatory Safari fallback when closedby attribute is unsupported
    const handleClick = (event: MouseEvent) => {
      if ('closedBy' in HTMLDialogElement.prototype) return;
      if (event.target !== dlg) return;
      const rect = dlg.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) dlg.close();
    };
    dlg.addEventListener('click', handleClick);
    return () => {
      dlg.removeEventListener('close', handleClose);
      dlg.removeEventListener('click', handleClick);
    };
  }, [onClose]);

  return (
    <dialog
      ref={ref}
      {...({ closedby: 'any' } as any)}
      aria-labelledby={titleId}
      className={cn('studio-dialog', className)}
    >
      <div className="flex items-center justify-between gap-4 border-b border-[var(--border-subtle)] px-5 py-3.5">
        <div className="min-w-0">
          <h2 id={titleId} className="text-sm font-semibold text-[var(--text-primary)] truncate">
            {title}
          </h2>
          {subtitle && <p className="text-xs text-[var(--text-secondary)] truncate mt-0.5">{subtitle}</p>}
        </div>
        <button
          type="button"
          onClick={() => ref.current?.close()}
          aria-label="关闭弹窗"
          className="inline-flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-white/5 hover:text-[var(--text-primary)] transition-colors shrink-0 cursor-pointer"
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="studio-scroll max-h-[calc(90dvh-64px)] overflow-y-auto p-5">{children}</div>
    </dialog>
  );
}
