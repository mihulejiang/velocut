import React, { useCallback, useMemo, useState } from 'react';
import {
  Background,
  BackgroundVariant,
  BaseEdge,
  EdgeProps,
  getBezierPath,
  Handle,
  MiniMap,
  NodeProps,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeChange,
} from '@xyflow/react';
import {
  Activity,
  Check,
  CheckCircle2,
  Clapperboard,
  Film,
  Gauge,
  Lock,
  Maximize2,
  Music,
  Play,
  ShieldCheck,
  Sliders,
  Sparkles,
  Terminal,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import type { AgentRecord, CanvasNodeKey, EpisodeDetail } from '../types';
import { fmtTime, mediaUrl } from '../api';
import { currentReviewPreview } from '../review';
import { cn, StatusPill } from './ui';

/* ==========================================================================
   Custom Animated Beam Edge (Tersa / React Flow UI Aesthetic)
   ========================================================================== */
function AnimatedBeamEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
}: EdgeProps) {
  const [edgePath] = getBezierPath({
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
    curvature: 0.35,
  });

  const active = Boolean(data?.active);
  const completed = Boolean(data?.completed);
  const waiting = Boolean(data?.waiting);

  const strokeColor = active
    ? 'var(--accent-cyan)'
    : waiting
    ? 'var(--accent-amber)'
    : completed
    ? 'color-mix(in oklab, var(--accent-emerald) 55%, transparent)'
    : 'var(--border-strong)';

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          stroke: strokeColor,
          strokeWidth: active ? 2.4 : 1.75,
        }}
      />
      {(active || completed) && (
        <path
          d={edgePath}
          fill="none"
          stroke={active ? 'var(--accent-orange)' : 'var(--accent-emerald)'}
          strokeWidth={active ? 2.4 : 1.4}
          className={active ? 'edge-flow-active' : ''}
          opacity={active ? 0.95 : 0.45}
        />
      )}
      {active && (
        <circle r="3.5" fill="var(--accent-orange)">
          <animateMotion dur="1.4s" repeatCount="indefinite" path={edgePath} />
        </circle>
      )}
    </>
  );
}

/* ==========================================================================
   Custom Rich Multimedia Workflow Nodes
   ========================================================================== */
