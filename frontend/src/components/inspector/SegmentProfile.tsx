import { useRef } from 'react';
import { fmtTime } from '../../api';
import type { SegmentCandidates, SegmentRequest } from '../../types';
import { cn } from '../ui';

type Range = Pick<SegmentRequest, 'start_t' | 'end_t' | 'source'>;

export function SegmentProfile({ profile, range, disabled, onChange }: {
  profile: SegmentCandidates['profile'];
  range: Range;
  disabled: boolean;
  onChange: (value: Range) => void;
}) {
  const graph = useRef<HTMLDivElement>(null);
  const origin = useRef<Range>(range);
  const drag = useRef<{ id: number; x: number; secondsPerPixel: number } | null>(null);
  const first = profile[0].t;
  const last = profile[profile.length - 1].t;
  const heights = profile.map(p => p.elevation_m);
  const low = Math.min(...heights);
  const high = Math.max(...heights);
  const fraction = (t: number) => (t - first) / (last - first);
  const start = fraction(range.start_t);
  const end = fraction(range.end_t);
  const curve = profile.map(p => {
    const y = 90 - (p.elevation_m - low) / Math.max(high - low, 1) * 80;
    return `${fraction(p.t) * 400},${y}`;
  }).join(' ');

  const restore = () => {
    drag.current = null;
    onChange(origin.current);
  };

  return (
    <section className="space-y-2" aria-label="赛段范围">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium">海拔剖面</h3>
        <span className="text-xs text-(--text-secondary)">{low.toFixed(0)}–{high.toFixed(0)} m · 横轴为骑行时间</span>
      </div>
      <div className="rounded-lg bg-(--surface-1) px-3 py-2">
        <div ref={graph} className="relative h-24">
          <svg aria-hidden="true" className="size-full" viewBox="0 0 400 100" preserveAspectRatio="none">
            <polygon points={`0,100 ${curve} 400,100`} fill="var(--text-secondary)" fillOpacity=".12" />
            <polyline points={curve} stroke="var(--text-secondary)" strokeWidth="1.5" fill="none" />
            <rect x={start * 400} width={(end - start) * 400} height="100" fill="var(--accent-orange)" fillOpacity=".14" />
          </svg>
          {(['start_t', 'end_t'] as const).map(key => {
            const left = key === 'start_t';
            const label = left ? '赛段起点' : '赛段终点';
            const min = left ? first : Math.min(last, range.start_t + 0.1);
            const max = left ? Math.max(first, range.end_t - 0.1) : last;
            const change = (t: number) => {
              const next = Number(Math.max(min, Math.min(max, Math.round(t * 10) / 10)).toFixed(3));
              if (next !== range[key]) onChange({ ...range, [key]: next, source: 'manual' });
            };
            return (
              <div key={key} className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-(--accent-orange)"
                style={{ left: `${fraction(range[key]) * 100}%` }}>
                {/* Separate vertical hit areas keep both handles reachable for very short ranges. */}
                <button
                  type="button" role="slider" disabled={disabled}
                  aria-label={label} aria-valuemin={min} aria-valuemax={max} aria-valuenow={range[key]}
                  aria-valuetext={fmtTime(range[key])}
                  title={`${label} · ${fmtTime(range[key])}`}
                  className={cn('absolute left-1/2 flex h-1/2 w-6 -translate-x-1/2 touch-none justify-center rounded-lg enabled:cursor-ew-resize focus-visible:outline-2 focus-visible:outline-(--accent-orange)',
                    left ? 'top-0 items-start' : 'bottom-0 items-end')}
                  onFocus={() => { origin.current = range; }}
                  onPointerDown={e => {
                    if (!e.isPrimary || e.button !== 0 || !graph.current) return;
                    const width = graph.current.getBoundingClientRect().width;
                    if (!width) return;
                    e.currentTarget.focus({ preventScroll: true });
                    e.currentTarget.setPointerCapture(e.pointerId);
                    origin.current = range;
                    drag.current = { id: e.pointerId, x: e.clientX, secondsPerPixel: (last - first) / width };
                  }}
                  onPointerMove={e => {
                    const d = drag.current;
                    if (!d || e.pointerId !== d.id || disabled) return;
                    change(origin.current[key] + (e.clientX - d.x) * d.secondsPerPixel);
                  }}
                  onPointerCancel={e => { if (drag.current?.id === e.pointerId) restore(); }}
                  onLostPointerCapture={() => { drag.current = null; }}
                  onKeyDown={e => {
                    const step = e.shiftKey ? 0.1 : 1;
                    if (e.key === 'Escape') {
                      if (!drag.current && range[key] === origin.current[key]) return;
                      restore();
                    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') change(range[key] - step);
                    else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') change(range[key] + step);
                    else if (e.key === 'Home') change(min);
                    else if (e.key === 'End') change(max);
                    else return;
                    e.preventDefault();
                    e.stopPropagation();
                  }}
                >
                  <span className="grid h-6 w-3.5 place-items-center rounded-md bg-(--accent-orange)">
                    <span className="h-3 w-1 border-x border-(--on-accent-orange)" />
                  </span>
                </button>
              </div>
            );
          })}
        </div>
        <div className="mt-2 flex items-center justify-between gap-1 text-meta tabular-nums">
          <span>起点 {fmtTime(range.start_t)}</span>
          <span>终点 {fmtTime(range.end_t)}</span>
        </div>
      </div>
      {!disabled && <p className="text-xs text-(--text-muted)">拖动橙色手柄，方向键调整 1 秒，按住 Shift 微调 0.1 秒，Esc 还原。</p>}
    </section>
  );
}
