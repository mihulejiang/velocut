import React, { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckSquare,
  Eye,
  EyeOff,
  GripVertical,
  Plus,
  Redo2,
  Save,
  Scissors,
  Square,
  Star,
  Trash2,
  Undo2,
  Volume2,
  VolumeX,
  Zap,
} from 'lucide-react';
import type { BgmTrack, EpisodeDetail, ShotItem, ShotlistDoc } from '../../types';
import { api, fmtTime } from '../../api';
import {
  fmtDb,
  INITIAL_SHOTLIST_HISTORY,
  MIN_SHOT_DUR_SEC,
  nextShotId,
  normalizeShotsAfterStructureChange,
  shotlistContentSig,
  shotlistHistoryReducer,
} from '../../shotlistHistory';
import { cn } from '../ui';
import { RawClipPreview } from './RawClipPreview';
import { SuggestionBox } from '../SuggestionBox';

const TRANSITIONS: Array<[string, string]> = [
  ['beat_cut', '踩点硬切'],
  ['dissolve_0.25s', '轻叠化 0.25s'],
  ['dissolve_0.50s', '柔和叠化 0.50s'],
  ['dissolve_0.75s', '暖金长溶入 0.75s'],
  ['smoothleft_0.55s', '舒展左滑 0.55s'],
  ['smoothright_0.55s', '舒展右滑 0.55s'],
  ['fade_in_black_0.5s', '黑场淡入 0.5s'],
];

const AUDIO_GROUPS = [
  ['wind', '高速破风'],
  ['wind_sunset', '落日轻风'],
  ['clean_233', '干净原声'],
  ['clean_239', '呼吸凸显(-5dB)'],
  ['finale_sunset', '收尾滑行'],
  ['voiceover', '人声口播'],
];

/** 与 renderer._pick_preset_for_shot 相同的关键词：命中时自动用落日预设，否则用整期日光预设。 */
const GOLDEN_KEYWORDS = ['Act4', '落日', '黄昏', '夕阳', '暮色', 'sunset', 'golden'];