function InputMediaNode({ data, selected }: NodeProps) {
  const ep = data.episode as EpisodeDetail | null;
  const clips = ep?.media_inventory?.clips || [];
  const sheets = (ep?.contact_sheets || []).slice(0, 4);
  const totalSec = ep?.media_inventory?.episode_config?.total_duration_sec || 0;
  const spec = clips[0] ? `${clips[0].width}×${clips[0].height} · ${String(clips[0].r_frame_rate || '24').split('/')[0]}fps` : '待扫描';

  return (
    <div className="node-shell w-[268px]" data-selected={selected ? 'true' : 'false'} data-status={clips.length ? 'completed' : 'idle'}>
      <div className="node-inner">
        <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--node-header-bg)] px-3.5 py-2.5">
          <div className="flex items-center gap-2 min-w-0">
            <span className="inline-flex size-6 items-center justify-center rounded-lg bg-(--text-muted)/15 text-[var(--text-primary)]">
              <Film className="size-3.5" />
            </span>
            <div className="min-w-0">
              <div className="text-xs font-medium text-[var(--text-primary)] truncate">原始素材 & 遥测输入</div>
              <div className="text-micro font-mono text-[var(--text-muted)] truncate">只读原片</div>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 rounded-full bg-(--accent-emerald)/10 border border-(--accent-emerald)/20 px-1.5 py-0.5 text-xs text-(--accent-emerald-text)">
            <Lock className="size-2.5" />只读
          </span>
        </div>

        <div className="p-3 space-y-2.5">
          {sheets.length > 0 ? (
            <div className="grid grid-cols-2 gap-1.5 rounded-lg overflow-hidden">
              {sheets.map((s) => (
                <div key={s.name} className="relative aspect-video bg-black/50 overflow-hidden rounded-lg border border-white/5">
                  <img
                    src={mediaUrl(s.rel_path)}
                    alt={s.name}
                    width={160}
                    height={90}
                    loading="lazy"
                    className="size-full object-cover"
                  />
                  <span className="absolute bottom-1 start-1 rounded-full bg-black/70 px-1 text-micro tabular-nums text-white/90">
                    {s.name.replace('.jpg', '')}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="flex h-24 items-center justify-center rounded-lg border border-dashed border-[var(--border-default)] text-xs text-[var(--text-muted)]">
              点击配置素材目录并运行体检
            </div>
          )}

          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <span className="tabular-nums font-medium text-[var(--text-primary)]">{clips.length} 段 · {fmtTime(totalSec)}</span>
            <span className="tabular-nums text-xs text-[var(--text-muted)]">{spec}</span>
          </div>

          <div className="flex items-center justify-between rounded-lg bg-[var(--surface-0)]/65 border border-[var(--border-subtle)] px-2.5 py-1.5 text-xs">
            <span className="inline-flex items-center gap-1 text-[var(--text-secondary)]">
              <Sparkles className="size-3 text-(--accent-orange-text)" />
              <span>{ep?.video_mode_meta?.short_name || 'SAFA 高光'}</span>
            </span>
            <span className={ep?.use_hud ? 'text-(--accent-cyan-text) font-medium' : 'text-[var(--text-muted)]'}>
              {ep?.use_hud
                ? ep?.hud_sync?.verified
                  ? `${ep?.video_mode_meta?.hud_style === 'velon_peloton' || ep?.video_mode_meta?.hud_style === 'kom_race' ? 'Velon HUD' : 'HUD'} ✓`
                  : '待双点校时'
                : ep?.video_mode_meta?.badge || '16:9'}
            </span>
          </div>
        </div>
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

function AgentFlowNode({ data, selected }: NodeProps) {
  const agent = data.agent as AgentRecord;
  const ep = data.episode as EpisodeDetail | null;
  const onRun = data.onRunAgent as (agentId: string) => void;
  const running = agent.status === 'running';

  const metaMap: Record<
    string,
    { step: string; icon: React.ReactNode; accent: string; body: React.ReactNode }
  > = {
    media_inspector: {
      step: '01',
      icon: <Activity className="size-3.5" />,
      accent: 'text-(--accent-cyan-text) bg-(--accent-cyan)/12',
      body: (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="text-[var(--text-secondary)]">接触表 & 风噪窗</span>
            <span className="tabular-nums text-[var(--text-primary)]">{ep?.contact_sheets?.length || 0} 张</span>
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className="text-[var(--text-secondary)]">FreeFrame 核查</span>
            {!ep?.media_inventory ? (
              <span className="text-[var(--text-muted)]">待体检</span>
            ) : ep.media_inventory.episode_config?.freeframe_detected ? (
              ep.freeframe_policy === 'continue_flat' ? (
                <span className="text-(--accent-cyan-text)">已放行 · 平面</span>
              ) : ep.freeframe_policy === 'skip_freeframe' ? (
                <span className="text-(--accent-cyan-text)">已放行 · 跳FF</span>
              ) : (
                <span className="text-(--accent-amber-text)">待选处理策略</span>
              )
            ) : (
              <span className="text-(--accent-emerald-text)">机内直出 ✓</span>
            )}
          </div>
        </div>
      ),
    },
    visual_director: {
      step: '02',
      icon: <Clapperboard className="size-3.5" />,
      accent: 'text-(--accent-orange-text) bg-(--accent-orange)/12',
      body: (() => {
        const shots = ep?.shotlist?.shots || [];
        const total = shots.reduce((s, x) => s + Math.max(0.5, (x.end_sec || 0) - (x.start_sec || 0)), 0) || 1;
        const colors = ['var(--accent-cyan)', 'var(--accent-amber)', 'var(--accent-emerald)', 'var(--accent-orange)'];
        const acts = Array.from(new Set(shots.map((s) => s.act || 'Act')));
        return (
          <div className="space-y-2">
            <div className="flex h-2 w-full overflow-hidden rounded-full bg-(--text-primary)/5 gap-[1px]">
              {shots.length > 0 ? (
                shots.map((s) => {
                  const pct = (Math.max(0.5, (s.end_sec || 0) - (s.start_sec || 0)) / total) * 100;
                  const c = colors[Math.max(0, acts.indexOf(s.act || 'Act')) % colors.length];
                  return <span key={s.shot_id} style={{ width: `${pct}%`, background: c }} className="h-full" />;
                })
              ) : (
                <span className="w-full bg-(--text-muted)/40" />
              )}
            </div>
            <div className="flex items-center justify-between text-xs tabular-nums">
              <span className="text-[var(--text-primary)]">{shots.length} 镜 · {fmtTime(ep?.shotlist?.actual_total_sec)}</span>
              <span className="text-(--accent-emerald-text)">1.0x 原速</span>
            </div>
          </div>
        );
      })(),
    },
    music_architect: {
      step: '03',
      icon: <Music className="size-3.5" />,
      accent: 'text-(--accent-violet-text) bg-(--accent-violet)/12',
      body: (() => {
        const rms: number[] = (ep?.beats_summary?.rms_1s_db || []).slice(0, 22);
        const hasRms = rms.length > 0;
        const bars = hasRms
          ? rms.map((v) => Math.max(18, Math.min(100, ((v + 38) / 24) * 100)))
          : [18, 22, 20, 24, 22, 18, 20, 24, 20, 18, 22, 20, 18, 22, 20, 18, 20, 18];
        return (
          <div className="space-y-2">
            <div className="flex items-end gap-[2px] h-7 px-1 rounded-lg bg-[var(--surface-0)]/65 py-1">
              {bars.map((h, i) => (
                <span
                  key={i}
                  style={{ height: `${h}%` }}
                  className={cn(
                    'flex-1 rounded-full',
                    hasRms
                      ? i > 12
                        ? 'bg-(--accent-orange)/80'
                        : 'bg-(--accent-cyan)/70'
                      : 'bg-(--text-muted)/25'
                  )}
                />
              ))}
            </div>
            <div className="flex items-center justify-between text-xs">
              <span className="truncate text-[var(--text-primary)] font-medium">
                {ep?.beats_summary?.track || ep?.shotlist?.bgm?.track || '待匹配曲目'}
              </span>
              <span className="tabular-nums text-[var(--accent-cyan)] shrink-0 ms-2">
                {ep?.beats_summary?.bpm ? `${ep.beats_summary.bpm} BPM` : '—'}
              </span>
            </div>
          </div>
        );
      })(),
    },
    render_engineer: {
      step: '04',
      icon: <Sliders className="size-3.5" />,
      accent: 'text-(--accent-amber-text) bg-(--accent-amber)/12',
      body: (
        <div className="space-y-2">
          <div className="flex items-center gap-1.5">
            <span className="h-2 flex-1 rounded-full bg-gradient-to-r from-sky-400 via-emerald-400 to-amber-400" />
            <span className="h-2 flex-1 rounded-full bg-gradient-to-r from-amber-500 via-orange-500 to-rose-400" />
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className="text-[var(--text-secondary)] truncate">
              {ep?.video_mode === 'kom_descent'
                ? 'KOM 原声主导 · 剖面 HUD'
                : ep?.video_mode === 'touring_story'
                ? `${(ep?.route_intro_sec ?? 6.5).toFixed(1)}s 轨迹开场 · 片尾账单`
                : ep?.video_mode === 'voiceover_guide'
                ? '口播闪避 · SRT 压制'
                : ep?.video_mode === 'vertical_sprint'
                ? '9:16 竖屏快切'
                : ep?.video_mode === 'group_multicam'
                ? '多机位声纹混剪'
                : '通透 HDR · 零假 ND'}
            </span>
            <span className="tabular-nums text-[var(--text-primary)] shrink-0 ms-1">-14 LUFS</span>
          </div>
        </div>
      ),
    },
  };

  const info = metaMap[agent.id] || {
    step: '00',
    icon: <Sparkles className="size-3.5" />,
    accent: 'text-(--accent-cyan-text) bg-(--accent-cyan)/12',
    body: null,
  };

  return (
    <div className="node-shell w-[300px]" data-selected={selected ? 'true' : 'false'} data-status={agent.status}>
      <Handle type="target" position={Position.Left} />
      <div className="node-inner">
        <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--node-header-bg)] px-3.5 py-2.5">
          <div className="flex items-center gap-2 min-w-0">
            <span className={cn('inline-flex size-6 items-center justify-center rounded-lg shrink-0', info.accent)}>
              {info.icon}
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="tabular-nums text-xs font-medium text-[var(--text-muted)]">{info.step}</span>
                <span title={agent.name} className="text-xs font-medium text-[var(--text-primary)] truncate">{agent.title}</span>
              </div>
            </div>
          </div>
          <StatusPill status={agent.status} />
        </div>

        <div className="p-3 space-y-2.5">
          {info.body}

          {running ? (
            <div className="space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="truncate text-(--accent-cyan-text)">{agent.summary}</span>
                <span className="tabular-nums text-(--accent-cyan-text) ms-2">{agent.percent}%</span>
              </div>
              <progress className="studio-progress" value={agent.percent} max={100} aria-label={agent.title} />
            </div>
          ) : (
            <div className="flex items-center justify-between gap-2 pt-0.5">
              <span className="text-xs text-[var(--text-muted)] truncate">{agent.summary}</span>
              <button
                type="button"
                disabled={!ep}
                onClick={(e) => {
                  e.stopPropagation();
                  onRun(agent.id);
                }}
                aria-label={`单独运行 ${agent.title}`}
                className="nodrag nopan inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)]/70 px-2 py-1 text-xs font-medium text-[var(--text-primary)] enabled:hover:border-[var(--accent-cyan)] enabled:hover:text-[var(--accent-cyan)] disabled:opacity-40 transition shrink-0 enabled:cursor-pointer"
              >
                <Play className="size-2.5 fill-current" />
                运行
              </button>
            </div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

function GateFlowNode({ data, selected }: NodeProps) {
  const gate = data.gate as { status: string; comment?: string };
  const hasShotlist = Boolean(data.hasShotlist);
  const onQuickApprove = data.onQuickApprove as () => void;
  const approved = gate?.status === 'approved';
  const nodeStatus = approved ? 'completed' : hasShotlist ? 'waiting_gate' : 'idle';

  return (
    <div
      className="node-shell w-[220px]"
      data-selected={selected ? 'true' : 'false'}
      data-status={nodeStatus}
    >
      <Handle type="target" position={Position.Left} />
      <div className="node-inner p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-(--accent-amber-text)">
            <ShieldCheck className="size-3.5" />
            闸门 1 · 人工审批
          </span>
          <StatusPill status={gate?.status || 'not_started'} />
        </div>
        <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
          核验分镜叙事、1.0x 原速与强拍对齐后放行渲染
        </p>
        {!approved ? (
          <button
            type="button"
            disabled={!hasShotlist}
            title={!hasShotlist ? '请先生成分镜单后再批准' : undefined}
            onClick={(e) => {
              e.stopPropagation();
              onQuickApprove();
            }}
            className="nodrag nopan w-full inline-flex items-center justify-center gap-1.5 rounded-lg bg-(--accent-emerald)/90 enabled:hover:bg-(--accent-emerald) text-slate-950 py-1.5 text-xs font-medium disabled:opacity-40 transition enabled:cursor-pointer"
          >
            <Check className="size-3.5" />
            {hasShotlist ? '批准分镜单' : '待生成分镜'}
          </button>
        ) : (
          <div className="flex items-center gap-1.5 text-xs text-(--accent-emerald-text)">
            <CheckCircle2 className="size-3.5 shrink-0" />
            <span className="truncate">已授权进入渲染阶段</span>
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

function OutputPreviewNode({ data, selected }: NodeProps) {
  const agent = data.agent as AgentRecord;
  const ep = data.episode as EpisodeDetail | null;
  const onOpenTimeline = data.onOpenTimeline as () => void;
  const exports = ep?.exports || [];
  const latest = currentReviewPreview(ep) ?? exports[exports.length - 1];
  const thumb = latest?.qa_frames?.[0]?.rel_path || latest?.qa_report?.qa_frames?.[0]?.rel_path || '';
  const lufs = latest?.qa_report?.loudness?.integrated_lufs;
  const vMeta = latest?.qa_report?.video;
  const gate2 = ep?.gates?.gate_2_preview;

  return (
    <div className="node-shell w-[300px]" data-selected={selected ? 'true' : 'false'} data-status={agent.status}>
      <Handle type="target" position={Position.Left} />
      <div className="node-inner">
        <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--node-header-bg)] px-3.5 py-2.5">
          <div className="flex items-center gap-2 min-w-0">
            <span className="inline-flex size-6 items-center justify-center rounded-lg bg-(--accent-emerald)/15 text-(--accent-emerald-text) shrink-0">
              <CheckCircle2 className="size-3.5" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="tabular-nums text-xs font-medium text-[var(--text-muted)]">05</span>
                <span className="text-xs font-medium text-[var(--text-primary)] truncate">QA 质检 & 成片监看</span>
              </div>
              <div className="text-micro font-mono text-[var(--text-muted)] truncate">闸门 2 · 终版交付</div>
            </div>
          </div>
          <StatusPill status={gate2?.status || 'pending'} label={gate2?.status === 'approved' ? '闸门2 ✓' : '待验收'} />
        </div>

        <div className="p-3 space-y-2.5">
          <div className="group relative aspect-video w-full overflow-hidden rounded-lg border border-white/10 bg-black">
            {thumb ? (
              <img
                src={mediaUrl(thumb)}
                alt={latest?.filename || '成片预览'}
                width={320}
                height={180}
                className="size-full object-cover transition duration-300 group-hover:scale-[1.03]"
              />
            ) : (
              <div className="flex size-full items-center justify-center text-xs text-(--text-muted)">等待渲染生成预览</div>
            )}
            <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-black/15 to-transparent" />
            {latest && (
              <>
                <span className="absolute top-2 start-2 rounded-lg bg-black/70 border border-white/15 px-1.5 py-0.5 text-xs font-mono text-white">
                  {latest.filename}
                </span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpenTimeline();
                  }}
                  className="nodrag nopan absolute inset-0 m-auto inline-flex size-10 items-center justify-center rounded-full bg-(--text-primary)/92 text-zinc-950 shadow-lg hover:scale-105 transition cursor-pointer"
                  aria-label="进入影院时间线播放"
                >
                  <Play className="size-4 fill-current translate-x-[1px]" />
                </button>
                <div className="absolute bottom-2 inset-x-2 flex items-center justify-between text-xs font-mono text-white/90">
                  <span>{vMeta?.width ? `${vMeta.width}×${vMeta.height} · ${vMeta.fps || 24}fps` : `${latest.size_mb} MB`}</span>
                  <span className="text-(--accent-emerald-text)">{lufs !== undefined && lufs !== null ? `${Number(lufs).toFixed(1)} LUFS` : `${exports.length} 版本`}</span>
                </div>
              </>
            )}
          </div>

          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="text-[var(--text-secondary)] truncate">共 {exports.length} 版导出 · 点击展开 QA 与发布包</span>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenTimeline();
              }}
              className="nodrag nopan text-[var(--accent-orange)] hover:underline font-medium shrink-0 cursor-pointer"
            >
              影院精剪 →
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

const nodeTypes = {
  inputMedia: InputMediaNode,
  agentNode: AgentFlowNode,
  gateNode: GateFlowNode,
  outputPreview: OutputPreviewNode,
};

const edgeTypes = {
  beam: AnimatedBeamEdge,
};

function CanvasDock({
  onRunStage,
  onToggleLogs,
  logsCount,
  isRunning,
  hasEpisode,
}: {
  onRunStage: (mode: 'stage1' | 'stage2' | 'stage3') => void;
  onToggleLogs: () => void;
  logsCount: number;
  isRunning: boolean;
  hasEpisode: boolean;
}) {
  const { fitView, zoomIn, zoomOut } = useReactFlow();
  return (
    <div className="pointer-events-auto fixed bottom-4 left-1/2 z-20 -translate-x-1/2 flex items-center gap-1 rounded-full glass-panel px-2 py-1.5">
      <button
        type="button"
        onClick={() => zoomOut({ duration: 200 })}
        aria-label="缩小画布"
        className="inline-flex size-7 items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition cursor-pointer"
      >
        <ZoomOut className="size-3.5" />
      </button>
      <button
        type="button"
        onClick={() => zoomIn({ duration: 200 })}
        aria-label="放大画布"
        className="inline-flex size-7 items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition cursor-pointer"
      >
        <ZoomIn className="size-3.5" />
      </button>
      <button
        type="button"
        onClick={() => fitView({ padding: 0.16, duration: 300 })}
        aria-label="自适应画布"
        className="inline-flex size-7 items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition cursor-pointer"
      >
        <Maximize2 className="size-3.5" />
      </button>

      <span className="mx-1 h-4 w-px bg-[var(--border-default)]" aria-hidden="true" />

      <button
        type="button"
        disabled={isRunning || !hasEpisode}
        onClick={() => onRunStage('stage1')}
        className="rounded-full px-2.5 py-1 text-xs font-medium text-[var(--text-secondary)] enabled:hover:bg-(--text-primary)/8 enabled:hover:text-[var(--text-primary)] disabled:opacity-40 transition enabled:cursor-pointer"
      >
        阶段 1 · 体检分镜
      </button>
      <button
        type="button"
        disabled={isRunning || !hasEpisode}
        onClick={() => onRunStage('stage2')}
        className="rounded-full px-2.5 py-1 text-xs font-medium text-[var(--text-secondary)] enabled:hover:bg-(--text-primary)/8 enabled:hover:text-[var(--text-primary)] disabled:opacity-40 transition enabled:cursor-pointer"
      >
        阶段 2 · 预览 QA
      </button>
      <button
        type="button"
        disabled={isRunning || !hasEpisode}
        onClick={() => onRunStage('stage3')}
        className="rounded-full px-2.5 py-1 text-xs font-medium text-[var(--text-secondary)] enabled:hover:bg-(--text-primary)/8 enabled:hover:text-[var(--text-primary)] disabled:opacity-40 transition enabled:cursor-pointer"
      >
        阶段 3 · 终版发布
      </button>

      <span className="mx-1 h-4 w-px bg-[var(--border-default)]" aria-hidden="true" />

      <button
        type="button"
        onClick={onToggleLogs}
        className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition cursor-pointer"
      >
        <Terminal className="size-3.5 text-[var(--accent-cyan)]" />
        <span>日志</span>
        {logsCount > 0 && <span className="tabular-nums rounded-full bg-(--text-primary)/10 px-1.5 text-xs">{logsCount}</span>}
      </button>
    </div>
  );
}

function WorkflowCanvasInner({
  episode,
  selectedNode,
  onSelectNode,
  onRunAgent,
  onRunStage,
  onQuickApproveGate1,
  onOpenTimeline,
  onToggleLogs,
  logsCount,
  isRunning,
}: {
  episode: EpisodeDetail | null;
  selectedNode: CanvasNodeKey | null;
  onSelectNode: (key: CanvasNodeKey | null) => void;
  onRunAgent: (agentId: string) => void;
  onRunStage: (mode: 'stage1' | 'stage2' | 'stage3') => void;
  onQuickApproveGate1: () => void;
  onOpenTimeline: () => void;
  onToggleLogs: () => void;
  logsCount: number;
  isRunning: boolean;
}) {
  const agentMap = useMemo(() => {
    const m: Record<string, AgentRecord> = {};
    for (const a of episode?.agents || []) m[a.id] = a;
    const defaults: Array<[AgentRecord['id'], string, string]> = [
      ['media_inspector', 'MediaTelemetryInspector', '素材与遥测体检'],
      ['visual_director', 'VisualDirector', '视觉编导与分镜'],
      ['music_architect', 'MusicBeatArchitect', '音乐与节拍对齐'],
      ['render_engineer', 'RenderHudEngineer', 'HDR 调色 / HUD / 渲染'],
      ['qa_publisher', 'QualityAssuranceReviewer', '视听 QA 与发布'],
    ];
    for (const [id, name, title] of defaults) {
      if (!m[id]) {
        m[id] = { id, name, title, phase: '', description: '', status: 'idle', percent: 0, summary: '待命' };
      }
    }
    return m;
  }, [episode]);

  const nodes: Node[] = useMemo(
    () => [
      {
        id: 'input_media',
        type: 'inputMedia',
        position: { x: 20, y: 155 },
        selected: selectedNode === 'input_media',
        data: { episode },
      },
      {
        id: 'media_inspector',
        type: 'agentNode',
        position: { x: 332, y: 35 },
        selected: selectedNode === 'media_inspector',
        data: { agent: agentMap.media_inspector, episode, onRunAgent },
      },
      {
        id: 'music_architect',
        type: 'agentNode',
        position: { x: 332, y: 265 },
        selected: selectedNode === 'music_architect',
        data: { agent: agentMap.music_architect, episode, onRunAgent },
      },
      {
        id: 'visual_director',
        type: 'agentNode',
        position: { x: 676, y: 150 },
        selected: selectedNode === 'visual_director',
        data: { agent: agentMap.visual_director, episode, onRunAgent },
      },
      {
        id: 'gate_1_shotlist',
        type: 'gateNode',
        position: { x: 1020, y: 170 },
        selected: selectedNode === 'gate_1_shotlist',
        data: {
          gate: episode?.gates?.gate_1_shotlist || { status: 'not_started' },
          hasShotlist: Boolean(episode?.shotlist?.shots?.length),
          onQuickApprove: onQuickApproveGate1,
        },
      },
      {
        id: 'render_engineer',
        type: 'agentNode',
        position: { x: 1284, y: 150 },
        selected: selectedNode === 'render_engineer',
        data: { agent: agentMap.render_engineer, episode, onRunAgent },
      },
      {
        id: 'qa_publisher',
        type: 'outputPreview',
        position: { x: 1628, y: 100 },
        selected: selectedNode === 'qa_publisher',
        data: { agent: agentMap.qa_publisher, episode, onOpenTimeline },
      },
    ],
    [episode, agentMap, selectedNode, onRunAgent, onQuickApproveGate1, onOpenTimeline]
  );

  // Nodes are controlled (rebuilt from episode data), so React Flow's measured sizes
  // must be fed back; without them the MiniMap treats every node as unsized and draws none.
  const [measured, setMeasured] = useState<Record<string, { width: number; height: number }>>({});
  const onNodesChange = useCallback((changes: NodeChange[]) => {
    const sized = changes.filter(
      (c): c is Extract<NodeChange, { type: 'dimensions' }> => c.type === 'dimensions' && Boolean(c.dimensions)
    );
    if (!sized.length) return;
    setMeasured((prev) => {
      const next = { ...prev };
      for (const c of sized) next[c.id] = c.dimensions!;
      return next;
    });
  }, []);
  const sizedNodes = useMemo(
    () => nodes.map((n) => (measured[n.id] ? { ...n, measured: measured[n.id] } : n)),
    [nodes, measured]
  );

  const edges: Edge[] = useMemo(() => {
    const g1Approved = episode?.gates?.gate_1_shotlist?.status === 'approved';
    const hasShotlist = Boolean(episode?.shotlist?.shots?.length);
    return [
      {
        id: 'e-in-ins',
        source: 'input_media',
        target: 'media_inspector',
        type: 'beam',
        data: { active: agentMap.media_inspector.status === 'running', completed: agentMap.media_inspector.status === 'completed' },
      },
      {
        id: 'e-in-mus',
        source: 'input_media',
        target: 'music_architect',
        type: 'beam',
        data: { active: agentMap.music_architect.status === 'running', completed: agentMap.music_architect.status === 'completed' },
      },
      {
        id: 'e-ins-dir',
        source: 'media_inspector',
        target: 'visual_director',
        type: 'beam',
        data: { active: agentMap.visual_director.status === 'running', completed: agentMap.visual_director.status === 'completed' },
      },
      {
        id: 'e-mus-dir',
        source: 'music_architect',
        target: 'visual_director',
        type: 'beam',
        data: { active: agentMap.visual_director.status === 'running', completed: agentMap.music_architect.status === 'completed' },
      },
      {
        id: 'e-dir-g1',
        source: 'visual_director',
        target: 'gate_1_shotlist',
        type: 'beam',
        data: { waiting: hasShotlist && !g1Approved, completed: g1Approved },
      },
      {
        id: 'e-g1-ren',
        source: 'gate_1_shotlist',
        target: 'render_engineer',
        type: 'beam',
        data: { active: agentMap.render_engineer.status === 'running', completed: agentMap.render_engineer.status === 'completed', waiting: hasShotlist && !g1Approved },
      },
      {
        id: 'e-ren-qa',
        source: 'render_engineer',
        target: 'qa_publisher',
        type: 'beam',
        data: { active: agentMap.qa_publisher.status === 'running', completed: agentMap.qa_publisher.status === 'completed' },
      },
    ];
  }, [agentMap, episode]);

  return (
    <div className="relative size-full">
      <ReactFlow
        nodes={sizedNodes}
        onNodesChange={onNodesChange}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        fitView
        fitViewOptions={{ padding: 0.08 }}
        minZoom={0.35}
        maxZoom={1.6}
        nodesDraggable={false}
        nodesConnectable={false}
        onNodeClick={(_, node) => onSelectNode(node.id as CanvasNodeKey)}
        onPaneClick={() => onSelectNode(null)}
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1.25} color="var(--canvas-dot)" />
        <MiniMap
          position="bottom-left"
          nodeStrokeWidth={3}
          maskColor="color-mix(in oklab, var(--canvas-bg) 40%, transparent)"
          bgColor="var(--surface-glass)"
          nodeColor={(n) => {
            if (n.id === 'gate_1_shotlist') return 'var(--accent-amber)';
            if (n.id === 'qa_publisher') return 'var(--accent-emerald)';
            if (n.id === 'input_media') return 'var(--accent-orange)';
            return 'var(--accent-cyan)';
          }}
          nodeStrokeColor="var(--border-strong)"
          style={{ width: 168, height: 100 }}
        />
      </ReactFlow>

      <CanvasDock
        onRunStage={onRunStage}
        onToggleLogs={onToggleLogs}
        logsCount={logsCount}
        isRunning={isRunning}
        hasEpisode={Boolean(episode)}
      />
    </div>
  );
}

export function WorkflowCanvas(props: Parameters<typeof WorkflowCanvasInner>[0]) {
  return (
    <ReactFlowProvider>
      <WorkflowCanvasInner {...props} />
    </ReactFlowProvider>
  );
}
