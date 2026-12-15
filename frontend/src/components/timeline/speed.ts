import type { DraftShot } from '../../draft';
import type { EpisodeDetail, TelemetrySpeedSeriesResponse } from '../../types';

type Sample = { t: number; speed: number };

// The server treats creation_time without a time zone as UTC.
function epoch(iso?: string | null) {
  if (!iso) return null;
  const date = iso.trim().replace(' ', 'T');
  const ms = Date.parse(/(z|[+-]\d{2}:?\d{2})$/i.test(date) ? date : date + 'Z');
  return Number.isFinite(ms) ? ms / 1000 : null;
}

/** Interpolate inside the sampled interval only. A gap between shots is not a speed ramp. */
export function speedAt(points: Sample[], t: number) {
  if (!points.length || t < points[0].t || t > points[points.length - 1].t) return null;
  let lo = 0;
  let hi = points.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid].t <= t) lo = mid;
    else hi = mid;
  }
  const a = points[lo];
  const b = points[hi];
  return b.t === a.t ? a.speed : a.speed + (b.speed - a.speed) * ((t - a.t) / (b.t - a.t));
}

// Match DraftPlayer: during a dissolve, the previous clip stays on screen until its out point.
export function visibleStart(shots: DraftShot[], s: DraftShot) {
  return s.idx ? Math.max(s.tIn, shots[s.idx - 1].tOut) : s.tIn;
}

export function projectSpeed(
  series: TelemetrySpeedSeriesResponse,
  clips: NonNullable<EpisodeDetail['media_inventory']>['clips'],
  shots: DraftShot[],
  offset: number,
) {
  const points = series.series
    .filter(p => Number.isFinite(p.t_rel_sec) && Number.isFinite(p.speed_kmh))
    .map(p => ({ t: p.t_rel_sec, speed: p.speed_kmh }))
    .sort((a, b) => a.t - b.t);
  if (!points.length) return [];
  const rideStart = series.start_epoch_sec ?? epoch(series.start_utc);
  return shots.map(s => {
    const clip = clips?.find(c => c.filename === s.filename || c.rel_path === s.filename)
      ?? (s.clip_id ? clips?.find(c => c.id === s.clip_id) : undefined);
    const clipStart = epoch(clip?.creation_time);
    const delta = clipStart !== null && rideStart !== null ? clipStart - rideStart : 0;
    // pipeline/renderer.py: source time = start_sec + (t - timeline_in_sec), always 1×.
    const shift = delta + s.start_sec + offset - s.tIn;
    const start = visibleStart(shots, s);
    const from = Math.max(start + shift, points[0].t);
    const to = Math.min(s.tOut + shift, points[points.length - 1].t);
    if (from >= to) return [];
    // Keep the two interpolated endpoints even for shots shorter than the sampling interval.
    // Retain the exact draft timestamps so rounding the UTC shift cannot put a seek outside the curve.
    const segment: Sample[] = [{ t: from === start + shift ? start : from - shift, speed: speedAt(points, from)! }];
    for (const p of points) {
      if (p.t > from && p.t < to) segment.push({ t: p.t - shift, speed: p.speed });
    }
    segment.push({ t: to === s.tOut + shift ? s.tOut : to - shift, speed: speedAt(points, to)! });
    return segment;
  });
}
