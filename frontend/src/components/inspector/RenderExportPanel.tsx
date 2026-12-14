import React, { useEffect, useId, useRef, useState } from 'react';
import { Clapperboard, Disc3, FolderOpen, Gauge, Layers, Save, ShieldAlert, SlidersHorizontal, Smartphone, Volume2, Zap } from 'lucide-react';
import type { BgmTrack, EpisodeDetail, HudThemeMeta, PresetsBundle } from '../../types';
import { api, mediaUrl } from '../../api';
import { cn, Select, StatusPill, StudioDialog } from '../ui';
import { SubtitleEditor } from './SubtitleEditor';

function rgbaToHex(rgba: unknown, fallback = '#ff5a1f'): string {
  if (!Array.isArray(rgba) || rgba.length < 3) return fallback;
  const toHex = (n: unknown) => Math.max(0, Math.min(255, Math.round(Number(n) || 0))).toString(16).padStart(2, '0');
  return `#${toHex(rgba[0])}${toHex(rgba[1])}${toHex(rgba[2])}`;
}

function hexToRgba(hex: string, alpha = 245): [number, number, number, number] {
  const cleaned = hex.replace('#', '');
  if (cleaned.length !== 6) return [255, 90, 31, alpha];
  const r = parseInt(cleaned.slice(0, 2), 16);
  const g = parseInt(cleaned.slice(2, 4), 16);
  const b = parseInt(cleaned.slice(4, 6), 16);
  if ([r, g, b].some(Number.isNaN)) return [255, 90, 31, alpha];
  return [r, g, b, alpha];
}

