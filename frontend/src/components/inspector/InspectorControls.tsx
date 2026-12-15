import React, { useId, useLayoutEffect, useRef, useState } from 'react';
import { ChevronDown, RotateCcw } from 'lucide-react';
import { cn, ScrubLabel } from '../ui';

/** Retain exiting content for the actual CSS transition, including interrupted exits.
 * Without a transition (keyboard, reduced motion, unsupported CSS) unmount before paint. */
export function useClosingContent<T>(ref: React.RefObject<HTMLElement | null>, current: T | null, property: 'height' | 'opacity') {
  const [previous, setPrevious] = useState(current);
  useLayoutEffect(() => {
    if (current !== null || previous === null) {
      setPrevious(current);
      return;
    }
    const transition = ref.current?.getAnimations?.().find((a) =>
      'transitionProperty' in a && a.transitionProperty === property
    );
    if (!transition) {
      setPrevious(null);
      return;
    }
    let active = true;
    const done = () => { if (active) setPrevious(null); };
    transition.finished.then(done, done);
    return () => { active = false; };
  }, [ref, current, previous, property]);
  return current ?? previous;
}

export function InspectorCollapse({
  id, open, keepMounted = false, children,
}: { id: string; open: boolean; keepMounted?: boolean; children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const mounted = useClosingContent(ref, open || keepMounted ? true : null, 'height');
  return (
    <div ref={ref} id={id} className="studio-collapse" data-open={open} inert={!open}>
      {mounted && <div className="space-y-2.5 px-1 pb-1 pt-2">{children}</div>}
    </div>
  );
}

export function InspectorGroup({
  title, children, defaultOpen = true, onReset, summary, keepMounted,
}: {
  title: string;
  children: React.ReactNode;
  defaultOpen?: boolean;
  onReset?: () => void;
  summary?: React.ReactNode;
  keepMounted?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const contentId = useId();
  return (
    <section>
      <div className="flex min-h-7 items-center gap-2">
        <h3 className="min-w-0 flex-1">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={contentId}
            onClick={() => setOpen(!open)}
            className="flex w-full items-center gap-1.5 py-1 text-sm font-medium cursor-pointer hover:text-(--text-secondary)"
          >
            <ChevronDown className={cn('size-3.5 shrink-0', !open && '-rotate-90')} />
            <span className="shrink-0">{title}</span>
            {summary && <span className="truncate text-xs text-(--text-secondary) font-normal tabular-nums">{summary}</span>}
          </button>
        </h3>
        {onReset && (
          <button
            type="button"
            title={`重置${title}`}
            onClick={onReset}
            className="shrink-0 cursor-pointer px-1 py-1 text-xs font-medium text-(--text-muted) hover:text-(--text-primary)"
          >
            重置本组
          </button>
        )}
      </div>
      <InspectorCollapse id={contentId} open={open} keepMounted={keepMounted}>{children}</InspectorCollapse>
    </section>
  );
}

export function ResetButton({ label, onReset }: { label: string; onReset: () => void }) {
  return (
    <button
      type="button"
      aria-label={`重置${label}`}
      title={`重置${label}`}
      className="inline-grid size-5 shrink-0 place-items-center rounded-md text-(--text-muted) hover:text-(--text-primary) hover:bg-(--text-primary)/8 cursor-pointer"
      onClick={onReset}
    >
      <RotateCcw className="size-3" />
    </button>
  );
}

type NumberFieldProps = {
  label: string;
  min?: number;
  max?: number;
  step?: number;
  ariaLabel?: string;
  placeholder?: string;
  inline?: boolean;
  metric?: boolean;
} & (
  | { value: number; initial: number; onChange: (value: number) => void }
  | { value: string; initial: string; onTextChange: (value: string) => void }
);

/** String-backed inputs must keep the empty value (automatic timing or bitrate). */
export function NumberField(props: NumberFieldProps) {
  const id = useId();
  const { label, value, min, max, step, ariaLabel, placeholder, inline, metric } = props;
  const set = (v: string | number) => {
    if ('onTextChange' in props) props.onTextChange(String(v));
    else props.onChange(Number(v));
  };
  const reset = () => set(props.initial);
  return (
    <div className={cn('min-w-0 text-meta', inline && 'flex items-center gap-1')}>
      <div className="flex items-center justify-between gap-0.5">
        <label htmlFor={id} className="text-(--text-secondary)">
          <ScrubLabel value={value === '' ? min ?? 0 : Number(value)} min={min} max={max} step={step} onChange={set} onReset={reset}>
            {label}
          </ScrubLabel>
        </label>
        {!inline && <ResetButton label={label} onReset={reset} />}
      </div>
      <input
        id={id}
        type="number"
        aria-label={ariaLabel}
        placeholder={placeholder}
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => set(e.target.value)}
        className={cn(
          'min-w-0 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 tabular-nums',
          inline ? 'w-[76px]' : 'w-full',
          metric && 'text-metric font-medium'
        )}
      />
      {inline && <ResetButton label={label} onReset={reset} />}
    </div>
  );
}

export function RangeField({
  label, value, min, max, step, initial, onChange, name, display = value.toFixed(2), unit, valueText,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  initial: number;
  onChange: (v: number) => void;
  name?: string;
  display?: string;
  unit?: string;
  valueText?: string;
}) {
  const id = useId();
  const reset = () => onChange(initial);
  return (
    <div>
      <div className="flex items-center gap-1 text-meta">
        <label htmlFor={id} className="flex-1 text-(--text-secondary)">
          <ScrubLabel value={value} min={min} max={max} step={step} onChange={onChange} onReset={reset}>
            {label}
          </ScrubLabel>
        </label>
        <span className="font-medium tabular-nums">
          {display}
          {unit && <span className="ms-0.5 text-xs font-normal text-(--text-muted)">{unit}</span>}
        </span>
        <ResetButton label={label} onReset={reset} />
      </div>
      <input
        id={id}
        name={name}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-valuetext={valueText ?? `${label} ${display}`}
        onChange={(e) => onChange(Number(e.target.value))}
        style={{ '--attr-min': min, '--attr-max': max, '--control-value': value } as React.CSSProperties}
        className="studio-slider block"
      />
    </div>
  );
}
