import React, { useEffect, useId, useRef, useState } from 'react';
import { clsx, type ClassValue } from 'clsx';
import { extendTailwindMerge } from 'tailwind-merge';
import { MoreHorizontal, X } from 'lucide-react';

// Register custom font sizes so tailwind-merge keeps them alongside text colours.
const twMerge = extendTailwindMerge({
  extend: { classGroups: { 'font-size': [{ text: ['micro', 'meta', 'item', 'metric'] }] } },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/** Place inside the field's label. The native input remains the keyboard control. */
export function ScrubLabel({
  children, value, onChange, onReset, min = -Infinity, max = Infinity, step = 1,
  disabled = false, className,
}: {
  children: React.ReactNode;
  value: number;
  onChange: (value: number) => void;
  onReset: () => void;
  min?: number;
  max?: number;
  step?: number;
  disabled?: boolean;
  className?: string;
}) {
  const drag = useRef<{ id: number; x: number; start: number; steps: number } | null>(null);
  return (
    <span
      className={cn('select-none', !disabled && 'touch-none cursor-ew-resize', className)}
      title={disabled ? undefined : '左右拖动调整，按住 Shift 细调，双击重置'}
      onDoubleClick={(e) => {
        if (disabled) return;
        e.preventDefault();
        onReset();
      }}
      onPointerDown={(e) => {
        if (disabled || e.button !== 0 || !e.isPrimary || !Number.isFinite(value)) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = { id: e.pointerId, x: e.clientX, start: value, steps: 0 };
      }}
      onPointerMove={(e) => {
        const d = drag.current;
        if (!d || d.id !== e.pointerId || disabled) return;
        // Accumulate travel so pressing Shift mid-drag does not jump or break integer fields.
        d.steps += (e.clientX - d.x) / (e.shiftKey ? 40 : 4);
        d.x = e.clientX;
        const next = Number((d.start + Math.trunc(d.steps) * step).toFixed(8));
        const bounded = Math.max(min, Math.min(max, next));
        if (next !== bounded) d.steps = (bounded - d.start) / step;
        if (bounded !== value) onChange(bounded);
      }}
      onPointerCancel={(e) => {
        if (drag.current?.id === e.pointerId && !disabled) onChange(drag.current.start);
      }}
      onLostPointerCapture={() => { drag.current = null; }}
    >
      {children}
    </span>
  );
}

/**
 * The one select control (DESIGN.md · Components): native <select> for keyboard
 * and screen-reader behaviour, styled once by `.studio-select`. Pass only layout
 * classes (width, flex, truncate, font-mono); size, colours and states come from here.
 */
export function Select({ className, ...props }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn('studio-select', className)} {...props} />;
}

/** Above this many options a Select groups them (DESIGN.md · Components). */
export const SELECT_GROUP_THRESHOLD = 7;

/**
 * Options for a `Select`. With more than SELECT_GROUP_THRESHOLD items and at least two
 * groups they render as native <optgroup>s (keeps keyboard and screen-reader behaviour);
 * otherwise as a flat list. Groups keep first-appearance order unless `groupOrder` is given.
 */
export function SelectOptions<T>({
  items,
  getValue,
  getLabel,
  getGroup,
  groupOrder,
}: {
  items: T[];
  getValue: (item: T) => string;
  getLabel: (item: T) => React.ReactNode;
  getGroup: (item: T) => string | null | undefined;
  groupOrder?: string[];
}) {
  const renderOption = (item: T) => {
    const value = getValue(item);
    return (
      <option key={value} value={value}>
        {getLabel(item)}
      </option>
    );
  };
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const g = getGroup(item) || '其他';
    const list = groups.get(g);
    if (list) list.push(item);
    else groups.set(g, [item]);
  }
  if (items.length <= SELECT_GROUP_THRESHOLD || groups.size < 2) return <>{items.map(renderOption)}</>;
  const keys = [...groups.keys()];
  if (groupOrder) {
    const rank = (k: string) => (groupOrder.includes(k) ? groupOrder.indexOf(k) : groupOrder.length);
    keys.sort((a, b) => rank(a) - rank(b));
  }
  return (
    <>
      {keys.map((k) => (
        <optgroup key={k} label={`${k}（${groups.get(k)!.length}）`}>
          {groups.get(k)!.map(renderOption)}
        </optgroup>
      ))}
    </>
  );
}

/** Year-month group label ("2026-11") from a date-like string; null when it has none. */
export function monthGroup(value: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d{2})/.exec(String(value ?? ''));
  return m ? `${m[1]}-${m[2]}` : null;
}

