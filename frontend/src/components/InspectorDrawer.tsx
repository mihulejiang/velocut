import React, { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Check,
  ClipboardCopy,
  Download,
  Film,
  Gauge,
  Music,
  Play,
  Plus,
  Save,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import type { BgmTrack, CanvasNodeKey, EpisodeDetail, PresetsBundle, ShotItem, ShotlistDoc } from '../types';
import { api, fmtTime, mediaUrl } from '../api';
import { cn, StatusPill, StudioDialog } from './ui';
import { WaveSurferTrack } from './WaveSurferTrack';

const TRANSITIONS = [
  ['beat_cut', '踩点硬切'],
  ['dissolve_0.25s', '轻叠化 0.25s'],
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

export function InspectorDrawer({
  nodeKey,
  episode,
  bgmTracks,
  presets,
  onClose,
  onRefresh,
  onRunAgent,
  onOpenLightbox,
  onOpenTimeline,
  onToast,
}: {
  nodeKey: CanvasNodeKey | null;
  episode: EpisodeDetail | null;
  bgmTracks: BgmTrack[];
  presets: PresetsBundle | null;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onRunAgent: (agentId: string, options?: Record<string, any>) => void;
  onOpenLightbox: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onOpenTimeline: () => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  // Shotlist local draft
  const [draft, setDraft] = useState<ShotlistDoc | null>(null);
  const [dirty, setDirty] = useState(false);
  const [alignBgm, setAlignBgm] = useState('');
  const [gate1Comment, setGate1Comment] = useState('');
  const [gate2Comment, setGate2Comment] = useState('');

  // Telemetry & HUD sync
  const [telePath, setTelePath] = useState('');
  const [offsetSec, setOffsetSec] = useState('0.0');
  const [syncEvents, setSyncEvents] = useState([
    { clip_filename: '', video_t_sec: '2.0', event_type: 'start_moving', label: '起步加速' },
    { clip_filename: '', video_t_sec: '12.0', event_type: 'brake_stop', label: '刹停归零' },
  ]);
  const [hudPreviewRel, setHudPreviewRel] = useState('');
  const [busy, setBusy] = useState(false);

  // BGM filter & audition
  const [bgmSearch, setBgmSearch] = useState('');
  const [bgmScene, setBgmScene] = useState('all');
  const [auditionFile, setAuditionFile] = useState('');

  // HDR presets editor
  const [activeGradeKey, setActiveGradeKey] = useState('safa_hdr_daylight');
  const [gradeDraft, setGradeDraft] = useState<Record<string, any> | null>(null);
  const [titleEnabled, setTitleEnabled] = useState(false);
  const [titleMain, setTitleMain] = useState('');
  const [titleSub, setTitleSub] = useState('');

  // Cleanup
  const [cleanupPlan, setCleanupPlan] = useState<any>(null);
  const [cleanupSelected, setCleanupSelected] = useState<string[]>([]);
  const [cleanupConfirmOpen, setCleanupConfirmOpen] = useState(false);

  useEffect(() => {
    if (!episode) return;
    if (episode.shotlist) {
      setDraft(structuredClone(episode.shotlist));
      setDirty(false);
      const bound = episode.shotlist.bgm?.file?.split('/').pop() || '';
      if (bound) {
        setAlignBgm(bound);
        if (!auditionFile) setAuditionFile(bound);
      }
    }
    setTelePath(episode.telemetry_file || '');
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
    setTitleMain(episode.name);
  }, [episode?.name, episode?.shotlist_filename, episode?.shotlist?.shots?.length]);

  useEffect(() => {
    if (presets?.color?.presets) {
      const k = presets.color.default_preset || 'safa_hdr_daylight';
      setActiveGradeKey(k);
      setGradeDraft(structuredClone(presets.color.presets[k] || null));
    }
  }, [presets]);

  const scenes = useMemo(() => {
    const m = new Map<string, string>();
    for (const t of bgmTracks) m.set(t.scene_id, t.scene_name.replace(/^场景[一二三四五]：/, ''));
    return Array.from(m.entries());
  }, [bgmTracks]);

  const filteredBgm = useMemo(() => {
    const q = bgmSearch.trim().toLowerCase();
    return bgmTracks.filter((t) => {
      if (bgmScene !== 'all' && t.scene_id !== bgmScene) return false;
      if (!q) return true;
      return `${t.title} ${t.artist} ${t.license} ${t.scene_fit || ''} ${t.style_tag || ''}`.toLowerCase().includes(q);
    });
  }, [bgmTracks, bgmSearch, bgmScene]);

  if (!nodeKey || !episode) return null;

  const titleMeta: Record<CanvasNodeKey, { title: string; sub: string; icon: React.ReactNode }> = {
    input_media: { title: '原始素材 & 遥测输入', sub: '只读原片、接触表看片与 .fit/.gpx 校时', icon: <Film className="size-4 text-sky-400" /> },
    media_inspector: { title: '01 素材与遥测体检', sub: 'MediaTelemetryInspector · 风噪与双点校时', icon: <Activity className="size-4 text-sky-400" /> },
    visual_director: { title: '02 视觉编导与分镜单', sub: 'VisualDirector · 全原速 1.0x 节奏编排', icon: <Sliders className="size-4 text-orange-400" /> },
    gate_1_shotlist: { title: '闸门 1 · 分镜人工审批', sub: '批准后方可进入批量渲染', icon: <ShieldCheck className="size-4 text-amber-400" /> },
    music_architect: { title: '03 音乐曲库与节拍对齐', sub: 'MusicBeatArchitect · WaveSurfer 实听与检拍', icon: <Music className="size-4 text-violet-400" /> },
    render_engineer: { title: '04 HDR 调色 / HUD / 渲染', sub: 'RenderHudEngineer · 固化通透 HDR（零假 ND）', icon: <Sparkles className="size-4 text-amber-400" /> },
    qa_publisher: { title: '05 QA 质检 · 闸门 2 · 发布', sub: 'QualityAssuranceReviewer · CC-BY 发布包与清理', icon: <ShieldCheck className="size-4 text-emerald-400" /> },
  };

  const hdr = titleMeta[nodeKey];
  const clips = episode.media_inventory?.clips || [];
  const sheets = episode.contact_sheets || [];
  const exports = episode.exports || [];
  const latestExport = exports[exports.length - 1];

  // Derived shotlist metrics
  const shots = draft?.shots || [];
  const totalShotDur = shots.reduce((s, x) => s + Math.max(0, Number(x.end_sec) - Number(x.start_sec)), 0);
  const hardCutRatio = shots.length
    ? Math.round((shots.filter((s) => !s.transition_in || s.transition_in === 'beat_cut' || s.transition_in.startsWith('fade_in')).length / shots.length) * 100)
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
  };

  const addShot = () => {
    const base: ShotlistDoc = draft ? structuredClone(draft) : { episode_name: episode.name, target_fps: 24, shots: [] };
    const n = base.shots.length + 1;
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

  const teleSummary = episode.telemetry_summary?.summary || episode.telemetry_summary;

  return (
    <>
      <aside
        aria-label={hdr.title}
        className="glass-panel fixed top-14 right-3 bottom-3 z-30 flex w-[min(470px,calc(100vw-24px))] flex-col rounded-2xl overflow-hidden"
      >
        {/* Drawer Header */}
        <div className="flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-4 py-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="inline-flex size-8 items-center justify-center rounded-xl bg-white/[0.05] border border-[var(--border-subtle)] shrink-0">
              {hdr.icon}
            </span>
            <div className="min-w-0">
              <h2 className="text-[13px] font-semibold text-[var(--text-primary)] truncate">{hdr.title}</h2>
              <p className="text-[11px] text-[var(--text-secondary)] truncate">{hdr.sub}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="收起属性抽屉"
            className="inline-flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-white/5 hover:text-[var(--text-primary)] transition cursor-pointer shrink-0"
          >
            <X className="size-4" />
          </button>
        </div>

        {/* Drawer Body */}
        <div className="studio-scroll min-h-0 flex-1 overflow-y-auto p-4 space-y-4">
          {/* ============ 1. MEDIA & TELEMETRY HUD ============ */}
          {(nodeKey === 'input_media' || nodeKey === 'media_inspector') && (
            <>
              <div className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3">
                <div className="min-w-0">
                  <div className="text-[10.5px] text-[var(--text-muted)]">只读原片源路径</div>
                  <div className="mt-0.5 font-mono text-[11px] text-[var(--text-primary)] truncate" title={episode.raw_dir}>
                    {episode.raw_dir || '未设置'}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => onRunAgent('media_inspector')}
                  className="inline-flex items-center gap-1 rounded-lg bg-sky-500/90 hover:bg-sky-500 px-2.5 py-1.5 text-[11px] font-semibold text-white shrink-0 cursor-pointer"
                >
                  <Play className="size-3 fill-current" />
                  重新体检
                </button>
              </div>

              {/* Contact Sheets Gallery */}
              <div>
                <div className="mb-2 flex items-center justify-between text-xs">
                  <span className="font-semibold">多模态接触表画廊（点击看大图）</span>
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
                        <span className="absolute bottom-1.5 start-1.5 rounded-md bg-black/75 px-1.5 py-0.5 text-[10px] font-mono text-white">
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

              {/* Raw Clips Compact List */}
              <div>
                <div className="mb-2 flex items-center justify-between text-xs">
                  <span className="font-semibold">原片技术规格与风噪</span>
                  <span className="tabular-nums text-[var(--text-muted)]">{clips.length} 段</span>
                </div>
                <div className="space-y-1.5">
                  {clips.map((c: any) => {
                    const act = episode.activity_summary?.per_clip?.[c.id];
                    const cleanRatio = act?.clean_windows_ratio ?? act?.clean_ratio;
                    return (
                      <div
                        key={c.filename}
                        className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 py-2 text-[11px]"
                      >
                        <div className="min-w-0">
                          <div className="font-mono font-medium text-[var(--text-primary)] truncate">{c.filename}</div>
                          <div className="tabular-nums text-[10px] text-[var(--text-muted)]">
                            {c.width}×{c.height} · {String(c.r_frame_rate || '24').split('/')[0]}fps · {Number(c.duration_sec || 0).toFixed(1)}s
                          </div>
                        </div>
                        <span
                          className={cn(
                            'rounded-full border px-2 py-0.5 text-[10px] shrink-0',
                            cleanRatio > 0.5
                              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400'
                              : 'border-amber-500/30 bg-amber-500/10 text-amber-300'
                          )}
                        >
                          {cleanRatio !== undefined ? (cleanRatio > 0.5 ? '原声干净' : '需抑风噪') : `${c.size_mb}M`}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Telemetry & 2-Event HUD Sync */}
              <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                    <Gauge className="size-3.5 text-[var(--accent-cyan)]" />
                    .fit / .gpx 遥测与 HUD 双事件点校时
                  </span>
                  <StatusPill
                    status={episode.hud_sync?.verified ? 'completed' : 'idle'}
                    label={episode.hud_sync?.verified ? `已校时 (${episode.hud_sync.offset_sec}s)` : '未校时'}
                  />
                </div>

                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={telePath}
                    onChange={(e) => setTelePath(e.target.value)}
                    placeholder="留空自动使用内置示例 sample_telemetry.gpx"
                    className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 font-mono text-[11px] text-[var(--text-primary)]"
                  />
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
                    className="rounded-lg bg-sky-500/90 hover:bg-sky-500 px-3 py-1.5 text-[11px] font-semibold text-white shrink-0 cursor-pointer"
                  >
                    解析遥测
                  </button>
                </div>

                {teleSummary && teleSummary.total_distance_km !== undefined && (
                  <div className="grid grid-cols-3 gap-1.5 text-center">
                    {[
                      ['里程', `${teleSummary.total_distance_km} km`],
                      ['极速', `${teleSummary.max_speed_kmh} km/h`],
                      ['爬升', `+${teleSummary.total_ascent_m} m`],
                    ].map(([k, v]) => (
                      <div key={k} className="rounded-lg bg-[var(--surface-0)] border border-[var(--border-subtle)] p-2">
                        <div className="text-[10px] text-[var(--text-muted)]">{k}</div>
                        <div className="tabular-nums text-xs font-semibold">{v}</div>
                      </div>
                    ))}
                  </div>
                )}

                <div className="space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-[var(--text-secondary)]">红线：至少 2 个视觉物理事件点核验 offset</span>
                    <label className="inline-flex items-center gap-1.5">
                      <span className="text-[var(--text-muted)]">offset(s)</span>
                      <input
                        type="number"
                        step="0.1"
                        value={offsetSec}
                        onChange={(e) => setOffsetSec(e.target.value)}
                        className="w-16 rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-0.5 tabular-nums text-[11px]"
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
                        className="rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 font-mono text-[10.5px]"
                      />
                      <input
                        type="number"
                        step="0.1"
                        value={ev.video_t_sec}
                        onChange={(e) =>
                          setSyncEvents((prev) => prev.map((x, i) => (i === idx ? { ...x, video_t_sec: e.target.value } : x)))
                        }
                        className="rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-[10.5px]"
                      />
                      <select
                        value={ev.event_type}
                        onChange={(e) =>
                          setSyncEvents((prev) => prev.map((x, i) => (i === idx ? { ...x, event_type: e.target.value } : x)))
                        }
                        className="rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 text-[10.5px]"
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
                          await onRefresh();
                        } catch (e: any) {
                          onToast(e.message, 'err');
                        } finally {
                          setBusy(false);
                        }
                      }}
                      className="flex-1 rounded-lg bg-emerald-500/90 hover:bg-emerald-500 py-1.5 text-[11px] font-semibold text-white cursor-pointer"
                    >
                      执行双点校时核验
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={async () => {
                        setBusy(true);
                        try {
                          const r = await api.previewHud(episode.name, { telemetry_file: telePath || undefined, sample_t_sec: 16 });
                          setHudPreviewRel(r.preview.rel_path);
                          onToast('已渲染 SAFA 极简 HUD 实景预览', 'ok');
                        } catch (e: any) {
                          onToast(e.message, 'err');
                        } finally {
                          setBusy(false);
                        }
                      }}
                      className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-3 py-1.5 text-[11px] font-medium hover:border-[var(--accent-orange)] cursor-pointer"
                    >
                      预览 HUD
                    </button>
                  </div>
                  {hudPreviewRel && (
                    <button
                      type="button"
                      onClick={() => onOpenLightbox([{ url: `${mediaUrl(hudPreviewRel)}?t=${Date.now()}`, title: 'SAFA 极简 HUD 实景预览' }], 0)}
                      className="w-full overflow-hidden rounded-lg border border-white/10 bg-black cursor-pointer"
                    >
                      <img
                        src={`${mediaUrl(hudPreviewRel)}?t=${Date.now()}`}
                        alt="SAFA 极简 HUD 预览"
                        width={640}
                        height={360}
                        className="w-full aspect-video object-cover"
                      />
                    </button>
                  )}
                </div>
              </div>
            </>
          )}

          {/* ============ 2. SHOTLIST & GATE 1 ============ */}
          {(nodeKey === 'visual_director' || nodeKey === 'gate_1_shotlist') && (
            <>
              {/* Metrics Ribbon */}
              <div className="grid grid-cols-3 gap-2">
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
                  <div className="text-[10px] text-[var(--text-muted)]">镜头 / 总时长</div>
                  <div className="tabular-nums text-xs font-semibold">
                    {shots.length} 镜 · {fmtTime(totalShotDur)}
                  </div>
                </div>
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
                  <div className="text-[10px] text-[var(--text-muted)]">硬切占比 (≥85%)</div>
                  <div className={cn('tabular-nums text-xs font-semibold', hardCutRatio >= 85 ? 'text-emerald-400' : 'text-amber-400')}>
                    {hardCutRatio}% {hardCutRatio >= 85 ? '✓' : '偏低'}
                  </div>
                </div>
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
                  <div className="text-[10px] text-[var(--text-muted)]">速度与 ND 红线</div>
                  <div className="text-xs font-semibold text-emerald-400">全 1.0x · 零假ND</div>
                </div>
              </div>

              {/* Action Bar */}
              <div className="flex flex-wrap items-center gap-1.5">
                <select
                  value={alignBgm}
                  onChange={(e) => setAlignBgm(e.target.value)}
                  aria-label="选择强拍对齐 BGM"
                  className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 text-[11.5px]"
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
                      const r = await api.alignShotlistBeats(episode.name, alignBgm || bgmTracks[0]?.filename || '');
                      setDraft(r.shotlist);
                      setDirty(false);
                      onToast(`强拍量化对齐完成（${r.beats?.bpm} BPM）`, 'ok');
                      await onRefresh();
                    } catch (e: any) {
                      onToast(e.message, 'err');
                    } finally {
                      setBusy(false);
                    }
                  }}
                  className="rounded-lg border border-sky-400/35 bg-sky-500/12 px-2.5 py-1.5 text-[11px] font-medium text-sky-300 hover:bg-sky-500/20 cursor-pointer"
                >
                  强拍对齐
                </button>
                <button
                  type="button"
                  onClick={addShot}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 text-[11px] hover:bg-[var(--surface-2)] cursor-pointer"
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
                  className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent-orange)] px-2.5 py-1.5 text-[11px] font-semibold text-white disabled:opacity-35 cursor-pointer"
                >
                  <Save className="size-3" />
                  保存
                </button>
              </div>

              {/* Card-based Shot Editor (replaces cramped 12-col table) */}
              <div className="space-y-2">
                {shots.map((shot, idx) => {
                  const dur = Math.max(0, Number(shot.end_sec) - Number(shot.start_sec));
                  return (
                    <div
                      key={`${shot.shot_id}-${idx}`}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 space-y-2 hover:border-[var(--border-strong)] transition"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="tabular-nums rounded-md bg-orange-500/15 px-1.5 py-0.5 text-[11px] font-bold text-orange-300">
                            {shot.shot_id}
                          </span>
                          <input
                            type="text"
                            value={shot.act || ''}
                            onChange={(e) => updateShot(idx, { act: e.target.value })}
                            aria-label="幕次"
                            className="w-28 rounded bg-transparent text-[11.5px] font-medium text-[var(--text-primary)] focus:bg-[var(--surface-0)] focus:outline-none px-1"
                          />
                          <span className="tabular-nums text-[10.5px] text-[var(--text-muted)]">
                            {dur.toFixed(1)}s · 1.0x
                            {shot.nearest_beat_err_ms != null ? ` · ${shot.nearest_beat_err_ms >= 0 ? '+' : ''}${Number(shot.nearest_beat_err_ms).toFixed(1)}ms` : ''}
                          </span>
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          <button type="button" onClick={() => moveShot(idx, -1)} aria-label="上移" className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer">
                            <ArrowUp className="size-3" />
                          </button>
                          <button type="button" onClick={() => moveShot(idx, 1)} aria-label="下移" className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer">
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
                            }}
                            aria-label="删除镜头"
                            className="p-1 text-[var(--text-muted)] hover:text-rose-400 cursor-pointer"
                          >
                            <Trash2 className="size-3" />
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-[1fr_56px_56px] gap-1.5">
                        <select
                          value={shot.filename}
                          onChange={(e) => updateShot(idx, { filename: e.target.value })}
                          className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 font-mono text-[10.5px] truncate"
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
                          className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 tabular-nums text-[10.5px]"
                        />
                        <input
                          type="number"
                          step="0.1"
                          value={shot.end_sec}
                          onChange={(e) => updateShot(idx, { end_sec: Number(e.target.value) })}
                          aria-label="出点秒"
                          className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-1 tabular-nums text-[10.5px]"
                        />
                      </div>

                      <div className="grid grid-cols-[1fr_1fr_auto] items-center gap-1.5">
                        <select
                          value={shot.transition_in || 'beat_cut'}
                          onChange={(e) => updateShot(idx, { transition_in: e.target.value })}
                          className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-[10.5px]"
                        >
                          {TRANSITIONS.map(([v, l]) => (
                            <option key={v} value={v}>{l}</option>
                          ))}
                        </select>
                        <select
                          value={shot.audio_group || 'wind'}
                          onChange={(e) => updateShot(idx, { audio_group: e.target.value })}
                          className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 text-[10.5px]"
                        >
                          {AUDIO_GROUPS.map(([v, l]) => (
                            <option key={v} value={v}>{l}</option>
                          ))}
                        </select>
                        <label className="inline-flex items-center gap-1 text-[10.5px] text-[var(--text-secondary)] px-1 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={shot.hud_enabled !== false}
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
                        className="w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 px-2 py-1 text-[11px] text-[var(--text-secondary)]"
                      />
                    </div>
                  );
                })}
              </div>

              {/* Gate 1 Approval Box */}
              <div className="rounded-xl border border-amber-500/35 bg-amber-500/[0.06] p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                    <ShieldCheck className="size-4" />
                    闸门 1 · 分镜审批放行
                  </span>
                  <StatusPill status={episode.gates?.gate_1_shotlist?.status || 'pending'} />
                </div>
                <input
                  type="text"
                  value={gate1Comment}
                  onChange={(e) => setGate1Comment(e.target.value)}
                  placeholder="审批备注或修改指令（如：缩短 Act2 时长）"
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
                />
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      if (dirty && draft) await api.saveShotlist(episode.name, draft);
                      await api.updateGate(episode.name, 'gate_1_shotlist', {
                        status: 'approved',
                        comment: gate1Comment || '分镜单已审阅通过',
                      });
                      setDirty(false);
                      onToast('闸门 1 已批准，可进入 Stage 2 渲染预览', 'ok');
                      await onRefresh();
                    }}
                    className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg bg-emerald-500/90 hover:bg-emerald-500 py-1.5 text-xs font-semibold text-white cursor-pointer"
                  >
                    <Check className="size-3.5" />
                    批准分镜单
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await api.updateGate(episode.name, 'gate_1_shotlist', {
                        status: 'revision_requested',
                        comment: gate1Comment || '请调整分镜节奏',
                      });
                      onToast('已退回分镜修改', 'info');
                      await onRefresh();
                    }}
                    className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-300 hover:bg-amber-500/20 cursor-pointer"
                  >
                    退回
                  </button>
                </div>
              </div>
            </>
          )}

          {/* ============ 3. BGM CATALOG & WAVESURFER ============ */}
          {nodeKey === 'music_architect' && (
            <>
              {auditionFile && (
                <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold truncate">{auditionFile.replace(/_/g, ' ').replace('.mp3', '')}</span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={async () => {
                        setBusy(true);
                        try {
                          const r = await api.analyzeBgm({ filename: auditionFile, episode_name: episode.name });
                          onToast(`已分析强拍：${r.beats.bpm} BPM · 强拍 ${r.beats.strong_beat_interval_sec}s`, 'ok');
                          await onRefresh();
                        } catch (e: any) {
                          onToast(e.message, 'err');
                        } finally {
                          setBusy(false);
                        }
                      }}
                      className="rounded-lg bg-[var(--accent-orange)] px-2.5 py-1 text-[11px] font-semibold text-white shrink-0 cursor-pointer"
                    >
                      分析强拍并绑定
                    </button>
                  </div>
                  <WaveSurferTrack audioUrl={mediaUrl(`assets/bgm/${auditionFile}`)} height={52} />
                </div>
              )}

              <search className="space-y-2">
                <div className="relative">
                  <Search className="pointer-events-none absolute start-2.5 top-2 size-3.5 text-[var(--text-muted)]" />
                  <input
                    type="search"
                    value={bgmSearch}
                    onChange={(e) => setBgmSearch(e.target.value)}
                    placeholder="搜索曲名、作者、CC0、日落、下坡…"
                    className="w-full rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] ps-8 pe-3 py-1.5 text-xs"
                  />
                </div>
                <div className="flex flex-wrap gap-1">
                  <button
                    type="button"
                    onClick={() => setBgmScene('all')}
                    className={cn(
                      'rounded-full border px-2.5 py-0.5 text-[10.5px] cursor-pointer transition',
                      bgmScene === 'all'
                        ? 'border-[var(--accent-orange)] bg-orange-500/15 text-orange-300'
                        : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
                    )}
                  >
                    全部 ({bgmTracks.length})
                  </button>
                  {scenes.map(([sid, sname]) => (
                    <button
                      key={sid}
                      type="button"
                      onClick={() => setBgmScene(sid)}
                      className={cn(
                        'rounded-full border px-2.5 py-0.5 text-[10.5px] cursor-pointer transition',
                        bgmScene === sid
                          ? 'border-[var(--accent-orange)] bg-orange-500/15 text-orange-300'
                          : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
                      )}
                    >
                      {sname.split('/')[0]}
                    </button>
                  ))}
                </div>
              </search>

              <div className="space-y-2">
                {filteredBgm.map((t) => {
                  const isBound = episode.beats_summary?.file?.endsWith(t.filename) || episode.shotlist?.bgm?.file?.endsWith(t.filename);
                  const isAud = auditionFile === t.filename;
                  return (
                    <div
                      key={t.filename}
                      className={cn(
                        'rounded-xl border p-3 transition space-y-1.5',
                        isAud
                          ? 'border-[var(--accent-cyan)] bg-sky-500/[0.06]'
                          : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
                      )}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="text-xs font-semibold text-[var(--text-primary)] truncate">{t.title}</span>
                            {isBound && (
                              <span className="rounded-full bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-[1px] text-[9.5px] text-emerald-400">
                                当期绑定
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-[var(--text-secondary)]">
                            {t.artist} · <span className="tabular-nums">{fmtTime(t.duration_sec)}</span> ·{' '}
                            <span className="tabular-nums">{Math.round(t.bitrate_kbps)}k</span> · {t.license}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => setAuditionFile(t.filename)}
                          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 text-[10.5px] font-medium hover:border-[var(--accent-cyan)] shrink-0 cursor-pointer"
                        >
                          <Play className="size-2.5 fill-current" />
                          波形试听
                        </button>
                      </div>
                      {t.scene_fit && <p className="text-[10.5px] text-[var(--text-muted)] line-clamp-2">{t.scene_fit}</p>}
                    </div>
                  );
                })}
              </div>
            </>
          )}

          {/* ============ 4. HDR GRADE & RENDER ============ */}
          {nodeKey === 'render_engineer' && (
            <>
              <div className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/[0.07] p-3 text-[11px] text-rose-200">
                <ShieldAlert className="size-4 text-rose-400 shrink-0 mt-0.5" />
                <div>
                  <strong className="font-semibold">永久红线已锁死：</strong>彻底禁用后期模拟假 ND 运动模糊（tmix/径向模糊）与无缓动阶跃突加速，全片锁定 1.0x 原速 + 先调色后叠 HUD。
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2">
                {Object.entries(presets?.color?.presets || {}).map(([k, p]: [string, any]) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => {
                      setActiveGradeKey(k);
                      setGradeDraft(structuredClone(p));
                    }}
                    className={cn(
                      'rounded-xl border p-2.5 text-start transition cursor-pointer space-y-1',
                      activeGradeKey === k
                        ? 'border-[var(--accent-orange)] bg-orange-500/10'
                        : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
                    )}
                  >
                    <div className="text-[11.5px] font-semibold text-[var(--text-primary)] truncate">{p.label || k}</div>
                    <div className="text-[10px] text-[var(--text-muted)] line-clamp-2">{p.scene_fit}</div>
                  </button>
                ))}
              </div>

              {gradeDraft && (
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-3">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold">HDR 滤镜参数微调</span>
                    <button
                      type="button"
                      onClick={async () => {
                        if (!presets) return;
                        const next = structuredClone(presets.color);
                        next.presets[activeGradeKey] = gradeDraft;
                        await api.savePreset('color', next);
                        onToast(`已固化调色预设：${activeGradeKey}`, 'ok');
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-white/10 hover:bg-white/15 px-2.5 py-1 text-[11px] font-medium cursor-pointer"
                    >
                      <Save className="size-3" />
                      保存预设
                    </button>
                  </div>
                  {[
                    ['vibrance', 'Vibrance 选择性增艳', -0.2, 0.5, 0.01],
                    ['cas_strength', 'CAS 自适应微锐化', 0, 0.6, 0.02],
                    ['eq_contrast', '对比度 Contrast', 0.9, 1.25, 0.01],
                    ['eq_saturation', '饱和度 Saturation', 0.85, 1.3, 0.01],
                  ].map(([field, label, min, max, step]) => (
                    <label key={String(field)} className="block space-y-1 text-[11px]">
                      <div className="flex justify-between">
                        <span className="text-[var(--text-secondary)]">{label}</span>
                        <span className="tabular-nums font-semibold">{Number(gradeDraft[String(field)] ?? 0).toFixed(2)}</span>
                      </div>
                      <input
                        type="range"
                        min={Number(min)}
                        max={Number(max)}
                        step={Number(step)}
                        value={Number(gradeDraft[String(field)] ?? 0)}
                        onChange={(e) => setGradeDraft({ ...gradeDraft, [String(field)]: Number(e.target.value) })}
                        className="w-full"
                      />
                    </label>
                  ))}
                </div>
              )}

              {/* Optional minimal title card */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 space-y-2">
                <label className="flex items-center justify-between text-xs font-medium cursor-pointer">
                  <span>叠加极简电影片头标题（0.6s–3.6s）</span>
                  <input type="checkbox" checked={titleEnabled} onChange={(e) => setTitleEnabled(e.target.checked)} />
                </label>
                {titleEnabled && (
                  <div className="grid grid-cols-2 gap-2">
                    <input
                      type="text"
                      value={titleMain}
                      onChange={(e) => setTitleMain(e.target.value)}
                      placeholder="主标题（如 环湖落日拉练）"
                      className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
                    />
                    <input
                      type="text"
                      value={titleSub}
                      onChange={(e) => setTitleSub(e.target.value)}
                      placeholder="副标题（如 42KM · GO ULTRA）"
                      className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
                    />
                  </div>
                )}
              </div>

              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() =>
                    onRunAgent('render_engineer', {
                      render_mode: 'preview',
                      color_preset: activeGradeKey,
                      title_card: { enabled: titleEnabled, title: titleMain, subtitle: titleSub },
                    })
                  }
                  className="rounded-xl bg-[var(--accent-orange)] py-2.5 text-xs font-semibold text-white hover:brightness-110 cursor-pointer"
                >
                  渲染 720p 预览版 (vN)
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onRunAgent('render_engineer', {
                      render_mode: 'final',
                      color_preset: activeGradeKey,
                      title_card: { enabled: titleEnabled, title: titleMain, subtitle: titleSub },
                    })
                  }
                  className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 py-2.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 cursor-pointer"
                >
                  渲染 2K 终版 (final-vN)
                </button>
              </div>
            </>
          )}

          {/* ============ 5. QA, GATE 2, PUBLISH & CLEANUP ============ */}
          {nodeKey === 'qa_publisher' && (
            <>
              <div className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3">
                <div>
                  <div className="text-xs font-semibold">{latestExport?.filename || '暂无导出'}</div>
                  <div className="text-[11px] text-[var(--text-secondary)]">
                    共 {exports.length} 个历史版本（严格递增永不覆盖）
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onOpenTimeline}
                  className="rounded-lg bg-[var(--accent-orange)] px-3 py-1.5 text-xs font-semibold text-white hover:brightness-110 cursor-pointer"
                >
                  影院播放审片 →
                </button>
              </div>

              {/* Gate 2 */}
              <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold">闸门 2 · 预览验收结论</span>
                  <StatusPill status={episode.gates?.gate_2_preview?.status || 'pending'} />
                </div>
                <input
                  type="text"
                  value={gate2Comment}
                  onChange={(e) => setGate2Comment(e.target.value)}
                  placeholder="填写验收意见或需微调的时间段"
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs"
                />
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      await api.updateGate(episode.name, 'gate_2_preview', {
                        status: 'approved',
                        version: latestExport?.filename || '',
                        comment: gate2Comment || '预览验收通过',
                      });
                      onToast('闸门 2 已通过，已解锁 2K 终版渲染', 'ok');
                      await onRefresh();
                    }}
                    className="flex-1 rounded-lg bg-emerald-500/90 hover:bg-emerald-500 py-1.5 text-xs font-semibold text-white cursor-pointer"
                  >
                    批准预览
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await api.updateGate(episode.name, 'gate_2_preview', {
                        status: 'revision_requested',
                        version: latestExport?.filename || '',
                        comment: gate2Comment || '需继续微调',
                      });
                      onToast('已记录退回迭代意见', 'info');
                      await onRefresh();
                    }}
                    className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-300 cursor-pointer"
                  >
                    退回修改
                  </button>
                </div>
              </div>

              {/* Publish Kit */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold">一键发布套件（CC-BY 署名 + 封面 + FCPXML）</span>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      await api.generatePublishKit(episode.name, { export_filename: latestExport?.filename, include_fcpxml: true });
                      onToast('已生成发布文案、封面帧与 FCPXML 工程', 'ok');
                      await onRefresh();
                    } catch (e: any) {
                      onToast(e.message, 'err');
                    } finally {
                      setBusy(false);
                    }
                  }}
                  className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] py-1.5 text-xs font-medium hover:border-[var(--accent-cyan)] cursor-pointer"
                >
                  <Sparkles className="size-3.5 text-[var(--accent-cyan)]" />
                  生成 / 刷新发布包
                </button>
                {episode.publish_kit?.music_credit?.attribution_text && (
                  <div className="rounded-lg bg-[var(--surface-0)] p-2.5 text-[11px] font-mono text-[var(--text-secondary)]">
                    {episode.publish_kit.music_credit.attribution_text}
                  </div>
                )}
              </div>

              {/* Safe 02_work Cleanup */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold">安全清理 02_work 中间缓存</span>
                  <button
                    type="button"
                    onClick={async () => {
                      const plan = await api.getCleanupPlan(episode.name);
                      setCleanupPlan(plan);
                      setCleanupSelected(plan.items.filter((i) => i.safe).map((i) => i.name));
                    }}
                    className="rounded-lg border border-[var(--border-default)] px-2.5 py-1 text-[11px] hover:bg-white/5 cursor-pointer"
                  >
                    扫描缓存
                  </button>
                </div>
                {cleanupPlan && (
                  <div className="space-y-1.5">
                    <div className="text-[11px] text-[var(--text-secondary)]">
                      可安全释放：<strong className="tabular-nums text-emerald-400">{cleanupPlan.reclaimable_mb} MB</strong>（自动保护 QA 证据目录）
                    </div>
                    {cleanupPlan.items.map((it: any) => (
                      <label
                        key={it.name}
                        className="flex items-center justify-between gap-2 rounded-lg bg-[var(--surface-0)] px-2.5 py-1.5 text-[11px] cursor-pointer"
                      >
                        <span className="flex items-center gap-2 min-w-0">
                          <input
                            type="checkbox"
                            checked={cleanupSelected.includes(it.name)}
                            onChange={(e) =>
                              setCleanupSelected((prev) =>
                                e.target.checked ? [...prev, it.name] : prev.filter((x) => x !== it.name)
                              )
                            }
                          />
                          <span className="font-mono truncate">{it.name}</span>
                          {!it.safe && (
                            <span className="rounded bg-amber-500/15 px-1 text-[9.5px] text-amber-300 shrink-0">建议保留</span>
                          )}
                        </span>
                        <span className="tabular-nums text-[var(--text-muted)] shrink-0">{it.size_mb} MB</span>
                      </label>
                    ))}
                    <button
                      type="button"
                      disabled={cleanupSelected.length === 0}
                      onClick={() => setCleanupConfirmOpen(true)}
                      className="w-full rounded-lg border border-rose-500/40 bg-rose-500/12 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-35 cursor-pointer"
                    >
                      清理已选 {cleanupSelected.length} 项缓存…
                    </button>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </aside>

      {/* Secondary Confirm Dialog for Safe Cleanup */}
      <StudioDialog
        open={cleanupConfirmOpen}
        onClose={() => setCleanupConfirmOpen(false)}
        title="确认清理 02_work 中间缓存"
        subtitle="仅删除勾选的中间切片目录，绝不触碰原片、01_analysis 或 03_export 成片"
      >
        <div className="space-y-4 w-[min(420px,80vw)]">
          <div className="rounded-xl bg-[var(--surface-1)] border border-[var(--border-subtle)] p-3 font-mono text-xs space-y-1">
            {cleanupSelected.map((n) => (
              <div key={n}>• 02_work/{n}</div>
            ))}
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setCleanupConfirmOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              onClick={async () => {
                const res = await api.executeCleanup(episode.name, cleanupSelected);
                setCleanupConfirmOpen(false);
                setCleanupPlan(null);
                onToast(`已安全清理 ${res.deleted.length} 项，释放 ${res.freed_mb} MB`, 'ok');
                await onRefresh();
              }}
              className="rounded-lg bg-rose-500 hover:bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white cursor-pointer"
            >
              确认永久清理
            </button>
          </div>
        </div>
      </StudioDialog>
    </>
  );
}
