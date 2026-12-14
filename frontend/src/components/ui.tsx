import React, { useEffect, useId, useRef } from 'react';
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
    accepted: {
      text: '已验收',
      cls: 'bg-(--accent-emerald)/12 text-(--accent-emerald-text) border-(--accent-emerald)/25',
      dot: 'bg-(--accent-emerald)',
    },
    running: {
      text: '执行中',
      cls: 'bg-(--accent-orange)/15 text-(--accent-orange-text) border-(--accent-orange)/35',
      dot: 'bg-(--accent-orange) animate-pulse',
    },
    waiting_gate: {
      text: '待审批',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber) animate-pulse',
    },
    pending_review: {
      text: '待审批',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber) animate-pulse',
    },
    pending_user_acceptance: {
      text: '待终审',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber) animate-pulse',
    },
    pending: {
      text: '待审批',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber)',
    },
    cancelled: {
      text: '已中止',
      cls: 'bg-(--accent-amber)/12 text-(--accent-amber-text) border-(--accent-amber)/30',
      dot: 'bg-(--accent-amber)',
    },
    revision_requested: {
      text: '需修改',
      cls: 'bg-(--accent-rose)/15 text-(--accent-rose-text) border-(--accent-rose)/35',
      dot: 'bg-(--accent-rose)',
    },
    changes_requested: {
      text: '需修改',
      cls: 'bg-(--accent-rose)/15 text-(--accent-rose-text) border-(--accent-rose)/35',
      dot: 'bg-(--accent-rose)',
    },
    rejected: {
      text: '已退回',
      cls: 'bg-(--accent-rose)/15 text-(--accent-rose-text) border-(--accent-rose)/35',
      dot: 'bg-(--accent-rose)',
    },
    failed: {
      text: '失败',
      cls: 'bg-(--accent-rose)/15 text-(--accent-rose-text) border-(--accent-rose)/35',
      dot: 'bg-(--accent-rose)',
    },
    not_started: {
      text: '未开始',
      cls: 'bg-(--text-muted)/10 text-(--text-secondary) border-(--text-muted)/25',
      dot: 'bg-(--text-muted)',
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
 * Compact trigger whose detailed parameters show on hover or keyboard focus,
 * so dense numbers stay out of the way until asked for.
 */
export function HoverInfo({
  children,
  rows,
  title,
  side = 'bottom',
  align = 'start',
  className,
}: {
  children: React.ReactNode;
  rows: Array<[string, React.ReactNode]>;
  title?: React.ReactNode;
  side?: 'top' | 'bottom';
  align?: 'start' | 'end';
  className?: string;
}) {
  return (
    <span tabIndex={0} className={cn('group/hi relative inline-flex outline-none', className)}>
      {children}
      <span
        role="tooltip"
        className={cn(
          'pointer-events-none invisible absolute z-50 w-64 rounded-xl glass-panel p-3 text-xs opacity-0 transition-opacity duration-150',
          'group-hover/hi:visible group-hover/hi:opacity-100 group-focus-visible/hi:visible group-focus-visible/hi:opacity-100',
          side === 'top' ? 'bottom-full mb-2' : 'top-full mt-2',
          align === 'end' ? 'end-0' : 'start-0'
        )}
      >
        {title && <span className="mb-1.5 block font-medium text-[var(--text-primary)]">{title}</span>}
        <span className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
          {rows.map(([k, v]) => (
            <React.Fragment key={k}>
              <span className="text-[var(--text-muted)] whitespace-nowrap">{k}</span>
              <span className="tabular-nums text-[var(--text-primary)] break-words">{v}</span>
            </React.Fragment>
          ))}
        </span>
      </span>
    </span>
  );
}

/**
 * Native <dialog closedby="any"> wrapper with Safari bounding-box fallback (modern-web-guidance: light-dismiss-a-dialog)
 */
export function StudioDialog({
  open,
  onClose,
  preventClose = false,
  title,
  subtitle,
  children,
  className,
}: {
  open: boolean;
  onClose: () => void;
  preventClose?: boolean;
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  className?: string;
}) {
  const ref = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    const dlg = ref.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      dlg.showModal();
      dlg.querySelector<HTMLElement>('[data-dialog-autofocus]')?.focus();
    } else if (!open && dlg.open) {
      dlg.close();
    }
  }, [open]);

  useEffect(() => {
    const dlg = ref.current;
    if (!dlg) return;
    const handleCancel = (event: Event) => {
      if (preventClose) event.preventDefault();
    };
    const handleClose = () => {
      if (preventClose && open) {
        if (!dlg.open) dlg.showModal();
        return;
      }
      onClose();
    };
    dlg.addEventListener('cancel', handleCancel);
    dlg.addEventListener('close', handleClose);

    // Mandatory Safari fallback when closedby attribute is unsupported
    const handleClick = (event: MouseEvent) => {
      if (preventClose) return;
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
      dlg.removeEventListener('cancel', handleCancel);
      dlg.removeEventListener('close', handleClose);
      dlg.removeEventListener('click', handleClick);
    };
  }, [onClose, preventClose, open]);

  return (
    <dialog
      ref={ref}
      {...({ closedby: preventClose ? 'none' : 'any' } as any)}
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
          disabled={preventClose}
          onClick={() => !preventClose && ref.current?.close()}
          aria-label="关闭弹窗"
          className="inline-flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] enabled:hover:bg-(--text-primary)/5 enabled:hover:text-[var(--text-primary)] disabled:opacity-40 transition-colors shrink-0 enabled:cursor-pointer"
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="studio-scroll max-h-[calc(90dvh-64px)] overflow-y-auto p-5">{children}</div>
    </dialog>
  );
}
