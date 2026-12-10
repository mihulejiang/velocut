import { currentReviewPreview } from '../review';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Download, Film, Maximize2, Minimize2, Music2, Pause, Play, SkipBack, SkipForward, Star, X } from 'lucide-react';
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

const TRACK_H = 52;
const THUMB_W = Math.round((320 * TRACK_H) / 140);
const HEADER_W = 'w-7'; // track header column; the ruler and playhead overlay start after it
const HEADER_OFFSET = 'ms-9'; // HEADER_W + gap-2

/** Panel chrome shared by player, inspector and timeline (floating panels on the page). */
const panel = 'rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-0)]';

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
    if (!episode || episode.disable_bgm) return '';
    const rel = bgmRelPath(episode);
    return rel ? mediaUrl(rel) : '';
  }, [episode]);
  const bgmStart = Number(episode?.bgm_start_sec ?? episode?.shotlist?.bgm?.bgm_start_sec ?? 0);

  // 'draft' plays the shotlist live; otherwise the filename of an export.
  const [source, setSource] = useState<string>('draft');
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [exportDur, setExportDur] = useState(0);
  const [videoDims, setVideoDims] = useState<{ w: number; h: number } | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [selectedIdx, setSelectedIdx] = useState<number | null>(null);
  const draftRef = useRef<DraftPlayerHandle | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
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
    setVideoDims(null);
    setSelectedIdx(null);
    setProgress(0);
  }, [episode?.name, setProgress]);

  useEffect(() => {
    const onFs = () => setIsFullscreen(document.fullscreenElement === stageRef.current);
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);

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

  /** Where a shot is actually on screen (after the previous shot's transition overlap). */
  const shotStart = useCallback(
    (s: DraftShot) => (s.idx > 0 ? Math.max(s.tIn, shots[s.idx - 1].tOut) : s.tIn),
    [shots]
  );

  const stepShot = (dir: -1 | 1) => {
    if (!shots.length) return;
    const cur = shotAt(shots, time);
    let idx = cur ? cur.idx : 0;
    // "Previous" first returns to the start of the current shot, as editors do.
    if (dir === -1 && cur && time - shotStart(cur) > 0.6) idx = cur.idx;
    else idx = Math.min(shots.length - 1, Math.max(0, idx + dir));
    seek(shotStart(shots[idx]));
  };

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

  // Space plays / pauses, as in every editor (not while typing or inside a modal dialog).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.code !== 'Space') return;
      if (document.querySelector('dialog[open]')) return;
      const el = e.target as HTMLElement | null;
      if (el?.closest('input, textarea, select, button, a, [contenteditable="true"]')) return;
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
    setVideoDims(null);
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

  // Major ticks carry a label; four minor ticks between them.
  const ticks = useMemo(() => {
    if (!total) return [] as Array<{ t: number; major: boolean }>;
    const major = total > 240 ? 30 : total > 90 ? 15 : total > 40 ? 10 : 5;
    const minor = major / 5;
    const out: Array<{ t: number; major: boolean }> = [];
    for (let k = 0; k * minor <= total + 1e-6; k++) out.push({ t: k * minor, major: k % 5 === 0 });
    return out;
  }, [total]);

  const pct = (t: number) => `${Math.min(100, Math.max(0, (t / (total || 1)) * 100))}%`;
  const gateVersion = activeExport?.filename || '';
  const reviewVersion = currentReviewPreview(episode)?.filename;
  const isPortrait = useMemo(() => {
    if (!isDraft) {
      if (videoDims && videoDims.w > 0 && videoDims.h > 0) return videoDims.h > videoDims.w;
      const vw = activeExport?.qa_report?.video?.width;
      const vh = activeExport?.qa_report?.video?.height;
      if (vw && vh) return vh > vw;
      return activeExport?.kind === 'vertical';
    }
    return episode?.video_mode_meta?.aspect === '9:16';
  }, [isDraft, videoDims, activeExport, episode?.video_mode_meta?.aspect]);
  const backdropShot = selected || currentShot || shots[0];
  const backdrop = backdropShot ? thumbStyle(episode, backdropShot.filename, backdropShot.start_sec, 140) : null;

  return (
    <div className="flex size-full flex-col gap-2 overflow-hidden bg-[var(--canvas-bg)] p-2">
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-2 lg:grid-cols-[minmax(0,1fr)_320px]">
        {/* Player */}
        <div className={cn(panel, 'flex min-h-0 min-w-0 flex-col')}>
          <div className="flex h-11 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-3">
            <div role="tablist" aria-label="播放内容" className="relative grid grid-cols-2 rounded-lg bg-[var(--surface-1)] p-0.5">
              <span
                aria-hidden="true"
                style={{ transform: isDraft ? 'translateX(0)' : 'translateX(100%)' }}
                className="absolute inset-y-0.5 start-0.5 w-[calc(50%-2px)] rounded-md bg-[var(--surface-2)] shadow-sm transition-transform duration-300 ease-[var(--ease-out)]"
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
                    'press relative z-10 rounded-md px-3 py-1 text-xs font-medium enabled:cursor-pointer disabled:opacity-40',
                    t.on ? 'text-[var(--text-primary)]' : 'text-[var(--text-muted)] enabled:hover:text-[var(--text-primary)]'
                  )}
                >
                  {t.label}
                </button>
              ))}
            </div>
            {!isDraft && activeExport ? (
              <div key="exp" className="anim-enter flex items-center gap-1">
                <select
                  aria-label="选择成片版本"
                  value={activeExport.filename}
                  onChange={(e) => switchSource(e.target.value)}
                  className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)] cursor-pointer"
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
                  className="press grid size-7 place-items-center rounded-md text-[var(--text-muted)] hover:bg-[var(--surface-1)] hover:text-[var(--text-primary)]"
                >
                  <Download className="size-3.5" />
                </a>
              </div>
            ) : (
              <span key="draft" className="anim-enter text-micro text-[var(--text-muted)]">实时预览 · 不含调色与数据仪表</span>
            )}
          </div>

          {/* Stage: the picture adapts between 16:9 landscape and 9:16 portrait without double letterboxing. */}
          <div
            ref={stageRef}
            style={{ containerType: 'size' }}
            className="relative flex min-h-0 flex-1 items-center justify-center bg-[#05060a] p-4"
          >
            <div
              style={
                isPortrait
                  ? { width: 'min(100%, calc(100cqh * 9 / 16))', aspectRatio: '9 / 16' }
                  : { width: 'min(100%, calc(100cqh * 16 / 9))', aspectRatio: '16 / 9' }
              }
              className="relative overflow-hidden rounded-md bg-black shadow-[0_12px_40px_-12px_rgb(0_0_0/0.9)] ring-1 ring-white/5"
            >
              {isDraft
                ? episode && (
                    <DraftPlayer
                      ref={draftRef}
                      episodeName={episode.name}
                      shots={shots}
                      total={draftTotal}
                      bgmUrl={bgmUrl}
                      bgmStartSec={bgmStart}
                      backdrop={backdrop}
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
                      onLoadedMetadata={(e) => {
                        setExportDur(e.currentTarget.duration || 0);
                        setVideoDims({
                          w: e.currentTarget.videoWidth || 0,
                          h: e.currentTarget.videoHeight || 0,
                        });
                      }}
                      className="absolute inset-0 size-full object-contain"
                    />
                  )}
            </div>

            {isFullscreen && (
              <div className="absolute inset-x-6 bottom-5 z-30 flex items-center gap-3 rounded-xl bg-black/75 px-3.5 py-2 text-white backdrop-blur-md ring-1 ring-white/15">
                <button
                  type="button"
                  onClick={togglePlay}
                  aria-label={playing ? '暂停' : '播放'}
                  className="press grid size-8 shrink-0 place-items-center rounded-full bg-white text-black hover:bg-white/90 cursor-pointer"
                >
                  {playing ? <Pause className="size-4 fill-current" /> : <Play className="size-4 translate-x-px fill-current" />}
                </button>
                <span className="tabular-nums text-xs shrink-0">
                  {fmtClock(time)} <span className="text-white/55">/ {fmtClock(total)}</span>
                </span>
                <input
                  type="range"
                  aria-label="播放进度"
                  min={0}
                  max={Math.max(0.1, total)}
                  step={0.05}
                  value={Math.min(time, Math.max(0.1, total))}
                  onChange={(e) => seek(Number(e.target.value))}
                  className="min-w-0 flex-1 accent-[var(--accent-orange)] cursor-pointer"
                />
                <button
                  type="button"
                  onClick={() => void document.exitFullscreen?.().catch(() => {})}
                  aria-label="退出全屏"
                  title="退出全屏"
                  className="press grid size-8 shrink-0 place-items-center rounded-lg text-white/80 hover:bg-white/10 hover:text-white cursor-pointer"
                >
                  <Minimize2 className="size-4" />
                </button>
              </div>
            )}
          </div>

          {/* Transport */}
          <div className="grid h-12 shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-3 border-t border-[var(--border-subtle)] px-4">
            <span className="tabular-nums text-xs">
              <span className="text-[var(--text-primary)]">{fmtClock(time)}</span>
              <span className="text-[var(--text-muted)]"> / {fmtClock(total)}</span>
            </span>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => stepShot(-1)}
                disabled={!isDraft || !shots.length}
                aria-label="上一个镜头"
                title="上一个镜头"
                className="press grid size-8 place-items-center rounded-full text-[var(--text-secondary)] enabled:hover:bg-[var(--surface-1)] enabled:hover:text-[var(--text-primary)] disabled:opacity-30 enabled:cursor-pointer"
              >
                <SkipBack className="size-4 fill-current" />
              </button>
              <button
                type="button"
                onClick={togglePlay}
                aria-label={playing ? '暂停' : '播放'}
                title="空格键播放 / 暂停"
                className="press grid size-9 place-items-center rounded-full bg-[var(--text-primary)] text-[var(--canvas-bg)] hover:bg-white cursor-pointer"
              >
                <span key={playing ? 'pause' : 'play'} className="anim-pop inline-flex">
                  {playing ? <Pause className="size-4 fill-current" /> : <Play className="size-4 translate-x-px fill-current" />}
                </span>
              </button>
              <button
                type="button"
                onClick={() => stepShot(1)}
                disabled={!isDraft || !shots.length}
                aria-label="下一个镜头"
                title="下一个镜头"
                className="press grid size-8 place-items-center rounded-full text-[var(--text-secondary)] enabled:hover:bg-[var(--surface-1)] enabled:hover:text-[var(--text-primary)] disabled:opacity-30 enabled:cursor-pointer"
              >
                <SkipForward className="size-4 fill-current" />
              </button>
            </div>
            <div className="flex min-w-0 items-center justify-end gap-2">
              {currentShot && (
                <span key={currentShot.shot_id} className="anim-enter truncate text-xs text-[var(--text-secondary)]">
                  <span className="text-[var(--text-muted)]">{currentShot.shot_id}</span> {actName(currentShot.act)}
                </span>
              )}
              <button
                type="button"
                onClick={() => stageRef.current?.requestFullscreen?.()}
                aria-label="全屏"
                title="全屏"
                className="press grid size-7 shrink-0 place-items-center rounded-md text-[var(--text-muted)] hover:bg-[var(--surface-1)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <Maximize2 className="size-3.5" />
              </button>
            </div>
          </div>
        </div>

        {/* Inspector + the one suggestion entry */}
        <aside className="flex min-h-0 min-w-0 flex-col gap-2">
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
              gateLabel="预览"
              gate={episode.gates?.gate_2_preview}
              anchor={{
                time_sec: time,
                shot_id: currentShot?.shot_id,
                version: isDraft ? '剪辑草稿' : activeExport?.filename,
              }}
              onSeek={seek}
              approveLabel="通过"
              reviewDisabled={isDraft || !reviewVersion || gateVersion !== reviewVersion}
              approveDisabledTitle="请切换到当前待审的预览成片"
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
        className={cn(panel, 'shrink-0 px-3 pt-1 pb-3')}
      >
        <div className={HEADER_OFFSET}>
          <div
            ref={rulerRef}
            onClick={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              seek(((e.clientX - r.left) / r.width) * total);
            }}
            className="relative h-7 cursor-pointer select-none"
          >
            {ticks.map(({ t, major }) => (
              <span
                key={t}
                style={{ left: pct(t) }}
                className={cn(
                  'absolute bottom-0 border-s',
                  major ? 'h-2.5 border-[var(--text-muted)]/60' : 'h-1 border-[var(--border-strong)]'
                )}
              >
                {major && (
                  <span className="absolute bottom-3 -translate-x-1/2 tabular-nums text-micro text-[var(--text-muted)]">{fmtClock(t)}</span>
                )}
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
                  className="absolute top-1 z-10 -translate-x-1/2 cursor-pointer"
                >
                  <span className="anim-pop block size-2 rotate-45 rounded-[2px] bg-(--accent-orange) shadow-[0_0_0_2px_var(--surface-0)] transition-transform duration-150 hover:scale-150" />
                </button>
              ))}
          </div>
        </div>

        <div className="relative space-y-1.5">
          <div className={cn('pointer-events-none absolute -top-7 bottom-0 end-0 z-20', 'start-9')}>
            {/* Where a click would land */}
            <div ref={hoverRef} style={{ opacity: 0 }} className="absolute inset-y-0 w-px -translate-x-1/2 bg-white/30 transition-opacity duration-150">
              <span
                ref={hoverLabelRef}
                className="absolute top-0 left-1/2 -translate-x-1/2 -translate-y-full rounded-md bg-[var(--surface-2)] px-1.5 py-px tabular-nums text-micro text-[var(--text-primary)] shadow-sm"
              />
            </div>
            {/* Playhead: a handle in the ruler and a hairline through the tracks */}
            <div style={{ left: 'calc(var(--p, 0) * 100%)' }} className="absolute inset-y-0 -translate-x-1/2">
              <span className="absolute top-3 left-1/2 h-3 w-2.5 -translate-x-1/2 rounded-[3px] bg-white shadow-[0_1px_4px_rgb(0_0_0/0.5)]" />
              <span className="absolute top-6 bottom-0 left-1/2 w-px -translate-x-1/2 bg-white" />
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span className={cn(HEADER_W, 'grid shrink-0 place-items-center text-[var(--text-muted)]')} title="画面">
              <Film className="size-3.5" />
            </span>
            <div
              ref={trackRef}
              className={cn('relative flex flex-1 gap-[3px] transition-opacity duration-200', !isDraft && 'opacity-40')}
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
                      if (isDraft) seek(shotStart(s));
                    }}
                    style={{ width: `${(s.dur / (draftTotal || 1)) * 100}%` }}
                    title={`${s.shot_id} · ${actName(s.act)}`}
                    className={cn(
                      'press group relative h-full min-w-[12px] overflow-hidden rounded-md bg-[var(--surface-2)] cursor-pointer',
                      isSel ? 'z-10 brightness-110' : 'brightness-[0.82] hover:brightness-100'
                    )}
                  >
                    {frames.map(
                      (fs, k) =>
                        fs && <span key={k} aria-hidden="true" className="absolute inset-y-0" style={{ ...fs, left: k * THUMB_W }} />
                    )}
                    <span aria-hidden="true" className="absolute inset-x-0 top-0 h-5 bg-gradient-to-b from-black/60 to-transparent" />
                    <span className="absolute top-0.5 start-1.5 text-micro font-medium text-white/90 drop-shadow">{s.shot_id}</span>
                    {s.is_climax && <Star className="absolute top-1 end-1 size-2.5 fill-(--accent-amber) text-(--accent-amber) drop-shadow" />}
                    <span
                      aria-hidden="true"
                      className={cn(
                        'pointer-events-none absolute inset-0 rounded-md transition-[box-shadow] duration-150',
                        isSel ? 'shadow-[inset_0_0_0_2px_white]' : 'shadow-[inset_0_0_0_1px_rgb(255_255_255/0.08)] group-hover:shadow-[inset_0_0_0_1px_rgb(255_255_255/0.3)]'
                      )}
                    />
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span className={cn(HEADER_W, 'grid shrink-0 place-items-center text-[var(--text-muted)]')} title="配乐">
              <Music2 className="size-3.5" />
            </span>
            <div className="min-w-0 flex-1">
              {bgmUrl ? (
                <MusicWave
                  url={bgmUrl}
                  label={episode?.shotlist?.bgm?.track}
                  startSec={bgmStart}
                  durSec={total}
                  onSeekFraction={(f) => seek(f * total)}
                />
              ) : (
                <div className="flex h-9 items-center rounded-md border border-dashed border-[var(--border-subtle)] px-3 text-xs text-[var(--text-muted)]">
                  {episode?.disable_bgm ? '已开启纯破风无 BGM 模式' : '还没有配乐'}
                </div>
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}

function Stat({ value, label }: { value: React.ReactNode; label: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="tabular-nums text-xl font-medium leading-none text-[var(--text-primary)]">{value}</span>
      <span className="text-micro text-[var(--text-muted)]">{label}</span>
    </div>
  );
}

function DraftOverview({ episode, shotCount, total }: { episode: EpisodeDetail | null; shotCount: number; total: number }) {
  const bgm = episode?.shotlist?.bgm;
  const rows: Array<[string, string]> = [
    ['配乐', episode?.disable_bgm ? '已关闭（纯破风）' : bgm?.track ? `${bgm.track}${bgm.artist ? ` · ${bgm.artist}` : ''}` : '未选'],
    ['风格', episode?.video_mode_meta?.short_name || episode?.video_mode_meta?.name || '—'],
    ['数据仪表', episode?.use_hud ? '开启' : '关闭'],
  ];
  return (
    <section aria-label="草稿概览" className={cn(panel, 'p-4')}>
      <h2 className="text-xs font-medium text-[var(--text-secondary)]">剪辑草稿</h2>
      <div className="mt-3 grid grid-cols-2 gap-3">
        <Stat value={fmtClock(total)} label="时长" />
        <Stat value={shotCount} label="镜头" />
      </div>
      <dl className="mt-4 space-y-2 border-t border-[var(--border-subtle)] pt-3 text-xs">
        {rows.map(([k, v]) => (
          <div key={k} className="flex items-center justify-between gap-3">
            <dt className="shrink-0 text-[var(--text-muted)]">{k}</dt>
            <dd className="truncate text-[var(--text-primary)]">{v}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function ShotCard({ episode, shot, onClose }: { episode: EpisodeDetail | null; shot: DraftShot; onClose: () => void }) {
  const THUMB_H = 128; // 292px wide at the contact sheet's tile ratio: fills the card
  const thumb = thumbStyle(episode, shot.filename, shot.start_sec, THUMB_H);
  const note = plainNotes(shot.notes);
  return (
    <section aria-label={`镜头 ${shot.shot_id}`} className={cn(panel, 'overflow-hidden')}>
      <div className="relative bg-black" style={{ height: THUMB_H }}>
        {thumb && <span aria-hidden="true" className="absolute inset-y-0 left-1/2 -translate-x-1/2" style={thumb} />}
        <span aria-hidden="true" className="absolute inset-0 bg-gradient-to-t from-black/70 via-transparent to-black/30" />
        <button
          type="button"
          onClick={onClose}
          aria-label="返回草稿概览"
          className="press absolute end-2 top-2 grid size-6 place-items-center rounded-full bg-black/45 text-white/85 backdrop-blur hover:bg-black/70 hover:text-white cursor-pointer"
        >
          <X className="size-3.5" />
        </button>
        <h2 className="absolute bottom-2.5 start-3 end-3 flex items-center gap-1.5 text-sm font-medium text-white">
          <span className="text-white/60">{shot.shot_id}</span>
          <span className="truncate">{actName(shot.act)}</span>
          {shot.is_climax && <Star className="size-3.5 shrink-0 fill-(--accent-amber) text-(--accent-amber)" />}
        </h2>
      </div>
      <div className="p-4">
        {note && <p className="mb-4 text-xs leading-relaxed text-[var(--text-secondary)]">{note}</p>}
        <div className="grid grid-cols-2 gap-3">
          <Stat value={`${shot.dur.toFixed(1)}s`} label="时长" />
          <Stat value={transitionLabel(shot.transition_in)} label="进入方式" />
        </div>
      </div>
    </section>
  );
}