/** Group labels for export records (`ExportRecord.kind`), in display order. */
export const EXPORT_KIND_GROUP: Record<string, string> = { final: '终版', preview: '预览', vertical: '竖版' };
export const EXPORT_KIND_ORDER = ['终版', '预览', '竖版', '其他'];

/** Group labels for clip curation tiers (`ClipCurationItem.curation_tier`), in display order. */
export const CLIP_TIER_GROUP: Record<string, string> = { highlight: '高光', candidate: '备选', skip_suggested: '建议跳过' };
export const CLIP_TIER_ORDER = ['高光', '备选', '建议跳过', '未评级'];

type SecondaryButtonSize = 'md' | 'sm' | 'xs';
const SECONDARY_SIZE: Record<SecondaryButtonSize, string> = {
  md: 'min-h-[30px] px-3 py-1 text-meta',
  sm: 'px-2.5 py-1 text-xs',
  xs: 'px-2 py-0.5 text-xs rounded-md',
};

/**
 * Neutral secondary button (DESIGN.md · Components · button-secondary): surface-muted
 * fill, default border, primary text, weight 500. Pass only layout classes
 * (width, shrink, margins, padding tweaks for block buttons).
 */
export const SecondaryButton = React.forwardRef<
  HTMLButtonElement,
  React.ButtonHTMLAttributes<HTMLButtonElement> & { size?: SecondaryButtonSize }
>(function SecondaryButton({ size = 'md', className, type = 'button', ...props }, ref) {
  return (
    <button
      ref={ref}
      type={type}
      className={cn(
        'inline-flex items-center justify-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--border-strong)] cursor-pointer disabled:cursor-not-allowed disabled:opacity-45',
        SECONDARY_SIZE[size],
        className,
      )}
      {...props}
    />
  );
});

export type MoreMenuItem = {
  label: string;
  icon?: React.ReactNode;
  onSelect: () => void;
  disabled?: boolean;
  /** Destructive: shown in the danger text colour, never as a filled red button. */
  danger?: boolean;
};

/**
 * "More" menu for secondary actions (DESIGN.md · Components): a card keeps one
 * visible primary action and puts the rest here. Arrow keys move, Escape closes
 * and returns focus to the trigger.
 */
export function MoreMenu({ label, items }: { label: string; items: MoreMenuItem[] }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuId = useId();
  const disabled = items.every((item) => item.disabled);

  useEffect(() => {
    if (!open) return;
    if (disabled) {
      setOpen(false);
      return;
    }
    const onPointerDown = (e: PointerEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    rootRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]:not(:disabled)')?.focus();
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open, disabled]);

  const onMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const enabled = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)'));
    const at = enabled.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const step = e.key === 'ArrowDown' ? 1 : -1;
      enabled[(at + step + enabled.length) % enabled.length]?.focus();
    } else if (e.key === 'Escape' || e.key === 'Tab') {
      // Escape closes only this menu, not the drawer or dialog around it.
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
      }
      setOpen(false);
      triggerRef.current?.focus();
    }
  };

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        title={label}
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          'inline-flex size-6 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed',
          open && 'bg-(--text-primary)/8 text-[var(--text-primary)]'
        )}
      >
        <MoreHorizontal className="size-3.5" />
      </button>
      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label={label}
          onKeyDown={onMenuKeyDown}
          className="anim-enter absolute end-0 top-full z-30 mt-1 min-w-36 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] p-1 shadow-(--shadow-floating)"
        >
          {items.map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              disabled={item.disabled}
              onClick={() => {
                setOpen(false);
                triggerRef.current?.focus();
                item.onSelect();
              }}
              className={cn(
                'flex w-full items-center gap-2 whitespace-nowrap rounded-md px-2 py-1.5 text-start text-meta font-medium transition-colors enabled:cursor-pointer enabled:hover:bg-(--text-primary)/8 focus-visible:bg-(--text-primary)/8 focus-visible:outline-none disabled:opacity-40',
                item.danger ? 'text-(--accent-rose-text)' : 'text-[var(--text-primary)]'
              )}
            >
              {item.icon && <span className="shrink-0 text-current [&>svg]:size-3.5">{item.icon}</span>}
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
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
      dot: 'bg-(--accent-orange)',
    },
    waiting_gate: {
      text: '待审批',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber)',
    },
    pending_review: {
      text: '待审批',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber)',
    },
    pending_user_acceptance: {
      text: '待终审',
      cls: 'bg-(--accent-amber)/15 text-(--accent-amber-text) border-(--accent-amber)/35',
      dot: 'bg-(--accent-amber)',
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
        'inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-micro font-medium whitespace-nowrap',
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