export function RenderExportPanel({
  episode,
  bgmTracks,
  presets,
  hudThemes,
  hudStyle,
  hudScale,
  hudOpacity,
  onHudStyleChange,
  onHudScaleChange,
  onHudOpacityChange,
  onRefresh,
  onRefreshPresets,
  onRunAgent,
  onOpenLightbox,
  onToast,
}: {
  episode: EpisodeDetail;
  bgmTracks: BgmTrack[];
  presets: PresetsBundle | null;
  hudThemes: HudThemeMeta[];
  hudStyle: string;
  hudScale: number;
  hudOpacity: number;
  onHudStyleChange: (style: string) => void;
  onHudScaleChange: (scale: number) => void;
  onHudOpacityChange: (opacity: number) => void;
  onRefresh: () => Promise<void>;
  onRefreshPresets: () => Promise<void>;
  onRunAgent: (agentId: string, options?: Record<string, any>) => void;
  onOpenLightbox: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const routeSecId = useId();
  const outroFadeId = useId();
  const renderHudScaleId = useId();
  const renderHudOpacityId = useId();
  const summaryRadioGroup = useId();

  const [activeGradeKey, setActiveGradeKey] = useState('safa_hdr_daylight');
  const [gradeDraft, setGradeDraft] = useState<Record<string, any> | null>(null);
  const [hudPresetDraft, setHudPresetDraft] = useState<Record<string, any> | null>(null);
  const [audioPresetDraft, setAudioPresetDraft] = useState<Record<string, any> | null>(null);
  const [activeAudioGroup, setActiveAudioGroup] = useState('wind');
  const [useCache, setUseCache] = useState(true);
  const [customHudMov, setCustomHudMov] = useState('');
  const [hudSettingBusy, setHudSettingBusy] = useState(false);

  const [disableBgm, setDisableBgm] = useState(false);
  const [introBusy, setIntroBusy] = useState(false);
  const introSource = episode.intro_source ?? 'route';
  const changeIntroSource = async (val: 'route' | 'velotrace_film') => {
    if (val === introSource) return;
    setIntroBusy(true);
    try {
      await api.updateEpisodeSettings(episode.name, { intro_source: val });
      onToast(val === 'velotrace_film' ? '开场改为 VeloTrace 实况' : '开场改回轨迹动画', 'ok');
      await onRefresh();
    } catch (err: any) {
      onToast(err.message, 'err');
    } finally {
      setIntroBusy(false);
    }
  };
  const filmPosition = episode.film_position ?? 'intro';
  const filmKeepAudio = episode.film_keep_audio ?? false;
  const changeFilmSetting = async (payload: { film_position?: 'intro' | 'outro'; film_keep_audio?: boolean }) => {
    setIntroBusy(true);
    try {
      await api.updateEpisodeSettings(episode.name, payload);
      if (payload.film_position) onToast(payload.film_position === 'outro' ? 'VeloTrace 实况改放片尾' : 'VeloTrace 实况改放开场', 'ok');
      else onToast(payload.film_keep_audio ? 'VeloTrace 实况保留原声，配乐在该段压低' : 'VeloTrace 实况去掉原声', 'ok');
      await onRefresh();
    } catch (err: any) {
      onToast(err.message, 'err');
    } finally {
      setIntroBusy(false);
    }
  };
  const [enableRouteIntro, setEnableRouteIntro] = useState(false);
  const [routeIntroSec, setRouteIntroSec] = useState(6.5);
  const [summaryPosition, setSummaryPosition] = useState<'after_intro' | 'outro' | 'none'>('after_intro');
  const [outroFadeSec, setOutroFadeSec] = useState(2.0);
  const [burnSubtitles, setBurnSubtitles] = useState(false);
  const [routeIntroLocal, setRouteIntroLocal] = useState<{ intro_png_rel?: string; outro_png_rel?: string } | null>(null);
  const [routePreviewTs, setRoutePreviewTs] = useState(() => Date.now());

  const [titleEnabled, setTitleEnabled] = useState(false);
  const [titleMain, setTitleMain] = useState('');
  const [titleSub, setTitleSub] = useState('');

  const [vertLayout, setVertLayout] = useState<'cinema_blur' | 'crop_fill'>('cinema_blur');
  const [vertDur, setVertDur] = useState(25);
  const [vertHeadline, setVertHeadline] = useState('');
  const [vertSubline, setVertSubline] = useState('');
  const [vertUseHud, setVertUseHud] = useState(Boolean(episode.use_hud));
  const [outResolution, setOutResolution] = useState<'auto' | '1080p' | '2k' | '4k'>('auto');
  const [outFps, setOutFps] = useState<'auto' | '24' | '30' | '60'>('auto');
  const [outBitrateTier, setOutBitrateTier] = useState<'auto' | 'standard' | 'high' | 'ultra' | 'custom'>('auto');
  const [customMbps, setCustomMbps] = useState('35');
  const [applySpecToPreview, setApplySpecToPreview] = useState(false);
  const [remuxSource, setRemuxSource] = useState('');
  const [remuxBgm, setRemuxBgm] = useState('');
  const [remuxBgmStart, setRemuxBgmStart] = useState('');
  const [remuxDisableBgm, setRemuxDisableBgm] = useState(false);
  const [remuxBusy, setRemuxBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const prevEpisodeRef = useRef(episode.name);
  const desktopBridge = typeof window !== 'undefined' ? window.velocutDesktop : undefined;
  const gate1Approved = episode.gates?.gate_1_shotlist?.status === 'approved';
  const isVerticalMode = episode.video_mode === 'vertical_sprint';
  // Final renders are long and costly, so they are confirmed with a summary first (DESIGN.md · Components).
  const [finalConfirmOpen, setFinalConfirmOpen] = useState(false);
  const finalLabel = isVerticalMode
    ? '渲染 9:16 竖屏终版 (vertical-vN)'
    : `渲染 ${outResolution === 'auto' ? '2K' : outResolution.toUpperCase()} 终版 (final-vN)`;
  const startFinalRender = () => {
    setFinalConfirmOpen(false);
    if (!gate1Approved) onToast('提示：闸门 1 尚未批准，将按当前分镜尝试渲染', 'info');
    onRunAgent('render_engineer', buildRenderOptions('final'));
  };

  useEffect(() => {
    const mm = episode.video_mode_meta;
    setEnableRouteIntro(
      typeof episode.enable_route_intro === 'boolean'
        ? episode.enable_route_intro
        : Boolean(mm?.enable_route_intro)
    );
    setRouteIntroSec(typeof episode.route_intro_sec === 'number' ? episode.route_intro_sec : 6.5);
    const savedPos = episode.summary_position;
    if (savedPos === 'after_intro' || savedPos === 'outro' || savedPos === 'none') {
      setSummaryPosition(savedPos);
    } else {
      setSummaryPosition(mm?.enable_summary_outro ? 'outro' : 'none');
    }
    setOutroFadeSec(typeof episode.outro_fade_sec === 'number' ? episode.outro_fade_sec : 2.0);
    setBurnSubtitles(
      typeof episode.burn_subtitles === 'boolean'
        ? episode.burn_subtitles
        : episode.video_mode === 'voiceover_guide'
    );
    setDisableBgm(Boolean(episode.disable_bgm));
    const tc = episode.title_card;
    setTitleEnabled(Boolean(tc?.enabled));
    setTitleMain(tc?.title || episode.name);
    setTitleSub(tc?.subtitle || '');
    setRouteIntroLocal(episode.route_intro_preview || null);
  }, [
    episode.name,
    episode.video_mode,
    episode.enable_route_intro,
    episode.route_intro_sec,
    episode.summary_position,
    episode.outro_fade_sec,
    episode.burn_subtitles,
    episode.disable_bgm,
    episode.title_card?.enabled,
    episode.title_card?.title,
    episode.title_card?.subtitle,
  ]);

  useEffect(() => {
    setCustomHudMov(episode.custom_hud_mov || '');
  }, [episode.name, episode.custom_hud_mov]);

  useEffect(() => {
    setVertUseHud(Boolean(episode.use_hud));
  }, [episode.name, episode.use_hud]);

  useEffect(() => {
    if (episode.video_mode_meta?.vertical_layout === 'crop_fill' || episode.video_mode_meta?.vertical_layout === 'cinema_blur') {
      setVertLayout(episode.video_mode_meta.vertical_layout);
    }
    if (episode.video_mode === 'vertical_sprint' && episode.video_mode_meta?.default_duration_sec) {
      setVertDur(episode.video_mode_meta.default_duration_sec);
    }
  }, [episode.name, episode.video_mode, episode.video_mode_meta?.vertical_layout, episode.video_mode_meta?.default_duration_sec]);

  useEffect(() => {
    const startVal = episode.bgm_start_sec ?? episode.shotlist?.bgm?.bgm_start_sec;
    setRemuxBgmStart(startVal !== null && startVal !== undefined ? String(startVal) : '');
  }, [episode.name, episode.bgm_start_sec, episode.shotlist?.bgm?.bgm_start_sec]);

  useEffect(() => {
    const exps = episode.exports || [];
    if (exps.length > 0) {
      const latest = exps[exps.length - 1];
      setRemuxSource((prev) => (exps.some((e) => e.filename === prev) ? prev : latest.filename));
    } else {
      setRemuxSource('');
    }
  }, [episode.name, episode.exports?.length]);

  useEffect(() => {
    const bound = episode.shotlist?.bgm?.file?.split(/[\\/]/).pop() || bgmTracks[0]?.filename || '';
    if (prevEpisodeRef.current !== episode.name) {
      prevEpisodeRef.current = episode.name;
      setRemuxBgm(bound);
    } else if (bound) {
      setRemuxBgm((prev) => prev || bound);
    }
  }, [episode.name, episode.shotlist?.bgm?.file, bgmTracks.length]);

  const activeGradeKeyRef = useRef(activeGradeKey);
  activeGradeKeyRef.current = activeGradeKey;

  useEffect(() => {
    const map = presets?.color?.presets;
    if (map) {
      const cur = activeGradeKeyRef.current;
      const nextKey = cur && cur in map ? cur : presets.color.default_preset || 'safa_hdr_daylight';
      setActiveGradeKey(nextKey);
      setGradeDraft(structuredClone(map[nextKey] || null));
    }
    if (presets?.hud) {
      setHudPresetDraft(structuredClone(presets.hud));
    }
    if (presets?.audio) {
      setAudioPresetDraft(structuredClone(presets.audio));
      const gKeys = Object.keys(presets.audio.groups || {});
      if (gKeys.length > 0 && !(activeAudioGroup in (presets.audio.groups || {}))) {
        setActiveAudioGroup(gKeys[0]);
      }
    }
  }, [presets]);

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

  const handleSaveRenderSettings = async () => {
    setHudSettingBusy(true);
    try {
      await api.updateEpisodeSettings(episode.name, {
        hud_style: hudStyle,
        hud_scale: hudScale,
        hud_opacity: hudOpacity,
        enable_route_intro: enableRouteIntro,
        route_intro_sec: routeIntroSec,
        summary_position: summaryPosition,
        outro_fade_sec: outroFadeSec,
        burn_subtitles: burnSubtitles,
        title_card: { enabled: titleEnabled, title: titleMain, subtitle: titleSub },
        disable_bgm: disableBgm,
      });
      onToast('已保存本期 HUD / 片头标题 / 轨迹开场 / 字幕 / BGM 参数', 'ok');
      await onRefresh();
    } catch (e: any) {
      onToast(e.message, 'err');
    } finally {
      setHudSettingBusy(false);
    }
  };

  const resolveSelectedBitrate = (): string | undefined => {
    if (outBitrateTier === 'auto') return undefined;
    if (outBitrateTier === 'custom') {
      const n = Number(customMbps);
      return Number.isFinite(n) && n >= 1 && n <= 200 ? `${n}M` : undefined;
    }
    return outBitrateTier;
  };

  const buildRenderOptions = (renderMode: 'preview' | 'final') => {
    const useCustomSpec = renderMode === 'final' || applySpecToPreview;
    return {
      render_mode: renderMode,
      color_preset: activeGradeKey,
      use_cache: useCache,
      use_hud: Boolean(episode.use_hud),
      hud_style: hudStyle,
      hud_scale: hudScale,
      hud_opacity: hudOpacity,
      custom_hud_mov: episode.custom_hud_mov || undefined,
      disable_bgm: disableBgm,
      bgm_start_sec: episode.bgm_start_sec ?? undefined,
      bgm_auto_level: true,
      enable_route_intro: enableRouteIntro,
      route_intro_sec: routeIntroSec,
      route_intro_title: titleMain.trim() || episode.name,
      route_intro_subtitle: titleSub.trim() || undefined,
      enable_summary_outro: summaryPosition !== 'none',
      summary_position: summaryPosition,
      outro_fade_sec: outroFadeSec,
      use_basemap: true,
      burn_subtitles: burnSubtitles,
      title_card: { enabled: titleEnabled, title: titleMain, subtitle: titleSub },
      resolution: useCustomSpec && outResolution !== 'auto' ? outResolution : undefined,
      fps: outFps !== 'auto' ? Number(outFps) : undefined,
      bitrate: useCustomSpec ? resolveSelectedBitrate() : undefined,
      ...(isVerticalMode
        ? {
            layout: vertLayout,
            target_duration_sec: vertDur,
            headline: vertHeadline.trim() || undefined,
            subline: vertSubline.trim() || undefined,
          }
        : {}),
    };
  };

  return (
    <>
      <div className="flex items-start gap-2 rounded-xl border border-(--accent-rose)/30 bg-(--accent-rose)/[0.07] p-3 text-xs text-(--accent-rose-text)">
        <ShieldAlert className="size-4 text-(--accent-rose-text) shrink-0 mt-0.5" />
        <div>
          <strong className="font-medium">永久红线已锁死：</strong>
          彻底禁用后期模拟假 ND 运动模糊（tmix/径向模糊）与无缓动阶跃突加速，全片锁定 1.0x 原速 + 先调色后叠 HUD。
        </div>
      </div>

      {/* HDR Color Presets */}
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
                ? 'border-[var(--accent-orange)] bg-(--accent-orange)/10'
                : 'border-[var(--border-subtle)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
            )}
          >
            <div className="text-xs font-medium text-[var(--text-primary)] truncate">{p.label || k}</div>
            <div className="text-micro text-[var(--text-muted)] line-clamp-2">{p.scene_fit}</div>
          </button>
        ))}
      </div>

      {gradeDraft && (
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5 space-y-3">
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium">HDR 滤镜参数微调</span>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                if (!presets) return;
                setBusy(true);
                try {
                  const next = structuredClone(presets.color);
                  next.presets[activeGradeKey] = gradeDraft;
                  await api.savePreset('color', next);
                  await onRefreshPresets();
                  onToast(`已固化调色预设：${activeGradeKey}`, 'ok');
                } catch (e: any) {
                  onToast(`保存调色预设失败：${e.message}`, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="inline-flex items-center gap-1 rounded-lg bg-(--text-primary)/10 hover:bg-(--text-primary)/15 px-2.5 py-1 text-xs font-medium disabled:opacity-50 cursor-pointer"
            >
              <Save className="size-3" />
              保存预设
            </button>
          </div>
          {[
            ['vibrance', '选择性增艳', -0.2, 0.5, 0.01],
            ['cas_strength', '自适应微锐化', 0, 0.6, 0.02],
            ['eq_contrast', '对比度', 0.9, 1.25, 0.01],
            ['eq_saturation', '饱和度', 0.85, 1.3, 0.01],
          ].map(([field, label, min, max, step]) => {
            const val = Number(gradeDraft[String(field)] ?? 0);
            return (
              <label key={String(field)} className="block space-y-0.5 text-xs">
                <div className="flex justify-between">
                  <span className="text-[var(--text-secondary)]">{label}</span>
                  <span className="tabular-nums font-medium">{val.toFixed(2)}</span>
                </div>
                <input
                  type="range"
                  min={Number(min)}
                  max={Number(max)}
                  step={Number(step)}
                  value={val}
                  aria-valuetext={`${label} ${val.toFixed(2)}`}
                  onChange={(e) => setGradeDraft({ ...gradeDraft, [String(field)]: Number(e.target.value) })}
                  style={
                    {
                      '--attr-min': Number(min),
                      '--attr-max': Number(max),
                      '--control-value': val,
                    } as React.CSSProperties
                  }
                  className="studio-slider"
                />
              </label>
            );
          })}
        </div>
      )}

      {/* Collapsible HUD Global Preset Editor (PUT /api/presets/hud) */}
      {hudPresetDraft && (
        <details className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 text-xs">
          <summary className="flex items-center justify-between gap-2 cursor-pointer select-none list-none">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
              <SlidersHorizontal className="size-3.5 text-[var(--text-secondary)]" />
              <span>HUD 全局预设（FTP / 心率 / 体重 / 平滑 / 单位 / 字段 / 强调色）</span>
            </span>
            <span className="text-micro text-[var(--text-muted)]">展开编辑</span>
          </summary>
          <div className="mt-3 space-y-2.5 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">默认 FTP (W)</span>
                <input
                  type="number"
                  min={50}
                  max={600}
                  value={hudPresetDraft.ftp_w ?? 260}
                  onChange={(e) => setHudPresetDraft({ ...hudPresetDraft, ftp_w: Number(e.target.value) })}
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                />
              </label>
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">最大心率 (bpm)</span>
                <input
                  type="number"
                  min={100}
                  max={230}
                  value={hudPresetDraft.max_hr_bpm ?? 190}
                  onChange={(e) => setHudPresetDraft({ ...hudPresetDraft, max_hr_bpm: Number(e.target.value) })}
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                />
              </label>
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">骑手体重 (kg)</span>
                <input
                  type="number"
                  min={30}
                  max={180}
                  step={0.5}
                  value={hudPresetDraft.rider_weight_kg ?? 68}
                  onChange={(e) => setHudPresetDraft({ ...hudPresetDraft, rider_weight_kg: Number(e.target.value) })}
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                />
              </label>
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">平滑窗口 (秒)</span>
                <input
                  type="number"
                  min={0.5}
                  max={10}
                  step={0.5}
                  value={hudPresetDraft.sync_policy?.default_smooth_window_sec ?? 3.0}
                  onChange={(e) =>
                    setHudPresetDraft({
                      ...hudPresetDraft,
                      sync_policy: {
                        ...(hudPresetDraft.sync_policy || {}),
                        default_smooth_window_sec: Number(e.target.value),
                      },
                    })
                  }
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                />
              </label>
            </div>

            <div className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 p-2">
              <div className="flex items-center gap-2">
                <span className="text-micro text-[var(--text-muted)]">单位制</span>
                <div role="radiogroup" aria-label="HUD 单位制" className="inline-flex rounded-md border border-[var(--border-subtle)] p-0.5">
                  {[
                    ['metric', '公制 km/h·m'],
                    ['imperial', '英制 mph·ft'],
                  ].map(([uKey, uLabel]) => {
                    const isMetric = (hudPresetDraft.units?.speed || 'km/h') !== 'mph';
                    const active = (uKey === 'metric') === isMetric;
                    return (
                      <button
                        key={uKey}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        onClick={() =>
                          setHudPresetDraft({
                            ...hudPresetDraft,
                            units:
                              uKey === 'metric'
                                ? { ...(hudPresetDraft.units || {}), speed: 'km/h', altitude: 'm', distance: 'km' }
                                : { ...(hudPresetDraft.units || {}), speed: 'mph', altitude: 'ft', distance: 'mi' },
                          })
                        }
                        className={cn(
                          'rounded px-2 py-0.5 text-micro cursor-pointer transition',
                          active ? 'bg-(--accent-orange)/20 text-(--accent-orange-text) font-medium' : 'text-[var(--text-secondary)]'
                        )}
                      >
                        {uLabel}
                      </button>
                    );
                  })}
                </div>
              </div>
              <label className="inline-flex items-center gap-1.5 text-micro text-[var(--text-secondary)] cursor-pointer">
                <span>强调色</span>
                <input
                  type="color"
                  value={rgbaToHex(hudPresetDraft.layout?.accent_color)}
                  onChange={(e) => {
                    const alpha = Number(hudPresetDraft.layout?.accent_color?.[3] ?? 245);
                    const nextRgba = hexToRgba(e.target.value, alpha);
                    setHudPresetDraft({
                      ...hudPresetDraft,
                      layout: {
                        ...(hudPresetDraft.layout || {}),
                        accent_color: nextRgba,
                        track_done_color: [nextRgba[0], nextRgba[1], nextRgba[2], 235],
                      },
                    });
                  }}
                  className="h-6 w-8 rounded border border-[var(--border-default)] bg-transparent cursor-pointer"
                />
              </label>
            </div>

            <div className="space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 p-2">
              <div className="text-micro text-[var(--text-muted)]">显示字段开关</div>
              <div className="flex flex-wrap gap-x-3 gap-y-1">
                {(
                  [
                    ['speed', '速度'],
                    ['grade', '坡度'],
                    ['elevation', '海拔'],
                    ['distance', '里程'],
                    ['route_map', '轨迹图'],
                  ] as const
                ).map(([fk, fl]) => (
                  <label key={fk} className="inline-flex items-center gap-1 text-micro text-[var(--text-secondary)] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean(hudPresetDraft.fields?.[fk] ?? true)}
                      onChange={(e) =>
                        setHudPresetDraft({
                          ...hudPresetDraft,
                          fields: { ...(hudPresetDraft.fields || {}), [fk]: e.target.checked },
                        })
                      }
                    />
                    <span>{fl}</span>
                  </label>
                ))}
              </div>
              <div className="grid grid-cols-3 gap-1.5 pt-1">
                {(
                  [
                    ['heart_rate', '心率'],
                    ['power', '功率'],
                    ['cadence', '踏频'],
                  ] as const
                ).map(([fk, fl]) => {
                  const curVal = hudPresetDraft.fields?.[fk];
                  const strVal = curVal === true ? 'true' : curVal === false ? 'false' : 'auto';
                  return (
                    <label key={fk} className="space-y-0.5 text-micro">
                      <span className="text-[var(--text-muted)]">{fl}</span>
                      <Select
                        value={strVal}
                        onChange={(e) => {
                          const v = e.target.value === 'true' ? true : e.target.value === 'false' ? false : 'auto';
                          setHudPresetDraft({
                            ...hudPresetDraft,
                            fields: { ...(hudPresetDraft.fields || {}), [fk]: v },
                          });
                        }}
                        className="w-full"
                      >
                        <option value="auto">自动</option>
                        <option value="true">开启</option>
                        <option value="false">关闭</option>
                      </Select>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="flex justify-end">
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await api.savePreset('hud', hudPresetDraft);
                    await onRefreshPresets();
                    onToast('已保存 HUD 全局预设', 'ok');
                  } catch (e: any) {
                    onToast(`保存 HUD 预设失败：${e.message}`, 'err');
                  } finally {
                    setBusy(false);
                  }
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50 cursor-pointer"
              >
                <Save className="size-3" />
                保存 HUD 预设
              </button>
            </div>
          </div>
        </details>
      )}

      {/* Collapsible Audio Mix Preset Editor (PUT /api/presets/audio) */}
      {audioPresetDraft && (
        <details className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 text-xs">
          <summary className="flex items-center justify-between gap-2 cursor-pointer select-none list-none">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
              <Volume2 className="size-3.5 text-(--accent-amber-text)" />
              <span>音频混音预设（目标 LUFS / 分组增益 / 高通 / BGM 闪避）</span>
            </span>
            <span className="text-micro text-[var(--text-muted)]">展开编辑</span>
          </summary>
          <div className="mt-3 space-y-2.5 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="grid grid-cols-3 gap-2">
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">目标 LUFS</span>
                <input
                  type="number"
                  min={-24}
                  max={-8}
                  step={0.5}
                  value={audioPresetDraft.master?.target_lufs ?? -14.0}
                  onChange={(e) =>
                    setAudioPresetDraft({
                      ...audioPresetDraft,
                      master: { ...(audioPresetDraft.master || {}), target_lufs: Number(e.target.value) },
                    })
                  }
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                />
              </label>
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">真峰值 dBTP</span>
                <input
                  type="number"
                  min={-3}
                  max={-0.5}
                  step={0.1}
                  value={audioPresetDraft.master?.target_tp ?? -1.2}
                  onChange={(e) =>
                    setAudioPresetDraft({
                      ...audioPresetDraft,
                      master: { ...(audioPresetDraft.master || {}), target_tp: Number(e.target.value) },
                    })
                  }
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                />
              </label>
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">BGM 基准 dB</span>
                <input
                  type="number"
                  min={-20}
                  max={3}
                  step={0.5}
                  value={audioPresetDraft.master?.bgm_base_db ?? -2.5}
                  onChange={(e) =>
                    setAudioPresetDraft({
                      ...audioPresetDraft,
                      master: { ...(audioPresetDraft.master || {}), bgm_base_db: Number(e.target.value) },
                    })
                  }
                  className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                />
              </label>
            </div>

            {audioPresetDraft.groups && Object.keys(audioPresetDraft.groups).length > 0 && (
              <div className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 p-2">
                <div className="flex flex-wrap gap-1">
                  {Object.entries(audioPresetDraft.groups).map(([gk, gVal]: [string, any]) => (
                    <button
                      key={gk}
                      type="button"
                      onClick={() => setActiveAudioGroup(gk)}
                      className={cn(
                        'rounded-full border px-2 py-0.5 text-micro cursor-pointer transition',
                        activeAudioGroup === gk
                          ? 'border-(--accent-amber) bg-(--accent-amber)/15 text-(--accent-amber-text) font-medium'
                          : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
                      )}
                    >
                      {String(gVal?.label || gk).split('（')[0]}
                    </button>
                  ))}
                </div>
                {audioPresetDraft.groups[activeAudioGroup] && (
                  <div className="grid grid-cols-3 gap-2">
                    <label className="space-y-0.5">
                      <span className="text-micro text-[var(--text-muted)]">原声增益 dB</span>
                      <input
                        type="number"
                        min={-30}
                        max={6}
                        step={0.5}
                        value={audioPresetDraft.groups[activeAudioGroup].ambient_gain_db ?? -12}
                        onChange={(e) =>
                          setAudioPresetDraft({
                            ...audioPresetDraft,
                            groups: {
                              ...audioPresetDraft.groups,
                              [activeAudioGroup]: {
                                ...audioPresetDraft.groups[activeAudioGroup],
                                ambient_gain_db: Number(e.target.value),
                              },
                            },
                          })
                        }
                        className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1 tabular-nums text-xs"
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-micro text-[var(--text-muted)]">高通 Hz</span>
                      <input
                        type="number"
                        min={40}
                        max={600}
                        step={10}
                        value={audioPresetDraft.groups[activeAudioGroup].highpass_hz ?? 200}
                        onChange={(e) =>
                          setAudioPresetDraft({
                            ...audioPresetDraft,
                            groups: {
                              ...audioPresetDraft.groups,
                              [activeAudioGroup]: {
                                ...audioPresetDraft.groups[activeAudioGroup],
                                highpass_hz: Number(e.target.value),
                              },
                            },
                          })
                        }
                        className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1 tabular-nums text-xs"
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-micro text-[var(--text-muted)]">BGM 闪避 dB</span>
                      <input
                        type="number"
                        min={-24}
                        max={0}
                        step={0.5}
                        value={audioPresetDraft.groups[activeAudioGroup].bgm_duck_db ?? 0}
                        onChange={(e) =>
                          setAudioPresetDraft({
                            ...audioPresetDraft,
                            groups: {
                              ...audioPresetDraft.groups,
                              [activeAudioGroup]: {
                                ...audioPresetDraft.groups[activeAudioGroup],
                                bgm_duck_db: Number(e.target.value),
                              },
                            },
                          })
                        }
                        className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1 tabular-nums text-xs"
                      />
                    </label>
                  </div>
                )}
              </div>
            )}

            <div className="flex justify-end">
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await api.savePreset('audio', audioPresetDraft);
                    await onRefreshPresets();
                    onToast('已保存音频混音预设', 'ok');
                  } catch (e: any) {
                    onToast(`保存音频预设失败：${e.message}`, 'err');
                  } finally {
                    setBusy(false);
                  }
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50 cursor-pointer"
              >
                <Save className="size-3" />
                保存音频预设
              </button>
            </div>
          </div>
        </details>
      )}

      {/* Dedicated HUD Master Switch & External Transparent HUD Overlay (.mov/.webm) */}
      <div className="rounded-xl border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <label className="flex flex-1 items-center justify-between gap-2 cursor-pointer select-none">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <Gauge className="size-3.5 text-[var(--text-secondary)] shrink-0" />
              启用本期 HUD 仪表盘
            </span>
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
          <StatusPill
            status={episode.hud_sync?.verified ? 'completed' : 'idle'}
            label={episode.hud_sync?.verified ? '已校时' : '未校时'}
          />
        </div>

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

      {/* Incremental Segment Cache Toggle */}
      <div className="rounded-xl border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-3 space-y-1.5">
        <label className="flex items-center justify-between text-xs font-medium cursor-pointer">
          <span className="inline-flex items-center gap-1.5 text-[var(--text-primary)]">
            <Zap className="size-3.5 text-[var(--text-secondary)]" />
            启用增量分段缓存（未改镜头秒复用）
          </span>
          <input type="checkbox" checked={useCache} onChange={(e) => setUseCache(e.target.checked)} />
        </label>
        {episode.last_render_cache_stats ? (
          <div className="tabular-nums text-micro text-[var(--text-secondary)]">
            上次渲染 {episode.last_render_cache_stats.export_filename}：缓存命中{' '}
            <strong className="text-(--accent-emerald-text)">
              {episode.last_render_cache_stats.hits}/{episode.last_render_cache_stats.total} (
              {episode.last_render_cache_stats.hit_ratio_pct}%)
            </strong>{' '}
            · 总耗时 {episode.last_render_cache_stats.elapsed_sec}s
            {episode.last_render_cache_stats.timeline_hit !== undefined && (
              <>
                {' '}· 时间线{episode.last_render_cache_stats.timeline_hit ? '复用' : '重拼'} / 混音
                {episode.last_render_cache_stats.audio_mix_hit ? '复用' : '重算'} / HUD
                {episode.last_render_cache_stats.hud_overlay_hit ? '复用' : '重绘'}
              </>
            )}
          </div>
        ) : (
          <div className="text-micro text-[var(--text-muted)]">
            微调单个镜头后重渲时仅重新编码改动镜头；只改 HUD 样式时复用已拼好的调色时间线与混音。
          </div>
        )}
      </div>

      {/* Mode-specific Render Options (HUD Scale/Opacity, Route Intro, Summary Position, Outro Fade, No-BGM) */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3 space-y-2.5 text-xs">
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium truncate">
            画面包装与音频策略 · <span className="text-[var(--text-primary)]">{episode.video_mode_meta?.short_name || 'SAFA 高光'}</span>
          </span>
          <div className="flex items-center gap-1.5 shrink-0">
            <Select
              aria-label="渲染 HUD 皮肤"
              value={hudStyle}
              onChange={(e) => onHudStyleChange(e.target.value)}
            >
              {hudThemes.map((t) => (
                <option key={t.id} value={t.id}>
                  HUD: {t.short_name}
                </option>
              ))}
            </Select>
            <button
              type="button"
              disabled={hudSettingBusy}
              onClick={handleSaveRenderSettings}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-0.5 text-micro font-medium hover:border-[var(--accent-orange)] disabled:opacity-50 cursor-pointer"
            >
              <Save className="size-2.5" />
              保存
            </button>
          </div>
        </div>

        {/* HUD Scale & Opacity Controls */}
        <div className="grid grid-cols-2 gap-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 p-2">
          <div className="space-y-0.5">
            <div className="flex items-center justify-between text-micro">
              <label htmlFor={renderHudScaleId} className="text-[var(--text-secondary)]">
                HUD 缩放
              </label>
              <span className="tabular-nums font-medium text-(--accent-orange-text)">{hudScale.toFixed(2)}×</span>
            </div>
            <input
              id={renderHudScaleId}
              name="render_hud_scale"
              type="range"
              min={0.8}
              max={1.6}
              step={0.02}
              value={hudScale}
              aria-valuetext={`${hudScale.toFixed(2)} 倍缩放`}
              onChange={(e) => onHudScaleChange(Number(e.target.value))}
              style={{ '--attr-min': 0.8, '--attr-max': 1.6, '--control-value': hudScale } as React.CSSProperties}
              className="studio-slider"
            />
          </div>
          <div className="space-y-0.5">
            <div className="flex items-center justify-between text-micro">
              <label htmlFor={renderHudOpacityId} className="text-[var(--text-secondary)]">
                HUD 不透明度
              </label>
              <span className="tabular-nums font-medium text-[var(--text-primary)]">{Math.round(hudOpacity * 100)}%</span>
            </div>
            <input
              id={renderHudOpacityId}
              name="render_hud_opacity"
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

        {/* Pure Wind / No-BGM Export Switch */}
        <label className="flex items-center justify-between gap-2 rounded-lg border border-(--accent-amber)/25 bg-(--accent-amber)/[0.06] px-2.5 py-2 text-xs cursor-pointer">
          <div className="min-w-0">
            <div className="font-medium text-(--accent-amber-text)">纯破风无 BGM 版（关闭 BGM 混音）</div>
            <div className="text-micro text-[var(--text-muted)]">
              适合抖音 / 小红书发布页直接套平台正版热门曲库，避免版权静音
            </div>
          </div>
          <input type="checkbox" checked={disableBgm} onChange={(e) => setDisableBgm(e.target.checked)} className="shrink-0" />
        </label>

        {/* Route Intro Toggle & Duration Slider */}
        <div className="space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/50 p-2">
          <div role="radiogroup" aria-label="开场来源" className="grid grid-cols-2 gap-1.5">
            {(
              [
                ['route', '轨迹动画', '内置 2D 底图轨迹生长'],
                ['velotrace_film', 'VeloTrace 实况', episode.velotrace_film ? `${episode.velotrace_film.duration_sec.toFixed(1)}s · 3D 飞越` : '先导入实况 MP4'],
              ] as const
            ).map(([val, label, desc]) => {
              const active = introSource === val;
              const disabled = introBusy || (val === 'velotrace_film' && !episode.velotrace_film);
              return (
                <button
                  key={val}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  disabled={disabled}
                  onClick={() => changeIntroSource(val)}
                  className={cn(
                    'rounded-lg border p-1.5 text-start transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed',
                    active
                      ? 'border-(--accent-orange) bg-(--accent-orange)/15 text-(--accent-orange-text)'
                      : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
                  )}
                >
                  <span className="block text-xs font-medium">{label}</span>
                  <span className="block text-micro text-[var(--text-muted)]">{desc}</span>
                </button>
              );
            })}
          </div>
          <div className="flex items-center justify-between gap-2 text-micro text-[var(--text-muted)]">
            <span className="min-w-0 truncate" title={episode.velotrace_film?.rel_path}>
              {episode.velotrace_film
                ? `已导入 ${episode.velotrace_film.source_name}（${episode.velotrace_film.width}×${episode.velotrace_film.height}）`
                : '在 VeloTrace「骑行实况」导出 MP4 后导入，放在开场或片尾'}
            </span>
            <label className="shrink-0 inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] px-2 py-0.5 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer">
              <Clapperboard className="size-3" />
              {introBusy ? '导入中…' : episode.velotrace_film ? '重新导入' : '导入 VeloTrace 实况'}
              <input
                type="file"
                accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.m4v,.webm"
                className="sr-only"
                disabled={introBusy}
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = '';
                  if (!file) return;
                  setIntroBusy(true);
                  try {
                    await api.uploadVelotraceFilm(episode.name, file);
                    onToast(`已导入 VeloTrace 实况，渲染时放在${filmPosition === 'outro' ? '片尾' : '开场'}`, 'ok');
                    await onRefresh();
                  } catch (err: any) {
                    onToast(err.message, 'err');
                  } finally {
                    setIntroBusy(false);
                  }
                }}
              />
            </label>
          </div>
          {introSource === 'velotrace_film' && (
            <>
              <div className="flex items-center justify-between gap-2 text-xs">
                <div role="radiogroup" aria-label="VeloTrace 实况位置" className="inline-flex rounded-md border border-[var(--border-subtle)] p-0.5">
                  {(
                    [
                      ['intro', '开场'],
                      ['outro', '片尾'],
                    ] as const
                  ).map(([val, label]) => (
                    <button
                      key={val}
                      type="button"
                      role="radio"
                      aria-checked={filmPosition === val}
                      disabled={introBusy}
                      onClick={() => filmPosition !== val && changeFilmSetting({ film_position: val })}
                      className={cn(
                        'rounded px-2 py-0.5 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed',
                        filmPosition === val
                          ? 'bg-(--accent-orange)/15 text-(--accent-orange-text)'
                          : 'text-[var(--text-secondary)]'
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <label className="inline-flex items-center gap-1.5 text-[var(--text-secondary)] cursor-pointer">
                  保留实况原声
                  <input
                    type="checkbox"
                    checked={filmKeepAudio}
                    disabled={introBusy}
                    onChange={(e) => changeFilmSetting({ film_keep_audio: e.target.checked })}
                  />
                </label>
              </div>
              <p className="text-micro text-[var(--text-muted)]">
                实况自带数据仪表：不调色、不叠 HUD；{filmKeepAudio ? '保留原声，配乐在实况段压低' : '原声去掉，配乐照常铺'}；
                {filmPosition === 'outro' ? '接在正片后、片尾账单卡前；' : ''}横屏与竖屏导出都按画幅缩放补边。
              </p>
            </>
          )}
          {introSource === 'route' && (
            <label className="flex items-center justify-between text-xs cursor-pointer">
              <span className="text-[var(--text-secondary)]">满屏深暗底图 GPS 轨迹生长开场动画</span>
              <input type="checkbox" checked={enableRouteIntro} onChange={(e) => setEnableRouteIntro(e.target.checked)} />
            </label>
          )}
          {introSource === 'route' && enableRouteIntro && (
            <div className="space-y-0.5 pt-1">
              <div className="flex items-center justify-between text-micro">
                <label htmlFor={routeSecId} className="text-[var(--text-muted)]">
                  轨迹动画时长
                </label>
                <span className="tabular-nums font-medium text-(--accent-orange-text)">{routeIntroSec.toFixed(1)}s</span>
              </div>
              <input
                id={routeSecId}
                name="route_intro_sec"
                type="range"
                min={3.0}
                max={10.0}
                step={0.5}
                value={routeIntroSec}
                aria-valuetext={`${routeIntroSec.toFixed(1)} 秒`}
                onChange={(e) => setRouteIntroSec(Number(e.target.value))}
                style={{ '--attr-min': 3.0, '--attr-max': 10.0, '--control-value': routeIntroSec } as React.CSSProperties}
                className="studio-slider"
              />
            </div>
          )}
        </div>

        {/* Summary Card Position Radios (modern-web-guidance: forms 2-5 options -> radio buttons) */}
        <fieldset className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/50 p-2 space-y-1.5">
          <legend className="px-1 text-micro font-medium text-[var(--text-secondary)]">骑行数据概览卡位置</legend>
          <div className="grid grid-cols-3 gap-1.5">
            {(
              [
                ['after_intro', '片头紧随轨迹'],
                ['outro', '片尾总结卡'],
                ['none', '不显示'],
              ] as const
            ).map(([val, label]) => {
              const radioId = `${summaryRadioGroup}-${val}`;
              return (
                <label
                  key={val}
                  htmlFor={radioId}
                  className={cn(
                    'flex items-center justify-center gap-1 rounded-lg border px-2 py-1 text-micro cursor-pointer transition',
                    summaryPosition === val
                      ? 'border-[var(--accent-orange)] bg-(--accent-orange)/15 text-(--accent-orange-text) font-medium'
                      : 'border-[var(--border-subtle)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]'
                  )}
                >
                  <input
                    id={radioId}
                    type="radio"
                    name={summaryRadioGroup}
                    value={val}
                    checked={summaryPosition === val}
                    onChange={() => setSummaryPosition(val)}
                    className="size-3"
                  />
                  <span>{label}</span>
                </label>
              );
            })}
          </div>
          {summaryPosition !== 'outro' && (
            <div className="space-y-0.5 pt-1">
              <div className="flex items-center justify-between text-micro">
                <label htmlFor={outroFadeId} className="text-[var(--text-muted)]">
                  片尾画面 / HUD / 音轨同步渐暗时长
                </label>
                <span className="tabular-nums font-medium text-[var(--text-primary)]">{outroFadeSec.toFixed(1)}s</span>
              </div>
              <input
                id={outroFadeId}
                name="outro_fade_sec"
                type="range"
                min={0.6}
                max={4.0}
                step={0.2}
                value={outroFadeSec}
                aria-valuetext={`${outroFadeSec.toFixed(1)} 秒渐暗`}
                onChange={(e) => setOutroFadeSec(Number(e.target.value))}
                style={
                  {
                    '--attr-min': 0.6,
                    '--attr-max': 4.0,
                    '--control-value': outroFadeSec,
                    '--slider-fill-color': 'var(--accent-orange)',
                  } as React.CSSProperties
                }
                className="studio-slider"
              />
            </div>
          )}
        </fieldset>

        <label className="flex items-center justify-between text-xs cursor-pointer">
          <span className="text-[var(--text-secondary)]">
            压制极简电影 SRT 字幕{episode.subtitles_rel_path ? '（已检出字幕）' : '（需 01_analysis/subtitles.srt）'}
          </span>
          <input type="checkbox" checked={burnSubtitles} onChange={(e) => setBurnSubtitles(e.target.checked)} />
        </label>
        <SubtitleEditor episode={episode} onRefresh={onRefresh} onToast={onToast} compact />

        {(enableRouteIntro || summaryPosition !== 'none' || episode.video_mode === 'touring_story') && (
          <div className="space-y-2 border-t border-[var(--border-subtle)] pt-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await api.previewRouteIntro(episode.name, {
                    title: titleMain || episode.name,
                    subtitle: titleSub || undefined,
                    duration_sec: routeIntroSec,
                    summary_position: summaryPosition,
                    use_basemap: true,
                  });
                  setRouteIntroLocal({
                    intro_png_rel: r.intro?.preview_png_rel,
                    outro_png_rel: r.outro?.preview_png_rel,
                  });
                  setRoutePreviewTs(Date.now());
                  onToast(`已生成 ${routeIntroSec.toFixed(1)}s 轨迹开场与数据概览卡预览`, 'ok');
                  await onRefresh();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="w-full rounded-lg border border-(--accent-rose)/35 bg-(--accent-rose)/10 py-1.5 text-xs font-medium text-(--accent-rose-text) hover:bg-(--accent-rose)/20 cursor-pointer"
            >
              生成轨迹开场 / 数据概览卡预览图
            </button>
            {(routeIntroLocal?.intro_png_rel || routeIntroLocal?.outro_png_rel) && (
              <div className="grid grid-cols-2 gap-1.5">
                {routeIntroLocal.intro_png_rel && (
                  <button
                    type="button"
                    onClick={() =>
                      onOpenLightbox(
                        [{ url: `${mediaUrl(routeIntroLocal.intro_png_rel!)}?t=${routePreviewTs}`, title: '动态 GPS 轨迹生长开场预览' }],
                        0
                      )
                    }
                    className="overflow-hidden rounded-lg border border-white/10 bg-black cursor-pointer"
                  >
                    <img
                      src={`${mediaUrl(routeIntroLocal.intro_png_rel)}?t=${routePreviewTs}`}
                      alt="动态轨迹开场"
                      width={320}
                      height={180}
                      className="w-full aspect-video object-cover"
                    />
                  </button>
                )}
                {routeIntroLocal.outro_png_rel && (
                  <button
                    type="button"
                    onClick={() =>
                      onOpenLightbox(
                        [{ url: `${mediaUrl(routeIntroLocal.outro_png_rel!)}?t=${routePreviewTs}`, title: '片尾骑行数据总结账单卡' }],
                        0
                      )
                    }
                    className="overflow-hidden rounded-lg border border-white/10 bg-black cursor-pointer"
                  >
                    <img
                      src={`${mediaUrl(routeIntroLocal.outro_png_rel)}?t=${routePreviewTs}`}
                      alt="片尾总结账单卡"
                      width={320}
                      height={180}
                      className="w-full aspect-video object-cover"
                    />
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Collapsible Output Specification (Resolution / FPS / Bitrate) */}
      {!isVerticalMode && (
        <details className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 text-xs">
          <summary className="flex items-center justify-between gap-2 cursor-pointer select-none list-none">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
              <SlidersHorizontal className="size-3.5 text-(--accent-orange-text)" />
              <span>输出规格（分辨率 / 帧率 / 码率）</span>
            </span>
            <span className="tabular-nums text-micro text-[var(--text-muted)]">
              {outResolution === 'auto' ? '默认 2K/720p' : outResolution.toUpperCase()} ·{' '}
              {outFps === 'auto' ? '原片帧率' : `${outFps}fps`} ·{' '}
              {outBitrateTier === 'auto'
                ? '默认码率'
                : outBitrateTier === 'custom'
                ? `${customMbps}M`
                : outBitrateTier}
            </span>
          </summary>
          <div className="mt-2.5 space-y-2.5 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="grid grid-cols-3 gap-2">
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">分辨率</span>
                <Select
                  aria-label="输出分辨率"
                  value={outResolution}
                  onChange={(e) => setOutResolution(e.target.value as 'auto' | '1080p' | '2k' | '4k')}
                  className="w-full"
                >
                  <option value="auto">默认 (终版2K/预览720p)</option>
                  <option value="1080p">1080p (1920×1080)</option>
                  <option value="2k">2K (2560×1440)</option>
                  <option value="4k">4K (3840×2160)</option>
                </Select>
              </label>
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">帧率 (FPS)</span>
                <Select
                  aria-label="输出帧率"
                  value={outFps}
                  onChange={(e) => setOutFps(e.target.value as 'auto' | '24' | '30' | '60')}
                  className="w-full"
                >
                  <option value="auto">跟随原片/分镜</option>
                  <option value="24">24 fps</option>
                  <option value="30">30 fps</option>
                  <option value="60">60 fps</option>
                </Select>
              </label>
              <label className="space-y-0.5">
                <span className="text-micro text-[var(--text-muted)]">码率档位</span>
                <Select
                  aria-label="输出码率档位"
                  value={outBitrateTier}
                  onChange={(e) =>
                    setOutBitrateTier(e.target.value as 'auto' | 'standard' | 'high' | 'ultra' | 'custom')
                  }
                  className="w-full"
                >
                  <option value="auto">默认 (30M/8M)</option>
                  <option value="standard">标准</option>
                  <option value="high">高码率</option>
                  <option value="ultra">极高</option>
                  <option value="custom">自定义 Mbps</option>
                </Select>
              </label>
            </div>
            {outBitrateTier === 'custom' && (
              <label className="flex items-center justify-between gap-2 text-micro">
                <span className="text-[var(--text-secondary)]">自定义视频目标码率 (1–200 Mbps)</span>
                <div className="flex items-center gap-1">
                  <input
                    type="number"
                    min={1}
                    max={200}
                    step={1}
                    value={customMbps}
                    onChange={(e) => setCustomMbps(e.target.value)}
                    className="w-20 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1 tabular-nums text-xs"
                  />
                  <span className="text-[var(--text-muted)]">Mbps</span>
                </div>
              </label>
            )}
            <label className="flex items-center gap-1.5 text-micro text-[var(--text-secondary)] cursor-pointer">
              <input
                type="checkbox"
                checked={applySpecToPreview}
                onChange={(e) => setApplySpecToPreview(e.target.checked)}
              />
              <span>预览版也应用上方自定义分辨率/码率（默认仅应用于终版，预览保持 720p 秒出）</span>
            </label>
          </div>
        </details>
      )}

      {/* Preview & Final Render Actions */}
      {!gate1Approved && (
        <div className="rounded-xl border border-(--accent-amber)/35 bg-(--accent-amber)/10 px-3 py-2 text-xs text-(--accent-amber-text)">
          闸门 1（分镜单）尚未批准：建议先在「闸门 1」审阅并批准分镜后再渲染，避免返工。
        </div>
      )}
      <div className="grid grid-cols-2 gap-2">
        <button
          type="button"
          onClick={() => {
            if (!gate1Approved) onToast('提示：闸门 1 尚未批准，将按当前分镜尝试渲染', 'info');
            onRunAgent('render_engineer', buildRenderOptions('preview'));
          }}
          className="rounded-xl bg-[var(--accent-orange)] py-2.5 text-xs font-medium text-[var(--on-accent-orange)] hover:brightness-110 cursor-pointer"
        >
          {isVerticalMode ? '渲染 9:16 竖屏预览 (vertical-vN)' : '渲染 720p 预览版 (vN)'}
        </button>
        <button
          type="button"
          onClick={() => setFinalConfirmOpen(true)}
          className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-3)] py-2.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] cursor-pointer"
        >
          {finalLabel}
        </button>
      </div>
      <StudioDialog
        open={finalConfirmOpen}
        onClose={() => setFinalConfirmOpen(false)}
        title="确认渲染终版"
        subtitle="终版是高码率渲染，耗时较长；会另存为新版本，不覆盖已有版本"
      >
        <div className="space-y-4 w-[min(420px,80vw)]">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 text-xs">
            <dt className="text-[var(--text-secondary)]">输出</dt>
            <dd className="text-[var(--text-primary)]">{finalLabel}</dd>
            <dt className="text-[var(--text-secondary)]">闸门 1 分镜单</dt>
            <dd className={gate1Approved ? 'text-(--accent-emerald-text)' : 'text-(--accent-amber-text)'}>
              {gate1Approved ? '已批准' : '未批准，将按当前分镜渲染'}
            </dd>
            <dt className="text-[var(--text-secondary)]">闸门 2 预览片</dt>
            <dd className={episode.gates?.gate_2_preview?.status === 'approved' ? 'text-(--accent-emerald-text)' : 'text-(--accent-amber-text)'}>
              {episode.gates?.gate_2_preview?.status === 'approved' ? '已验收' : '尚未验收'}
            </dd>
            <dt className="text-[var(--text-secondary)]">数据仪表 HUD</dt>
            <dd className="text-[var(--text-primary)]">{episode.use_hud ? '叠加' : '不叠加'}</dd>
          </dl>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              data-dialog-autofocus
              onClick={() => setFinalConfirmOpen(false)}
              className="rounded-lg border border-[var(--border-default)] px-3.5 py-1.5 text-xs cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              onClick={startFinalRender}
              className="rounded-lg bg-[var(--accent-orange)] px-3.5 py-1.5 text-xs font-medium text-[var(--on-accent-orange)] hover:brightness-110 cursor-pointer"
            >
              开始渲染终版
            </button>
          </div>
        </div>
      </StudioDialog>

      {/* P1-4b Lossless Video (-c:v copy) Fast Audio-Only Remux */}
      {episode.exports && episode.exports.length > 0 && (
        <div className="rounded-xl border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <Disc3 className="size-3.5 text-[var(--text-secondary)]" />
              秒级仅换音轨无损重封装（-c:v copy）
            </span>
            <span className="rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 px-2 py-0.5 text-micro text-[var(--text-secondary)]">
              视频流零重编码
            </span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <Select
              aria-label="选择源成片版本"
              value={remuxSource}
              onChange={(e) => setRemuxSource(e.target.value)}
              className="font-mono truncate"
            >
              {episode.exports.map((ex) => (
                <option key={ex.filename} value={ex.filename}>
                  {ex.filename} ({ex.size_mb}MB)
                </option>
              ))}
            </Select>
            <Select
              aria-label="选择替换 BGM 曲目"
              disabled={remuxDisableBgm}
              value={remuxBgm}
              onChange={(e) => setRemuxBgm(e.target.value)}
              className="truncate"
            >
              {bgmTracks.map((t) => (
                <option key={t.filename} value={t.filename}>
                  {t.title} — {t.artist}
                </option>
              ))}
            </Select>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-3">
              <label className="inline-flex items-center gap-1.5 text-micro text-[var(--text-secondary)] cursor-pointer">
                <input
                  type="checkbox"
                  checked={remuxDisableBgm}
                  onChange={(e) => setRemuxDisableBgm(e.target.checked)}
                />
                <span>纯破风无 BGM</span>
              </label>
              {!remuxDisableBgm && (
                <label className="inline-flex items-center gap-1 text-micro text-[var(--text-muted)]">
                  <span>起播(s)</span>
                  <input
                    type="number"
                    min={0}
                    step={0.1}
                    value={remuxBgmStart}
                    onChange={(e) => setRemuxBgmStart(e.target.value)}
                    placeholder="自动"
                    className="w-16 rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-1.5 py-0.5 tabular-nums text-micro text-[var(--text-primary)]"
                  />
                </label>
              )}
            </div>
            <button
              type="button"
              disabled={remuxBusy || !remuxSource}
              onClick={async () => {
                setRemuxBusy(true);
                try {
                  const parsedStart = remuxBgmStart.trim() !== '' ? Math.max(0, Number(remuxBgmStart)) : undefined;
                  const r = await api.remuxAudio(episode.name, {
                    source_export: remuxSource,
                    bgm_filename: remuxDisableBgm ? undefined : remuxBgm || undefined,
                    bgm_start_sec: Number.isFinite(parsedStart) ? parsedStart : undefined,
                    disable_bgm: remuxDisableBgm,
                    bgm_auto_level: true,
                  });
                  onToast(
                    `无损换曲完成：${r.remux.filename}（耗时 ${r.remux.elapsed_sec}s，已自动响度平衡）`,
                    'ok'
                  );
                  await onRefresh();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setRemuxBusy(false);
                }
              }}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-3)] hover:border-[var(--border-strong)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-40 cursor-pointer shrink-0"
            >
              {remuxBusy ? '无损重封装中…' : '秒级无损换曲 (vN+1)'}
            </button>
          </div>
        </div>
      )}

      {/* One-Click 9:16 Vertical Highlight Derivative */}
      <div className="rounded-xl border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-3.5 space-y-3">
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
            <Smartphone className="size-3.5 text-[var(--text-secondary)]" />
            一键派生 9:16 竖屏高光（抖音 / 小红书 / Reels）
          </span>
          <span className="tabular-nums rounded-full bg-(--text-primary)/5 border border-[var(--border-default)] px-2 py-0.5 text-micro text-[var(--text-secondary)]">
            1080×1920
          </span>
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          {[
            ['cinema_blur', '电影宽幅柔焦', '完整保留 16:9 公路视野'],
            ['crop_fill', '满屏中心竖裁', '9:16 无黑边近距冲击'],
          ].map(([id, label, desc]) => (
            <button
              key={id}
              type="button"
              onClick={() => setVertLayout(id as 'cinema_blur' | 'crop_fill')}
              className={cn(
                'rounded-lg border p-2 text-start transition cursor-pointer',
                vertLayout === id
                  ? 'border-(--accent-orange) bg-(--accent-orange)/15'
                  : 'border-[var(--border-subtle)] bg-[var(--surface-0)]/60 hover:border-[var(--border-strong)]'
              )}
            >
              <div className="text-xs font-medium text-[var(--text-primary)]">{label}</div>
              <div className="text-micro text-[var(--text-muted)]">{desc}</div>
            </button>
          ))}
        </div>
        <div className="grid grid-cols-[auto_1fr] items-center gap-2">
          <div className="flex items-center gap-1">
            {[20, 25, 30].map((sec) => (
              <button
                key={sec}
                type="button"
                onClick={() => setVertDur(sec)}
                className={cn(
                  'rounded-lg border px-2 py-1 tabular-nums text-micro cursor-pointer',
                  vertDur === sec
                    ? 'border-(--accent-orange) bg-(--accent-orange)/20 text-(--accent-orange-text) font-medium'
                    : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
                )}
              >
                {sec}s
              </button>
            ))}
          </div>
          <input
            type="text"
            value={vertHeadline}
            onChange={(e) => setVertHeadline(e.target.value)}
            placeholder="可选顶部主标题（默认期次名）"
            className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 text-xs"
          />
        </div>
        <input
          type="text"
          value={vertSubline}
          onChange={(e) => setVertSubline(e.target.value)}
          placeholder="可选副标题（留空使用实测相机或通用骑行高光文案）"
          className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 text-xs"
        />
        <label className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)]/60 px-2.5 py-1.5 text-xs cursor-pointer select-none">
          <span className="font-medium text-[var(--text-primary)]">
            9:16 叠悬浮胶囊 HUD <span className="font-mono text-micro text-[var(--text-secondary)]">(vertical_pill)</span>
          </span>
          <span className="relative inline-flex items-center shrink-0">
            <input
              type="checkbox"
              {...({ switch: '' } as any)}
              role="switch"
              aria-checked={vertUseHud}
              checked={vertUseHud}
              onChange={(e) => setVertUseHud(e.target.checked)}
              className="peer sr-only"
            />
            <span className="h-4.5 w-8 rounded-full bg-(--text-muted)/70 transition-colors peer-checked:bg-(--accent-orange) peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[var(--accent-orange)] after:content-[''] after:absolute after:top-0.5 after:start-0.5 after:size-3.5 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-3.5" />
          </span>
        </label>
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              const res = await api.exportVertical(episode.name, {
                layout: vertLayout,
                target_duration_sec: vertDur,
                headline: vertHeadline.trim() || undefined,
                subline: vertSubline.trim() || undefined,
                color_preset: activeGradeKey,
                use_hud: vertUseHud,
                hud_style: vertUseHud ? 'vertical_pill' : undefined,
              });
              onToast(`9:16 竖屏派生已启动 (${res.run_id})，完成后自动出现在影院时间线`, 'ok');
            } catch (e: any) {
              onToast(e.message, 'err');
            } finally {
              setBusy(false);
            }
          }}
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl border border-[var(--border-default)] bg-[var(--surface-3)] py-2 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:opacity-50 cursor-pointer"
        >
          <Smartphone className="size-3.5" />
          派生 9:16 竖屏高光 (vertical-vN.mp4)
        </button>
      </div>

      {/* 高光片段 → VeloTrace 路线影片 */}
      <div className="rounded-xl border border-[var(--border-default)] bg-(--text-primary)/[0.03] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
            <Clapperboard className="size-3.5" />
            高光片段 → VeloTrace 路线影片
          </span>
          <span className="tabular-nums rounded-full bg-(--text-primary)/5 border border-[var(--border-default)] px-2 py-0.5 text-micro text-[var(--text-secondary)]">
            1920×1080 · 逐镜头
          </span>
        </div>
        <p className="text-micro leading-relaxed text-[var(--text-secondary)]">
          按分镜每个镜头导出一段调色短片（不叠 HUD），写入校正后的真实拍摄时间。在 VeloTrace「骑行实况 → 相机片段」里选中这些文件，会自动落到路线对应位置。
          {episode.hud_sync?.verified
            ? ` 已按核验偏移 ${Number(episode.hud_sync.offset_sec ?? 0) >= 0 ? '+' : ''}${Number(episode.hud_sync.offset_sec ?? 0).toFixed(1)}s 校正时间。`
            : ' 本期还没完成 HUD 双事件点校时，按相机时钟导出，VeloTrace 里可能需要手动调偏移。'}
        </p>
        <button
          type="button"
          disabled={busy || episode.gates?.gate_1_shotlist?.status !== 'approved'}
          title={episode.gates?.gate_1_shotlist?.status !== 'approved' ? '需先通过闸门 1（分镜审批）' : undefined}
          onClick={async () => {
            setBusy(true);
            try {
              const res = await api.exportHighlights(episode.name, { color_preset: activeGradeKey });
              onToast(`高光片段导出已启动 (${res.run_id})`, 'ok');
            } catch (e: any) {
              onToast(e.message, 'err');
            } finally {
              setBusy(false);
            }
          }}
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl border border-[var(--border-default)] bg-[var(--surface-3)] py-2 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:opacity-50 cursor-pointer"
        >
          <Clapperboard className="size-3.5" />
          {episode.gates?.gate_1_shotlist?.status === 'approved' ? '导出高光片段 (highlights-vN)' : '导出高光片段（需先通过闸门 1）'}
        </button>
        {(episode.highlight_exports ?? []).slice(0, 3).map((h) => (
          <div
            key={h.name}
            className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-0)]/60 px-2.5 py-1.5 text-xs"
          >
            <span className="min-w-0 truncate">
              <span className="font-mono text-[var(--text-primary)]">{h.name}</span>
              <span className="text-[var(--text-muted)]">
                {' '}
                · {h.count} 段{h.skipped.length ? ` · 跳过 ${h.skipped.length}` : ''}
                {h.offset_verified ? '' : ' · 未校时'}
              </span>
            </span>
            <button
              type="button"
              title={h.abs_dir}
              onClick={async () => {
                try {
                  await api.revealHighlights(episode.name, h.name);
                } catch (e: any) {
                  onToast(e.message, 'err');
                }
              }}
              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[var(--border-default)] px-2 py-0.5 text-micro text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <FolderOpen className="size-3" />
              打开所在文件夹
            </button>
          </div>
        ))}
      </div>
    </>
  );
}
