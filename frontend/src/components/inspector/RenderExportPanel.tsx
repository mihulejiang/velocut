import React, { useEffect, useState } from 'react';
import { Gauge, Layers, Save, ShieldAlert, Smartphone, Zap } from 'lucide-react';
import type { EpisodeDetail, HudThemeMeta, PresetsBundle } from '../../types';
import { api, mediaUrl } from '../../api';
import { cn, StatusPill } from '../ui';

export function RenderExportPanel({
  episode,
  presets,
  hudThemes,
  hudStyle,
  onHudStyleChange,
  onRefresh,
  onRunAgent,
  onOpenLightbox,
  onToast,
}: {
  episode: EpisodeDetail;
  presets: PresetsBundle | null;
  hudThemes: HudThemeMeta[];
  hudStyle: string;
  onHudStyleChange: (style: string) => void;
  onRefresh: () => Promise<void>;
  onRunAgent: (agentId: string, options?: Record<string, any>) => void;
  onOpenLightbox: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const [activeGradeKey, setActiveGradeKey] = useState('safa_hdr_daylight');
  const [gradeDraft, setGradeDraft] = useState<Record<string, any> | null>(null);
  const [useCache, setUseCache] = useState(true);
  const [customHudMov, setCustomHudMov] = useState('');
  const [hudSettingBusy, setHudSettingBusy] = useState(false);

  const [disableBgm, setDisableBgm] = useState(false);
  const [enableRouteIntro, setEnableRouteIntro] = useState(false);
  const [enableSummaryOutro, setEnableSummaryOutro] = useState(false);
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
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setTitleMain(episode.name);
    const mm = episode.video_mode_meta;
    setEnableRouteIntro(Boolean(mm?.enable_route_intro));
    setEnableSummaryOutro(Boolean(mm?.enable_summary_outro));
    setBurnSubtitles(episode.video_mode === 'voiceover_guide');
    setDisableBgm(false);
    setRouteIntroLocal(episode.route_intro_preview || null);
  }, [episode.name, episode.video_mode]);

  useEffect(() => {
    setCustomHudMov(episode.custom_hud_mov || '');
  }, [episode.name, episode.custom_hud_mov]);

  useEffect(() => {
    setVertUseHud(Boolean(episode.use_hud));
  }, [episode.name, episode.use_hud]);

  useEffect(() => {
    if (presets?.color?.presets) {
      const k = presets.color.default_preset || 'safa_hdr_daylight';
      setActiveGradeKey(k);
      setGradeDraft(structuredClone(presets.color.presets[k] || null));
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

  const buildRenderOptions = (renderMode: 'preview' | 'final') => ({
    render_mode: renderMode,
    color_preset: activeGradeKey,
    use_cache: useCache,
    use_hud: Boolean(episode.use_hud),
    hud_style: hudStyle,
    custom_hud_mov: episode.custom_hud_mov || undefined,
    disable_bgm: disableBgm,
    enable_route_intro: enableRouteIntro,
    enable_summary_outro: enableSummaryOutro,
    burn_subtitles: burnSubtitles,
    title_card: { enabled: titleEnabled, title: titleMain, subtitle: titleSub },
  });

  return (
    <>
      <div className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/[0.07] p-3 text-[11px] text-rose-200">
        <ShieldAlert className="size-4 text-rose-400 shrink-0 mt-0.5" />
        <div>
          <strong className="font-semibold">永久红线已锁死：</strong>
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

      {/* Dedicated HUD Master Switch & External Transparent HUD Overlay (.mov/.webm) */}
      <div className="rounded-xl border border-sky-500/30 bg-sky-500/[0.06] p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <label className="flex flex-1 items-center justify-between gap-2 cursor-pointer select-none">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--text-primary)]">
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
              <span className="h-5 w-9 rounded-full bg-zinc-600/70 transition-colors peer-checked:bg-emerald-500 peer-disabled:opacity-50 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[var(--accent-cyan)] after:content-[''] after:absolute after:top-0.5 after:start-0.5 after:size-4 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-4" />
            </span>
          </label>
          <StatusPill
            status={episode.hud_sync?.verified ? 'completed' : 'idle'}
            label={episode.hud_sync?.verified ? '已校时' : '未校时'}
          />
        </div>

        <div className="space-y-1 border-t border-[var(--border-subtle)] pt-2">
          <label className="inline-flex items-center gap-1 text-[10.5px] font-medium text-[var(--text-secondary)]">
            <Layers className="size-3 text-sky-400" />
            <span>外部透明 HUD 叠层路径 (.mov/.webm，如 Cyclemetry/OVRLEY 导出)</span>
          </label>
          <div className="flex gap-1.5">
            <input
              type="text"
              value={customHudMov}
              onChange={(e) => setCustomHudMov(e.target.value)}
              placeholder="/Users/.../cyclemetry_hud_alpha.mov（留空使用内置 HUD）"
              className="min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 font-mono text-[10.5px] text-[var(--text-primary)]"
            />
            <button
              type="button"
              disabled={hudSettingBusy}
              onClick={handleSaveCustomHudMov}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--text-primary)] hover:border-[var(--accent-cyan)] disabled:opacity-50 shrink-0 cursor-pointer"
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
      <div className="rounded-xl border border-sky-500/25 bg-sky-500/[0.06] p-3 space-y-1.5">
        <label className="flex items-center justify-between text-xs font-medium cursor-pointer">
          <span className="inline-flex items-center gap-1.5 text-sky-200">
            <Zap className="size-3.5 text-sky-400" />
            启用增量分段缓存（未改镜头秒复用）
          </span>
          <input type="checkbox" checked={useCache} onChange={(e) => setUseCache(e.target.checked)} />
        </label>
        {episode.last_render_cache_stats ? (
          <div className="tabular-nums text-[10.5px] text-[var(--text-secondary)]">
            上次渲染 {episode.last_render_cache_stats.export_filename}：缓存命中{' '}
            <strong className="text-emerald-400">
              {episode.last_render_cache_stats.hits}/{episode.last_render_cache_stats.total} (
              {episode.last_render_cache_stats.hit_ratio_pct}%)
            </strong>{' '}
            · 总耗时 {episode.last_render_cache_stats.elapsed_sec}s
          </div>
        ) : (
          <div className="text-[10.5px] text-[var(--text-muted)]">
            微调单个镜头后重渲预览时仅重新编码改动镜头，大幅缩短等待。
          </div>
        )}
      </div>

      {/* Mode-specific Render Options (KOM / Touring / Voiceover) */}
      <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3 space-y-2.5 text-xs">
        <div className="flex items-center justify-between">
          <span className="font-semibold">
            模式专项渲染开关 · <span className="text-sky-300">{episode.video_mode_meta?.short_name || 'SAFA 高光'}</span>
          </span>
          <select
            aria-label="渲染 HUD 皮肤"
            value={hudStyle}
            onChange={(e) => onHudStyleChange(e.target.value)}
            className="rounded-md border border-[var(--border-default)] bg-[var(--surface-0)] px-2 py-0.5 text-[10.5px]"
          >
            {hudThemes.map((t) => (
              <option key={t.id} value={t.id}>
                HUD: {t.short_name}
              </option>
            ))}
          </select>
        </div>

        <label className="flex items-center justify-between text-[11.5px] cursor-pointer">
          <span className="text-[var(--text-secondary)]">KOM 纯原声沉浸（关闭 BGM 混音）</span>
          <input type="checkbox" checked={disableBgm} onChange={(e) => setDisableBgm(e.target.checked)} />
        </label>

        <label className="flex items-center justify-between text-[11.5px] cursor-pointer">
          <span className="text-[var(--text-secondary)]">拼接 4s 动态 GPS 轨迹生长开场动画</span>
          <input type="checkbox" checked={enableRouteIntro} onChange={(e) => setEnableRouteIntro(e.target.checked)} />
        </label>

        <label className="flex items-center justify-between text-[11.5px] cursor-pointer">
          <span className="text-[var(--text-secondary)]">拼接 3.2s 片尾骑行数据总结账单卡</span>
          <input type="checkbox" checked={enableSummaryOutro} onChange={(e) => setEnableSummaryOutro(e.target.checked)} />
        </label>

        <label className="flex items-center justify-between text-[11.5px] cursor-pointer">
          <span className="text-[var(--text-secondary)]">
            压制极简电影 SRT 字幕{episode.subtitles_rel_path ? '（已检出字幕）' : '（需 01_analysis/subtitles.srt）'}
          </span>
          <input type="checkbox" checked={burnSubtitles} onChange={(e) => setBurnSubtitles(e.target.checked)} />
        </label>

        {(enableRouteIntro || enableSummaryOutro || episode.video_mode === 'touring_story') && (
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
                  });
                  setRouteIntroLocal({
                    intro_png_rel: r.intro?.preview_png_rel,
                    outro_png_rel: r.outro?.preview_png_rel,
                  });
                  setRoutePreviewTs(Date.now());
                  onToast('已生成 4s 轨迹开场与 3.2s 片尾账单卡预览', 'ok');
                  await onRefresh();
                } catch (e: any) {
                  onToast(e.message, 'err');
                } finally {
                  setBusy(false);
                }
              }}
              className="w-full rounded-lg border border-rose-400/35 bg-rose-500/10 py-1.5 text-[11px] font-medium text-rose-200 hover:bg-rose-500/20 cursor-pointer"
            >
              生成轨迹开场 / 片尾账单卡预览图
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
      <div className="grid grid-cols-2 gap-2">
        <button
          type="button"
          onClick={() => onRunAgent('render_engineer', buildRenderOptions('preview'))}
          className="rounded-xl bg-[var(--accent-orange)] py-2.5 text-xs font-semibold text-white hover:brightness-110 cursor-pointer"
        >
          渲染 720p 预览版 (vN)
        </button>
        <button
          type="button"
          onClick={() => onRunAgent('render_engineer', buildRenderOptions('final'))}
          className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 py-2.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 cursor-pointer"
        >
          渲染 2K 终版 (final-vN)
        </button>
      </div>

      {/* One-Click 9:16 Vertical Highlight Derivative */}
      <div className="rounded-xl border border-violet-500/30 bg-violet-500/[0.06] p-3.5 space-y-3">
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-violet-200">
            <Smartphone className="size-3.5 text-violet-400" />
            一键派生 9:16 竖屏高光（抖音 / 小红书 / Reels）
          </span>
          <span className="tabular-nums rounded-full bg-violet-500/15 border border-violet-400/30 px-2 py-0.5 text-[10px] text-violet-300">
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
                  ? 'border-violet-400 bg-violet-500/15'
                  : 'border-[var(--border-subtle)] bg-[var(--surface-0)]/60 hover:border-[var(--border-strong)]'
              )}
            >
              <div className="text-[11px] font-semibold text-[var(--text-primary)]">{label}</div>
              <div className="text-[10px] text-[var(--text-muted)]">{desc}</div>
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
                  'rounded-md border px-2 py-1 tabular-nums text-[10.5px] cursor-pointer',
                  vertDur === sec
                    ? 'border-violet-400 bg-violet-500/20 text-violet-200 font-semibold'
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
            className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-0)] px-2.5 py-1 text-[11px]"
          />
        </div>
        <label className="flex items-center justify-between gap-2 rounded-lg border border-violet-400/25 bg-[var(--surface-0)]/60 px-2.5 py-1.5 text-[11px] cursor-pointer select-none">
          <span className="font-medium text-violet-200">
            9:16 叠悬浮胶囊 HUD <span className="font-mono text-[10px] text-violet-300/75">(vertical_pill)</span>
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
            <span className="h-4.5 w-8 rounded-full bg-zinc-600/70 transition-colors peer-checked:bg-violet-500 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-violet-400 after:content-[''] after:absolute after:top-0.5 after:start-0.5 after:size-3.5 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-3.5" />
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
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-violet-500 to-fuchsia-500 py-2 text-xs font-semibold text-white hover:brightness-110 disabled:opacity-50 cursor-pointer"
        >
          <Smartphone className="size-3.5" />
          派生 9:16 竖屏高光 (vertical-vN.mp4)
        </button>
      </div>
    </>
  );
}
