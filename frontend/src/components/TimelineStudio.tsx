import { currentReviewPreview } from '../review';
import React, { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import {
  Download,
  Film,
  Maximize2,
  Minimize2,
  Music2,
  Pause,
  Play,
  Redo2,
  Save,
  Scissors,
  SkipBack,
  SkipForward,
  Star,
  Undo2,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import type { EpisodeDetail, ExportRecord, ShotItem, ShotlistDoc } from '../types';
import { api, mediaUrl } from '../api';
import {
  fmtDb,
  INITIAL_SHOTLIST_HISTORY,
  MIN_SHOT_DUR_SEC,
  nextShotId,
  normalizeShotsAfterStructureChange,
  shotlistContentSig,
  shotlistHistoryReducer,
} from '../shotlistHistory';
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
import { cn, EXPORT_KIND_GROUP, EXPORT_KIND_ORDER, SecondaryButton, Select, SelectOptions } from './ui';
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
 * what it is, edit shot order / split / audio right on the timeline, and write suggestions in one place.
 */
export function TimelineStudio({
  episode,
  onRefresh,
  onApproveGate2,
  onRejectGate2,
  onToast,
  onCreateDraft,
}: {
  episode: EpisodeDetail | null;
  onRefresh?: () => Promise<void>;
  onApproveGate2: (version: string, comment: string) => Promise<void> | void;
  onRejectGate2: (version: string, comment: string) => Promise<void> | void;
  onRunQa?: (exportFilename: string) => void;
  onGeneratePublishKit?: (exportFilename: string) => Promise<void>;
  onOpenLightbox?: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onToast?: (msg: string, type?: 'ok' | 'err' | 'info') => void;
  /** Takes the user to the shotlist step when there is no draft yet. */
  onCreateDraft?: () => void;
}) {
  const exports = episode?.exports || [];
  const [history, dispatchHistory] = useReducer(shotlistHistoryReducer, INITIAL_SHOTLIST_HISTORY);
  const { doc: localDoc, past, future, dirty } = history;
  const [externalUpdatePending, setExternalUpdatePending] = useState(false);
  const [saving, setSaving] = useState(false);
  const [dragFromIdx, setDragFromIdx] = useState<number | null>(null);
  const [dragOver, setDragOver] = useState<{ idx: number; pos: 'before' | 'after' } | null>(null);
  const lastContextKeyRef = useRef<string>('');
  const lastSelfSavedSigRef = useRef<string | null>(null);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  const shotlistRev = useMemo(() => (episode?.shotlist ? JSON.stringify(episode.shotlist) : ''), [episode?.shotlist]);

  useEffect(() => {
    const ctxKey = `${episode?.name || ''}|${episode?.video_mode || ''}|${episode?.shotlist_filename || ''}`;
    const isContextSwitch = lastContextKeyRef.current !== ctxKey;
    lastContextKeyRef.current = ctxKey;

    if (isContextSwitch) {
      lastSelfSavedSigRef.current = null;
      setExternalUpdatePending(false);
      dispatchHistory({ type: 'RESET', doc: episode?.shotlist || null });
      return;
    }

    const incomingSig = shotlistContentSig(episode?.shotlist);
    if (lastSelfSavedSigRef.current && incomingSig === lastSelfSavedSigRef.current) {
      lastSelfSavedSigRef.current = null;
      setExternalUpdatePending(false);
      dispatchHistory({ type: 'SYNC_KEEP_HISTORY', doc: episode?.shotlist || null });
      return;
    }

    if (dirtyRef.current) {
      setExternalUpdatePending(true);
      return;
    }

    setExternalUpdatePending(false);
    dispatchHistory({ type: 'RESET', doc: episode?.shotlist || null });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [episode?.name, episode?.video_mode, episode?.shotlist_filename, shotlistRev]);

  const commitDoc = useCallback((next: ShotlistDoc, coalesceKey?: string) => {
    dispatchHistory({ type: 'COMMIT', next, coalesceKey, now: Date.now() });
  }, []);

  const handleUndo = useCallback(() => {
    dispatchHistory({ type: 'UNDO' });
  }, []);

  const handleRedo = useCallback(() => {
    dispatchHistory({ type: 'REDO' });
  }, []);

  const handleSaveDoc = useCallback(async () => {
    if (!episode || !localDoc || !dirty) return;
    setSaving(true);
    try {
      const res = await api.saveShotlist(episode.name, localDoc);
      lastSelfSavedSigRef.current = shotlistContentSig(res.shotlist || localDoc);
      setExternalUpdatePending(false);
      dispatchHistory({ type: 'MARK_SAVED', doc: res.shotlist || localDoc });
      onToast?.('时间线分镜改动已保存', 'ok');
      await onRefresh?.();
    } catch (e: any) {
      onToast?.(`保存失败：${e.message}`, 'err');
    } finally {
      setSaving(false);
    }
  }, [episode, localDoc, dirty, onRefresh, onToast]);

  const shots = useMemo(() => buildDraftShots(localDoc?.shots || episode?.shotlist?.shots || []), [localDoc, episode?.shotlist]);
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
  // First QA frame as the export's poster, so the player is never a blank black box while loading.
  const exportPosterRel = activeExport?.qa_frames?.[0]?.rel_path || activeExport?.qa_report?.qa_frames?.[0]?.rel_path;
  const exportPoster = exportPosterRel ? mediaUrl(exportPosterRel) : undefined;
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

  // Space plays / pauses, Cmd/Ctrl+Z undo & redo when editing draft timeline.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (document.querySelector('dialog[open]')) return;
      const el = e.target as HTMLElement | null;
      if (e.code === 'Space') {
        if (el?.closest('input, textarea, select, button, a, [contenteditable="true"]')) return;
        e.preventDefault();
        togglePlay();
        return;
      }
      if (isDraft && (e.metaKey || e.ctrlKey) && !e.altKey) {
        if (
          el?.closest(
            'input:not([type="checkbox"]):not([type="range"]):not([type="button"]), textarea, [contenteditable="true"]'
          )
        ) {
          return;
        }
        const k = e.key.toLowerCase();
        if (k === 'z' && !e.shiftKey) {
          if (!past.length) return;
          e.preventDefault();
          handleUndo();
        } else if ((k === 'z' && e.shiftKey) || (e.ctrlKey && !e.metaKey && k === 'y')) {
          if (!future.length) return;
          e.preventDefault();
          handleRedo();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [togglePlay, isDraft, past.length, future.length, handleUndo, handleRedo]);

  const updateShotAt = useCallback(
    (idx: number, patch: Partial<ShotItem>, coalesceKey?: string) => {
      if (!localDoc) return;
      const next = structuredClone(localDoc);
      if (!next.shots[idx]) return;
      next.shots[idx] = { ...next.shots[idx], ...patch, speed: 1.0, digital_nd: false };
      commitDoc(next, coalesceKey);
    },
    [localDoc, commitDoc]
  );

  const reorderTimelineShot = useCallback(
    (fromIdx: number, toIdx: number) => {
      if (!localDoc || fromIdx === toIdx) return;
      if (fromIdx < 0 || fromIdx >= localDoc.shots.length || toIdx < 0 || toIdx >= localDoc.shots.length) return;
      const next = structuredClone(localDoc);
      const [item] = next.shots.splice(fromIdx, 1);
      next.shots.splice(toIdx, 0, item);
      next.shots = normalizeShotsAfterStructureChange(next.shots);
      commitDoc(next);
      setSelectedIdx(toIdx);
    },
    [localDoc, commitDoc]
  );

  const splitTimelineShot = useCallback(
    (targetShot?: DraftShot) => {
      if (!localDoc || !isDraft) return;
      const target = targetShot || selected || currentShot;
      if (!target) {
        onToast?.('请先选中或定位到一个镜头再拆分', 'info');
        return;
      }
      const idx = target.idx;
      const orig = localDoc.shots[idx];
      if (!orig) return;
      const sIn = Number(orig.start_sec);
      const sOut = Number(orig.end_sec);
      if (sOut - sIn < MIN_SHOT_DUR_SEC * 2 - 1e-6) {
        onToast?.(`镜头时长不足 ${(MIN_SHOT_DUR_SEC * 2).toFixed(1)}s，拆分后每段至少需 ${MIN_SHOT_DUR_SEC.toFixed(1)}s`, 'err');
        return;
      }
      let splitSec = (sIn + sOut) / 2;
      if (time >= target.tIn + MIN_SHOT_DUR_SEC && time <= target.tOut - MIN_SHOT_DUR_SEC) {
        splitSec = sIn + (time - target.tIn);
      }
      splitSec = Math.round(splitSec * 100) / 100;
      if (splitSec < sIn + MIN_SHOT_DUR_SEC - 1e-6 || splitSec > sOut - MIN_SHOT_DUR_SEC + 1e-6) {
        splitSec = Math.round(((sIn + sOut) / 2) * 100) / 100;
      }
      const next = structuredClone(localDoc);
      const first: ShotItem = { ...next.shots[idx], end_sec: splitSec, speed: 1.0, digital_nd: false };
      const second: ShotItem = {
        ...next.shots[idx],
        shot_id: nextShotId(next.shots),
        start_sec: splitSec,
        end_sec: sOut,
        transition_in: 'beat_cut',
        is_climax: false,
        drop_locked: false,
        speed: 1.0,
        digital_nd: false,
        notes: orig.notes ? `${orig.notes}（后段）` : '拆分后段',
      };
      next.shots.splice(idx, 1, first, second);
      next.shots = normalizeShotsAfterStructureChange(next.shots);
      commitDoc(next);
      setSelectedIdx(idx + 1);
      onToast?.(`已将 ${orig.shot_id} 拆分为 ${first.shot_id} + ${second.shot_id}（记得点击保存）`, 'ok');
    },
    [localDoc, isDraft, selected, currentShot, time, commitDoc, onToast]
  );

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
  // With no draft yet, fall back to the first source clip's opening frame so the empty player still shows footage.
  const firstClip = episode?.media_inventory?.clips?.[0];
  const backdrop = backdropShot
    ? thumbStyle(episode, backdropShot.filename, backdropShot.start_sec, 140)
    : firstClip
    ? thumbStyle(episode, firstClip.filename, 0, 140)
    : null;

  return (
    <div className="flex size-full flex-col gap-2 overflow-hidden bg-[var(--canvas-bg)] p-2">
      {externalUpdatePending && (
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-xl border border-(--accent-amber)/45 bg-(--accent-amber)/10 px-3 py-1.5 text-xs">
          <span className="text-(--accent-amber-text) font-medium">
            服务端分镜已更新，当前保留你的未保存本地时间线编辑
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => {
                setExternalUpdatePending(false);
                dispatchHistory({ type: 'RESET', doc: episode?.shotlist || null });
                onToast?.('已重新加载服务端最新分镜', 'info');
              }}
              className="rounded-md bg-(--accent-orange) px-2 py-0.5 text-micro font-medium text-[var(--on-accent-orange)] hover:brightness-110 cursor-pointer"
            >
              重新加载
            </button>
            <SecondaryButton
              type="button"
              onClick={() => setExternalUpdatePending(false)}
              size="xs"
            >
              保留本地编辑
            </SecondaryButton>
          </div>
        </div>
      )}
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
                <Select
                  aria-label="选择成片版本"
                  value={activeExport.filename}
                  onChange={(e) => switchSource(e.target.value)}
                >
                  <SelectOptions
                    items={[...exports].reverse()}
                    getValue={(ex) => ex.filename}
                    getLabel={(ex) => ex.filename.replace(/\.mp4$/, '')}
                    getGroup={(ex) => EXPORT_KIND_GROUP[ex.kind]}
                    groupOrder={EXPORT_KIND_ORDER}
                  />
                </Select>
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
              <div key="draft" className="anim-enter flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => splitTimelineShot()}
                  disabled={!shots.length}
                  title="在当前播放头（或中点）拆分镜头"
                  aria-label="拆分镜头"
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-micro text-[var(--text-secondary)] enabled:hover:text-[var(--text-primary)] disabled:opacity-35 enabled:cursor-pointer"
                >
                  <Scissors className="size-3" />
                  拆分
                </button>
                <button
                  type="button"
                  onClick={handleUndo}
                  disabled={past.length === 0}
                  title="撤销 (Cmd/Ctrl+Z)"
                  aria-label="撤销"
                  className="grid size-7 place-items-center rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] enabled:hover:text-[var(--text-primary)] disabled:opacity-35 enabled:cursor-pointer"
                >
                  <Undo2 className="size-3.5" />
                </button>
                <button
                  type="button"
                  onClick={handleRedo}
                  disabled={future.length === 0}
                  title="重做 (Cmd/Ctrl+Shift+Z)"
                  aria-label="重做"
                  className="grid size-7 place-items-center rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] enabled:hover:text-[var(--text-primary)] disabled:opacity-35 enabled:cursor-pointer"
                >
                  <Redo2 className="size-3.5" />
                </button>
                {dirty && (
                  <button
                    type="button"
                    disabled={saving}
                    onClick={handleSaveDoc}
                    className="inline-flex h-7 items-center gap-1 rounded-md bg-[var(--accent-orange)] px-2.5 text-micro font-medium text-[var(--on-accent-orange)] hover:brightness-110 disabled:opacity-50 cursor-pointer"
                  >
                    <Save className="size-3" />
                    {saving ? '保存中…' : '保存分镜'}
                  </button>
                )}
                {!dirty && <span className="hidden sm:inline text-micro text-[var(--text-muted)]">可拖拽排镜 · 实时预览</span>}
              </div>
            )}
          </div>

          {/* Stage: the picture adapts between 16:9 landscape and 9:16 portrait without double letterboxing. */}
          <div
            ref={stageRef}
            style={{ containerType: 'size' }}
            className="relative flex min-h-0 flex-1 items-center justify-center bg-[var(--preview-surround)] p-4"
          >
            <div
              style={
                isPortrait
                  ? { width: 'min(100%, calc(100cqh * 9 / 16))', aspectRatio: '9 / 16' }
                  : { width: 'min(100%, calc(100cqh * 16 / 9))', aspectRatio: '16 / 9' }
              }
              className="relative overflow-hidden rounded-md bg-black shadow-(--shadow-floating)"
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
                      onCreateDraft={onCreateDraft}
                    />
                  )
                : activeExport && (
                    <video
                      ref={videoRef}
                      key={activeExport.rel_path}
                      src={mediaUrl(activeExport.rel_path)}
                      poster={exportPoster}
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
              <ShotCard
                episode={episode}
                shot={selected}
                editable={isDraft && Boolean(localDoc)}
                onToggleMute={() => updateShotAt(selected.idx, { mute: !selected.mute })}
                onVolumeChange={(db) => updateShotAt(selected.idx, { volume_db: db }, `tl-vol-${selected.idx}`)}
                onSplit={() => splitTimelineShot(selected)}
                onClose={() => setSelectedIdx(null)}
              />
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
              <span className="absolute top-3 left-1/2 h-3 w-2.5 -translate-x-1/2 rounded-[3px] bg-[var(--text-primary)] shadow-sm" />
              <span className="absolute top-6 bottom-0 left-1/2 w-px -translate-x-1/2 bg-[var(--text-primary)]" />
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
                const isDropLeft = dragOver?.idx === s.idx && dragOver.pos === 'before' && dragFromIdx !== s.idx;
                const isDropRight = dragOver?.idx === s.idx && dragOver.pos === 'after' && dragFromIdx !== s.idx;
                // Film strip: as many frames as fit, spread across the shot's source range.
                const clipPx = trackW ? (s.dur / (draftTotal || 1)) * trackW : THUMB_W;
                const n = Math.max(1, Math.ceil(clipPx / THUMB_W));
                const frames = Array.from({ length: n }, (_, k) =>
                  thumbStyle(episode, s.filename, s.start_sec + (k * (s.end_sec - s.start_sec)) / n, TRACK_H)
                );
                return (
                  <button
                    key={`${s.shot_id}-${s.idx}`}
                    type="button"
                    draggable={isDraft}
                    onDragStart={(e) => {
                      if (!isDraft) return;
                      setDragFromIdx(s.idx);
                      e.dataTransfer.effectAllowed = 'move';
                      e.dataTransfer.setData('text/plain', String(s.idx));
                    }}
                    onDragOver={(e) => {
                      if (!isDraft || dragFromIdx === null || dragFromIdx === s.idx) return;
                      e.preventDefault();
                      e.dataTransfer.dropEffect = 'move';
                      const r = e.currentTarget.getBoundingClientRect();
                      const pos: 'before' | 'after' = e.clientX < r.left + r.width / 2 ? 'before' : 'after';
                      setDragOver((cur) => (cur && cur.idx === s.idx && cur.pos === pos ? cur : { idx: s.idx, pos }));
                    }}
                    onDragLeave={(e) => {
                      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                        setDragOver((cur) => (cur?.idx === s.idx ? null : cur));
                      }
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      if (!isDraft || dragFromIdx === null) return;
                      const pos = dragOver?.idx === s.idx ? dragOver.pos : 'before';
                      let targetIdx = pos === 'after' ? s.idx + 1 : s.idx;
                      if (dragFromIdx < targetIdx) targetIdx -= 1;
                      reorderTimelineShot(dragFromIdx, targetIdx);
                      setDragFromIdx(null);
                      setDragOver(null);
                    }}
                    onDragEnd={() => {
                      setDragFromIdx(null);
                      setDragOver(null);
                    }}
                    onClick={() => {
                      setSelectedIdx(s.idx);
                      if (isDraft) seek(shotStart(s));
                    }}
                    style={{ width: `${(s.dur / (draftTotal || 1)) * 100}%` }}
                    title={`${s.shot_id} · ${actName(s.act)}${isDraft ? '（可拖拽调整顺序）' : ''}`}
                    className={cn(
                      'press group relative h-full min-w-[12px] overflow-hidden rounded-md bg-[var(--surface-2)] cursor-pointer',
                      isSel ? 'z-10 brightness-110' : 'brightness-[0.82] hover:brightness-100',
                      dragFromIdx === s.idx && 'opacity-45',
                      isDropLeft && 'border-s-2 border-s-[var(--accent-orange)]',
                      isDropRight && 'border-e-2 border-e-[var(--accent-orange)]'
                    )}
                  >
                    {frames.map(
                      (fs, k) =>
                        fs && <span key={k} aria-hidden="true" className="absolute inset-y-0" style={{ ...fs, left: k * THUMB_W }} />
                    )}
                    <span aria-hidden="true" className="absolute inset-x-0 top-0 h-5 bg-gradient-to-b from-black/60 to-transparent" />
                    <span className="absolute top-0.5 start-1.5 text-micro font-medium text-white/90 drop-shadow">{s.shot_id}</span>
                    {s.is_climax && <Star className="absolute top-1 end-1 size-2.5 fill-(--accent-amber) text-(--accent-amber) drop-shadow" />}
                    {s.mute ? (
                      <span
                        title="已静音"
                        className="absolute bottom-1 end-1 rounded bg-black/70 px-1 py-0.5 text-(--accent-rose-text)"
                      >
                        <VolumeX className="size-2.5" />
                      </span>
                    ) : s.volume_db && Math.abs(Number(s.volume_db)) >= 0.1 ? (
                      <span className="absolute bottom-0.5 end-1 rounded bg-black/65 px-1 text-micro tabular-nums text-white/90">
                        {Number(s.volume_db) > 0 ? `+${Number(s.volume_db).toFixed(0)}` : Number(s.volume_db).toFixed(0)}dB
                      </span>
                    ) : null}
                    <span
                      aria-hidden="true"
                      className={cn(
                        'pointer-events-none absolute inset-0 rounded-md transition-[box-shadow] duration-150',
                        isSel ? 'shadow-[inset_0_0_0_2px_var(--accent-orange)]' : 'shadow-[inset_0_0_0_1px_var(--border-subtle)] group-hover:shadow-[inset_0_0_0_1px_var(--border-strong)]'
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

function ShotCard({
  episode,
  shot,
  editable,
  onToggleMute,
  onVolumeChange,
  onSplit,
  onClose,
}: {
  episode: EpisodeDetail | null;
  shot: DraftShot;
  editable: boolean;
  onToggleMute: () => void;
  onVolumeChange: (db: number) => void;
  onSplit: () => void;
  onClose: () => void;
}) {
  const THUMB_H = 128; // 292px wide at the contact sheet's tile ratio: fills the card
  const thumb = thumbStyle(episode, shot.filename, shot.start_sec, THUMB_H);
  const note = plainNotes(shot.notes);
  const isMuted = Boolean(shot.mute);
  const volDb = Number(shot.volume_db ?? 0);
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
      <div className="p-3.5 space-y-3">
        {note && <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{note}</p>}
        <div className="grid grid-cols-2 gap-3">
          <Stat value={`${shot.dur.toFixed(1)}s`} label="时长" />
          <Stat value={transitionLabel(shot.transition_in)} label="进入方式" />
        </div>
        {editable && (
          <div className="space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="flex items-center gap-2 text-micro">
              <button
                type="button"
                onClick={onToggleMute}
                className={cn(
                  'inline-flex items-center gap-1 rounded-md border px-2 py-1 text-micro font-medium cursor-pointer shrink-0',
                  isMuted
                    ? 'border-(--accent-rose)/45 bg-(--accent-rose)/15 text-(--accent-rose-text)'
                    : 'border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                )}
              >
                {isMuted ? <VolumeX className="size-3" /> : <Volume2 className="size-3" />}
                {isMuted ? '已静音' : '原声'}
              </button>
              <input
                type="range"
                min={-24}
                max={12}
                step={0.5}
                disabled={isMuted}
                value={volDb}
                onChange={(e) => onVolumeChange(Number(e.target.value))}
                aria-label="单镜音量 dB"
                className="min-w-0 flex-1 accent-[var(--accent-orange)] disabled:opacity-35 cursor-pointer"
              />
              <button
                type="button"
                disabled={isMuted || Math.abs(volDb) < 0.05}
                onClick={() => onVolumeChange(0)}
                title="归零 (0 dB)"
                className="w-12 text-right tabular-nums text-[var(--text-secondary)] enabled:cursor-pointer"
              >
                {fmtDb(volDb)}
              </button>
            </div>
            <button
              type="button"
              onClick={onSplit}
              className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] py-1.5 text-xs text-[var(--text-primary)] hover:bg-[var(--surface-2)] cursor-pointer"
            >
              <Scissors className="size-3.5 text-(--accent-orange-text)" />
              拆分当前镜头
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
