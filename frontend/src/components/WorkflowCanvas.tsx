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
  useStore,
  useViewport,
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
    ? 'var(--accent-orange)'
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
        <circle className="motion-reduce:hidden" r="3.5" fill="var(--accent-orange)">
          <animateMotion dur="1.4s" repeatCount="indefinite" path={edgePath} />
        </circle>
      )}
    </>
  );
}

/* ==========================================================================
   Workflow nodes (DESIGN.md · Layout): a node shows its stage name, one key
   figure and its state. Details, secondary figures and actions live in the
   inspector drawer; the single-run button appears on hover, focus or selection.
   Source media and the finished preview keep their picture: the footage leads.
   ========================================================================== */
function NodeHeader({
  step,
  icon,
  title,
  sub,
  right,
}: {
  step?: string;
  icon: React.ReactNode;
  title: string;
  sub?: string;
  right: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-2 px-3.5 pt-3">
      <div className="flex items-center gap-2 min-w-0">
        <span className="inline-flex size-7 items-center justify-center rounded-lg bg-(--text-primary)/6 text-[var(--text-secondary)] shrink-0">
          {icon}
        </span>
        <div className="min-w-0">
          <div className="flex items-baseline gap-1.5 min-w-0">
            {step && <span className="tabular-nums text-xs text-[var(--text-muted)]">{step}</span>}
            <span title={title} className="text-sm font-medium text-[var(--text-primary)] truncate">{title}</span>
          </div>
          {sub && <div className="text-xs text-[var(--text-muted)] truncate">{sub}</div>}
        </div>
      </div>
      <div className="flex items-center gap-1.5 shrink-0">{right}</div>
    </div>
  );
}

/** One key figure on the left, its qualifier or state on the right. */
function NodeMetric({ value, aside }: { value: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2 text-sm">
      <span className="tabular-nums text-[var(--text-primary)] truncate">{value}</span>
      {aside && <span className="text-xs shrink-0">{aside}</span>}
    </div>
  );
}

