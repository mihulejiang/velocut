import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, Eye, EyeOff, Plus, Save, Star, Trash2, Zap } from 'lucide-react';
import type { BgmTrack, EpisodeDetail, ShotItem, ShotlistDoc } from '../../types';
import { api, fmtTime } from '../../api';
import { cn, StatusPill } from '../ui';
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
  const [draft, setDraft] = useState<ShotlistDoc | null>(null);
  const [dirty, setDirty] = useState(false);
  const [alignBgm, setAlignBgm] = useState('');
  const [lockDrop, setLockDrop] = useState(true);
  const [minDurSec, setMinDurSec] = useState('');
  const [maxDurSec, setMaxDurSec] = useState('');
  const [busy, setBusy] = useState(false);
  const [previewIdx, setPreviewIdx] = useState<number | null>(null);

  const shotlistRev = useMemo(() => (episode.shotlist ? JSON.stringify(episode.shotlist) : ''), [episode.shotlist]);

  useEffect(() => {
    setPreviewIdx(null);
    if (episode.shotlist) {
      setDraft(structuredClone(episode.shotlist));
      setDirty(false);
      const bound = episode.shotlist.bgm?.file?.split(/[\\/]/).pop() || '';
      setAlignBgm(bound);
    } else {
      setDraft(null);
      setDirty(false);
      setAlignBgm('');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [episode.name, episode.video_mode, episode.shotlist_filename, shotlistRev]);

  const clips = episode.media_inventory?.clips || [];
  const curationByFile = new Map(
    (episode.clip_curation?.clips || []).map((c: any) => [String(c.filename), c] as [string, any])
  );
  const TIER_STYLE: Record<string, [string, string]> = {
    highlight: ['高光', 'bg-(--accent-emerald)/15 text-(--accent-emerald-text) border-(--accent-emerald)/30'],
    candidate: ['备选', 'bg-(--accent-cyan)/10 text-(--accent-cyan-text) border-(--accent-cyan)/25'],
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

  const updateShot = (idx: number, patch: Partial<ShotItem>) => {
    if (!draft) return;
    const next = structuredClone(draft);
    next.shots[idx] = { ...next.shots[idx], ...patch, speed: 1.0, digital_nd: false };
    setDraft(next);
    setDirty(true);
  };

  const moveShot = (idx: number, dir: -1 | 1) => {
    if (!draft) return;
    const to = idx + dir;
    if (to < 0 || to >= draft.shots.length) return;
    const next = structuredClone(draft);
    const [item] = next.shots.splice(idx, 1);
    next.shots.splice(to, 0, item);
    setDraft(next);
    setDirty(true);
    setPreviewIdx(null);
  };

  const addShot = () => {
    const base: ShotlistDoc = draft ? structuredClone(draft) : { episode_name: episode.name, target_fps: 24, shots: [] };
    const maxId = base.shots.reduce((m, s) => {
      const match = /^C(\d+)$/i.exec(String(s.shot_id || '').trim());
      return match ? Math.max(m, Number(match[1])) : m;
    }, 0);
    const n = maxId + 1;
    base.shots.push({
      shot_id: `C${String(n).padStart(2, '0')}`,
      act: 'Act1 晨光出发',
      filename: clips[0]?.filename || 'clip.mp4',
      start_sec: 0,
      end_sec: 4.8,
      speed: 1.0,
      digital_nd: false,
      hud_enabled: Boolean(episode.use_hud),
      transition_in: 'beat_cut',
      audio_group: 'wind',
      notes: '新增镜头',
    });
    setDraft(base);
    setDirty(true);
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
                await api.saveShotlist(episode.name, draft);
                setDirty(false);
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
              setDraft(r.shotlist);
              setDirty(false);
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
          className="inline-flex items-center gap-1 rounded-lg border border-(--accent-cyan)/35 bg-(--accent-cyan)/12 px-2.5 py-1.5 text-xs font-medium text-(--accent-cyan-text) hover:bg-(--accent-cyan)/20 cursor-pointer"
        >
          <Zap className="size-3" />
          强拍对齐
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
              await api.saveShotlist(episode.name, draft);
              setDirty(false);
              onToast('分镜单已保存（生成 shotlist_active.json / .md）', 'ok');
              await onRefresh();
            } catch (e: any) {
              onToast(e.message, 'err');
            } finally {
              setBusy(false);
            }
          }}
          className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent-orange)] px-2.5 py-1.5 text-xs font-semibold text-slate-950 disabled:opacity-35 cursor-pointer"
        >
          <Save className="size-3" />
          保存
        </button>
      </div>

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
          return (
            <div
              key={`${shot.shot_id}-${idx}`}
              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 space-y-2 hover:border-[var(--border-strong)] transition"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <button
                    type="button"
                    onClick={() => {
                      if (!draft) return;
                      const next = structuredClone(draft);
                      const willSet = !next.shots[idx].is_climax;
                      next.shots.forEach((s, i) => {
                        s.is_climax = i === idx ? willSet : false;
                      });
                      setDraft(next);
                      setDirty(true);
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
                    onChange={(e) => updateShot(idx, { act: e.target.value })}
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
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => setPreviewIdx(previewIdx === idx ? null : idx)}
                    aria-label={previewIdx === idx ? '收起原片预览' : '预览原片并选入出点'}
                    title={previewIdx === idx ? '收起原片预览' : '预览原片并选入出点'}
                    className={cn(
                      'p-1 cursor-pointer',
                      previewIdx === idx ? 'text-(--accent-cyan-text)' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
                    )}
                  >
                    {previewIdx === idx ? <EyeOff className="size-3" /> : <Eye className="size-3" />}
                  </button>
                  <button
                    type="button"
                    onClick={() => moveShot(idx, -1)}
                    aria-label="上移"
                    className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <ArrowUp className="size-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => moveShot(idx, 1)}
                    aria-label="下移"
                    className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <ArrowDown className="size-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (!draft) return;
                      const next = structuredClone(draft);
                      next.shots.splice(idx, 1);
                      setDraft(next);
                      setDirty(true);
                      setPreviewIdx(null);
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
                  onChange={(e) => updateShot(idx, { start_sec: Number(e.target.value) })}
                  aria-label="入点秒"
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 tabular-nums text-micro"
                />
                <input
                  type="number"
                  step="0.1"
                  value={shot.end_sec}
                  onChange={(e) => updateShot(idx, { end_sec: Number(e.target.value) })}
                  aria-label="出点秒"
                  className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 tabular-nums text-micro"
                />
              </div>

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

              <input
                type="text"
                value={shot.notes || ''}
                onChange={(e) => updateShot(idx, { notes: e.target.value })}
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
            if (dirty && draft) await api.saveShotlist(episode.name, draft);
            await api.updateGate(episode.name, 'gate_1_shotlist', { status: 'approved', comment });
            setDirty(false);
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
