import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Activity, Film, Music, ShieldCheck, Sliders, Sparkles, X } from 'lucide-react';
import type { BgmTrack, CanvasNodeKey, MainNodeKey, EpisodeDetail, HudThemeMeta, PresetsBundle } from '../types';
import { useClosingContent } from './inspector/InspectorControls';
import { deriveTitles, isDeriveNode } from './DeriveCanvas';
import { DerivePanel } from './inspector/DerivePanel';
import { MediaTelemetryPanel } from './inspector/MediaTelemetryPanel';
import { ShotlistGatePanel } from './inspector/ShotlistGatePanel';
import { BgmLibraryPanel } from './inspector/BgmLibraryPanel';
import { RenderExportPanel } from './inspector/RenderExportPanel';
import { QaPublishPanel } from './inspector/QaPublishPanel';

const FALLBACK_HUD_THEMES: HudThemeMeta[] = [
  {
    id: 'safa_minimal',
    name: 'SAFA 极简电影底栏',
    short_name: 'SAFA 极简',
    subtitle: '无边框底部暗角 + 发光轨迹',
    best_for: 'SAFA 高光',
    aspect: '16:9',
    accent_hex: '#ff5a1f',
  },
  {
    id: 'velon_peloton',
    name: '环法 / Velon 职业赛事条',
    short_name: 'Velon 赛事条',
    subtitle: '磨砂播报条 + 功率W/kg + 彩色海拔剖面',
    best_for: 'KOM 竞速',
    aspect: '16:9',
    accent_hex: '#38bdf8',
  },
  {
    id: 'norcal_crit',
    name: 'NorCal 绕圈赛数据舱',
    short_name: 'NorCal 数据舱',
    subtitle: 'Z1–Z7 七段功率条 + 绕圈小卡',
    best_for: '团骑冲刺',
    aspect: '16:9',
    accent_hex: '#f59e0b',
  },
  {
    id: 'alpine_arc',
    name: 'F1 / MotoGP 极速放坡弧形表',
    short_name: 'F1 放坡弧表',
    subtitle: '240° 速度弧 + 实时坡度倾角线',
    best_for: '山路放坡',
    aspect: '16:9',
    accent_hex: '#22d3ee',
  },
  {
    id: 'vertical_pill',
    name: '9:16 竖屏悬浮磨砂胶囊',
    short_name: '竖屏悬浮胶囊',
    subtitle: '短视频安全区悬浮胶囊 + 迷你轨迹',
    best_for: '9:16 竖屏',
    aspect: '9:16',
    accent_hex: '#a855f7',
  },
];

const TITLE_META: Record<MainNodeKey, { title: string; sub: string; code?: string; icon: React.ReactNode }> = {
  segment_selector: {
    title: '02 选赛段',
    sub: '赛段范围、素材覆盖与片段清单',
    icon: <Activity className="size-4 text-[var(--text-secondary)]" />,
  },
  input_media: {
    title: '原始素材 & 遥测输入',
    sub: '只读原片、接触表看片与 .fit/.gpx 校时',
    icon: <Film className="size-4 text-[var(--text-secondary)]" />,
  },
  media_inspector: {
    title: '01 素材与遥测体检',
    sub: '风噪与双点校时',
    code: 'MediaTelemetryInspector',
    icon: <Activity className="size-4 text-[var(--text-secondary)]" />,
  },
  visual_director: {
    title: '02 视觉编导与分镜单',
    sub: '全原速 1.0x 节奏编排',
    code: 'VisualDirector',
    icon: <Sliders className="size-4 text-[var(--text-secondary)]" />,
  },
  gate_1_shotlist: {
    title: '闸门 1 · 分镜人工审批',
    sub: '批准后方可进入批量渲染',
    icon: <ShieldCheck className="size-4 text-[var(--text-secondary)]" />,
  },
  music_architect: {
    title: '03 音乐曲库与节拍对齐',
    sub: 'WaveSurfer 实听与检拍',
    code: 'MusicBeatArchitect',
    icon: <Music className="size-4 text-[var(--text-secondary)]" />,
  },
  render_engineer: {
    title: '04 HDR 调色 / HUD / 渲染',
    sub: '固化通透 HDR（零假 ND）',
    code: 'RenderHudEngineer',
    icon: <Sparkles className="size-4 text-[var(--text-secondary)]" />,
  },
  qa_publisher: {
    title: '05 QA 质检 · 闸门 2 · 发布',
    sub: 'CC-BY 发布包与清理',
    code: 'QualityAssuranceReviewer',
    icon: <ShieldCheck className="size-4 text-[var(--text-secondary)]" />,
  },
};