function InputMediaNode({ data, selected }: NodeProps) {
  const ep = data.episode as EpisodeDetail | null;
  const clips = ep?.media_inventory?.clips || [];
  const sheets = (ep?.contact_sheets || []).slice(0, 4);
  const totalSec = ep?.media_inventory?.episode_config?.total_duration_sec || 0;

  return (
    <div className="node-shell w-[268px]" data-selected={selected ? 'true' : 'false'} data-status={clips.length ? 'completed' : 'idle'}>
      <div className="node-inner">
        <NodeHeader
          icon={<Film className="size-4" />}
          title="原始素材 & 遥测输入"
          sub="只读原片"
          right={
            <span className="inline-flex items-center gap-1 rounded-full border border-[var(--border-default)] bg-(--text-primary)/5 px-1.5 py-0.5 text-xs text-[var(--text-secondary)]">
              <Lock className="size-3" />只读
            </span>
          }
        />
        <div className="p-3.5 pt-3 space-y-3">
          {sheets.length > 0 ? (
            <div className="grid grid-cols-2 gap-1.5">
              {sheets.map((s) => (
                <img
                  key={s.name}
                  src={mediaUrl(s.rel_path)}
                  alt={s.name}
                  width={160}
                  height={90}
                  loading="lazy"
                  className="aspect-video w-full rounded-md object-cover bg-[var(--preview-surround)]"
                />
              ))}
            </div>
          ) : (
            <div className="flex h-24 items-center justify-center rounded-lg border border-dashed border-[var(--border-default)] text-xs text-[var(--text-muted)]">
              点击配置素材目录并运行体检
            </div>
          )}
          <NodeMetric
            value={`${clips.length} 段 · ${fmtTime(totalSec)}`}
            aside={
              ep?.use_hud ? (
                ep?.hud_sync?.verified ? (
                  <span className="text-(--accent-emerald-text)">HUD 已校时</span>
                ) : (
                  <span className="text-(--accent-amber-text)">HUD 待校时</span>
                )
              ) : undefined
            }
          />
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
  const targetTop = Boolean(data.targetTop);
  const running = agent.status === 'running';

  const metaMap: Record<string, { step: string; icon: React.ReactNode; metric: React.ReactNode }> = {
    media_inspector: {
      step: '01',
      icon: <Activity className="size-4" />,
      metric: (
        <NodeMetric
          value={`接触表 ${ep?.contact_sheets?.length || 0} 张`}
          aside={
            !ep?.media_inventory ? (
              <span className="text-[var(--text-muted)]">待体检</span>
            ) : ep.media_inventory.episode_config?.freeframe_detected ? (
              ep.freeframe_policy === 'continue_flat' ? (
                <span className="text-(--accent-emerald-text)">FreeFrame 按平面放行</span>
              ) : ep.freeframe_policy === 'skip_freeframe' ? (
                <span className="text-(--accent-emerald-text)">FreeFrame 已跳过</span>
              ) : (
                <span className="text-(--accent-amber-text)">FreeFrame 待选策略</span>
              )
            ) : (
              <span className="text-[var(--text-muted)]">机内直出</span>
            )
          }
        />
      ),
    },
    visual_director: {
      step: '02',
      icon: <Clapperboard className="size-4" />,
      metric: (
        <NodeMetric
          value={`${ep?.shotlist?.shots?.length || 0} 镜 · ${fmtTime(ep?.shotlist?.actual_total_sec)}`}
          aside={<span className="text-[var(--text-muted)]">1.0x 原速</span>}
        />
      ),
    },
    music_architect: {
      step: '03',
      icon: <Music className="size-4" />,
      metric: (
        <NodeMetric
          value={ep?.beats_summary?.track || ep?.shotlist?.bgm?.track || '待匹配曲目'}
          aside={
            <span className="tabular-nums text-[var(--text-muted)]">
              {ep?.beats_summary?.bpm ? `${ep.beats_summary.bpm} BPM` : '—'}
            </span>
          }
        />
      ),
    },
    render_engineer: {
      step: '04',
      icon: <Sliders className="size-4" />,
      metric: (
        <NodeMetric
          value={
            ep?.video_mode === 'kom_descent'
              ? 'KOM 原声主导 · 剖面 HUD'
              : ep?.video_mode === 'touring_story'
              ? `${(ep?.route_intro_sec ?? 6.5).toFixed(1)}s 轨迹开场 · 片尾账单`
              : ep?.video_mode === 'voiceover_guide'
              ? '口播闪避 · SRT 压制'
              : ep?.video_mode === 'vertical_sprint'
              ? '9:16 竖屏快切'
              : ep?.video_mode === 'group_multicam'
              ? '多机位声纹混剪'
              : '通透 HDR · 零假 ND'
          }
          aside={<span className="tabular-nums text-[var(--text-muted)]">-14 LUFS</span>}
        />
      ),
    },
  };

  const info = metaMap[agent.id] || { step: '00', icon: <Sparkles className="size-4" />, metric: null };

  return (
    <div className="node-shell group w-[320px]" data-selected={selected ? 'true' : 'false'} data-status={agent.status}>
      <Handle type="target" position={targetTop ? Position.Top : Position.Left} />
      <div className="node-inner">
        <NodeHeader
          step={info.step}
          icon={info.icon}
          title={agent.title}
          right={
            <>
              {!running && (
                <button
                  type="button"
                  disabled={!ep}
                  onClick={(e) => {
                    e.stopPropagation();
                    onRun(agent.id);
                  }}
                  aria-label={`单独运行 ${agent.title}`}
                  title="单独运行"
                  className={cn(
                    'nodrag nopan inline-flex h-6 items-center justify-center overflow-hidden rounded-md text-[var(--text-secondary)] enabled:hover:border-[var(--border-strong)] enabled:hover:text-[var(--text-primary)] disabled:opacity-40 transition enabled:cursor-pointer',
                    'w-0 border-0 group-hover:w-6 group-hover:border focus-visible:w-6 focus-visible:border border-[var(--border-default)]',
                    selected && 'w-6 border'
                  )}
                >
                  <Play className="size-3 fill-current" />
                </button>
              )}
              <StatusPill status={agent.status} />
            </>
          }
        />
        <div className="p-3.5 pt-3">
          {running ? (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2 text-sm">
                <span className="truncate text-(--accent-orange-text)">{agent.summary}</span>
                <span className="tabular-nums text-(--accent-orange-text)">{agent.percent}%</span>
              </div>
              <progress className="studio-progress" value={agent.percent} max={100} aria-label={agent.title} />
            </div>
          ) : (
            info.metric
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
      className="node-shell w-[260px]"
      data-kind="gate"
      data-selected={selected ? 'true' : 'false'}
      data-status={nodeStatus}
      title="核验分镜叙事、1.0x 原速与强拍对齐后放行渲染"
    >
      <Handle type="target" position={Position.Left} />
      <div className="node-inner">
        <NodeHeader
          icon={<ShieldCheck className="size-4" />}
          title="闸门 1 · 人工审批"
          right={<StatusPill status={gate?.status || 'not_started'} />}
        />
        <div className="p-3.5 pt-3">
          {!approved ? (
            <button
              type="button"
              disabled={!hasShotlist}
              title={!hasShotlist ? '请先生成分镜单后再批准' : undefined}
              onClick={(e) => {
                e.stopPropagation();
                onQuickApprove();
              }}
              className="nodrag nopan w-full inline-flex items-center justify-center gap-1.5 rounded-lg bg-(--accent-orange) enabled:hover:brightness-110 text-[var(--on-accent-orange)] py-1.5 text-sm font-medium disabled:opacity-40 transition enabled:cursor-pointer"
            >
              <Check className="size-4" />
              {hasShotlist ? '批准分镜单' : '待生成分镜'}
            </button>
          ) : (
            <NodeMetric value={`${data.shotCount as number} 镜已放行`} aside={<span className="text-[var(--text-muted)]">可进入渲染</span>} />
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} />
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
  const gate2 = ep?.gates?.gate_2_preview;

  return (
    <div className="node-shell w-[300px]" data-kind="gate" data-selected={selected ? 'true' : 'false'} data-status={agent.status}>
      <Handle type="target" position={Position.Left} />
      <div className="node-inner">
        <NodeHeader
          step="05"
          icon={<CheckCircle2 className="size-4" />}
          title="QA 质检 & 成片监看"
          sub="闸门 2 · 终版交付"
          right={<StatusPill status={gate2?.status || 'pending'} label={gate2?.status === 'approved' ? '闸门2 ✓' : '待验收'} />}
        />
        <div className="p-3.5 pt-3 space-y-3">
          <React.ViewTransition name="velocut-picture" enter="none" exit="none">
            <div className="group relative aspect-video w-full overflow-hidden rounded-lg bg-[var(--preview-surround)]">
              {thumb ? (
                <img
                  src={mediaUrl(thumb)}
                  alt={latest?.filename || '成片预览'}
                  width={320}
                  height={180}
                  className="size-full object-cover"
                />
              ) : (
                <div className="flex size-full items-center justify-center text-xs text-[var(--text-muted)]">等待渲染生成预览</div>
              )}
              {latest && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpenTimeline();
                  }}
                  className="nodrag nopan absolute inset-0 m-auto inline-flex size-10 items-center justify-center rounded-full bg-(--text-primary)/92 text-zinc-950 shadow-lg hover:scale-105 transition cursor-pointer"
                  aria-label="进入影院时间线播放"
                  title="在影院时间线中播放"
                >
                  <Play className="size-4 fill-current translate-x-[1px]" />
                </button>
              )}
            </div>
          </React.ViewTransition>
          <NodeMetric
            value={latest ? latest.filename : '尚无导出'}
            aside={
              <span className="tabular-nums text-[var(--text-muted)]">
                {lufs !== undefined && lufs !== null ? `${Number(lufs).toFixed(1)} LUFS` : `${exports.length} 版`}
              </span>
            }
          />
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
    <div
      aria-label="画布操作"
      role="group"
      className={cn(
        'pointer-events-auto fixed bottom-4 left-1/2 z-20 flex w-max -translate-x-1/2 items-center gap-0.5 whitespace-nowrap rounded-full glass-panel px-2 py-1.5 xl:gap-1',
        import.meta.env.VITE_DEMO === 'true' && 'max-xl:bottom-14'
      )}
    >
      <button
        type="button"
        onClick={() => zoomOut({ duration: zoomDuration(200) })}
        aria-label="缩小画布"
        title="缩小画布"
        className="inline-flex size-7 items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition-colors cursor-pointer"
      >
        <ZoomOut className="size-3.5" />
      </button>
      <button
        type="button"
        onClick={() => zoomIn({ duration: zoomDuration(200) })}
        aria-label="放大画布"
        title="放大画布"
        className="inline-flex size-7 items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition-colors cursor-pointer"
      >
        <ZoomIn className="size-3.5" />
      </button>
      <button
        type="button"
        onClick={() => fitView({ ...FIT_VIEW, duration: zoomDuration(300) })}
        aria-label="自适应画布"
        title="自适应画布"
        className="inline-flex size-7 items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition-colors cursor-pointer"
      >
        <Maximize2 className="size-3.5" />
      </button>

      <span className="mx-1 h-4 w-px bg-[var(--border-default)]" aria-hidden="true" />

      {([
        ['stage1', '阶段 1 · 体检分镜', Clapperboard],
        ['stage2', '阶段 2 · 预览 QA', Film],
        ['stage3', '阶段 3 · 终版发布', ShieldCheck],
      ] as const).map(([mode, label, Icon]) => (
        <button
          key={mode}
          type="button"
          disabled={isRunning || !hasEpisode}
          aria-label={label}
          title={label}
          onClick={() => onRunStage(mode)}
          className="inline-flex items-center justify-center rounded-full px-1.5 py-1 text-meta font-medium text-[var(--text-secondary)] transition-colors enabled:cursor-pointer enabled:hover:bg-(--text-primary)/8 enabled:hover:text-[var(--text-primary)] disabled:opacity-40 max-lg:size-7 xl:px-2.5"
        >
          <Icon className="size-3.5 lg:hidden" />
          <span className="hidden lg:inline">{label}</span>
        </button>
      ))}

      <span className="mx-1 h-4 w-px bg-[var(--border-default)]" aria-hidden="true" />

      <button
        type="button"
        onClick={onToggleLogs}
        aria-label="日志"
        title="显示或收起日志"
        className="inline-flex items-center gap-1.5 rounded-full px-1.5 py-1 text-meta xl:px-2.5 font-medium text-[var(--text-secondary)] hover:bg-(--text-primary)/8 hover:text-[var(--text-primary)] transition-colors cursor-pointer"
      >
        <Terminal className="size-3.5 text-[var(--text-secondary)]" />
        <span className="hidden lg:inline">日志</span>
        {logsCount > 0 && <span className="tabular-nums rounded-full bg-(--text-primary)/10 px-1.5 text-xs">{logsCount}</span>}
      </button>
    </div>
  );
}

const FIT_VIEW = { padding: 0.08 };

function zoomDuration(ms: number) {
  return document.documentElement.hasAttribute('data-keyboard') || window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ? 0 : ms;
}

/** True when some node lies outside the visible pane, i.e. the MiniMap is worth showing. */
function useNodesOverflow(nodes: Node[]) {
  const { getNodesBounds } = useReactFlow();
  const { x, y, zoom } = useViewport();
  const width = useStore((s) => s.width);
  const height = useStore((s) => s.height);
  if (!width || !height || !nodes.length) return false;
  const b = getNodesBounds(nodes);
  const left = b.x * zoom + x;
  const top = b.y * zoom + y;
  return left < 0 || top < 0 || left + b.width * zoom > width || top + b.height * zoom > height;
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

  // Two rows (DESIGN.md · Layout): prepare on top, produce and deliver below,
  // so the whole flow fits a 1280×800 screen at zoom ≥ 0.9 (32px column gaps).
  const nodes: Node[] = useMemo(
    () => [
      {
        id: 'input_media',
        type: 'inputMedia',
        position: { x: 0, y: 0 },
        selected: selectedNode === 'input_media',
        data: { episode },
      },
      {
        id: 'media_inspector',
        type: 'agentNode',
        position: { x: 300, y: 0 },
        selected: selectedNode === 'media_inspector',
        data: { agent: agentMap.media_inspector, episode, onRunAgent },
      },
      {
        id: 'music_architect',
        type: 'agentNode',
        position: { x: 300, y: 150 },
        selected: selectedNode === 'music_architect',
        data: { agent: agentMap.music_architect, episode, onRunAgent },
      },
      {
        id: 'visual_director',
        type: 'agentNode',
        position: { x: 652, y: 75 },
        selected: selectedNode === 'visual_director',
        data: { agent: agentMap.visual_director, episode, onRunAgent },
      },
      {
        id: 'gate_1_shotlist',
        type: 'gateNode',
        position: { x: 1004, y: 75 },
        selected: selectedNode === 'gate_1_shotlist',
        data: {
          gate: episode?.gates?.gate_1_shotlist || { status: 'not_started' },
          hasShotlist: Boolean(episode?.shotlist?.shots?.length),
          shotCount: episode?.shotlist?.shots?.length || 0,
          onQuickApprove: onQuickApproveGate1,
        },
      },
      {
        id: 'render_engineer',
        type: 'agentNode',
        position: { x: 652, y: 400 },
        selected: selectedNode === 'render_engineer',
        data: { agent: agentMap.render_engineer, episode, onRunAgent, targetTop: true },
      },
      {
        id: 'qa_publisher',
        type: 'outputPreview',
        position: { x: 1004, y: 330 },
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

  const overflowing = useNodesOverflow(sizedNodes);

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
        fitViewOptions={FIT_VIEW}
        minZoom={0.35}
        maxZoom={1.6}
        nodesDraggable={false}
        nodesConnectable={false}
        onNodeClick={(_, node) => onSelectNode(node.id as CanvasNodeKey)}
        onPaneClick={() => onSelectNode(null)}
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1.25} color="var(--canvas-dot)" />
        {overflowing && <MiniMap
          position="bottom-left"
          nodeStrokeWidth={3}
          maskColor="color-mix(in oklab, var(--canvas-bg) 40%, transparent)"
          bgColor="var(--surface-glass)"
          nodeColor={(n) => {
            if (n.selected) return 'var(--accent-orange)';
            return 'var(--text-muted)';
          }}
          nodeStrokeColor="var(--border-strong)"
          style={{ width: 168, height: 100 }}
        />}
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
