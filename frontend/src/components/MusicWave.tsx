import React, { useEffect, useState } from 'react';

/**
 * Waveform of just the stretch of music the cut uses (startSec … startSec+durSec),
 * so it lines up bar-for-bar with the picture track above it.
 */
export function MusicWave({
  url,
  startSec,
  durSec,
  progress,
  bars = 180,
  height = 36,
  onSeekFraction,
}: {
  url: string;
  startSec: number;
  durSec: number;
  progress: number;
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

  return (
    <div
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        onSeekFraction?.((e.clientX - r.left) / r.width);
      }}
      style={{ height }}
      className="flex cursor-pointer items-center gap-px rounded-lg bg-[var(--surface-1)] px-1"
    >
      {peaks === null ? (
        <span className="w-full text-center text-micro text-[var(--text-muted)]">载入音乐…</span>
      ) : (
        peaks.map((p, i) => (
          <span
            key={i}
            style={{ height: `${Math.max(10, p * 92)}%` }}
            className={`flex-1 rounded-full ${i / peaks.length < progress ? 'bg-(--accent-cyan)' : 'bg-(--accent-cyan)/35'}`}
          />
        ))
      )}
    </div>
  );
}
