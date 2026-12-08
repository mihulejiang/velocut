import React, { useEffect, useId, useRef, useState } from 'react';
import { Clapperboard, Disc3, FolderOpen, Gauge, Layers, Save, ShieldAlert, Smartphone, Zap } from 'lucide-react';
import type { BgmTrack, EpisodeDetail, HudThemeMeta, PresetsBundle } from '../../types';
import { api, mediaUrl } from '../../api';
import { cn, StatusPill } from '../ui';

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
  const [vertUseHud, setVertUseHud] = useState(Boolean(episode.use_hud));
  const [remuxSource, setRemuxSource] = useState('');
  const [remuxBgm, setRemuxBgm] = useState('');
  const [remuxDisableBgm, setRemuxDisableBgm] = useState(false);
  const [remuxBusy, setRemuxBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const prevEpisodeRef = useRef(episode.name);
  const desktopBridge = typeof window !== 'undefined' ? window.velocutDesktop : undefined;
  const gate1Approved = episode.gates?.gate_1_shotlist?.status === 'approved';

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
    if (!map) return;
    const cur = activeGradeKeyRef.current;
    const nextKey = cur && cur in map ? cur : presets.color.default_preset || 'safa_hdr_daylight';
    setActiveGradeKey(nextKey);
    setGradeDraft(structuredClone(map[nextKey] || null));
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

  const buildRenderOptions = (renderMode: 'preview' | 'final') => ({
    render_mode: renderMode,
    color_preset: activeGradeKey,
    use_cache: useCache,
    use_hud: Boolean(episode.use_hud),
    hud_style: hudStyle,
    hud_scale: hudScale,
    hud_opacity: hudOpacity,
    custom_hud_mov: episode.custom_hud_mov || undefined,
    disable_bgm: disableBgm,
    bgm_auto_level: true,
    enable_route_intro: enableRouteIntro,
    route_intro_sec: routeIntroSec,
    enable_summary_outro: summaryPosition !== 'none',
    summary_position: summaryPosition,
    outro_fade_sec: outroFadeSec,
    use_basemap: true,
    burn_subtitles: burnSubtitles,
    title_card: { enabled: titleEnabled, title: titleMain, subtitle: titleSub },
  });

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

      {/* Dedicated HUD Master Switch & External Transparent HUD Overlay (.mov/.webm) */}
      <div className="rounded-xl border border-(--accent-cyan)/30 bg-(--accent-cyan)/[0.06] p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <label className="flex flex-1 items-center justify-between gap-2 cursor-pointer select-none">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <Gauge className="size-3.5 text-[var(--accent-cyan)] shrink-0" />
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
              <span className="h-5 w-9 rounded-full bg-(--text-muted)/70 transition-colors peer-checked:bg-(--accent-emerald) peer-disabled:opacity-50 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[var(--accent-cyan)] after:content-[''] after:absolute after:top-0.5 after:start-0.5 after:size-4 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-4" />
            </span>
          </label>
          <StatusPill
            status={episode.hud_sync?.verified ? 'completed' : 'idle'}
            label={episode.hud_sync?.verified ? '已校时' : '未校时'}
          />
        </div>

        <div className="space-y-1 border-t border-[var(--border-subtle)] pt-2">
          <label className="inline-flex items-center gap-1 text-micro font-medium text-[var(--text-secondary)]">
            <Layers className="size-3 text-(--accent-cyan-text)" />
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
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 text-xs text-[var(--text-secondary)] hover:border-[var(--accent-cyan)] hover:text-[var(--text-primary)] disabled:opacity-50 shrink-0 cursor-pointer"
              >
                <FolderOpen className="size-3" />
                浏览…
              </button>
            )}
            <button
              type="button"
              disabled={hudSettingBusy}
              onClick={handleSaveCustomHudMov}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-cyan)] disabled:opacity-50 shrink-0 cursor-pointer"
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
      <div className="rounded-xl border border-(--accent-cyan)/25 bg-(--accent-cyan)/[0.06] p-3 space-y-1.5">
        <label className="flex items-center justify-between text-xs font-medium cursor-pointer">
          <span className="inline-flex items-center gap-1.5 text-(--accent-cyan-text)">
            <Zap className="size-3.5 text-(--accent-cyan-text)" />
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
            画面包装与音频策略 · <span className="text-(--accent-cyan-text)">{episode.video_mode_meta?.short_name || 'SAFA 高光'}</span>
          </span>
          <div className="flex items-center gap-1.5 shrink-0">
            <select
              aria-label="渲染 HUD 皮肤"
              value={hudStyle}
              onChange={(e) => onHudStyleChange(e.target.value)}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-0.5 text-micro"
            >
              {hudThemes.map((t) => (
                <option key={t.id} value={t.id}>
                  HUD: {t.short_name}
                </option>
              ))}
            </select>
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
              <span className="tabular-nums font-medium text-(--accent-cyan-text)">{Math.round(hudOpacity * 100)}%</span>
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
                  '--slider-fill-color': 'var(--accent-cyan)',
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
                      ? 'border-(--accent-cyan) bg-(--accent-cyan)/15 text-(--accent-cyan-text)'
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
                          ? 'bg-(--accent-cyan)/15 text-(--accent-cyan-text)'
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
                <span className="tabular-nums font-medium text-(--accent-cyan-text)">{outroFadeSec.toFixed(1)}s</span>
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
                    '--slider-fill-color': 'var(--accent-cyan)',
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
          className="rounded-xl bg-[var(--accent-orange)] py-2.5 text-xs font-semibold text-slate-950 hover:brightness-110 cursor-pointer"
        >
          渲染 720p 预览版 (vN)
        </button>
        <button
          type="button"
          onClick={() => {
            if (!gate1Approved) onToast('提示：闸门 1 尚未批准，将按当前分镜尝试渲染', 'info');
            onRunAgent('render_engineer', buildRenderOptions('final'));
          }}
          className="rounded-xl border border-(--accent-emerald)/40 bg-(--accent-emerald)/15 py-2.5 text-xs font-medium text-(--accent-emerald-text) hover:bg-(--accent-emerald)/25 cursor-pointer"
        >
          渲染 2K 终版 (final-vN)
        </button>
      </div>

      {/* P1-4b Lossless Video (-c:v copy) Fast Audio-Only Remux */}
      {episode.exports && episode.exports.length > 0 && (
        <div className="rounded-xl border border-(--accent-cyan)/30 bg-(--accent-cyan)/[0.06] p-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-(--accent-cyan-text)">
              <Disc3 className="size-3.5 text-(--accent-cyan-text)" />
              秒级仅换音轨无损重封装（-c:v copy）
            </span>
            <span className="rounded-full border border-(--accent-cyan)/30 bg-(--accent-cyan)/15 px-2 py-0.5 text-micro text-(--accent-cyan-text)">
              视频流零重编码
            </span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <select
              aria-label="选择源成片版本"
              value={remuxSource}
              onChange={(e) => setRemuxSource(e.target.value)}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 font-mono text-micro truncate"
            >
              {episode.exports.map((ex) => (
                <option key={ex.filename} value={ex.filename}>
                  {ex.filename} ({ex.size_mb}MB)
                </option>
              ))}
            </select>
            <select
              aria-label="选择替换 BGM 曲目"
              disabled={remuxDisableBgm}
              value={remuxBgm}
              onChange={(e) => setRemuxBgm(e.target.value)}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-1.5 text-micro truncate disabled:opacity-45"
            >
              {bgmTracks.map((t) => (
                <option key={t.filename} value={t.filename}>
                  {t.title} — {t.artist}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-center justify-between gap-2">
            <label className="inline-flex items-center gap-1.5 text-micro text-[var(--text-secondary)] cursor-pointer">
              <input
                type="checkbox"
                checked={remuxDisableBgm}
                onChange={(e) => setRemuxDisableBgm(e.target.checked)}
              />
              <span>输出纯破风无 BGM 版</span>
            </label>
            <button
              type="button"
              disabled={remuxBusy || !remuxSource}
              onClick={async () => {
                setRemuxBusy(true);
                try {
                  const r = await api.remuxAudio(episode.name, {
                    source_export: remuxSource,
                    bgm_filename: remuxDisableBgm ? undefined : remuxBgm || undefined,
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
              className="rounded-lg bg-(--accent-cyan)/90 hover:bg-(--accent-cyan) px-3 py-1.5 text-xs font-medium text-slate-950 disabled:opacity-40 cursor-pointer shrink-0"
            >
              {remuxBusy ? '无损重封装中…' : '秒级无损换曲 (vN+1)'}
            </button>
          </div>
        </div>
      )}

      {/* One-Click 9:16 Vertical Highlight Derivative */}
      <div className="rounded-xl border border-(--accent-violet)/30 bg-(--accent-violet)/[0.06] p-3.5 space-y-3">
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-(--accent-violet-text)">
            <Smartphone className="size-3.5 text-(--accent-violet-text)" />
            一键派生 9:16 竖屏高光（抖音 / 小红书 / Reels）
          </span>
          <span className="tabular-nums rounded-full bg-(--accent-violet)/15 border border-(--accent-violet)/30 px-2 py-0.5 text-micro text-(--accent-violet-text)">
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
                  ? 'border-(--accent-violet) bg-(--accent-violet)/15'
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
                    ? 'border-(--accent-violet) bg-(--accent-violet)/20 text-(--accent-violet-text) font-medium'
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
            placeholder="可选顶部标题（默认期次名）"
            className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 text-xs"
          />
        </div>
        <label className="flex items-center justify-between gap-2 rounded-lg border border-(--accent-violet)/25 bg-[var(--surface-0)]/60 px-2.5 py-1.5 text-xs cursor-pointer select-none">
          <span className="font-medium text-(--accent-violet-text)">
            9:16 叠悬浮胶囊 HUD <span className="font-mono text-micro text-(--accent-violet-text)/75">(vertical_pill)</span>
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
            <span className="h-4.5 w-8 rounded-full bg-(--text-muted)/70 transition-colors peer-checked:bg-(--accent-violet) peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-(--accent-violet) after:content-[''] after:absolute after:top-0.5 after:start-0.5 after:size-3.5 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-3.5" />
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
                headline: vertHeadline || undefined,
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
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-(--accent-violet) py-2 text-xs font-medium text-white hover:brightness-110 disabled:opacity-50 cursor-pointer"
        >
          <Smartphone className="size-3.5" />
          派生 9:16 竖屏高光 (vertical-vN.mp4)
        </button>
      </div>

      {/* 高光片段 → VeloTrace 路线影片 */}
      <div className="rounded-xl border border-(--accent-cyan)/30 bg-(--accent-cyan)/[0.05] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-(--accent-cyan-text)">
            <Clapperboard className="size-3.5" />
            高光片段 → VeloTrace 路线影片
          </span>
          <span className="tabular-nums rounded-full bg-(--accent-cyan)/15 border border-(--accent-cyan)/30 px-2 py-0.5 text-micro text-(--accent-cyan-text)">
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
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-(--accent-cyan)/90 py-2 text-xs font-medium text-slate-950 hover:bg-(--accent-cyan) disabled:opacity-50 cursor-pointer"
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
