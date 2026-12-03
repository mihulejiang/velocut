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
      cls: 'bg-(--accent-emerald)/12 text-(--accent-emerald-text) border-(--accent-emerald)/25',
      dot: 'bg-(--accent-emerald)',
    },
    approved: {
      text: '已批准',
      cls: 'bg-(--accent-emerald)/12 text-(--accent-emerald-text) border-(--accent-emerald)/25',
      dot: 'bg-(--accent-emerald)',
    },
    running: {
      text: '执行中',
      cls: 'bg-(--accent-cyan)/15 text-(--accent-cyan-text) border-(--accent-cyan)/35',
      dot: 'bg-(--accent-cyan) animate-pulse',
    },
    waiting_gate: {
      text: '待审批',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber) animate-pulse',
    },
    pending: {
      text: '待审批',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber)',
    },
    revision_requested: {
      text: '需修改',
      cls: 'bg-(--accent-rose)/15 text-(--accent-rose-text) border-(--accent-rose)/35',
      dot: 'bg-(--accent-rose)',
    },
    failed: {
      text: '失败',
      cls: 'bg-(--accent-rose)/15 text-(--accent-rose-text) border-(--accent-rose)/35',
      dot: 'bg-(--accent-rose)',
    },
    idle: {
      text: '待命',
      cls: 'bg-(--text-muted)/10 text-(--text-secondary) border-(--text-muted)/20',
      dot: 'bg-(--text-muted)',
    },
  };
  const info = map[status] || map.idle;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap',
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
          <h2 id={titleId} className="text-base font-medium text-[var(--text-primary)] truncate">
            {title}
          </h2>
          {subtitle && <p className="text-xs text-[var(--text-secondary)] truncate mt-0.5">{subtitle}</p>}
        </div>
        <button
          type="button"
          onClick={() => ref.current?.close()}
          aria-label="关闭弹窗"
          className="inline-flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-(--text-primary)/5 hover:text-[var(--text-primary)] transition-colors shrink-0 cursor-pointer"
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="studio-scroll max-h-[calc(90dvh-64px)] overflow-y-auto p-5">{children}</div>
    </dialog>
  );
}
