import { memo, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type Ref } from 'react';
import { Gauge } from 'lucide-react';
import type { EpisodeDetail, TelemetrySpeedSeriesResponse } from '../../types';
import { api } from '../../api';
import { shotAt, type DraftShot } from '../../draft';
import { projectSpeed, speedAt } from './speed';

export const SpeedTrack = memo(function SpeedTrack({
  episode, shots, duration, isDraft, updateRef,
}: {
  episode: EpisodeDetail | null;
  shots: DraftShot[];
  duration: number;
  isDraft: boolean;
  updateRef: Ref<(time: number) => void>;
}) {
  const [data, setData] = useState<TelemetrySpeedSeriesResponse | null>();
  const name = (episode?.telemetry_file || episode?.telemetry_summary) && shots.length ? episode?.name : null;
  useEffect(() => {
    setData(undefined);
    if (!name) return;
    let current = true;
    api.getTelemetrySpeedSeries(name, 1200).then(result => {
      if (current) setData(result.ok && Array.isArray(result.series) ? result : null);
    }).catch(() => {
      if (current) setData(null);
    });
    return () => { current = false; };
  }, [name, episode?.telemetry_file, episode?.telemetry_summary?.analyzed_at]);

  const clips = episode?.media_inventory?.clips;
  const sync = episode?.hud_sync;
  const verified = sync?.verified && Number.isFinite(sync.offset_sec);
  const offset = verified ? sync.offset_sec : 0;
  const segments = useMemo(
    () => data && data.episode_name === name ? projectSpeed(data, clips, shots, offset) : [],
    [data, name, clips, shots, offset]
  );
  const peak = Math.max(0, ...segments.map(segment => segment.reduce((max, p) => Math.max(max, p.speed), 0)));
  const available = duration > 0 && segments.some(segment => segment.length);
  const output = useRef<HTMLSpanElement>(null);
  const position = useRef(0);
  const update = (time: number) => {
    position.current = time;
    const el = output.current;
    if (!el) return;
    // Exports can include extra cards. Like the shot strip, this track remains a draft reference.
    const draftTime = isDraft ? time : time / duration * shots[shots.length - 1].tOut;
    const shot = shotAt(shots, draftTime);
    const speed = shot ? speedAt(segments[shot.idx], draftTime) : null;
    const text = speed == null ? '—' : speed.toFixed(1);
    if (text !== el.textContent) el.textContent = text;
  };
  useImperativeHandle(updateRef, () => update);
  // Fill the current reading even if data arrived with playback paused.
  useLayoutEffect(() => update(position.current), [segments, duration]);

  return (
    <div className="flex items-center gap-2">
      <span className="grid w-7 shrink-0 place-items-center text-[var(--text-muted)]" role="img" aria-label="速度轨" title="速度（km/h）">
        <Gauge className="size-3.5" />
      </span>
      <div className="relative h-7 min-w-0 flex-1 overflow-hidden rounded-md bg-(--text-primary)/[0.03]">
        {available ? (
          <>
            <svg viewBox={`0 0 ${shots[shots.length - 1].tOut} 28`} preserveAspectRatio="none" className="size-full text-(--data-speed)" aria-hidden="true">
              {segments.map((segment, i) => {
                if (!segment.length) return null;
                const line = segment.map(({ t, speed }) => `${t.toFixed(4)},${(27 - 25 * speed / (peak || 1)).toFixed(2)}`).join(' ');
                return (
                  <g key={i}>
                    <polygon points={`${segment[0].t},28 ${line} ${segment[segment.length - 1].t},28`} fill="currentColor" fillOpacity={0.14} />
                    <polyline points={line} fill="none" stroke="currentColor" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
                  </g>
                );
              })}
            </svg>
            <span
              title={verified ? '按已核验的时间偏移对齐' : '按素材时间估算，尚未核验时间偏移'}
              className="absolute end-0 inset-y-0 inline-flex items-center gap-1 bg-(--surface-0)/75 px-1.5 text-xs tabular-nums"
            >
              {(!isDraft || !verified) && <span className="text-[var(--text-muted)]">{isDraft ? '估算' : '草稿'}</span>}
              <span ref={output} className="w-10 text-right text-meta font-medium text-(--data-speed)" />
              <span className="text-[var(--text-secondary)]">km/h</span>
            </span>
          </>
        ) : name && data === undefined ? (
          <span className="anim-delayed-fade flex h-full items-center px-2 text-xs text-[var(--text-muted)]">载入遥测…</span>
        ) : (
          <span className="flex h-full items-center px-2 text-xs text-[var(--text-muted)]">本期未关联遥测</span>
        )}
      </div>
    </div>
  );
});
