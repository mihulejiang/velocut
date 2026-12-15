import React, { useEffect, useRef, useState } from 'react';
import WaveSurfer from 'wavesurfer.js';
import { Pause, Play, Volume2 } from 'lucide-react';
import { fmtTime } from '../api';

export function WaveSurferTrack({
  audioUrl,
  height = 54,
  syncTimeSec,
  durationOverride,
  strongBeatSec,
  dropPoints = [],
  compact = false,
  onSeek,
}: {
  audioUrl: string;
  height?: number;
  syncTimeSec?: number;
  durationOverride?: number;
  strongBeatSec?: number;
  dropPoints?: number[];
  compact?: boolean;
  onSeek?: (sec: number) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const [ready, setReady] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [curTime, setCurTime] = useState(0);
  const [dur, setDur] = useState(durationOverride || 0);
  const [err, setErr] = useState('');

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !audioUrl) return;
    setReady(false);
    setPlaying(false);
    setErr('');

    // WaveSurfer draws on canvas, so it needs resolved colors rather than var() references.
    const token = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    const ws = WaveSurfer.create({
      container: el,
      height,
      waveColor: token('--border-strong'),
      progressColor: token('--accent-orange'),
      cursorColor: token('--text-primary'),
      cursorWidth: 1.5,
      barWidth: 2,
      barGap: 1.5,
      barRadius: 2,
      normalize: true,
      interact: true,
      url: audioUrl,
    });

    ws.on('ready', (d) => {
      setReady(true);
      setDur(d || durationOverride || 0);
    });
    ws.on('play', () => setPlaying(true));
    ws.on('pause', () => setPlaying(false));
    ws.on('finish', () => setPlaying(false));
    ws.on('timeupdate', (t) => setCurTime(t));
    ws.on('interaction', (newTime) => {
      setCurTime(newTime);
      onSeek?.(newTime);
    });
    ws.on('error', (e) => {
      setErr(String(e || '音频加载失败'));
    });

    wsRef.current = ws;
    return () => {
      ws.destroy();
      wsRef.current = null;
    };
  }, [audioUrl, height]);

  // Keep cursor synced when driven by video player
  useEffect(() => {
    const ws = wsRef.current;
    if (!ws || !ready || syncTimeSec === undefined || playing) return;
    const total = ws.getDuration();
    if (total > 0 && Math.abs(ws.getCurrentTime() - syncTimeSec) > 0.25) {
      ws.setTime(Math.min(total - 0.05, Math.max(0, syncTimeSec)));
    }
  }, [syncTimeSec, ready, playing]);

  const togglePlay = () => {
    wsRef.current?.playPause();
  };

  const totalDur = dur || durationOverride || 0;
  const visibleDrops = dropPoints.filter((d) => Number.isFinite(d) && d > 0 && d < totalDur).slice(0, 5);

  return (
    <div className="flex flex-col gap-1.5">
      {!compact && (
        <div className="flex items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={togglePlay}
              disabled={!ready}
              aria-label={playing ? '暂停试听' : '播放试听'}
              className="press inline-flex size-7 items-center justify-center rounded-full bg-[var(--text-primary)] text-[var(--surface-0)] disabled:opacity-40 cursor-pointer"
            >
              {playing ? <Pause className="size-3.5" /> : <Play className="size-3.5 translate-x-[0.5px]" />}
            </button>
            <span className="inline-flex items-center gap-1 text-[var(--text-secondary)]">
              <Volume2 className="size-3.5 text-[var(--text-secondary)]" />
              <span className={!ready && !err ? 'anim-delayed-fade' : ''}>{ready ? 'WaveSurfer 实时波形' : err ? err : '波形解码中…'}</span>
            </span>
          </div>
          <span className="tabular-nums text-xs text-[var(--text-secondary)]">
            {fmtTime(curTime)} / {totalDur ? fmtTime(totalDur) : '—'}
            {strongBeatSec != null && <> · 强拍 {strongBeatSec.toFixed(2)}s</>}
          </span>
        </div>
      )}

      <div className="relative rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-0)]/70 px-2.5 py-2 overflow-hidden">
        {compact && (
          <button
            type="button"
            onClick={togglePlay}
            disabled={!ready}
            aria-label={playing ? '暂停音乐' : '试听音乐'}
            className="press absolute start-2 top-2 z-20 inline-flex size-6 items-center justify-center rounded-full bg-(--surface-0)/80 border border-[var(--border-strong)] hover:bg-[var(--surface-3)] cursor-pointer"
          >
            {playing ? <Pause className="size-3" /> : <Play className="size-3 translate-x-[0.5px]" />}
          </button>
        )}
        <div ref={containerRef} className={compact ? 'ps-7' : ''} />
        {ready && visibleDrops.length > 0 && (
          <div className="pointer-events-none absolute inset-x-2.5 inset-y-0">
            {visibleDrops.map((d, i) => {
              const pct = Math.min(98, Math.max(2, (d / totalDur) * 100));
              return (
                <div
                  key={`${d}-${i}`}
                  style={{ left: `${pct}%` }}
                  className="absolute top-0 bottom-0 w-px bg-(--accent-orange)/55"
                >
                  <span className="absolute top-1 -translate-x-1/2 rounded-full bg-(--accent-orange) px-1 py-[1px] text-micro font-medium tabular-nums text-[var(--on-accent-orange)]">
                    {Math.round(d)}s
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
