import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Download, Film, Music2, Pause, Play, Star, X } from 'lucide-react';
import type { EpisodeDetail, ExportRecord } from '../types';
import { mediaUrl } from '../api';
import {
  actName,
  bgmRelPath,
  buildDraftShots,
  fmtClock,
  plainNotes,
  shotAt,
  thumbStyle,
  transitionLabel,
  type DraftShot,
} from '../draft';
import { useSuggestions } from '../suggestions';
import { cn } from './ui';
import { DraftPlayer, type DraftPlayerHandle } from './DraftPlayer';
import { SuggestionBox } from './SuggestionBox';
import { MusicWave } from './MusicWave';

const ACT_TINTS = ['bg-(--accent-cyan)', 'bg-(--accent-amber)', 'bg-(--accent-emerald)', 'bg-(--accent-orange)'];
const TRACK_H = 48;
const THUMB_W = Math.round((320 * TRACK_H) / 140);

/**
 * The edit page: watch the AI's draft cut live (no render), select a shot to see
 * what it is, and write suggestions in one place. Exports are one click away in
 * the source switch for comparing the finished film.
 */
export function TimelineStudio({
  episode,
  onApproveGate2,
  onRejectGate2,
}: {
  episode: EpisodeDetail | null;
  onApproveGate2: (version: string, comment: string) => Promise<void> | void;
  onRejectGate2: (version: string, comment: string) => Promise<void> | void;
  onRunQa?: (exportFilename: string) => void;
  onGeneratePublishKit?: (exportFilename: string) => Promise<void>;
  onOpenLightbox?: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onToast?: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const exports = episode?.exports || [];
  const shots = useMemo(() => buildDraftShots(episode?.shotlist?.shots || []), [episode?.shotlist]);
  const draftTotal = shots.length ? shots[shots.length - 1].tOut : 0;
  const bgmUrl = useMemo(() => {
    const rel = bgmRelPath(episode);
    return rel ? mediaUrl(rel) : '';
  }, [episode]);
  const bgmStart = Number(episode?.shotlist?.bgm?.bgm_start_sec || 0);

  // 'draft' plays the shotlist live; otherwise the filename of an export.
  const [source, setSource] = useState<string>('draft');
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [exportDur, setExportDur] = useState(0);
  const [selectedIdx, setSelectedIdx] = useState<number | null>(null);
  const draftRef = useRef<DraftPlayerHandle | null>(null);
  const trackRef = useRef<HTMLDivElement | null>(null);
  const [trackW, setTrackW] = useState(0);
  useEffect(() => {
    const el = trackRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setTrackW(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const timelineRef = useRef<HTMLElement | null>(null);
  const rulerRef = useRef<HTMLDivElement | null>(null);
  const hoverRef = useRef<HTMLDivElement | null>(null);
  const hoverLabelRef = useRef<HTMLSpanElement | null>(null);
  const totalRef = useRef(0);
  const { items: suggestions } = useSuggestions(episode?.name);

  /** Playhead + played music move every frame through one CSS variable, not React state. */
  const setProgress = useCallback((t: number) => {
    const tot = totalRef.current || 1;
    timelineRef.current?.style.setProperty('--p', String(Math.min(1, Math.max(0, t / tot))));
  }, []);

  // A different episode starts fresh: draft view, from the top, nothing selected.
  useEffect(() => {
    setSource('draft');
    setTime(0);
    setPlaying(false);
    setSelectedIdx(null);
    setProgress(0);
  }, [episode?.name, setProgress]);

  const isDraft = source === 'draft';
  const activeExport: ExportRecord | undefined = isDraft ? undefined : exports.find((e) => e.filename === source);
  useEffect(() => {
    if (!isDraft && !activeExport) setSource('draft');
  }, [isDraft, activeExport]);

  const total = isDraft ? draftTotal : exportDur || draftTotal;
  totalRef.current = total;
  const currentShot = isDraft ? shotAt(shots, time) : undefined;
  const selected: DraftShot | undefined = selectedIdx !== null ? shots[selectedIdx] : undefined;

  const seek = useCallback(
    (t: number) => {
      const c = Math.max(0, Math.min(total, t));
      setTime(c);
      setProgress(c);
      if (isDraft) draftRef.current?.seek(c);
      else if (videoRef.current) videoRef.current.currentTime = c;
    },
    [isDraft, total, setProgress]
  );

  // The finished film reports time only a few times a second; follow it per frame while it plays.
  useEffect(() => {
    if (isDraft || !playing) return;
    let raf = 0;
    const loop = () => {
      if (videoRef.current) setProgress(videoRef.current.currentTime);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [isDraft, playing, setProgress]);

  const togglePlay = useCallback(() => {
    if (isDraft) draftRef.current?.toggle();
    else {
      const v = videoRef.current;
      if (!v) return;
      if (v.paused) void v.play().catch(() => {});
      else v.pause();
    }
  }, [isDraft]);

  // Space plays / pauses, as in every editor (not while typing).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (e.code !== 'Space' || el.closest('input, textarea, select, [contenteditable="true"]')) return;
      e.preventDefault();
      togglePlay();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [togglePlay]);

  const switchSource = (next: string) => {
    draftRef.current?.pause();
    videoRef.current?.pause();
    setPlaying(false);
    setTime(0);
    setProgress(0);
    setSource(next);
  };

  const showHover = (clientX: number | null) => {
    const line = hoverRef.current;
    const ruler = rulerRef.current;
    if (!line || !ruler) return;
    if (clientX === null || !total) {
      line.style.opacity = '0';
      return;
    }
    const r = ruler.getBoundingClientRect();
    const f = (clientX - r.left) / r.width;
    if (f < 0 || f > 1) {
      line.style.opacity = '0';
      return;
    }
    line.style.opacity = '1';
    line.style.left = `${f * 100}%`;
    if (hoverLabelRef.current) hoverLabelRef.current.textContent = fmtClock(f * total);
  };

  const ticks = useMemo(() => {
    if (!total) return [];
    const step = total > 240 ? 30 : total > 90 ? 15 : 10;
    const out: number[] = [];
    for (let t = 0; t <= total; t += step) out.push(t);
    return out;
  }, [total]);

  const pct = (t: number) => `${Math.min(100, Math.max(0, (t / (total || 1)) * 100))}%`;
  const gateVersion = activeExport?.filename || exports[exports.length - 1]?.filename || '';

  return (
    <div className="flex size-full flex-col overflow-hidden bg-[var(--canvas-bg)]">
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_340px]">
        {/* Player */}
        <div className="flex min-h-0 min-w-0 flex-col gap-3 p-4">
          <div className="flex items-center justify-between gap-3">
            <div role="tablist" aria-label="播放内容" className="relative grid grid-cols-2 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-1)] p-0.5">
              <span
                aria-hidden="true"
                style={{ transform: isDraft ? 'translateX(0)' : 'translateX(100%)' }}
                className="absolute inset-y-0.5 start-0.5 w-[calc(50%-2px)] rounded-full bg-[var(--surface-2)] shadow-sm transition-transform duration-300 ease-[var(--ease-out)]"
              />
              {[
                { id: 'draft', label: '剪辑草稿', on: isDraft, disabled: false, go: () => switchSource('draft') },
                {
                  id: 'export',
                  label: '已导出成片',
                  on: !isDraft,
                  disabled: !exports.length,
                  go: () => switchSource(exports[exports.length - 1].filename),
                },
              ].map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={t.on}
                  disabled={t.disabled}
                  onClick={() => !t.on && t.go()}
                  className={cn(
                    'press relative z-10 rounded-full px-3 py-1 text-xs font-medium enabled:cursor-pointer disabled:opacity-40',
                    t.on ? 'text-[var(--text-primary)]' : 'text-[var(--text-secondary)] enabled:hover:text-[var(--text-primary)]'
                  )}
                >
                  {t.label}
                </button>
              ))}
            </div>
            {!isDraft && activeExport && (
              <div className="flex items-center gap-1.5">
                <select
                  aria-label="选择成片版本"
                  value={activeExport.filename}
                  onChange={(e) => switchSource(e.target.value)}
                  className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 py-1 text-xs text-[var(--text-primary)] cursor-pointer"
                >
                  {[...exports].reverse().map((ex) => (
                    <option key={ex.filename} value={ex.filename}>
                      {ex.filename.replace(/\.mp4$/, '')}
                    </option>
                  ))}
                </select>
                <a
                  href={mediaUrl(activeExport.rel_path)}
                  download={activeExport.filename}
                  aria-label="下载这个成片"
                  title="下载这个成片"
                  className="press inline-flex size-7 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <Download className="size-3.5" />
                </a>
              </div>
            )}
          </div>

          <div className="relative min-h-0 flex-1 overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-black">
            {isDraft
              ? episode && (
                  <DraftPlayer
                    ref={draftRef}
                    episodeName={episode.name}
                    shots={shots}
                    total={draftTotal}
                    bgmUrl={bgmUrl}
                    bgmStartSec={bgmStart}
                    onTime={setTime}
                    onFrame={setProgress}
                    onPlayingChange={setPlaying}
                    onShowExport={exports.length ? () => switchSource(exports[exports.length - 1].filename) : undefined}
                  />
                )
              : activeExport && (
                  <video
                    ref={videoRef}
                    key={activeExport.rel_path}
                    src={mediaUrl(activeExport.rel_path)}
                    playsInline
                    onPlay={() => setPlaying(true)}
                    onPause={() => setPlaying(false)}
                    onTimeUpdate={(e) => setTime(e.currentTarget.currentTime)}
                    onLoadedMetadata={(e) => setExportDur(e.currentTarget.duration || 0)}
                    className="absolute inset-0 size-full object-contain"
                  />
                )}
          </div>

          <div className="flex items-center justify-center gap-4">
            <span className="w-28 text-end tabular-nums text-xs text-[var(--text-secondary)]">
              {fmtClock(time)} <span className="text-[var(--text-muted)]">/ {fmtClock(total)}</span>
            </span>
            <button
              type="button"
              onClick={togglePlay}
              aria-label={playing ? '暂停' : '播放'}
              title="空格键播放 / 暂停"
              className="press inline-flex size-10 items-center justify-center rounded-full bg-(--accent-orange) text-white shadow-[0_4px_14px_-4px_var(--accent-orange)] hover:brightness-110 active:shadow-none cursor-pointer"
            >
              <span key={playing ? 'pause' : 'play'} className="anim-pop inline-flex">
                {playing ? <Pause className="size-4 fill-current" /> : <Play className="size-4 translate-x-px fill-current" />}
              </span>
            </button>
            <span className="w-28 truncate text-xs text-[var(--text-secondary)]">
              {currentShot ? `${currentShot.shot_id} · ${actName(currentShot.act)}` : ''}
            </span>
          </div>
        </div>

        {/* Properties + the one suggestion entry */}
        <aside className="flex min-h-0 min-w-0 flex-col gap-3 border-s border-[var(--border-subtle)] bg-[var(--surface-0)] p-3">
          <div key={selected ? selected.shot_id : 'overview'} className="anim-enter">
            {selected ? (
              <ShotCard episode={episode} shot={selected} onClose={() => setSelectedIdx(null)} />
            ) : (
              <DraftOverview episode={episode} shotCount={shots.length} total={draftTotal} />
            )}
          </div>
          {episode && (
            <SuggestionBox
              className="min-h-0 flex-1"
              episodeName={episode.name}
              gateLabel="预览审批"
              gate={episode.gates?.gate_2_preview}
              anchor={{
                time_sec: time,
                shot_id: currentShot?.shot_id,
                version: isDraft ? '剪辑草稿' : activeExport?.filename,
              }}
              onSeek={seek}
              approveLabel="通过"
              defaultApproveComment="预览验收通过"
              onApprove={(comment) => onApproveGate2(gateVersion, comment)}
              onReject={(comment) => onRejectGate2(gateVersion, comment)}
            />
          )}
        </aside>
      </div>

      {/* Timeline */}
      <section
        ref={timelineRef}
        aria-label="时间线"
        onMouseMove={(e) => showHover(e.clientX)}
        onMouseLeave={() => showHover(null)}
        className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--surface-0)] px-4 pt-2 pb-3"
      >
        <div className="ms-6">
          <div
            ref={rulerRef}
            onClick={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              seek(((e.clientX - r.left) / r.width) * total);
            }}
            className="relative h-6 cursor-pointer select-none"
          >
            {ticks.map((t) => (
              <span key={t} style={{ left: pct(t) }} className="absolute bottom-0 h-2 border-s border-[var(--border-strong)]">
                <span className="absolute bottom-2 -translate-x-1/2 tabular-nums text-micro text-[var(--text-muted)]">{fmtClock(t)}</span>
              </span>
            ))}
            {suggestions
              .filter((n) => n.time_sec !== undefined)
              .map((n) => (
                <button
                  key={n.id}
                  type="button"
                  title={n.text}
                  aria-label={`跳到建议：${n.text}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    seek(n.time_sec!);
                  }}
                  style={{ left: pct(n.time_sec!) }}
                  className="absolute top-0.5 z-10 -translate-x-1/2 cursor-pointer"
                >
                  <span className="anim-pop block size-2.5 rounded-full bg-(--accent-orange-text) shadow-[0_0_0_3px_var(--surface-0)] transition-transform duration-150 hover:scale-150" />
                </button>
              ))}
          </div>
        </div>

        <div className="relative mt-1 space-y-1.5">
          {/* Playhead across both tracks */}
          <div className="pointer-events-none absolute -top-7 bottom-0 start-6 end-0 z-20">
            {/* Where a click would land */}
            <div ref={hoverRef} style={{ opacity: 0 }} className="absolute inset-y-0 w-px -translate-x-1/2 bg-white/35 transition-opacity duration-150">
              <span
                ref={hoverLabelRef}
                className="absolute -top-0.5 left-1/2 -translate-x-1/2 -translate-y-full rounded bg-[var(--surface-2)] px-1 tabular-nums text-micro text-[var(--text-primary)]"
              />
            </div>
            <div style={{ left: 'calc(var(--p, 0) * 100%)' }} className="absolute top-7 bottom-0 w-0.5 -translate-x-1/2 rounded-full bg-white shadow-[0_0_6px_rgb(255_255_255/0.5)]">
              <span className="absolute -top-1 left-1/2 size-2.5 -translate-x-1/2 rounded-full bg-white" />
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Film className="size-4 shrink-0 text-[var(--text-muted)]" aria-label="画面" />
            <div
              ref={trackRef}
              className={cn('relative flex flex-1 gap-0.5 overflow-hidden rounded-lg', !isDraft && 'opacity-50')}
              style={{ height: TRACK_H }}
              title={isDraft ? undefined : '成片含片头片尾，镜头位置以剪辑草稿为准'}
            >
              {shots.map((s) => {
                const isSel = selectedIdx === s.idx;
                // Film strip: as many frames as fit, spread across the shot's source range.
                const clipPx = trackW ? (s.dur / (draftTotal || 1)) * trackW : THUMB_W;
                const n = Math.max(1, Math.ceil(clipPx / THUMB_W));
                const frames = Array.from({ length: n }, (_, k) =>
                  thumbStyle(episode, s.filename, s.start_sec + (k * (s.end_sec - s.start_sec)) / n, TRACK_H)
                );
                return (
                  <button
                    key={s.shot_id}
                    type="button"
                    onClick={() => {
                      setSelectedIdx(s.idx);
                      if (isDraft) seek(s.idx > 0 ? Math.max(s.tIn, shots[s.idx - 1].tOut) : s.tIn);
                    }}
                    style={{ width: `${(s.dur / (draftTotal || 1)) * 100}%` }}
                    title={`${s.shot_id} · ${actName(s.act)}`}
                    className={cn(
                      'press relative h-full min-w-[14px] overflow-hidden rounded-md bg-[var(--surface-2)] cursor-pointer',
                      isSel ? 'ring-2 ring-(--accent-orange) ring-inset brightness-110' : 'brightness-90 hover:brightness-110'
                    )}
                  >
                    {frames.map(
                      (fs, k) =>
                        fs && <span key={k} aria-hidden="true" className="absolute inset-y-0" style={{ ...fs, left: k * THUMB_W }} />
                    )}
                    <span className={cn('absolute inset-x-0 top-0 h-0.5 opacity-80', ACT_TINTS[s.actIdx % ACT_TINTS.length])} />
                    <span className="absolute bottom-0.5 start-1 rounded bg-black/55 px-1 text-micro leading-tight text-white/90">{s.shot_id}</span>
                    {s.is_climax && <Star className="absolute top-1 end-1 size-3 fill-(--accent-amber) text-(--accent-amber)" />}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Music2 className="size-4 shrink-0 text-[var(--text-muted)]" aria-label="配乐" />
            <div className="min-w-0 flex-1">
              {bgmUrl ? (
                <MusicWave
                  url={bgmUrl}
                  startSec={bgmStart}
                  durSec={total}
                  onSeekFraction={(f) => seek(f * total)}
                />
              ) : (
                <div className="flex h-9 items-center rounded-lg border border-dashed border-[var(--border-subtle)] px-3 text-xs text-[var(--text-muted)]">
                  还没有配乐
                </div>
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}

function DraftOverview({ episode, shotCount, total }: { episode: EpisodeDetail | null; shotCount: number; total: number }) {
  const bgm = episode?.shotlist?.bgm;
  const rows: Array<[string, string]> = [
    ['配乐', bgm?.track ? `${bgm.track}${bgm.artist ? ` · ${bgm.artist}` : ''}` : '未选'],
    ['风格', episode?.video_mode_meta?.short_name || episode?.video_mode_meta?.name || '—'],
    ['数据仪表', episode?.use_hud ? '开启' : '关闭'],
  ];
  return (
    <section aria-label="草稿概览" className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
      <h2 className="text-sm font-medium text-[var(--text-primary)]">剪辑草稿</h2>
      <div className="mt-3 grid grid-cols-2 gap-3">
        <div>
          <div className="tabular-nums text-xl font-medium text-[var(--text-primary)]">{fmtClock(total)}</div>
          <div className="text-micro text-[var(--text-muted)]">时长</div>
        </div>
        <div>
          <div className="tabular-nums text-xl font-medium text-[var(--text-primary)]">{shotCount}</div>
          <div className="text-micro text-[var(--text-muted)]">镜头</div>
        </div>
      </div>
      <dl className="mt-3 space-y-1.5 border-t border-[var(--border-subtle)] pt-3 text-xs">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-3">
            <dt className="text-[var(--text-muted)]">{k}</dt>
            <dd className="truncate text-[var(--text-primary)]">{v}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function ShotCard({ episode, shot, onClose }: { episode: EpisodeDetail | null; shot: DraftShot; onClose: () => void }) {
  const thumb = thumbStyle(episode, shot.filename, shot.start_sec, 120);
  const note = plainNotes(shot.notes);
  return (
    <section aria-label={`镜头 ${shot.shot_id}`} className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
      <div className="flex items-start justify-between gap-2">
        <h2 className="text-sm font-medium text-[var(--text-primary)]">
          {shot.shot_id} · {actName(shot.act)}
          {shot.is_climax && <Star className="ms-1.5 inline size-3.5 -translate-y-px fill-(--accent-amber) text-(--accent-amber)" />}
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="返回草稿概览"
          className="press rounded-md p-0.5 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)] cursor-pointer"
        >
          <X className="size-4" />
        </button>
      </div>
      {thumb && (
        <div className="mt-3 flex h-[120px] justify-center overflow-hidden rounded-lg bg-black">
          <span aria-hidden="true" style={thumb} />
        </div>
      )}
      {note && <p className="mt-3 text-xs leading-relaxed text-[var(--text-secondary)]">{note}</p>}
      <dl className="mt-3 grid grid-cols-2 gap-3 border-t border-[var(--border-subtle)] pt-3">
        <div className="flex flex-col-reverse">
          <dt className="text-micro text-[var(--text-muted)]">时长</dt>
          <dd className="tabular-nums text-base font-medium text-[var(--text-primary)]">{shot.dur.toFixed(1)} 秒</dd>
        </div>
        <div className="flex flex-col-reverse">
          <dt className="text-micro text-[var(--text-muted)]">进入方式</dt>
          <dd className="text-base font-medium text-[var(--text-primary)]">{transitionLabel(shot.transition_in)}</dd>
        </div>
      </dl>
    </section>
  );
}