export function InspectorDrawer({
  nodeKey: selected,
  onSelectNode,
  episode,
  bgmTracks,
  presets,
  onClose,
  onRefresh,
  onRefreshBgm,
  onRefreshPresets,
  onRunAgent,
  onRunStage,
  onOpenLightbox,
  onOpenTimeline,
  onToast,
}: {
  nodeKey: CanvasNodeKey | null;
  onSelectNode: (key: CanvasNodeKey) => void;
  episode: EpisodeDetail | null;
  bgmTracks: BgmTrack[];
  presets: PresetsBundle | null;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onRefreshBgm: () => Promise<void>;
  onRefreshPresets: () => Promise<void>;
  onRunAgent: (agentId: string, options?: Record<string, any>) => void;
  onRunStage?: (mode: 'stage1' | 'stage2' | 'stage3', options?: Record<string, any>) => void;
  onOpenLightbox: (items: Array<{ url: string; title: string; caption?: string }>, index: number) => void;
  onOpenTimeline: () => void;
  onToast: (msg: string, type?: 'ok' | 'err' | 'info') => void;
}) {
  const drawer = useRef<HTMLElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const nodeKey = useClosingContent(drawer, selected, 'opacity');
  useLayoutEffect(() => {
    if (body.current) body.current.scrollTop = 0;
  }, [nodeKey]);
  const [hudStyle, setHudStyle] = useState<string>('safa_minimal');
  const [hudScale, setHudScale] = useState<number>(1.0);
  const [hudOpacity, setHudOpacity] = useState<number>(1.0);

  useEffect(() => {
    if (!episode) return;
    const rawHud = episode.hud_style || episode.video_mode_meta?.hud_style || 'safa_minimal';
    setHudStyle(rawHud === 'kom_race' ? 'velon_peloton' : rawHud);
    setHudScale(typeof episode.hud_scale === 'number' ? episode.hud_scale : 1.0);
    setHudOpacity(typeof episode.hud_opacity === 'number' ? episode.hud_opacity : 1.0);
  }, [
    episode?.name,
    episode?.video_mode,
    episode?.hud_style,
    episode?.hud_scale,
    episode?.hud_opacity,
    episode?.video_mode_meta?.hud_style,
  ]);

  useEffect(() => {
    if (!selected || !episode) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (document.querySelector('dialog[open]')) return;
      onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected, episode, onClose]);

  if (!nodeKey || !episode) return null;

  const hdr = isDeriveNode(nodeKey)
    ? { title: deriveTitles[nodeKey], sub: '成片派生 · 版本独立保存', code: undefined, icon: <Film className="size-4" /> }
    : TITLE_META[nodeKey];
  const hudThemes = presets?.hud_themes?.length ? presets.hud_themes : FALLBACK_HUD_THEMES;

  return (
    <aside
      ref={drawer}
      data-open={Boolean(selected)}
      inert={!selected}
      aria-label={hdr.title}
      className="studio-drawer absolute top-2 right-3 bottom-3 z-30 flex w-[min(470px,calc(100vw-24px))] flex-col rounded-2xl overflow-hidden text-meta tabular-nums"
    >
      {/* Drawer Header */}
      <div className="flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-4 py-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="inline-flex size-8 items-center justify-center rounded-xl bg-(--text-primary)/[0.05] border border-[var(--border-subtle)] shrink-0">
            {hdr.icon}
          </span>
          <div className="min-w-0">
            <h2 title={hdr.code} className="text-base font-medium text-[var(--text-primary)] truncate">{hdr.title}</h2>
            <p className="text-xs text-[var(--text-secondary)] truncate">{hdr.sub}</p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="收起属性抽屉"
          className="inline-flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-(--text-primary)/5 hover:text-[var(--text-primary)] transition cursor-pointer shrink-0"
        >
          <X className="size-4" />
        </button>
      </div>

      {/* Drawer Body */}
      <div
        ref={body}
        className={nodeKey === 'render_engineer'
          ? 'flex min-h-0 flex-1 flex-col'
          : 'studio-scroll min-h-0 flex-1 overflow-y-auto p-4 space-y-4'}
      >
        {isDeriveNode(nodeKey) && (
          <DerivePanel key={episode.name} nodeKey={nodeKey} episode={episode}
            onRefresh={onRefresh} onSelect={onSelectNode} onToast={onToast} />
        )}
        {(nodeKey === 'input_media' || nodeKey === 'media_inspector') && (
          <MediaTelemetryPanel
            episode={episode}
            hudThemes={hudThemes}
            hudStyle={hudStyle}
            hudScale={hudScale}
            hudOpacity={hudOpacity}
            onHudStyleChange={setHudStyle}
            onHudScaleChange={setHudScale}
            onHudOpacityChange={setHudOpacity}
            onRefresh={onRefresh}
            onRunAgent={onRunAgent}
            onRunStage={onRunStage}
            onOpenLightbox={onOpenLightbox}
            onToast={onToast}
          />
        )}

        {(nodeKey === 'visual_director' || nodeKey === 'gate_1_shotlist') && (
          <ShotlistGatePanel
            episode={episode}
            bgmTracks={bgmTracks}
            colorPresets={presets?.color?.presets || {}}
            onRefresh={onRefresh}
            onRunStage={onRunStage}
            onToast={onToast}
          />
        )}

        {nodeKey === 'music_architect' && (
          <BgmLibraryPanel
            episode={episode}
            bgmTracks={bgmTracks}
            onRefresh={onRefresh}
            onRefreshBgm={onRefreshBgm}
            onToast={onToast}
          />
        )}

        {nodeKey === 'render_engineer' && (
          <RenderExportPanel
            episode={episode}
            bgmTracks={bgmTracks}
            presets={presets}
            hudThemes={hudThemes}
            hudStyle={hudStyle}
            hudScale={hudScale}
            hudOpacity={hudOpacity}
            onHudStyleChange={setHudStyle}
            onHudScaleChange={setHudScale}
            onHudOpacityChange={setHudOpacity}
            onRefresh={onRefresh}
            onRefreshPresets={onRefreshPresets}
            onRunAgent={onRunAgent}
            onOpenLightbox={onOpenLightbox}
            onToast={onToast}
          />
        )}

        {nodeKey === 'qa_publisher' && (
          <QaPublishPanel
            episode={episode}
            onRefresh={onRefresh}
            onOpenTimeline={onOpenTimeline}
            onOpenLightbox={onOpenLightbox}
            onToast={onToast}
          />
        )}
      </div>
    </aside>
  );
}
