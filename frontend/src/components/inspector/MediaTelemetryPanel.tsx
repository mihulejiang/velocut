import React, { useCallback, useEffect, useId, useState } from 'react';
import { AlertTriangle, Ban, Crosshair, ExternalLink, Filter, FolderOpen, Gauge, Layers, Play, RefreshCw, RotateCcw, Save, Sparkles } from 'lucide-react';
import type { EpisodeDetail, HudThemeMeta, VelotraceRecentActivity, VelotraceStatus } from '../../types';
import { api, mediaUrl } from '../../api';
import { cn, StatusPill } from '../ui';
import { SubtitleEditor } from './SubtitleEditor';
import { VisualHudSyncWidget } from './VisualHudSyncWidget';

const MULTICAM_ROLES: Array<[string, string]> = [
  ['cam_a', '主机位 (cam_a)'],
  ['cam_b', '副机位 (cam_b)'],
  ['rear', '尾座/后视 (rear)'],
  ['cam_follow', '队友跟拍 (follow)'],
  ['drone', '无人机航拍 (drone)'],
];

export function MediaTelemetryPanel({
  episode,
  hudThemes,
  hudStyle,
  hudScale,
  hudOpacity,
  onHudStyleChange,
  onHudScaleChange,
  onHudOpacityChange,
  onRefresh,
  onRunAgent,
  onRunStage,
  onOpenLightbox,
  onToast,
}: {
  episode: EpisodeDetail;
  hudThemes: HudThemeMeta[];
  hudStyle: string;
  hudScale: number;
  hudOpacity: number;
  onHudStyleChange: (style: string) => void;
  onHudScaleChange: (scale: number) => void;
  onHudOpacityChange: (opacity: number) => void;
  onRefresh: () => Promise<void>;
  onRunAgent: (agentId: string, options?: Record<string, any>) => void;
  onRunStage?: (mode: 'stage1' | 'stage2' | 'stage3', options?: Record<string, any>) => void;
  onOpenLightbox: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const hudScaleId = useId();
  const hudOpacityId = useId();
  const rawDirInputId = useId();
  const styleNoteInputId = useId();
  const [rawDirDraft, setRawDirDraft] = useState('');
  const [styleNoteDraft, setStyleNoteDraft] = useState('');
  const [epMetaBusy, setEpMetaBusy] = useState(false);
  const [ffBusy, setFfBusy] = useState(false);
  const [telePath, setTelePath] = useState('');
  const [vtStatus, setVtStatus] = useState<VelotraceStatus | null>(null);
  const [vtRecent, setVtRecent] = useState<VelotraceRecentActivity[]>([]);
  const [vtRecentLoading, setVtRecentLoading] = useState(false);
  const [vtRecentError, setVtRecentError] = useState<string | null>(null);
  const [vtRef, setVtRef] = useState('');
  const [excludeBusy, setExcludeBusy] = useState<string | null>(null);
  const [mcDraft, setMcDraft] = useState<Record<string, { angle: string; offset_sec: string }>>({});
  const [mcBusy, setMcBusy] = useState(false);
  const [customHudMov, setCustomHudMov] = useState('');
  const [offsetSec, setOffsetSec] = useState('0.0');
  const [syncEvents, setSyncEvents] = useState([
    { clip_filename: '', video_t_sec: '2.0', event_type: 'start_moving', label: '起步加速' },
    { clip_filename: '', video_t_sec: '12.0', event_type: 'brake_stop', label: '刹停归零' },
  ]);
  const [hudPreviewRel, setHudPreviewRel] = useState('');
  const [previewTs, setPreviewTs] = useState(() => Date.now());
  const [hudGallery, setHudGallery] = useState<
    Array<{ id: string; name: string; short_name: string; subtitle: string; rel_path: string; accent_hex: string }>
  >([]);
  const [runWhisper, setRunWhisper] = useState(false);
  const [busy, setBusy] = useState(false);
  const [hudSettingBusy, setHudSettingBusy] = useState(false);
  const desktopBridge = typeof window !== 'undefined' ? window.velocutDesktop : undefined;

  useEffect(() => {
    setHudPreviewRel('');
    setHudGallery([]);
    setVtRef('');
    setSyncEvents([
      { clip_filename: '', video_t_sec: '2.0', event_type: 'start_moving', label: '起步加速' },
      { clip_filename: '', video_t_sec: '12.0', event_type: 'brake_stop', label: '刹停归零' },
    ]);
  }, [episode.name]);

  useEffect(() => {
    setTelePath(episode.telemetry_file || '');
  }, [episode.name, episode.telemetry_file]);

  useEffect(() => {
    setRawDirDraft(episode.raw_dir || '');
    setStyleNoteDraft(episode.style_note || '');
  }, [episode.name, episode.raw_dir, episode.style_note]);

  const loadVtActivities = useCallback(async () => {
    setVtRecentLoading(true);
    setVtRecentError(null);
    try {
      const r = await api.listVelotraceActivities(25);
      setVtRecent(r.activities || []);
    } catch (e: any) {
      setVtRecent([]);
      setVtRecentError(e?.message || '无法读取 VeloTrace 活动列表');
    } finally {
      setVtRecentLoading(false);
    }
  }, []);

  useEffect(() => {
    api
      .getVelotraceStatus()
      .then((st) => {
        setVtStatus(st);
        if (st?.import_configured) {
          void loadVtActivities();
        }
      })
      .catch(() => setVtStatus(null));
  }, [loadVtActivities]);

  const importFromVelotrace = async (ref: string) => {
    setBusy(true);
    try {
      const r = await api.importVelotrace(episode.name, ref);
      onToast(
        r.reused ? `VeloTrace 轨迹未变化，沿用 ${r.velotrace.gpx_file.split(/[\\/]/).pop()}` : `已从 VeloTrace 导入：${r.summary.name}`,
        'ok'
      );
      setVtRef('');
      await onRefresh();
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    setCustomHudMov(episode.custom_hud_mov || '');
  }, [episode.name, episode.custom_hud_mov]);

  useEffect(() => {
    if (episode.hud_sync?.offset_sec !== undefined && episode.hud_sync?.offset_sec !== null) {
      setOffsetSec(String(episode.hud_sync.offset_sec));
    } else {
      setOffsetSec('0.0');
    }
  }, [episode.name, episode.hud_sync?.offset_sec]);

  useEffect(() => {
    if (episode.media_inventory?.clips?.length) {
      const first = episode.media_inventory.clips[0].filename;
      const last = episode.media_inventory.clips[episode.media_inventory.clips.length - 1].filename;
      setSyncEvents((prev) =>
        prev.map((ev, i) => ({
          ...ev,
          clip_filename: ev.clip_filename || (i === 0 ? first : last),
        }))
      );
    }
  }, [episode.name, episode.media_inventory?.clips?.length]);

  const clips = episode.media_inventory?.clips || [];
  const excludedClips = episode.excluded_clips || [];
  const excludedSet = new Set(excludedClips);
  const sheets = episode.contact_sheets || [];

  const [mcBaseline, setMcBaseline] = useState<Record<string, { angle: string; offset_sec: string }>>({});

  useEffect(() => {
    const angleMap: Record<string, string> = episode.multicam_sync?.clip_angle_map || {};
    const pairs: Array<Record<string, any>> = Array.isArray(episode.multicam_sync?.sync_pairs)
      ? episode.multicam_sync.sync_pairs
      : [];
    const offsetsByFile: Record<string, number> = {};
    for (const p of pairs) {
      if (p?.secondary_filename) offsetsByFile[String(p.secondary_filename)] = Number(p.offset_sec || 0);
    }
    const overridesObj: Record<string, any> = episode.multicam_sync?.clip_overrides || {};
    const nextDraft: Record<string, { angle: string; offset_sec: string }> = {};
    for (const c of clips as any[]) {
      const fn = String(c.filename || '');
      if (!fn) continue;
      const rawAng = overridesObj[fn]?.angle || angleMap[fn] || 'cam_a';
      const normAng = rawAng === 'cam_drone' ? 'drone' : rawAng;
      const offVal =
        overridesObj[fn]?.offset_sec !== undefined
          ? Number(overridesObj[fn].offset_sec)
          : offsetsByFile[fn] !== undefined
          ? offsetsByFile[fn]
          : 0;
      nextDraft[fn] = { angle: normAng, offset_sec: String(offVal) };
    }
    setMcDraft(nextDraft);
    setMcBaseline(nextDraft);
  }, [episode.name, clips.length, episode.multicam_sync?.updated_at, episode.multicam_sync?.summary]);

  const toggleExcludeClip = async (clip: { filename: string; rel_path?: string }) => {
    const fn = String(clip.filename || '');
    const rp = clip.rel_path ? String(clip.rel_path) : '';
    const isExcl = excludedSet.has(fn) || (Boolean(rp) && excludedSet.has(rp));
    setExcludeBusy(fn);
    try {
      const next = isExcl
        ? excludedClips.filter((x) => x !== fn && (!rp || x !== rp))
        : Array.from(new Set([...excludedClips, fn]));
      await api.updateEpisodeSettings(episode.name, { excluded_clips: next });
      onToast(
        isExcl ? `已恢复素材 ${rp || fn}` : `已屏蔽废片 ${rp || fn}（自动编排将跳过）`,
        'ok'
      );
      await onRefresh();
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setExcludeBusy(null);
    }
  };
  const teleSummary = episode.telemetry_summary?.summary || episode.telemetry_summary;
  const perClipMap = episode.activity_summary?.per_clip_map;
  const perClipRaw = episode.activity_summary?.per_clip;
  const curation = episode.clip_curation;
  const curationMap = curation?.per_clip_map;
  const syncAssist = episode.hud_sync_assist;
  const epCfg = episode.media_inventory?.episode_config;
  const freeframeDetected = Boolean(epCfg?.freeframe_detected);
  const freeframeClips: string[] = Array.isArray(epCfg?.freeframe_clips) ? epCfg.freeframe_clips : [];

  const handleApplyFreeframePolicy = async (policy: 'continue_flat' | 'skip_freeframe') => {
    setFfBusy(true);
    try {
      await api.updateEpisodeSettings(episode.name, { freeframe_policy: policy });
      onToast(
        policy === 'continue_flat'
          ? '已设为「按标准平面继续编排」，正在继续生成分镜单…'
          : '已设为「跳过疑似 FreeFrame 片段」，正在继续生成分镜单…',
        'ok'
      );
      await onRefresh();
      if (onRunStage) {
        onRunStage('stage1', { freeframe_policy: policy, resume_after_freeframe: true });
      } else {
        onRunAgent('visual_director', { freeframe_policy: policy });
      }
    } catch (e: any) {
      onToast(`保存 FreeFrame 策略失败：${e.message}`, 'err');
    } finally {
      setFfBusy(false);
    }
  };

  const handleSaveEpisodeMeta = async () => {
    setEpMetaBusy(true);
    try {
      const payload: { raw_dir?: string; style_note?: string } = { style_note: styleNoteDraft.trim() };
      const trimmedRaw = rawDirDraft.trim();
      if (trimmedRaw && trimmedRaw !== (episode.raw_dir || '').trim()) {
        payload.raw_dir = trimmedRaw;
      }
      await api.updateEpisodeSettings(episode.name, payload);
      onToast(payload.raw_dir ? '已更新只读原片目录与风格备注（建议重新体检）' : '已保存风格备注', 'ok');
      await onRefresh();
    } catch (e: any) {
      onToast(`保存失败：${e.message}`, 'err');
    } finally {
      setEpMetaBusy(false);
    }
  };

  const handleToggleHud = async (next: boolean) => {
    setHudSettingBusy(true);
    try {
      await api.updateEpisodeSettings(episode.name, { use_hud: next });
      onToast(next ? '已启用本期 HUD 仪表盘' : '已关闭本期 HUD 仪表盘', 'ok');
      await onRefresh();
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setHudSettingBusy(false);
    }
  };

  const handleSaveCustomHudMov = async () => {
    setHudSettingBusy(true);
    try {
      const cleaned = customHudMov.trim();
      await api.updateEpisodeSettings(episode.name, { custom_hud_mov: cleaned });
      onToast(cleaned ? '已保存外部透明 HUD 叠层路径' : '已清除外部透明 HUD 叠层路径', 'ok');
      await onRefresh();
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setHudSettingBusy(false);
    }
  };

  return (
    <>
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-[var(--text-primary)]">只读原片目录 & 风格备注</span>
          <button
            type="button"
            onClick={() => onRunAgent('media_inspector')}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] shrink-0 cursor-pointer"
          >
            <Play className="size-3 fill-current" />
            重新体检
          </button>
        </div>

        <div className="space-y-1">
          <label htmlFor={rawDirInputId} className="block text-micro text-[var(--text-muted)]">
            只读原片源路径（绝不改动或删除目录内原片）
          </label>
          <div className="flex gap-1.5">
            <input
              id={rawDirInputId}
              name="raw_dir"
              type="text"
              value={rawDirDraft}
              onChange={(e) => setRawDirDraft(e.target.value)}
              placeholder="/Users/.../原片目录"
              className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 font-mono text-micro text-[var(--text-primary)]"
            />
            {desktopBridge?.pickDirectory && (
              <button
                type="button"
                disabled={epMetaBusy}
                onClick={async () => {
                  const picked = await desktopBridge.pickDirectory({
                    title: '重绑只读原片目录',
                    defaultPath: rawDirDraft || undefined,
                  });
                  if (picked) setRawDirDraft(picked);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 text-xs text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)] disabled:opacity-50 shrink-0 cursor-pointer"
              >
                <FolderOpen className="size-3" />
                浏览…
              </button>
            )}
          </div>
        </div>

        <div className="space-y-1">
          <label htmlFor={styleNoteInputId} className="block text-micro text-[var(--text-muted)]">
            本期风格口径（style_note）
          </label>
          <div className="flex gap-1.5">
            <input
              id={styleNoteInputId}
              name="style_note"
              type="text"
              value={styleNoteDraft}
              onChange={(e) => setStyleNoteDraft(e.target.value)}
              placeholder="SAFA Brian 电影速度感（全原速 1.0x + 通透 HDR）"
              className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
            />
            <button
              type="button"
              disabled={epMetaBusy}
              onClick={handleSaveEpisodeMeta}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-orange)] disabled:opacity-50 shrink-0 cursor-pointer"
            >
              <Save className="size-3" />
              保存
            </button>
          </div>
        </div>
      </div>

      {/* GoPro 8:7 / 4:3 / FreeFrame Policy Unblock Banner */}
      {freeframeDetected && (
        <div className="rounded-xl border border-(--accent-amber)/45 bg-(--accent-amber)/10 p-3 space-y-2.5 text-xs">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-start gap-2 min-w-0">
              <AlertTriangle className="size-4 text-(--accent-amber-text) shrink-0 mt-0.5" />
              <div className="min-w-0">
                <div className="font-medium text-(--accent-amber-text)">
                  检测到疑似 FreeFrame / 8:7 / 4:3 画幅素材（{freeframeClips.length} 段）
                </div>
                <div className="mt-0.5 text-micro text-[var(--text-secondary)]">
                  若原片为 GoPro 8:7/4:3 或已确认可直接按平面裁切，请选择处理策略继续编排：
                </div>
              </div>
            </div>
            {episode.freeframe_policy && (
              <StatusPill
                status="completed"
                label={episode.freeframe_policy === 'continue_flat' ? '按平面继续' : '跳过 FreeFrame'}
              />
            )}
          </div>
          {freeframeClips.length > 0 && (
            <div className="font-mono text-micro text-[var(--text-muted)] truncate" title={freeframeClips.join(', ')}>
              涉及片段：{freeframeClips.slice(0, 4).join('、')}
              {freeframeClips.length > 4 ? ` 等 ${freeframeClips.length} 段` : ''}
            </div>
          )}
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={ffBusy}
              onClick={() => handleApplyFreeframePolicy('continue_flat')}
              className="rounded-lg bg-(--accent-amber) px-2.5 py-1.5 text-xs font-semibold text-slate-950 hover:brightness-110 disabled:opacity-50 cursor-pointer"
            >
              按标准平面继续编排
            </button>
            <button
              type="button"
              disabled={ffBusy}
              onClick={() => handleApplyFreeframePolicy('skip_freeframe')}
              className="rounded-lg border border-(--accent-amber)/50 bg-[var(--surface-0)] px-2.5 py-1.5 text-xs font-medium text-(--accent-amber-text) hover:bg-(--accent-amber)/15 disabled:opacity-50 cursor-pointer"
            >
              跳过疑似 FreeFrame 片段继续
            </button>
          </div>
        </div>
      )}

      {/* Contact Sheets Gallery */}
      <div>
        <div className="mb-2 flex items-center justify-between text-xs">
          <span className="font-medium">多模态接触表画廊（点击看大图）</span>
          <span className="tabular-nums text-[var(--text-muted)]">{sheets.length} 张</span>
        </div>
        {sheets.length > 0 ? (
          <div className="grid grid-cols-2 gap-2">
            {sheets.map((s, idx) => (
              <button
                key={s.name}
                type="button"
                onClick={() =>
                  onOpenLightbox(
                    sheets.map((x) => ({ url: mediaUrl(x.rel_path), title: x.name, caption: x.rel_path })),
                    idx
                  )
                }
                className="group relative aspect-video overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-black cursor-pointer"
              >
                <img
                  src={mediaUrl(s.rel_path)}
                  alt={s.name}
                  width={320}
                  height={180}
                  loading="lazy"
                  className="size-full object-cover group-hover:scale-105 transition duration-300"
                />
                <span className="absolute bottom-1.5 start-1.5 rounded-lg bg-black/75 px-1.5 py-0.5 text-micro font-mono text-white">
                  {s.name}
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className="rounded-xl border border-dashed border-[var(--border-default)] py-6 text-center text-xs text-[var(--text-muted)]">
            运行「素材体检」后自动生成带时间码的接触表
          </div>
        )}
      </div>

      {/* Raw Clips Compact List + Intelligent Curation Scores (P1-5) */}
      <div>
        <div className="mb-2 flex items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 min-w-0">
            <span className="font-medium">原片技术规格与智能粗筛</span>
            <span className="tabular-nums text-[var(--text-muted)]">{clips.length} 段</span>
          </div>
          <button
            type="button"
            disabled={busy || clips.length === 0}
            onClick={async () => {
              setBusy(true);
              try {
                const r = await api.buildClipCuration(episode.name);
                const c = r.clip_curation;
                onToast(
                  `智能粗筛完成：高光 ${c.highlight_count} · 候选 ${c.candidate_count} · 建议略过 ${c.skip_suggested_count}`,
                  'ok'
                );
                await onRefresh();
              } catch (e: any) {
                onToast(e.message, 'err');
              } finally {
                setBusy(false);
              }
            }}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] px-2 py-0.5 text-micro font-medium text-[var(--text-primary)] hover:bg-(--text-primary)/[0.03] disabled:opacity-40 cursor-pointer shrink-0"
          >
            <Filter className="size-2.5" />
            智能粗筛打分
          </button>
        </div>
        {curation && (
          <div className="mb-2 flex flex-wrap items-center gap-1.5 text-micro tabular-nums">
            <span className="rounded-full border border-(--accent-emerald)/30 bg-(--accent-emerald)/10 px-2 py-0.5 text-(--accent-emerald-text)">
              高光 {curation.highlight_count}
            </span>
            <span className="rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 px-2 py-0.5 text-[var(--text-secondary)]">
              候选 {curation.candidate_count}
            </span>
            <span className="rounded-full border border-(--accent-rose)/30 bg-(--accent-rose)/10 px-2 py-0.5 text-(--accent-rose-text)">
              建议略过 {curation.skip_suggested_count}
            </span>
          </div>
        )}
        <div className="space-y-1.5">
          {clips.map((c: any) => {
            const act =
              perClipMap?.[c.id] ??
              (Array.isArray(perClipRaw)
                ? perClipRaw.find((x: any) => String(x.clip_id) === String(c.id))
                : perClipRaw?.[c.id]);
            const cur =
              curationMap?.[c.id] ??
              curation?.clips?.find((x) => String(x.clip_id) === String(c.id) || x.filename === c.filename);
            const cleanRatio: number | undefined =
              act?.clean_ratio ??
              act?.clean_windows_ratio ??
              (act?.window_count ? act.clean_audio_windows / act.window_count : undefined);
            const isExcluded = excludedSet.has(c.filename) || (c.rel_path && excludedSet.has(c.rel_path));
            const tierLabel =
              cur?.curation_tier === 'highlight'
                ? '高光'
                : cur?.curation_tier === 'skip_suggested'
                ? '略过'
                : '候选';
            return (
              <div
                key={c.rel_path || c.filename}
                className={cn(
                  'rounded-xl border px-3 py-2 text-xs space-y-1 transition',
                  isExcluded
                    ? 'border-(--accent-rose)/35 bg-(--accent-rose)/[0.05] opacity-70'
                    : 'border-[var(--border-subtle)] bg-[var(--surface-1)]'
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div
                      className={cn(
                        'font-mono font-medium truncate',
                        isExcluded ? 'line-through text-[var(--text-muted)]' : 'text-[var(--text-primary)]'
                      )}
                      title={c.rel_path || c.filename}
                    >
                      {c.rel_path && c.rel_path !== c.filename ? c.rel_path : c.filename}
                    </div>
                    <div className="tabular-nums text-micro text-[var(--text-muted)]">
                      {c.width}×{c.height} · {String(c.r_frame_rate || '24').split('/')[0]}fps ·{' '}
                      {Number(c.duration_sec || 0).toFixed(1)}s
                      {isExcluded && <span className="ms-1.5 text-(--accent-rose-text)">· 已手动屏蔽</span>}
                    </div>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    {cur && (
                      <span
                        title={cur.reasons?.join('；')}
                        className={cn(
                          'rounded-full border px-2 py-0.5 text-micro font-medium tabular-nums',
                          cur.curation_tier === 'highlight'
                            ? 'border-(--accent-emerald)/40 bg-(--accent-emerald)/15 text-(--accent-emerald-text)'
                            : cur.curation_tier === 'skip_suggested'
                            ? 'border-(--accent-rose)/40 bg-(--accent-rose)/15 text-(--accent-rose-text)'
                            : 'border-[var(--border-default)] bg-(--text-primary)/[0.03] text-[var(--text-primary)]'
                        )}
                      >
                        {tierLabel} {cur.score}
                      </span>
                    )}
                    <span
                      title={cleanRatio !== undefined ? `原声干净窗口占比 ${Math.round(cleanRatio * 100)}%` : undefined}
                      className={cn(
                        'rounded-full border px-2 py-0.5 text-micro',
                        cleanRatio === undefined
                          ? 'border-(--text-muted)/30 bg-(--text-muted)/10 text-(--text-secondary)'
                          : cleanRatio > 0.5
                          ? 'border-(--accent-emerald)/30 bg-(--accent-emerald)/10 text-(--accent-emerald-text)'
                          : 'border-(--accent-amber)/30 bg-(--accent-amber)/10 text-(--accent-amber-text)'
                      )}
                    >
                      {cleanRatio !== undefined ? (cleanRatio > 0.5 ? '原声干净' : '需抑风噪') : `${c.size_mb}M`}
                    </span>
                    <button
                      type="button"
                      disabled={excludeBusy === c.filename}
                      onClick={() => void toggleExcludeClip(c)}
                      title={isExcluded ? '恢复此片段参与自动分镜编排' : '手动屏蔽废片（自动编排将严格跳过）'}
                      className={cn(
                        'inline-flex items-center gap-0.5 rounded-full border px-1.5 py-0.5 text-micro cursor-pointer transition disabled:opacity-45',
                        isExcluded
                          ? 'border-(--accent-emerald)/40 bg-(--accent-emerald)/12 text-(--accent-emerald-text) hover:bg-(--accent-emerald)/20'
                          : 'border-[var(--border-default)] bg-[var(--surface-0)] text-[var(--text-muted)] hover:border-(--accent-rose)/50 hover:text-(--accent-rose-text)'
                      )}
                    >
                      {isExcluded ? <RotateCcw className="size-2.5" /> : <Ban className="size-2.5" />}
                      {isExcluded ? '恢复' : '屏蔽'}
                    </button>
                  </div>
                </div>
                {cur?.reasons && cur.reasons.length > 0 && (
                  <div className="text-micro text-[var(--text-muted)] truncate" title={cur.reasons.join(' · ')}>
                    {cur.reasons.slice(0, 2).join(' · ')}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Telemetry & 2-Event HUD Sync */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5 space-y-3">
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium">
            <Gauge className="size-3.5 text-[var(--text-secondary)]" />
            .fit / .gpx 遥测与 HUD 双事件点校时
          </span>
          <StatusPill
            status={episode.hud_sync?.verified ? 'completed' : 'idle'}
            label={episode.hud_sync?.verified ? `已校时 (${episode.hud_sync.offset_sec}s)` : '未校时'}
          />
        </div>

        {/* Dedicated Episode HUD Master Switch + External Transparent HUD .mov/.webm */}
        <div className="rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-2.5 space-y-2.5">
          <label className="flex items-center justify-between gap-2 cursor-pointer select-none">
            <div className="min-w-0">
              <div className="text-xs font-medium text-[var(--text-primary)]">启用本期 HUD 仪表盘</div>
              <div className="text-micro text-[var(--text-muted)]">
                开启后渲染阶段将严格在 HDR 调色后叠加同步仪表盘
              </div>
            </div>
            <span className="relative inline-flex items-center shrink-0">
              <input
                type="checkbox"
                {...({ switch: '' } as any)}
                role="switch"
                aria-checked={Boolean(episode.use_hud)}
                disabled={hudSettingBusy}
                checked={Boolean(episode.use_hud)}
                onChange={(e) => handleToggleHud(e.target.checked)}
                className="peer sr-only"
              />
              <span className="h-5 w-9 rounded-full bg-(--text-muted)/70 transition-colors peer-checked:bg-(--accent-orange) peer-disabled:opacity-50 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[var(--accent-orange)] after:content-[''] after:absolute after:top-0.5 after:start-0.5 after:size-4 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-4" />
            </span>
          </label>

          <div className="space-y-1 border-t border-[var(--border-subtle)] pt-2">
            <label className="inline-flex items-center gap-1 text-micro font-medium text-[var(--text-secondary)]">
              <Layers className="size-3 text-[var(--text-secondary)]" />
              <span>外部透明 HUD 叠层路径 (.mov/.webm，如 Cyclemetry/OVRLEY 导出)</span>
            </label>
            <div className="flex gap-1.5">
              <input
                type="text"
                value={customHudMov}
                onChange={(e) => setCustomHudMov(e.target.value)}
                placeholder="/Users/.../cyclemetry_hud_alpha.mov（留空使用内置 HUD）"
                className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 font-mono text-micro text-[var(--text-primary)]"
              />
              {desktopBridge?.pickFile && (
                <button
                  type="button"
                  disabled={hudSettingBusy}
                  onClick={async () => {
                    const picked = await desktopBridge.pickFile({
                      title: '选择外部透明 HUD 视频 (.mov / .webm / .mp4)',
                      defaultPath: customHudMov || undefined,
                      filters: [{ name: '透明 HUD 视频', extensions: ['mov', 'webm', 'mp4'] }],
                    });
                    if (picked) setCustomHudMov(picked);
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 text-xs text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)] disabled:opacity-50 shrink-0 cursor-pointer"
                >
                  <FolderOpen className="size-3" />
                  浏览…
                </button>
              )}
              <button
                type="button"
                disabled={hudSettingBusy}
                onClick={handleSaveCustomHudMov}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:opacity-50 shrink-0 cursor-pointer"
              >
                <Save className="size-3" />
                保存
              </button>
            </div>
          </div>
        </div>

        {episode.velotrace && (
          <div className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs">
            <span className="min-w-0 truncate text-[var(--text-secondary)]">
              VeloTrace 活动：<span className="text-[var(--text-primary)]">{episode.velotrace.name}</span>
              {episode.velotrace.start_time ? ` · ${episode.velotrace.start_time.slice(0, 10)}` : ''}
            </span>
            <span className="flex shrink-0 items-center gap-2">
              {episode.velotrace.web_url && (
                <a
                  href={episode.velotrace.web_url}
                  target="_blank"
                  rel="noopener"
                  className="inline-flex items-center gap-1 text-(--accent-orange-text) hover:underline"
                >
                  在 VeloTrace 中查看
                  <ExternalLink className="size-3" />
                </a>
              )}
              {vtStatus?.import_configured && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => importFromVelotrace(episode.velotrace!.activity_id)}
                  className="text-[var(--text-muted)] hover:text-[var(--text-primary)] disabled:opacity-50 cursor-pointer"
                >
                  重新导入
                </button>
              )}
            </span>
          </div>
        )}

        {vtStatus?.import_configured && (
          <div className="space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 p-2">
            <div className="flex items-center justify-between gap-2 text-micro">
              <span className="text-[var(--text-secondary)]">从 VeloTrace 选择最近骑行活动</span>
              <button
                type="button"
                disabled={vtRecentLoading}
                onClick={() => void loadVtActivities()}
                className="inline-flex items-center gap-1 text-(--accent-orange-text) hover:underline disabled:opacity-50 cursor-pointer"
              >
                <RefreshCw className={cn('size-2.5', vtRecentLoading && 'animate-spin')} />
                刷新列表
              </button>
            </div>
            <div className="flex gap-1.5">
              <select
                aria-label="从 VeloTrace 选择最近骑行活动"
                disabled={vtRecentLoading || vtRecent.length === 0}
                value={vtRecent.some((a) => a.id === vtRef) ? vtRef : ''}
                onChange={(e) => setVtRef(e.target.value)}
                className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 text-micro text-[var(--text-primary)] disabled:opacity-55"
              >
                <option value="">
                  {vtRecentLoading
                    ? '正在读取 VeloTrace 活动列表…'
                    : vtRecent.length > 0
                    ? `选择最近骑行活动（${vtRecent.length} 条）`
                    : vtRecentError
                    ? 'VeloTrace 暂不可达（可下方手工粘贴）'
                    : '暂无活动'}
                </option>
                {vtRecent.map((act) => {
                  const dateStr = act.start_time ? String(act.start_time).slice(0, 10) : '未知日期';
                  const km = (Number(act.distance_m || 0) / 1000).toFixed(1);
                  const elev = act.elevation_gain_m != null ? ` · +${Math.round(act.elevation_gain_m)}m` : '';
                  return (
                    <option key={act.id} value={act.id}>
                      {dateStr} · {act.name}（{km} km{elev}）
                    </option>
                  );
                })}
              </select>
              <button
                type="button"
                disabled={busy || !vtRef.trim()}
                onClick={() => importFromVelotrace(vtRef.trim())}
                className="rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] px-2.5 py-1.5 text-micro font-medium text-[var(--text-primary)] hover:bg-(--text-primary)/[0.03] disabled:opacity-50 shrink-0 cursor-pointer"
              >
                一键导入
              </button>
            </div>
            <div className="flex gap-1.5">
              <input
                type="text"
                value={vtRef}
                onChange={(e) => setVtRef(e.target.value)}
                placeholder="或手工粘贴 VeloTrace 活动 ID / 链接"
                className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 font-mono text-micro text-[var(--text-primary)]"
              />
              {!episode.velotrace && (
                <button
                  type="button"
                  disabled={busy || !vtRef.trim()}
                  onClick={() => importFromVelotrace(vtRef.trim())}
                  className="rounded-lg border border-[var(--border-default)] px-2.5 py-1 text-micro text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)] disabled:opacity-50 shrink-0 cursor-pointer"
                >
                  导入
                </button>
              )}
            </div>
          </div>
        )}

        <div className="flex gap-1.5">
          <input
            type="text"
            value={telePath}
            onChange={(e) => setTelePath(e.target.value)}
            placeholder="留空使用本期已关联的遥测文件"
            className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-primary)]"
          />
          {desktopBridge?.pickFile && (
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const picked = await desktopBridge.pickFile({
                  title: '选择 .fit / .gpx 码表轨迹文件',
                  defaultPath: telePath || undefined,
                  filters: [{ name: '骑行遥测', extensions: ['fit', 'gpx'] }],
                });
                if (picked) setTelePath(picked);
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 text-xs text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)] disabled:opacity-50 shrink-0 cursor-pointer"
            >
              <FolderOpen className="size-3" />
              浏览…
            </button>
          )}
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await api.analyzeTelemetry(episode.name, telePath);
                onToast('遥测解析完成', 'ok');
                await onRefresh();
              } catch (e: any) {
                onToast(e.message, 'err');
              } finally {
                setBusy(false);
              }
            }}
            className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] shrink-0 cursor-pointer"
          >
            解析遥测
          </button>
        </div>

        {teleSummary && teleSummary.total_distance_km !== undefined && (
          <div className="grid grid-cols-3 gap-1.5 text-center">
            {/* Same metric colors as VeloTrace: speed in the info hue, climb in the goal hue. */}
            {[
              ['里程', teleSummary.total_distance_km, 'km', 'text-[var(--text-primary)]'],
              ['极速', teleSummary.max_speed_kmh, 'km/h', 'text-(--data-speed)'],
              ['爬升', teleSummary.total_ascent_m == null ? null : `+${teleSummary.total_ascent_m}`, 'm', 'text-(--accent-emerald-text)'],
            ].map(([k, raw, unit, tone]) => {
              const missing = raw === null || raw === undefined;
              const v = missing ? '—' : raw;
              return (
              <div key={k} className="rounded-lg bg-[var(--surface-0)] border border-[var(--border-subtle)] p-2">
                <div className="text-micro text-[var(--text-muted)]">{k}</div>
                <div className={cn('tabular-nums text-base font-medium', missing ? 'text-[var(--text-muted)]' : tone)}>
                  {v}
                  {!missing && <span className="ms-0.5 text-micro font-normal text-[var(--text-muted)]">{unit}</span>}
                </div>
              </div>
              );
            })}
          </div>
        )}

        <div className="space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
          {/* P0-3 Handlebar Bike-Computer Crop & Auto Offset Assist */}
          <div className="rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-2.5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1 text-xs font-medium text-[var(--text-primary)]">
                <Crosshair className="size-3 text-[var(--text-secondary)]" />
                车把码表放大校时 & 自动预估偏移
              </span>
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    const r = await api.autoEstimateHudSync(episode.name);
                    const est = r.hud_sync_assist;
                    setPreviewTs(Date.now());
                    onToast(
                      `码表辅助校时完成：预估 ${est.suggested_offset_sec >= 0 ? '+' : ''}${est.suggested_offset_sec}s（${est.confidence} 置信）`,
                      'ok'
                    );
                    await onRefresh();
                  } catch (e: any) {
                    onToast(e.message, 'err');
                  } finally {
                    setBusy(false);
                  }
                }}
                className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-2 py-0.5 text-micro font-medium text-[var(--text-primary)] disabled:opacity-40 cursor-pointer shrink-0"
              >
                抽取码表特写并预估
              </button>
            </div>
            {syncAssist ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2 text-micro">
                  <span className="text-[var(--text-secondary)] tabular-nums">
                    建议偏移{' '}
                    <strong className="text-[var(--text-primary)]">
                      {syncAssist.suggested_offset_sec >= 0 ? '+' : ''}
                      {syncAssist.suggested_offset_sec}s
                    </strong>{' '}
                    · 置信度{' '}
                    <span
                      className={cn(
                        'font-medium',
                        syncAssist.confidence === 'high'
                          ? 'text-(--accent-emerald-text)'
                          : syncAssist.confidence === 'medium'
                          ? 'text-(--accent-amber-text)'
                          : 'text-(--text-secondary)'
                      )}
                    >
                      {syncAssist.confidence === 'high' ? '高' : syncAssist.confidence === 'medium' ? '中' : '低(请看码表)'}
                    </span>
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setOffsetSec(String(syncAssist.suggested_offset_sec));
                      onToast(`已将预估偏移 ${syncAssist.suggested_offset_sec}s 填入校验框`, 'info');
                    }}
                    className="rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 px-2 py-0.5 text-micro font-medium text-[var(--text-secondary)] hover:bg-(--text-primary)/5 cursor-pointer shrink-0"
                  >
                    填入 offset
                  </button>
                </div>
                {syncAssist.clips?.some((c) => c.crop_rel_path) && (
                  <div className="grid grid-cols-2 gap-1.5">
                    {syncAssist.clips
                      .filter((c) => c.crop_rel_path)
                      .map((c, idx, arr) => (
                        <button
                          key={c.clip_id}
                          type="button"
                          onClick={() =>
                            onOpenLightbox(
                              arr.map((x) => ({
                                url: `${mediaUrl(x.crop_rel_path!)}?t=${previewTs}`,
                                title: `${x.clip_filename} @ ${x.video_t_sec}s`,
                                caption: `预估偏移 ${syncAssist.suggested_offset_sec}s · FIT 速度 ${
                                  x.telemetry_at_suggested?.speed_kmh ?? '-'
                                } km/h`,
                              })),
                              idx
                            )
                          }
                          className="group relative overflow-hidden rounded-lg border border-white/10 bg-black text-start cursor-pointer"
                        >
                          <img
                            src={`${mediaUrl(c.crop_rel_path!)}?t=${previewTs}`}
                            alt={`${c.clip_filename} 码表特写`}
                            width={180}
                            height={180}
                            className="w-full aspect-square object-cover group-hover:scale-105 transition duration-200"
                          />
                          <div className="bg-[var(--surface-0)]/95 px-1.5 py-1 text-micro font-mono text-[var(--text-secondary)] truncate">
                            {c.clip_id} · {c.video_t_sec}s · {c.telemetry_at_suggested?.speed_kmh ?? '-'}km/h
                          </div>
                        </button>
                      ))}
                  </div>
                )}
                {syncAssist.clips?.[0]?.offset_table && syncAssist.clips[0].offset_table.length > 0 && (
                  <div className="space-y-1">
                    <div className="text-micro text-[var(--text-muted)]">
                      首镜 ({syncAssist.clips[0].clip_id} @ {syncAssist.clips[0].video_t_sec}s) 候选偏移 .fit 速度对照（点选填入）：
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {syncAssist.clips[0].offset_table.map((row) => (
                        <button
                          key={row.offset_sec}
                          type="button"
                          onClick={() => setOffsetSec(String(row.offset_sec))}
                          className={cn(
                            'rounded-full border px-1.5 py-0.5 tabular-nums text-micro cursor-pointer transition',
                            Number(offsetSec) === row.offset_sec
                              ? 'border-(--accent-orange) bg-(--accent-orange)/20 text-(--accent-orange-text) font-medium'
                              : 'border-[var(--border-subtle)] bg-[var(--surface-0)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]'
                          )}
                        >
                          {row.offset_sec >= 0 ? `+${row.offset_sec}` : row.offset_sec}s: {row.speed_kmh ?? '-'}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="text-micro text-[var(--text-muted)]">
                自动抽取视频底部车把码表特写并结合运动曲线预估 .fit 时间差，辅助完成下方双事件点红线校验。
              </div>
            )}
          </div>

          {/* Visual Interactive HUD Dual-Point Sync Calibrator */}
          <VisualHudSyncWidget
            episode={episode}
            onMarkEvent={(slotIdx, ev) => {
              setSyncEvents((prev) =>
                prev.map((x, i) =>
                  i === slotIdx
                    ? {
                        ...x,
                        clip_filename: ev.clip_filename,
                        video_t_sec: String(ev.video_t_sec),
                        event_type: ev.event_type || x.event_type,
                      }
                    : x
                )
              );
              if (ev.estimated_offset_sec !== null) {
                setOffsetSec(String(ev.estimated_offset_sec));
                onToast(
                  `已标记事件点 ${slotIdx + 1}：${ev.clip_filename} @ ${ev.video_t_sec}s（估算 offset ${
                    ev.estimated_offset_sec >= 0 ? '+' : ''
                  }${ev.estimated_offset_sec}s）`,
                  'ok'
                );
              } else {
                onToast(`已标记事件点 ${slotIdx + 1}：${ev.clip_filename} @ ${ev.video_t_sec}s`, 'ok');
              }
            }}
            onToast={onToast}
          />

          <div className="flex items-center justify-between text-xs">
            <span className="text-[var(--text-secondary)]">红线：至少 2 个视觉物理事件点核验 offset</span>
            <label className="inline-flex items-center gap-1.5">
              <span className="text-[var(--text-muted)]">offset(s)</span>
              <input
                type="number"
                step="0.1"
                value={offsetSec}
                onChange={(e) => setOffsetSec(e.target.value)}
                className="w-16 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-0.5 tabular-nums text-xs"
              />
            </label>
          </div>
          {syncEvents.map((ev, idx) => (
            <div key={idx} className="grid grid-cols-[1fr_68px_90px] gap-1.5">
              <input
                type="text"
                value={ev.clip_filename}
                onChange={(e) =>
                  setSyncEvents((prev) => prev.map((x, i) => (i === idx ? { ...x, clip_filename: e.target.value } : x)))
                }
                placeholder="源文件名"
                className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 font-mono text-micro"
              />
              <input
                type="number"
                step="0.1"
                value={ev.video_t_sec}
                onChange={(e) =>
                  setSyncEvents((prev) => prev.map((x, i) => (i === idx ? { ...x, video_t_sec: e.target.value } : x)))
                }
                className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-micro"
              />
              <select
                value={ev.event_type}
                onChange={(e) =>
                  setSyncEvents((prev) => prev.map((x, i) => (i === idx ? { ...x, event_type: e.target.value } : x)))
                }
                className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 text-micro"
              >
                <option value="start_moving">起步加速</option>
                <option value="brake_stop">刹停归零</option>
                <option value="corner_decel">急弯减速</option>
              </select>
            </div>
          ))}
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await api.verifyHudSync(
                    episode.name,
                    Number(offsetSec) || 0,
                    syncEvents.map((e) => ({
                      clip_filename: e.clip_filename,
                      video_t_sec: Number(e.video_t_sec) || 0,
                      event_type: e.event_type,
                      label: e.label,
                    }))
                  );
                  onToast('双事件点 HUD 同步核验通过并落盘', 'ok');
                  setPreviewTs(Date.now());
                  await onRefresh();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="flex-1 rounded-lg bg-(--accent-emerald)/90 hover:bg-(--accent-emerald) py-1.5 text-xs font-medium text-slate-950 cursor-pointer"
            >
              执行双点校时核验
            </button>
            <select
              aria-label="选择 HUD 预览皮肤"
              value={hudStyle}
              onChange={(e) => onHudStyleChange(e.target.value)}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 text-xs"
            >
              {hudThemes.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.short_name}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await api.previewHud(episode.name, {
                    telemetry_file: telePath || undefined,
                    sample_t_sec: 16,
                    hud_style: hudStyle,
                    hud_scale: hudScale,
                    hud_opacity: hudOpacity,
                  });
                  setHudPreviewRel(r.preview.rel_path);
                  setPreviewTs(Date.now());
                  const label = hudThemes.find((t) => t.id === hudStyle)?.name || hudStyle;
                  onToast(`已渲染「${label}」实景预览（${hudScale.toFixed(2)}× · ${Math.round(hudOpacity * 100)}%）`, 'ok');
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs font-medium hover:border-[var(--accent-orange)] cursor-pointer shrink-0"
            >
              单套预览
            </button>
          </div>

          {/* Verified Sync Event Check Images Echo */}
          {Array.isArray(episode.hud_sync?.events) &&
            episode.hud_sync.events.some((ev: any) => ev.check_image_rel_path) && (
              <div className="space-y-1.5 rounded-lg border border-(--accent-emerald)/30 bg-(--accent-emerald)/[0.05] p-2">
                <div className="flex items-center justify-between text-micro">
                  <span className="font-medium text-(--accent-emerald-text)">
                    双点校时实测核验图（点击放大查验速度变化）
                  </span>
                  <span className="tabular-nums font-mono text-[var(--text-muted)]">
                    offset {Number(episode.hud_sync.offset_sec ?? 0) >= 0 ? '+' : ''}
                    {episode.hud_sync.offset_sec}s
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  {episode.hud_sync.events
                    .filter((ev: any) => ev.check_image_rel_path)
                    .map((ev: any, idx: number, arr: any[]) => (
                      <button
                        key={ev.check_image_rel_path || idx}
                        type="button"
                        onClick={() =>
                          onOpenLightbox(
                            arr.map((x: any) => ({
                              url: `${mediaUrl(x.check_image_rel_path)}?t=${previewTs}`,
                              title: `核验点 #${x.index} · ${x.label || x.event_type}`,
                              caption: `${x.clip_filename} @ ${x.video_t_sec}s → 遥测 ${x.telemetry_t_sec}s（${x.speed_minus_2s_kmh} → ${x.telemetry_sample?.speed_kmh} → ${x.speed_plus_2s_kmh} km/h）`,
                            })),
                            idx
                          )
                        }
                        className="group overflow-hidden rounded-lg border border-white/10 bg-black text-start cursor-pointer"
                      >
                        <img
                          src={`${mediaUrl(ev.check_image_rel_path)}?t=${previewTs}`}
                          alt={`HUD 校时核验图 #${ev.index}`}
                          width={320}
                          height={180}
                          className="w-full aspect-video object-cover group-hover:scale-105 transition duration-200"
                        />
                        <div className="bg-[var(--surface-0)]/95 px-1.5 py-1 text-micro font-mono text-[var(--text-secondary)] truncate">
                          #{ev.index} {ev.clip_filename}@{ev.video_t_sec}s · {ev.telemetry_sample?.speed_kmh ?? '-'}km/h
                        </div>
                      </button>
                    ))}
                </div>
              </div>
            )}

          {/* HUD Scale & Opacity Sliders (modern-web-guidance: slider) */}
          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/70 p-2.5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-[var(--text-primary)]">HUD 尺寸与透明度微调</span>
              <button
                type="button"
                disabled={hudSettingBusy}
                onClick={async () => {
                  setHudSettingBusy(true);
                  try {
                    await api.updateEpisodeSettings(episode.name, {
                      hud_style: hudStyle,
                      hud_scale: hudScale,
                      hud_opacity: hudOpacity,
                    });
                    onToast(`已保存 HUD 参数：${hudStyle} · ${hudScale.toFixed(2)}× · ${Math.round(hudOpacity * 100)}%`, 'ok');
                    await onRefresh();
                  } catch (e: any) {
                    onToast(e.message, 'err');
                  } finally {
                    setHudSettingBusy(false);
                  }
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-0.5 text-micro font-medium text-[var(--text-primary)] hover:border-[var(--accent-orange)] disabled:opacity-50 cursor-pointer"
              >
                <Save className="size-2.5" />
                保存参数
              </button>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-0.5">
                <div className="flex items-center justify-between text-micro">
                  <label htmlFor={hudScaleId} className="text-[var(--text-secondary)]">
                    字号与轨迹缩放
                  </label>
                  <span className="tabular-nums font-medium text-(--accent-orange-text)">{hudScale.toFixed(2)}×</span>
                </div>
                <input
                  id={hudScaleId}
                  name="hud_scale"
                  type="range"
                  min={0.8}
                  max={1.6}
                  step={0.02}
                  value={hudScale}
                  aria-valuetext={`${hudScale.toFixed(2)} 倍缩放`}
                  onChange={(e) => onHudScaleChange(Number(e.target.value))}
                  style={
                    {
                      '--attr-min': 0.8,
                      '--attr-max': 1.6,
                      '--control-value': hudScale,
                    } as React.CSSProperties
                  }
                  className="studio-slider"
                />
              </div>
              <div className="space-y-0.5">
                <div className="flex items-center justify-between text-micro">
                  <label htmlFor={hudOpacityId} className="text-[var(--text-secondary)]">
                    不透明度
                  </label>
                  <span className="tabular-nums font-medium text-[var(--text-primary)]">{Math.round(hudOpacity * 100)}%</span>
                </div>
                <input
                  id={hudOpacityId}
                  name="hud_opacity"
                  type="range"
                  min={0.3}
                  max={1.0}
                  step={0.05}
                  value={hudOpacity}
                  aria-valuetext={`${Math.round(hudOpacity * 100)}% 不透明度`}
                  onChange={(e) => onHudOpacityChange(Number(e.target.value))}
                  style={
                    {
                      '--attr-min': 0.3,
                      '--attr-max': 1.0,
                      '--control-value': hudOpacity,
                      '--slider-fill-color': 'var(--accent-orange)',
                    } as React.CSSProperties
                  }
                  className="studio-slider"
                />
              </div>
            </div>
          </div>

          {/* 5-Theme HUD Comparison Gallery Trigger & Visual Grid */}
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                const r = await api.previewHudGallery(episode.name, {
                  telemetry_file: telePath || undefined,
                  sample_t_sec: 16,
                  hud_scale: hudScale,
                  hud_opacity: hudOpacity,
                });
                setHudGallery(r.gallery.items || []);
                setPreviewTs(Date.now());
                onToast('已生成 5 套高颜值 HUD 皮肤同屏对比图（点击大图切换对比）', 'ok');
              } catch (e: any) {
                onToast(e.message, 'err');
              } finally {
                setBusy(false);
              }
            }}
            className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-(--text-primary)/[0.03] py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-(--text-primary)/[0.03] cursor-pointer"
          >
            <Sparkles className="size-3.5 text-[var(--text-secondary)]" />
            一键生成 5 套电影/赛事级 HUD 同屏对比画廊
          </button>

          {hudGallery.length > 0 && (
            <div className="grid grid-cols-2 gap-1.5 pt-1">
              {hudGallery.map((g, gIdx) => {
                const active = hudStyle === g.id;
                return (
                  <div
                    key={g.id}
                    className={cn(
                      'group relative overflow-hidden rounded-lg border transition',
                      active
                        ? 'border-[var(--accent-orange)] ring-1 ring-(--accent-orange)/50'
                        : 'border-(--text-primary)/10 hover:border-[var(--border-strong)]'
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        onHudStyleChange(g.id);
                        onOpenLightbox(
                          hudGallery.map((x) => ({
                            url: `${mediaUrl(x.rel_path)}?t=${previewTs}`,
                            title: x.name,
                            caption: x.subtitle,
                          })),
                          gIdx
                        );
                      }}
                      className="block w-full bg-black cursor-pointer text-start"
                    >
                      <img
                        src={`${mediaUrl(g.rel_path)}?t=${previewTs}`}
                        alt={g.name}
                        width={320}
                        height={180}
                        className="w-full aspect-video object-cover group-hover:scale-[1.03] transition duration-200"
                      />
                      <div className="flex items-center justify-between gap-1 bg-[var(--surface-0)]/95 px-2 py-1">
                        <span className="text-micro font-medium text-[var(--text-primary)] truncate">{g.short_name}</span>
                        <span
                          className="size-2 rounded-full shrink-0"
                          style={{ backgroundColor: g.accent_hex }}
                        />
                      </div>
                    </button>
                  </div>
                );
              })}
            </div>
          )}

          {hudPreviewRel && (
            <button
              type="button"
              onClick={() => onOpenLightbox([{ url: `${mediaUrl(hudPreviewRel)}?t=${previewTs}`, title: 'HUD 实景预览' }], 0)}
              className="w-full overflow-hidden rounded-lg border border-white/10 bg-black cursor-pointer"
            >
              <img
                src={`${mediaUrl(hudPreviewRel)}?t=${previewTs}`}
                alt="HUD 预览"
                width={640}
                height={360}
                className="w-full aspect-video object-cover"
              />
            </button>
          )}
        </div>
      </div>

      {/* Voiceover VAD & Multicam FFT Sync Toolbox */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5 space-y-3">
        <div className="text-xs font-medium">多模式专项分析（口播人声 VAD / 团骑多机位同步）</div>

        {/* Voiceover VAD */}
        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/70 p-2.5 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-(--accent-emerald-text)">口播人声活跃段 (VAD)</span>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await api.analyzeVoiceover(episode.name, runWhisper);
                  onToast(
                    `人声检测完成：${r.voiceover.speech_clip_count}/${r.voiceover.clip_count} 段含人声（${r.voiceover.total_speech_sec}s）`,
                    'ok'
                  );
                  await onRefresh();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg bg-(--accent-emerald)/85 hover:bg-(--accent-emerald) px-2.5 py-1 text-micro font-medium text-slate-950 cursor-pointer"
            >
              检测人声段
            </button>
          </div>
          <label className="flex items-center gap-1.5 text-micro text-[var(--text-secondary)] cursor-pointer">
            <input type="checkbox" checked={runWhisper} onChange={(e) => setRunWhisper(e.target.checked)} />
            <span>若 .venv 已安装 faster-whisper，同步转写 SRT 字幕</span>
          </label>
          {episode.voiceover_analysis ? (
            <div className="text-micro text-[var(--text-secondary)] space-y-1">
              <div className="tabular-nums text-[var(--text-primary)]">
                检出 {episode.voiceover_analysis.speech_clip_count}/{episode.voiceover_analysis.clip_count} 段含清晰人声 · 共{' '}
                {episode.voiceover_analysis.total_speech_sec}s
              </div>
              <div className="text-micro text-[var(--text-muted)]">{episode.voiceover_analysis.whisper_hint}</div>
            </div>
          ) : (
            <div className="text-micro text-[var(--text-muted)]">
              零依赖 300–3400Hz 语音频带能量判定，自动过滤低频风噪与静音停顿。
            </div>
          )}
          <SubtitleEditor episode={episode} onRefresh={onRefresh} onToast={onToast} />
        </div>

        {/* Multicam FFT Sync */}
        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/70 p-2.5 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-(--accent-amber-text)">多机位识别 & FFT 声纹互相关</span>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await api.syncMulticam(episode.name);
                  onToast(r.multicam.summary, 'ok');
                  await onRefresh();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="rounded-lg bg-(--accent-amber)/85 hover:bg-(--accent-amber) px-2.5 py-1 text-micro font-medium text-slate-950 cursor-pointer"
            >
              识别并同步机位
            </button>
          </div>
          {episode.multicam_sync ? (
            <div className="space-y-1 text-micro">
              <div className="text-[var(--text-primary)]">{episode.multicam_sync.summary}</div>
              {Array.isArray(episode.multicam_sync.sync_pairs) && episode.multicam_sync.sync_pairs.length > 0 && (
                <div className="space-y-1 pt-1">
                  {episode.multicam_sync.sync_pairs.slice(0, 4).map((p: any, i: number) => (
                    <div key={i} className="flex items-center justify-between gap-2 font-mono text-micro text-[var(--text-secondary)]">
                      <span className="truncate">
                        {p.secondary_angle}: {p.secondary_filename}
                      </span>
                      <span className="tabular-nums text-(--accent-amber-text) shrink-0">
                        Δ{p.offset_sec}s ({p.method === 'manual_override' ? '人工微调' : `conf ${p.confidence}`})
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="text-micro text-[var(--text-muted)]">
              自动分组胸挂主视 / 尾座副机 / 队友跟拍 / 无人机空镜，并计算精确偏移秒数。
            </div>
          )}

          {/* Manual Multicam Role & Offset Override Editor */}
          {clips.length > 0 && (
            <div className="space-y-1.5 border-t border-[var(--border-subtle)] pt-2">
              <div className="flex items-center justify-between gap-2 text-micro">
                <span className="font-medium text-[var(--text-secondary)]">人工微调机位角色与偏移 (s)</span>
                <button
                  type="button"
                  disabled={mcBusy}
                  onClick={async () => {
                    const overrides: Array<{ filename: string; angle?: string; offset_sec?: number }> = [];
                    for (const [filename, cfg] of Object.entries(mcDraft)) {
                      const base = mcBaseline[filename];
                      const nextAng = cfg.angle || 'cam_a';
                      const nextOff = nextAng === 'cam_a' ? 0 : Number(cfg.offset_sec) || 0;
                      const baseAng = base?.angle || 'cam_a';
                      const baseOff = baseAng === 'cam_a' ? 0 : Number(base?.offset_sec) || 0;
                      const angChanged = nextAng !== baseAng;
                      const offChanged = Math.abs(nextOff - baseOff) > 1e-4;
                      if (!base || angChanged || offChanged) {
                        const patch: { filename: string; angle?: string; offset_sec?: number } = { filename };
                        if (!base || angChanged) patch.angle = nextAng;
                        if (offChanged) patch.offset_sec = nextOff;
                        overrides.push(patch);
                      }
                    }
                    if (overrides.length === 0) {
                      onToast('未检测到机位角色或偏移改动', 'info');
                      return;
                    }
                    setMcBusy(true);
                    try {
                      const r = await api.saveMulticamOverrides(episode.name, overrides);
                      onToast(r.multicam?.summary || '多机位角色与偏移已保存', 'ok');
                      await onRefresh();
                    } catch (e: any) {
                      onToast(`保存多机位微调失败：${e.message}`, 'err');
                    } finally {
                      setMcBusy(false);
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-md border border-(--accent-amber)/45 bg-(--accent-amber)/12 px-2 py-0.5 text-micro font-medium text-(--accent-amber-text) hover:bg-(--accent-amber)/20 disabled:opacity-45 cursor-pointer"
                >
                  <Save className="size-2.5" />
                  {mcBusy ? '保存中…' : '保存微调'}
                </button>
              </div>
              <div className="max-h-44 space-y-1 overflow-y-auto studio-scroll pr-0.5">
                {clips.map((c: any) => {
                  const fn = String(c.filename || '');
                  const entry = mcDraft[fn] || { angle: 'cam_a', offset_sec: '0' };
                  return (
                    <div key={fn} className="grid grid-cols-[minmax(0,1fr)_116px_62px] items-center gap-1 text-micro">
                      <span className="font-mono text-[var(--text-secondary)] truncate" title={c.rel_path || fn}>
                        {c.rel_path || fn}
                      </span>
                      <select
                        aria-label={`${fn} 机位角色`}
                        value={entry.angle}
                        onChange={(e) =>
                          setMcDraft((prev) => ({
                            ...prev,
                            [fn]: { ...entry, angle: e.target.value },
                          }))
                        }
                        className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 py-0.5 text-micro"
                      >
                        {MULTICAM_ROLES.map(([val, label]) => (
                          <option key={val} value={val}>
                            {label}
                          </option>
                        ))}
                        {!MULTICAM_ROLES.some(([val]) => val === entry.angle) && (
                          <option value={entry.angle}>{entry.angle}</option>
                        )}
                      </select>
                      <input
                        type="number"
                        step="0.1"
                        aria-label={`${fn} 偏移秒数`}
                        disabled={entry.angle === 'cam_a'}
                        value={entry.angle === 'cam_a' ? '0' : entry.offset_sec}
                        onChange={(e) =>
                          setMcDraft((prev) => ({
                            ...prev,
                            [fn]: { ...entry, offset_sec: e.target.value },
                          }))
                        }
                        title={entry.angle === 'cam_a' ? '主机位作为时间基准 (0s)' : '相对主机位偏移秒数'}
                        className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 py-0.5 tabular-nums text-micro disabled:opacity-45"
                      />
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
