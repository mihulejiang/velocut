import React, { useEffect, useState } from 'react';

/**
 * Waveform of just the stretch of music the cut uses (startSec … startSec+durSec),
 * so it lines up bar-for-bar with the picture track above it.
 */
export function MusicWave({
  url,
  label,
  startSec,
  durSec,
  bars = 180,
  height = 40,
  onSeekFraction,
}: {
  url: string;
  /** Track name shown on the clip, like an editor's audio clip. */
  label?: string;
  startSec: number;
  durSec: number;
  bars?: number;
  height?: number;
  onSeekFraction?: (f: number) => void;
}) {
  const [peaks, setPeaks] = useState<number[] | null>(null);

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
      const s0 = Math.max(0, Math.floor(startSec * sr));
      const s1 = Math.min(ch.length, Math.floor((startSec + durSec) * sr));
      const per = Math.max(1, Math.floor((s1 - s0) / bars));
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
      className="group relative cursor-pointer overflow-hidden rounded-md bg-(--accent-cyan)/10 shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--accent-cyan)_22%,transparent)] transition-[box-shadow] duration-150 hover:shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--accent-cyan)_45%,transparent)]"
    >
      {peaks === null ? (
        <span className="anim-delayed-fade flex h-full items-center justify-center text-micro text-[var(--text-muted)]">载入音乐…</span>
      ) : (
        <>
          <div className="anim-enter absolute inset-0 flex items-center gap-px px-1 pt-3">{row('bg-(--accent-cyan)/45')}</div>
          {/* Played part: same bars, clipped by the playhead's --p, so it moves every frame. */}
          <div
            aria-hidden="true"
            style={{ clipPath: 'inset(0 calc((1 - var(--p, 0)) * 100%) 0 0)' }}
            className="absolute inset-0 flex items-center gap-px px-1 pt-3"
          >
            {row('bg-(--accent-cyan)')}
          </div>
          {label && (
            <span className="absolute top-0.5 start-1.5 truncate text-micro font-medium text-(--accent-cyan-text)/90">{label}</span>
          )}
        </>
      )}
    </div>
  );
}