export function ShotlistGatePanel({
  episode,
  bgmTracks,
  colorPresets,
  onRefresh,
  onRunStage,
  onToast,
}: {
  episode: EpisodeDetail;
  bgmTracks: BgmTrack[];
  colorPresets: Record<string, Record<string, any>>;
  onRefresh: () => Promise<void>;
  onRunStage?: (mode: 'stage1' | 'stage2' | 'stage3', options?: Record<string, any>) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const [history, dispatchHistory] = useReducer(shotlistHistoryReducer, INITIAL_SHOTLIST_HISTORY);
  const { doc: draft, past, future, dirty } = history;
  const [externalUpdatePending, setExternalUpdatePending] = useState(false);
  const [alignBgm, setAlignBgm] = useState('');
  const [lockDrop, setLockDrop] = useState(true);
  const [minDurSec, setMinDurSec] = useState('');
  const [maxDurSec, setMaxDurSec] = useState('');
  const [busy, setBusy] = useState(false);
  const [previewIdx, setPreviewIdx] = useState<number | null>(null);
  const [splitIdx, setSplitIdx] = useState<number | null>(null);
  const [splitSecInput, setSplitSecInput] = useState('');
  const [selectedIndices, setSelectedIndices] = useState<Set<number>>(new Set());
  const [batchColor, setBatchColor] = useState('__keep__');
  const [batchAudio, setBatchAudio] = useState('__keep__');
  const [dragFromIdx, setDragFromIdx] = useState<number | null>(null);
  const [dragOver, setDragOver] = useState<{ idx: number; pos: 'before' | 'after' } | null>(null);
  const cardRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const lastContextKeyRef = useRef<string>('');
  const lastSelfSavedSigRef = useRef<string | null>(null);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  const shotlistRev = useMemo(() => (episode.shotlist ? JSON.stringify(episode.shotlist) : ''), [episode.shotlist]);

  useEffect(() => {
    const ctxKey = `${episode.name}|${episode.video_mode}|${episode.shotlist_filename || ''}`;
    const isContextSwitch = lastContextKeyRef.current !== ctxKey;
    lastContextKeyRef.current = ctxKey;

    if (isContextSwitch) {
      lastSelfSavedSigRef.current = null;
      setExternalUpdatePending(false);
      setPreviewIdx(null);
      setSplitIdx(null);
      setSelectedIndices(new Set());
      dispatchHistory({ type: 'RESET', doc: episode.shotlist || null });
      setAlignBgm(episode.shotlist?.bgm?.file?.split(/[\\/]/).pop() || '');
      return;
    }

    const incomingSig = shotlistContentSig(episode.shotlist);
    // 本端刚保存后由 onRefresh / SSE 推回的一致副本：同步服务端派生字段但保留 Undo/Redo 历史栈
    if (lastSelfSavedSigRef.current && incomingSig === lastSelfSavedSigRef.current) {
      lastSelfSavedSigRef.current = null;
      setExternalUpdatePending(false);
      dispatchHistory({ type: 'SYNC_KEEP_HISTORY', doc: episode.shotlist || null });
      return;
    }

    // 存在未保存本地编辑时，不静默冲掉用户的修改，改以提示条让用户决定
    if (dirtyRef.current) {
      setExternalUpdatePending(true);
      return;
    }

    setExternalUpdatePending(false);
    setPreviewIdx(null);
    setSplitIdx(null);
    setSelectedIndices(new Set());
    dispatchHistory({ type: 'RESET', doc: episode.shotlist || null });
    setAlignBgm(episode.shotlist?.bgm?.file?.split(/[\\/]/).pop() || '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [episode.name, episode.video_mode, episode.shotlist_filename, shotlistRev]);

  const commitDraft = useCallback((next: ShotlistDoc, coalesceKey?: string) => {
    dispatchHistory({ type: 'COMMIT', next, coalesceKey, now: Date.now() });
  }, []);

  const handleUndo = useCallback(() => {
    dispatchHistory({ type: 'UNDO' });
    setSplitIdx(null);
    setSelectedIndices(new Set());
  }, []);

  const handleRedo = useCallback(() => {
    dispatchHistory({ type: 'REDO' });
    setSplitIdx(null);
    setSelectedIndices(new Set());
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey) return;
      if (document.querySelector('dialog[open]')) return;
      const el = e.target as HTMLElement | null;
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
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [past.length, future.length, handleUndo, handleRedo]);

  const clips = episode.media_inventory?.clips || [];
  const curationByFile = new Map(
    (episode.clip_curation?.clips || []).map((c: any) => [String(c.filename), c] as [string, any])
  );
  const TIER_STYLE: Record<string, [string, string]> = {
    highlight: ['高光', 'bg-(--accent-emerald)/15 text-(--accent-emerald-text) border-(--accent-emerald)/30'],
    candidate: ['备选', 'bg-(--text-primary)/5 text-[var(--text-secondary)] border-[var(--border-default)]'],
    skip_suggested: ['建议跳过', 'bg-(--accent-rose)/15 text-(--accent-rose-text) border-(--accent-rose)/30'],
  };
  const shots = draft?.shots || [];
  const totalShotDur = shots.reduce((s, x) => s + Math.max(0, Number(x.end_sec) - Number(x.start_sec)), 0);
  const hardCutRatio = shots.length
    ? Math.round(
        (shots.filter((s) => !s.transition_in || s.transition_in === 'beat_cut' || s.transition_in.startsWith('fade_in'))
          .length /
          shots.length) *
          100
      )
    : 100;

  const updateShot = (idx: number, patch: Partial<ShotItem>, coalesceKey?: string) => {
    if (!draft) return;
    const next = structuredClone(draft);
    const updated: ShotItem = { ...next.shots[idx], ...patch, speed: 1.0, digital_nd: false };
    if ('start_sec' in patch || 'end_sec' in patch) {
      next.shots[idx] = updated;
      next.shots = normalizeShotsAfterStructureChange(next.shots);
    } else {
      next.shots[idx] = updated;
    }
    commitDraft(next, coalesceKey);
  };

  const reorderShot = (fromIdx: number, toIdx: number) => {
    if (!draft || fromIdx === toIdx) return;
    if (fromIdx < 0 || fromIdx >= draft.shots.length || toIdx < 0 || toIdx >= draft.shots.length) return;
    const next = structuredClone(draft);
    const [item] = next.shots.splice(fromIdx, 1);
    next.shots.splice(toIdx, 0, item);
    next.shots = normalizeShotsAfterStructureChange(next.shots);
    commitDraft(next);
    setPreviewIdx(null);
    setSplitIdx(null);
    setSelectedIndices(new Set());
  };

  const moveShot = (idx: number, dir: -1 | 1) => {
    reorderShot(idx, idx + dir);
  };

  const splitShotAt = (idx: number, rawSplitSec: number) => {
    if (!draft) return;
    const orig = draft.shots[idx];
    if (!orig) return;
    const sIn = Number(orig.start_sec);
    const sOut = Number(orig.end_sec);
    if (sOut - sIn < MIN_SHOT_DUR_SEC * 2 - 1e-6) {
      onToast(`镜头时长不足 ${(MIN_SHOT_DUR_SEC * 2).toFixed(1)}s，拆分后每段至少需 ${MIN_SHOT_DUR_SEC.toFixed(1)}s`, 'err');
      return;
    }
    const splitSec = Math.round(rawSplitSec * 100) / 100;
    if (
      !Number.isFinite(splitSec) ||
      splitSec < sIn + MIN_SHOT_DUR_SEC - 1e-6 ||
      splitSec > sOut - MIN_SHOT_DUR_SEC + 1e-6
    ) {
      onToast(
        `分割点须距入出点至少 ${MIN_SHOT_DUR_SEC.toFixed(1)}s（有效区间 ${(sIn + MIN_SHOT_DUR_SEC).toFixed(2)}s ~ ${(sOut - MIN_SHOT_DUR_SEC).toFixed(2)}s）`,
        'err'
      );
      return;
    }
    const next = structuredClone(draft);
    const first: ShotItem = {
      ...next.shots[idx],
      end_sec: splitSec,
      speed: 1.0,
      digital_nd: false,
    };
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
    commitDraft(next);
    setSplitIdx(null);
    setSelectedIndices(new Set());
    onToast(`已将 ${orig.shot_id} 在 ${splitSec.toFixed(2)}s 拆分为 ${first.shot_id} + ${second.shot_id}`, 'ok');
  };

  const addShot = () => {
    const base: ShotlistDoc = draft ? structuredClone(draft) : { episode_name: episode.name, target_fps: 24, shots: [] };
    base.shots.push({
      shot_id: nextShotId(base.shots),
      act: 'Act1 晨光出发',
      filename: clips[0]?.filename || 'clip.mp4',
      start_sec: 0,
      end_sec: 4.8,
      speed: 1.0,
      digital_nd: false,
      hud_enabled: Boolean(episode.use_hud),
      transition_in: 'beat_cut',
      audio_group: 'wind',
      mute: false,
      volume_db: 0,
      notes: '新增镜头',
    });
    base.shots = normalizeShotsAfterStructureChange(base.shots);
    commitDraft(base);
  };

  const toggleSelect = (idx: number) => {
    setSelectedIndices((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (selectedIndices.size === shots.length && shots.length > 0) {
      setSelectedIndices(new Set());
    } else {
      setSelectedIndices(new Set(shots.map((_, i) => i)));
    }
  };

  const applyBatchPatch = (patcher: (shot: ShotItem) => ShotItem, desc: string) => {
    if (!draft || selectedIndices.size === 0) return;
    const next = structuredClone(draft);
    let count = 0;
    next.shots = next.shots.map((s, i) => {
      if (!selectedIndices.has(i)) return s;
      count += 1;
      return { ...patcher(s), speed: 1.0, digital_nd: false };
    });
    commitDraft(next);
    onToast(`已对 ${count} 条选中镜头应用：${desc}`, 'ok');
  };

  return (
    <>
      {/* Metrics Ribbon */}
      <div className="grid grid-cols-3 gap-2">
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
          <div className="text-micro text-[var(--text-muted)]">镜头 / 总时长</div>
          <div className="tabular-nums text-xs font-medium">
            {shots.length} 镜 · {fmtTime(totalShotDur)}
          </div>
        </div>
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
          <div className="text-micro text-[var(--text-muted)]">硬切占比 (≥85%)</div>
          <div className={cn('tabular-nums text-xs font-medium', hardCutRatio >= 85 ? 'text-(--accent-emerald-text)' : 'text-(--accent-amber-text)')}>
            {hardCutRatio}% {hardCutRatio >= 85 ? '✓' : '偏低'}
          </div>
        </div>
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
          <div className="text-micro text-[var(--text-muted)]">速度与 ND 红线</div>
          <div className="text-xs font-medium text-(--accent-emerald-text)">全 1.0x · 零假ND</div>
        </div>
      </div>

      {/* FreeFrame Waiting Gate Reminder */}
      {Boolean(episode.media_inventory?.episode_config?.freeframe_detected) && !episode.freeframe_policy && (
        <div className="rounded-xl border border-(--accent-amber)/45 bg-(--accent-amber)/10 p-3 space-y-2 text-xs">
          <div className="flex items-start gap-2">
            <AlertTriangle className="size-4 text-(--accent-amber-text) shrink-0 mt-0.5" />
            <div>
              <div className="font-medium text-(--accent-amber-text)">检测到疑似 FreeFrame / 8:7 / 4:3 素材，阶段 1 已暂停</div>
              <div className="text-micro text-[var(--text-secondary)]">请选择处理策略后继续自动编排分镜并进入闸门 1：</div>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await api.updateEpisodeSettings(episode.name, { freeframe_policy: 'continue_flat' });
                  onToast('已设为「按标准平面继续编排」，继续运行阶段 1…', 'ok');
                  await onRefresh();
                  onRunStage?.('stage1', { freeframe_policy: 'continue_flat', resume_after_freeframe: true });
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg bg-(--accent-amber) px-2.5 py-1.5 text-xs font-semibold text-slate-950 hover:brightness-110 disabled:opacity-50 cursor-pointer"
            >
              按标准平面继续编排
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await api.updateEpisodeSettings(episode.name, { freeframe_policy: 'skip_freeframe' });
                  onToast('已设为「跳过疑似 FreeFrame 片段」，继续运行阶段 1…', 'ok');
                  await onRefresh();
                  onRunStage?.('stage1', { freeframe_policy: 'skip_freeframe', resume_after_freeframe: true });
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg border border-(--accent-amber)/50 bg-[var(--surface-0)] px-2.5 py-1.5 text-xs font-medium text-(--accent-amber-text) hover:bg-(--accent-amber)/15 disabled:opacity-50 cursor-pointer"
            >
              跳过疑似 FreeFrame 片段继续
            </button>
          </div>
        </div>
      )}

      {/* External server update banner (never silently drop unsaved local edits) */}
      {externalUpdatePending && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-(--accent-amber)/45 bg-(--accent-amber)/10 px-3 py-2 text-xs">
          <span className="text-(--accent-amber-text) font-medium">
            服务端分镜已更新，当前保留你的未保存本地编辑
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => {
                setExternalUpdatePending(false);
                setPreviewIdx(null);
                setSplitIdx(null);
                setSelectedIndices(new Set());
                dispatchHistory({ type: 'RESET', doc: episode.shotlist || null });
                onToast('已重新加载服务端最新分镜', 'info');
              }}
              className="rounded-lg bg-(--accent-amber) px-2 py-1 text-micro font-semibold text-slate-950 hover:brightness-110 cursor-pointer"
            >
              重新加载
            </button>
            <button
              type="button"
              onClick={() => setExternalUpdatePending(false)}
              className="rounded-lg border border-(--accent-amber)/45 bg-[var(--surface-0)] px-2 py-1 text-micro text-(--accent-amber-text) hover:bg-(--accent-amber)/15 cursor-pointer"
            >
              保留本地编辑
            </button>
          </div>
        </div>
      )}

      {/* Action Bar */}
      <div className="flex flex-wrap items-center gap-1.5">
        <select
          value={alignBgm}
          onChange={(e) => setAlignBgm(e.target.value)}
          aria-label="选择强拍对齐 BGM"
          className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 text-xs"
        >
          {bgmTracks.map((t) => (
            <option key={t.filename} value={t.filename}>
              {t.title} — {t.artist}
            </option>
          ))}
        </select>
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              if (dirty && draft) {
                const saveRes = await api.saveShotlist(episode.name, draft);
                lastSelfSavedSigRef.current = shotlistContentSig(saveRes.shotlist || draft);
                dispatchHistory({ type: 'MARK_SAVED', doc: saveRes.shotlist || draft });
              }
              const climaxShot = shots.find((s) => s.is_climax)?.shot_id;
              const minVal = minDurSec.trim() ? Number(minDurSec) : undefined;
              const maxVal = maxDurSec.trim() ? Number(maxDurSec) : undefined;
              const r = await api.alignShotlistBeats(episode.name, alignBgm || bgmTracks[0]?.filename || '', {
                lock_climax_to_drop: lockDrop,
                climax_shot_id: climaxShot,
                min_duration_sec: Number.isFinite(minVal) ? minVal : undefined,
                max_duration_sec: Number.isFinite(maxVal) ? maxVal : undefined,
              });
              lastSelfSavedSigRef.current = shotlistContentSig(r.shotlist);
              dispatchHistory({ type: 'SYNC_KEEP_HISTORY', doc: r.shotlist });
              const dlr = r.drop_lock_report || r.shotlist?.drop_lock_report;
              const dbr = r.duration_bounds_report || r.shotlist?.duration_bounds_report;
              const boundNote = dbr?.min_duration_sec || dbr?.max_duration_sec
                ? ` · 总长 ${dbr.actual_total_sec}s (${dbr.satisfied ? '区间达标' : '未完全满足区间'})`
                : '';
              onToast(
                (dlr?.locked ? `强拍对齐完成 · ${dlr.reason}` : `强拍量化对齐完成（${r.beats?.bpm} BPM）`) + boundNote,
                'ok'
              );
              await onRefresh();
            } catch (e: any) {
              onToast(e.message, 'err');
            } finally {
              setBusy(false);
            }
          }}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-(--text-primary)/[0.03] cursor-pointer"
        >
          <Zap className="size-3" />
          强拍对齐
        </button>
        <button
          type="button"
          onClick={handleUndo}
          disabled={past.length === 0}
          title={`撤销上一步编辑 (Cmd/Ctrl+Z) · 可撤销 ${past.length} 步`}
          aria-label="撤销"
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1.5 text-xs hover:bg-[var(--surface-2)] disabled:opacity-35 cursor-pointer"
        >
          <Undo2 className="size-3" />
        </button>
        <button
          type="button"
          onClick={handleRedo}
          disabled={future.length === 0}
          title={`重做编辑 (Cmd/Ctrl+Shift+Z) · 可重做 ${future.length} 步`}
          aria-label="重做"
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1.5 text-xs hover:bg-[var(--surface-2)] disabled:opacity-35 cursor-pointer"
        >
          <Redo2 className="size-3" />
        </button>
        <button
          type="button"
          onClick={toggleSelectAll}
          disabled={shots.length === 0}
          title={selectedIndices.size === shots.length && shots.length > 0 ? '清空多选' : '全选所有镜头进行批量修改'}
          className={cn(
            'inline-flex items-center gap-1 rounded-lg border px-2 py-1.5 text-xs cursor-pointer disabled:opacity-35',
            selectedIndices.size > 0
              ? 'border-(--accent-orange)/40 bg-(--accent-orange)/12 text-(--accent-orange-text)'
              : 'border-[var(--border-default)] bg-[var(--surface-1)] hover:bg-[var(--surface-2)]'
          )}
        >
          {selectedIndices.size === shots.length && shots.length > 0 ? (
            <CheckSquare className="size-3" />
          ) : (
            <Square className="size-3" />
          )}
          {selectedIndices.size > 0 ? `已选 ${selectedIndices.size}` : '多选'}
        </button>
        <button
          type="button"
          onClick={addShot}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 text-xs hover:bg-[var(--surface-2)] cursor-pointer"
        >
          <Plus className="size-3" />
          新增
        </button>
        <button
          type="button"
          disabled={!dirty || busy || !draft}
          onClick={async () => {
            if (!draft) return;
            setBusy(true);
            try {
              const res = await api.saveShotlist(episode.name, draft);
              lastSelfSavedSigRef.current = shotlistContentSig(res.shotlist || draft);
              setExternalUpdatePending(false);
              dispatchHistory({ type: 'MARK_SAVED', doc: res.shotlist || draft });
              onToast('分镜单已保存（生成 shotlist_active.json / .md）', 'ok');
              await onRefresh();
            } catch (e: any) {
              onToast(e.message, 'err');
            } finally {
              setBusy(false);
            }
          }}
          className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent-orange)] px-2.5 py-1.5 text-xs font-semibold text-[var(--on-accent-orange)] disabled:opacity-35 cursor-pointer"
        >
          <Save className="size-3" />
          保存
        </button>
      </div>

      {/* Multi-select Batch Bar */}
      {selectedIndices.size > 0 && (
        <div className="rounded-xl border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-2.5 space-y-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-[var(--text-primary)]">
              批量编辑已选中的 {selectedIndices.size} 条镜头（单步可撤销）
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => applyBatchPatch((s) => ({ ...s, mute: true }), '批量静音')}
                className="inline-flex items-center gap-1 rounded-lg border border-(--accent-rose)/35 bg-(--accent-rose)/10 px-2 py-1 text-micro font-medium text-(--accent-rose-text) hover:bg-(--accent-rose)/20 cursor-pointer"
              >
                <VolumeX className="size-3" />
                批量静音
              </button>
              <button
                type="button"
                onClick={() => applyBatchPatch((s) => ({ ...s, mute: false }), '批量取消静音')}
                className="inline-flex items-center gap-1 rounded-lg border border-(--accent-emerald)/35 bg-(--accent-emerald)/10 px-2 py-1 text-micro font-medium text-(--accent-emerald-text) hover:bg-(--accent-emerald)/20 cursor-pointer"
              >
                <Volume2 className="size-3" />
                取消静音
              </button>
              <button
                type="button"
                onClick={() => setSelectedIndices(new Set())}
                className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-micro text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                清空选择
              </button>
            </div>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
            <div className="flex items-center gap-1">
              <select
                value={batchColor}
                onChange={(e) => setBatchColor(e.target.value)}
                aria-label="批量调色预设"
                className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-micro"
              >
                <option value="__keep__">批量调色：选择预设…</option>
                <option value="">自动 · 跟随整期默认</option>
                {Object.entries(colorPresets).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v?.label || v?.name || k}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={batchColor === '__keep__'}
                onClick={() => {
                  const chosen = batchColor === '' ? undefined : batchColor;
                  const label = chosen ? colorPresets[chosen]?.label || colorPresets[chosen]?.name || chosen : '自动默认';
                  applyBatchPatch((s) => ({ ...s, color_preset: chosen }), `调色 → ${label}`);
                }}
                className="shrink-0 rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] px-2 py-1 text-micro font-medium text-[var(--text-primary)] disabled:opacity-40 cursor-pointer"
              >
                套用
              </button>
            </div>
            <div className="flex items-center gap-1">
              <select
                value={batchAudio}
                onChange={(e) => setBatchAudio(e.target.value)}
                aria-label="批量音频分组"
                className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-micro"
              >
                <option value="__keep__">批量音频分组：选择…</option>
                {AUDIO_GROUPS.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={batchAudio === '__keep__'}
                onClick={() => {
                  const label = AUDIO_GROUPS.find(([v]) => v === batchAudio)?.[1] || batchAudio;
                  applyBatchPatch((s) => ({ ...s, audio_group: batchAudio }), `音频分组 → ${label}`);
                }}
                className="shrink-0 rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] px-2 py-1 text-micro font-medium text-[var(--text-primary)] disabled:opacity-40 cursor-pointer"
              >
                套用
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Drop Lock Toggle & Target Duration Bounds (P1-4a) */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 py-2 text-xs space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)] cursor-pointer">
            <input type="checkbox" checked={lockDrop} onChange={(e) => setLockDrop(e.target.checked)} />
            <Zap className="size-3 text-(--accent-amber-text)" />
            <span>高潮镜头自动撞音乐 Drop（点镜头星标可手动指定）</span>
          </label>
          {draft?.drop_lock_report?.reason && (
            <span
              className={cn(
                'text-micro font-mono',
                draft.drop_lock_report.locked ? 'text-(--accent-emerald-text)' : 'text-(--accent-amber-text)'
              )}
            >
              {draft.drop_lock_report.reason}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-1.5 text-micro">
          <div className="flex items-center gap-1.5">
            <span className="text-[var(--text-muted)]">目标总时长区间(s)</span>
            <input
              type="number"
              min={15}
              max={600}
              step={5}
              value={minDurSec}
              onChange={(e) => setMinDurSec(e.target.value)}
              placeholder="如 120"
              aria-label="目标最小时长秒"
              className="w-[76px] rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-0.5 tabular-nums text-micro"
            />
            <span className="text-[var(--text-muted)]">–</span>
            <input
              type="number"
              min={15}
              max={600}
              step={5}
              value={maxDurSec}
              onChange={(e) => setMaxDurSec(e.target.value)}
              placeholder="如 150"
              aria-label="目标最大时长秒"
              className="w-[76px] rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-0.5 tabular-nums text-micro"
            />
          </div>
          {draft?.duration_bounds_report &&
            (draft.duration_bounds_report.min_duration_sec != null ||
              draft.duration_bounds_report.max_duration_sec != null) && (
              <span
                className={cn(
                  'rounded-full border px-2 py-0.5 tabular-nums text-micro font-medium',
                  draft.duration_bounds_report.satisfied
                    ? 'border-(--accent-emerald)/35 bg-(--accent-emerald)/12 text-(--accent-emerald-text)'
                    : 'border-(--accent-amber)/35 bg-(--accent-amber)/12 text-(--accent-amber-text)'
                )}
              >
                {draft.duration_bounds_report.satisfied ? '区间达标' : '超出约束'}{' '}
                {draft.duration_bounds_report.actual_total_sec}s
              </span>
            )}
        </div>
      </div>

      {/* Card-based Shot Editor */}
      <div className="space-y-2">
        {shots.map((shot, idx) => {
          const dur = Math.max(0, Number(shot.end_sec) - Number(shot.start_sec));
          const isSelected = selectedIndices.has(idx);
          const isMuted = Boolean(shot.mute);
          const volDb = Number(shot.volume_db ?? 0);
          const isDropBefore = dragOver?.idx === idx && dragOver.pos === 'before' && dragFromIdx !== idx;
          const isDropAfter = dragOver?.idx === idx && dragOver.pos === 'after' && dragFromIdx !== idx;
          return (
            <div
              key={`${shot.shot_id}-${idx}`}
              ref={(el) => {
                cardRefs.current[idx] = el;
              }}
              onDragOver={(e) => {
                if (dragFromIdx === null || dragFromIdx === idx) return;
                e.preventDefault();
                e.dataTransfer.dropEffect = 'move';
                const rect = e.currentTarget.getBoundingClientRect();
                const pos: 'before' | 'after' = e.clientY < rect.top + rect.height / 2 ? 'before' : 'after';
                setDragOver((cur) => (cur && cur.idx === idx && cur.pos === pos ? cur : { idx, pos }));
              }}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                  setDragOver((cur) => (cur?.idx === idx ? null : cur));
                }
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (dragFromIdx === null) return;
                const pos = dragOver?.idx === idx ? dragOver.pos : 'before';
                let targetIdx = pos === 'after' ? idx + 1 : idx;
                if (dragFromIdx < targetIdx) targetIdx -= 1;
                reorderShot(dragFromIdx, targetIdx);
                setDragFromIdx(null);
                setDragOver(null);
              }}
              className={cn(
                'rounded-xl border bg-[var(--surface-1)] p-2.5 space-y-2 transition',
                isSelected
                  ? 'border-(--accent-orange)/55 bg-(--accent-orange)/5'
                  : 'border-[var(--border-subtle)] hover:border-[var(--border-strong)]',
                dragFromIdx === idx && 'opacity-45',
                isDropBefore && 'border-t-2 border-t-[var(--accent-orange)]',
                isDropAfter && 'border-b-2 border-b-[var(--accent-orange)]'
              )}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span
                    draggable
                    onDragStart={(e) => {
                      setDragFromIdx(idx);
                      e.dataTransfer.effectAllowed = 'move';
                      e.dataTransfer.setData('text/plain', String(idx));
                      const cardEl = cardRefs.current[idx];
                      if (cardEl && e.dataTransfer.setDragImage) {
                        e.dataTransfer.setDragImage(cardEl, 24, 18);
                      }
                    }}
                    onDragEnd={() => {
                      setDragFromIdx(null);
                      setDragOver(null);
                    }}
                    title="按住拖拽排序"
                    aria-label={`拖拽排序 ${shot.shot_id}`}
                    className="cursor-grab active:cursor-grabbing select-none p-0.5 text-[var(--text-muted)] hover:text-[var(--text-primary)] shrink-0"
                  >
                    <GripVertical className="size-3.5" />
                  </span>
                  <input
                    type="checkbox"
                    checked={isSelected}
                    onChange={() => toggleSelect(idx)}
                    aria-label={`选择镜头 ${shot.shot_id}`}
                    className="shrink-0 cursor-pointer accent-[var(--accent-orange)]"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      if (!draft) return;
                      const next = structuredClone(draft);
                      const willSet = !next.shots[idx].is_climax;
                      next.shots.forEach((s, i) => {
                        s.is_climax = i === idx ? willSet : false;
                      });
                      commitDraft(next);
                    }}
                    title={shot.is_climax ? '取消高潮镜标记' : '设为撞 Drop 高潮镜'}
                    aria-label="标记高潮镜"
                    className={cn(
                      'p-0.5 rounded-lg transition cursor-pointer',
                      shot.is_climax ? 'text-(--accent-amber-text)' : 'text-[var(--text-muted)] hover:text-(--accent-amber-text)/60'
                    )}
                  >
                    <Star className={cn('size-3.5', shot.is_climax && 'fill-(--accent-amber)')} />
                  </button>
                  <span className="tabular-nums rounded-lg bg-(--accent-orange)/15 px-1.5 py-0.5 text-xs font-medium text-(--accent-orange-text)">
                    {shot.shot_id}
                  </span>
                  {(() => {
                    const cur = curationByFile.get(shot.filename);
                    const style = cur ? TIER_STYLE[cur.curation_tier] : undefined;
                    return style ? (
                      <span
                        title={(cur.reasons || []).join('；')}
                        className={cn('rounded-full border px-1 py-[1px] text-micro font-medium', style[1])}
                      >
                        {style[0]} {cur.score}
                      </span>
                    ) : null;
                  })()}
                  {shot.drop_locked && (
                    <span className="rounded-full bg-(--accent-amber)/20 border border-(--accent-amber)/35 px-1 py-[1px] text-micro font-medium text-(--accent-amber-text)">
                      ⚡Drop
                    </span>
                  )}
                  <input
                    type="text"
                    value={shot.act || ''}
                    onChange={(e) => updateShot(idx, { act: e.target.value }, `act-${idx}`)}
                    aria-label="幕次"
                    className="w-24 rounded-lg bg-transparent text-xs font-medium text-[var(--text-primary)] focus:bg-[var(--surface-0)] focus:outline-none px-1"
                  />
                  <span className="tabular-nums text-micro text-[var(--text-muted)] truncate">
                    {dur.toFixed(1)}s · 1.0x
                    {shot.nearest_beat_err_ms != null
                      ? ` · ${shot.nearest_beat_err_ms >= 0 ? '+' : ''}${Number(shot.nearest_beat_err_ms).toFixed(1)}ms`
                      : ''}
                  </span>
                </div>
                <div className="flex items-center gap-0.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      if (splitIdx === idx) {
                        setSplitIdx(null);
                      } else {
                        const mid = (Number(shot.start_sec) + Number(shot.end_sec)) / 2;
                        setSplitSecInput(mid.toFixed(2));
                        setSplitIdx(idx);
                      }
                    }}
                    aria-label="拆分镜头"
                    title="将此镜头按中点或指定时间点拆分为相邻两镜"
                    className={cn(
                      'p-1 cursor-pointer',
                      splitIdx === idx ? 'text-(--accent-orange-text)' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
                    )}
                  >
                    <Scissors className="size-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setPreviewIdx(previewIdx === idx ? null : idx)}
                    aria-label={previewIdx === idx ? '收起原片预览' : '预览原片并选入出点'}
                    title={previewIdx === idx ? '收起原片预览' : '预览原片并选入出点'}
                    className={cn(
                      'p-1 cursor-pointer',
                      previewIdx === idx ? 'text-(--accent-orange-text)' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
                    )}
                  >
                    {previewIdx === idx ? <EyeOff className="size-3" /> : <Eye className="size-3" />}
                  </button>
                  <button
                    type="button"
                    onClick={() => moveShot(idx, -1)}
                    disabled={idx === 0}
                    aria-label="上移"
                    className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                  >
                    <ArrowUp className="size-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => moveShot(idx, 1)}
                    disabled={idx === shots.length - 1}
                    aria-label="下移"
                    className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                  >
                    <ArrowDown className="size-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (!draft) return;
                      const next = structuredClone(draft);
                      next.shots.splice(idx, 1);
                      next.shots = normalizeShotsAfterStructureChange(next.shots);
                      commitDraft(next);
                      setPreviewIdx(null);
                      setSplitIdx(null);
                      setSelectedIndices(new Set());
                    }}
                    aria-label="删除镜头"
                    className="p-1 text-[var(--text-muted)] hover:text-(--accent-rose-text) cursor-pointer"
                  >
                    <Trash2 className="size-3" />
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-[1fr_56px_56px] gap-1.5">
                <select
                  value={shot.filename}
                  onChange={(e) => updateShot(idx, { filename: e.target.value })}
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 font-mono text-micro truncate"
                >
                  {Array.from(new Set([shot.filename, ...clips.map((c: any) => c.filename)])).map((fn) => (
                    <option key={fn} value={fn}>
                      {fn}
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  step="0.1"
                  value={shot.start_sec}
                  onChange={(e) => updateShot(idx, { start_sec: Number(e.target.value) }, `in-${idx}`)}
                  aria-label="入点秒"
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 tabular-nums text-micro"
                />
                <input
                  type="number"
                  step="0.1"
                  value={shot.end_sec}
                  onChange={(e) => updateShot(idx, { end_sec: Number(e.target.value) }, `out-${idx}`)}
                  aria-label="出点秒"
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 tabular-nums text-micro"
                />
              </div>

              {/* Inline Split Bar */}
              {splitIdx === idx && (
                <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-(--accent-orange)/35 bg-(--accent-orange)/8 px-2 py-1.5 text-micro">
                  <Scissors className="size-3 text-(--accent-orange-text) shrink-0" />
                  <span className="text-[var(--text-secondary)]">分割点(s)</span>
                  <input
                    type="number"
                    step="0.1"
                    value={splitSecInput}
                    onChange={(e) => setSplitSecInput(e.target.value)}
                    aria-label="拆分时间点秒"
                    className="w-20 rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-0.5 tabular-nums text-micro"
                  />
                  <button
                    type="button"
                    onClick={() => setSplitSecInput(((Number(shot.start_sec) + Number(shot.end_sec)) / 2).toFixed(2))}
                    className="rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-0.5 text-micro hover:bg-[var(--surface-2)] cursor-pointer"
                  >
                    中点
                  </button>
                  <button
                    type="button"
                    onClick={() => splitShotAt(idx, Number(splitSecInput))}
                    className="rounded-md bg-[var(--accent-orange)] px-2 py-0.5 text-micro font-semibold text-[var(--on-accent-orange)] hover:brightness-110 cursor-pointer"
                  >
                    确认拆分
                  </button>
                  <button
                    type="button"
                    onClick={() => setSplitIdx(null)}
                    className="rounded-md border border-[var(--border-subtle)] px-1.5 py-0.5 text-micro text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    取消
                  </button>
                </div>
              )}

              {previewIdx === idx && (
                <RawClipPreview
                  episodeName={episode.name}
                  filename={shot.filename}
                  startSec={Number(shot.start_sec)}
                  endSec={Number(shot.end_sec)}
                  onSetIn={(sec) => {
                    if (sec >= Number(shot.end_sec)) {
                      onToast('入点必须早于出点', 'err');
                      return;
                    }
                    updateShot(idx, { start_sec: sec });
                  }}
                  onSetOut={(sec) => {
                    if (sec <= Number(shot.start_sec)) {
                      onToast('出点必须晚于入点', 'err');
                      return;
                    }
                    updateShot(idx, { end_sec: sec });
                  }}
                  onSplitAt={(sec) => splitShotAt(idx, sec)}
                  onToast={onToast}
                />
              )}

              <div className="grid grid-cols-[1fr_1fr_1fr_auto] items-center gap-1.5">
                <select
                  value={shot.transition_in || 'beat_cut'}
                  onChange={(e) => updateShot(idx, { transition_in: e.target.value })}
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-micro"
                >
                  {TRANSITIONS.map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                  {shot.transition_in && !TRANSITIONS.some(([v]) => v === shot.transition_in) && (
                    <option value={shot.transition_in}>{shot.transition_in}</option>
                  )}
                </select>
                <select
                  value={shot.audio_group || 'wind'}
                  onChange={(e) => updateShot(idx, { audio_group: e.target.value })}
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-micro"
                >
                  {AUDIO_GROUPS.map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
                <select
                  value={shot.color_preset || ''}
                  onChange={(e) => updateShot(idx, { color_preset: e.target.value || undefined })}
                  aria-label="单镜调色"
                  title="单镜调色预设"
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-micro"
                >
                  <option value="">
                    {(() => {
                      const text = `${shot.act || ''} ${shot.notes || ''} ${shot.audio_group || ''}`;
                      return GOLDEN_KEYWORDS.some((k) => text.includes(k)) ? '自动 · 落日' : '自动 · 整期默认';
                    })()}
                  </option>
                  {Object.entries(colorPresets).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v?.label || v?.name || k}
                    </option>
                  ))}
                  {shot.color_preset && !(shot.color_preset in colorPresets) && (
                    <option value={shot.color_preset}>{shot.color_preset}（预设已不存在）</option>
                  )}
                </select>
                <label
                  title={episode.use_hud ? '单镜头 HUD 叠层开关' : '整期 HUD 已关闭（请先开启整期 HUD 总开关）'}
                  className={cn(
                    'inline-flex items-center gap-1 text-micro px-1',
                    episode.use_hud
                      ? 'text-[var(--text-secondary)] cursor-pointer'
                      : 'text-[var(--text-muted)] opacity-55 cursor-not-allowed'
                  )}
                >
                  <input
                    type="checkbox"
                    disabled={!episode.use_hud}
                    checked={Boolean(episode.use_hud) && shot.hud_enabled !== false}
                    onChange={(e) => updateShot(idx, { hud_enabled: e.target.checked })}
                  />
                  HUD
                </label>
              </div>

              {/* Per-shot Mute & Volume dB */}
              <div className="flex items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/55 px-2 py-1 text-micro">
                <button
                  type="button"
                  onClick={() => updateShot(idx, { mute: !isMuted })}
                  title={isMuted ? '取消此镜静音' : '静音此镜原声'}
                  aria-label={isMuted ? '取消静音' : '静音'}
                  className={cn(
                    'inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-micro font-medium cursor-pointer shrink-0',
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
                  onChange={(e) => updateShot(idx, { volume_db: Number(e.target.value) }, `vol-${idx}`)}
                  aria-label={`镜头 ${shot.shot_id} 音量 dB`}
                  className="min-w-0 flex-1 accent-[var(--accent-orange)] disabled:opacity-35 cursor-pointer"
                />
                <button
                  type="button"
                  disabled={isMuted || Math.abs(volDb) < 0.05}
                  onClick={() => updateShot(idx, { volume_db: 0 })}
                  title="点击归零 (0 dB)"
                  className={cn(
                    'w-14 text-right tabular-nums shrink-0 enabled:cursor-pointer enabled:hover:text-[var(--text-primary)]',
                    isMuted
                      ? 'text-[var(--text-muted)] line-through'
                      : Math.abs(volDb) >= 0.05
                        ? 'text-(--accent-orange-text) font-medium'
                        : 'text-[var(--text-muted)]'
                  )}
                >
                  {fmtDb(volDb)}
                </button>
              </div>

              <input
                type="text"
                value={shot.notes || ''}
                onChange={(e) => updateShot(idx, { notes: e.target.value }, `notes-${idx}`)}
                placeholder="画面内容与节奏备注"
                className="w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 px-2 py-1 text-xs text-[var(--text-secondary)]"
              />
            </div>
          );
        })}
      </div>

      {/* Gate 1: same edit-suggestion list as the timeline page */}
      <SuggestionBox
        episodeName={episode.name}
        gateLabel="闸门 1"
        gate={episode.gates?.gate_1_shotlist}
        approveLabel="批准分镜单"
        approveDisabled={!draft || shots.length === 0}
        approveDisabledTitle="需先生成或添加分镜后再批准闸门 1"
        rejectLabel="退回分镜修改"
        defaultApproveComment="分镜单已审阅通过"
        onApprove={async (comment) => {
          try {
            if (dirty && draft) {
              const res = await api.saveShotlist(episode.name, draft);
              lastSelfSavedSigRef.current = shotlistContentSig(res.shotlist || draft);
              dispatchHistory({ type: 'MARK_SAVED', doc: res.shotlist || draft });
            }
            await api.updateGate(episode.name, 'gate_1_shotlist', { status: 'approved', comment });
            onToast('闸门 1 已批准，可进入阶段 2 渲染预览', 'ok');
            await onRefresh();
          } catch (e: any) {
            onToast(`批准闸门 1 失败：${e.message}`, 'err');
            throw e;
          }
        }}
        onReject={async (comment) => {
          try {
            await api.updateGate(episode.name, 'gate_1_shotlist', { status: 'revision_requested', comment });
            onToast('已提交剪辑建议并退回分镜修改', 'info');
            await onRefresh();
          } catch (e: any) {
            onToast(`退回修改失败：${e.message}`, 'err');
            throw e;
          }
        }}
      />
    </>
  );
}
