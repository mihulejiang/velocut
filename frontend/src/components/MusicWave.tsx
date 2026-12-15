import { useEffect, useMemo, useState } from 'react';
import type { EpisodeDetail } from '../types';

function beatMarks(start: number | undefined, duration: number, interval: number | undefined, beats: EpisodeDetail['beats_summary']) {
  const ticks: number[] = [];
  const drops: number[] = [];
  if (start == null || !Number.isFinite(start) || !Number.isFinite(duration) || duration <= 0) return { ticks, drops };
  if (interval && Number.isFinite(interval) && interval > 0) {
    const phase = Number.isFinite(beats?.phase_sec) ? beats?.phase_sec : 0;
    const first = Math.ceil((start - phase) / interval);
    // Thin a very dense grid without changing its phase.
    const step = Math.max(1, Math.ceil(duration / interval / 320));
    for (let i = 0; i < 320; i++) {
      const time = (first + i * step) * interval + phase - start;
      if (time >= duration) break;
      ticks.push(time);
    }
  }
  if (Array.isArray(beats?.drop_points)) {
    for (const point of beats.drop_points) {
      const sec = typeof point === 'number' ? point : point?.quantized_sec ?? point?.time_sec;
      if (Number.isFinite(sec) && sec >= start && sec < start + duration) drops.push(sec - start);
    }
  }
  return { ticks, drops };
}

/**
 * Waveform of just the stretch of music the cut uses (startSec … startSec+durSec),
 * so it lines up bar-for-bar with the picture track above it.
 */
export function MusicWave({
  url,
  label,
  startSec,
  durSec,
  strongBeatSec,
  beats,
  bars = 180,
  height = 40,
  onSeekFraction,
}: {
  url: string;
  /** Track name shown on the clip, like an editor's audio clip. */
  label?: string;
  startSec?: number;
  durSec: number;
  strongBeatSec?: number;
  beats?: EpisodeDetail['beats_summary'];
  bars?: number;
  height?: number;
  onSeekFraction?: (f: number) => void;
}) {
  const [peaks, setPeaks] = useState<number[] | null>(null);
  const { ticks, drops } = useMemo(
    () => beatMarks(startSec, durSec, strongBeatSec, beats),
    [startSec, durSec, strongBeatSec, beats]
  );

  useEffect(() => {
    let cancelled = false;
    setPeaks(null);
    if (!url || durSec <= 0) return;
    (async () => {
      const buf = await fetch(url).then((r) => r.arrayBuffer());
      const ctx = new OfflineAudioContext(1, 1, 44100);
      const audio = await ctx.decodeAudioData(buf);
      const ch = audio.getChannelData(0);
      const sr = audio.sampleRate;
      const s0 = Math.max(0, Math.floor((startSec ?? 0) * sr));
      const s1 = Math.min(ch.length, s0 + Math.floor(durSec * sr));
      const per = Math.max(1, Math.floor(durSec * sr / bars));
      const out: number[] = [];
      for (let i = 0; i < bars; i++) {
        let m = 0;
        const a = s0 + i * per;
        const b = Math.min(s1, a + per);
        for (let j = a; j < b; j += 32) m = Math.max(m, Math.abs(ch[j]));
        out.push(m);
      }
      const max = Math.max(...out, 1e-3);
      if (!cancelled) setPeaks(out.map((v) => v / max));
    })().catch(() => !cancelled && setPeaks([]));
    return () => {
      cancelled = true;
    };
  }, [url, startSec, durSec, bars]);

  const row = (cls: string) =>
    peaks!.map((p, i) => <span key={i} style={{ height: `${Math.max(10, p * 92)}%` }} className={`flex-1 rounded-full ${cls}`} />);

  return (
    <div
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        onSeekFraction?.((e.clientX - r.left) / r.width);
      }}
      style={{ height }}
      className="relative cursor-pointer overflow-hidden rounded-md bg-(--text-primary)/5 outline-1 -outline-offset-1 outline-[var(--border-default)] hover:outline-[var(--border-strong)]"
    >
      {peaks === null ? (
        <span className="anim-delayed-fade flex h-full items-center justify-center text-xs text-[var(--text-muted)]">载入音乐…</span>
      ) : (
        <>
          <div className="absolute inset-0 flex items-center gap-px pt-2">{row('bg-(--text-primary)/30')}</div>
          {/* Played part: same bars, clipped by the playhead's --p, so it moves every frame. */}
          <div
            aria-hidden="true"
            style={{ clipPath: 'inset(0 calc((1 - var(--p, 0)) * 100%) 0 0)' }}
            className="absolute inset-0 flex items-center gap-px pt-2"
          >
            {row('bg-(--accent-orange)')}
          </div>
          {label && (
            <span className="absolute bottom-1 start-1 max-w-[50%] truncate rounded bg-(--surface-1)/90 px-1 text-micro font-medium text-[var(--text-secondary)]">{label}</span>
          )}
        </>
      )}
      {ticks.map(t => (
        <span key={t} aria-hidden="true" style={{ left: `${t / durSec * 100}%` }} className="absolute top-0 h-1.5 w-px bg-[var(--text-secondary)]" />
      ))}
      {drops.map((t, i) => (
        <span
          key={i}
          role="img"
          aria-label={`Drop ${t.toFixed(2)} 秒`}
          title={`Drop · ${t.toFixed(2)} 秒`}
          style={{ left: `${t / durSec * 100}%` }}
          className="absolute top-0 h-5 w-0.5 bg-(--accent-orange) before:absolute before:-left-0.5 before:size-1.5 before:rounded-b-sm before:bg-inherit"
        />
      ))}
    </div>
  );
}
