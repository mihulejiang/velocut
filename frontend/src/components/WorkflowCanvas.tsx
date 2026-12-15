import React, { useCallback, useEffect, useMemo, useState } from 'react';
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
  CircleAlert,
  Clapperboard,
  CornerUpLeft,
  Film,
  Lock,
  Maximize2,
  Music,
  Play,
  RotateCcw,
  ShieldCheck,
  Sliders,
  Terminal,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import type { AgentRecord, CanvasNodeKey, EpisodeDetail } from '../types';
import { fmtTime, mediaUrl } from '../api';
import { currentReviewPreview } from '../review';
import { cn, SecondaryButton } from './ui';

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
  const stroke = active ? 'var(--accent-orange)' : completed ? 'var(--text-muted)' : 'var(--border-strong)';
  return (
    <>
      <BaseEdge id={id} path={edgePath} style={{ stroke, strokeWidth: 1.75, opacity: completed ? 0.5 : 1 }} />
      {active && (
        <>
          <path d={edgePath} fill="none" stroke={stroke} strokeWidth={2.4} className="edge-flow-active" />
          <circle className="motion-reduce:hidden" r="3.5" fill={stroke}>
            <animateMotion dur="1.4s" repeatCount="indefinite" path={edgePath} />
          </circle>
        </>
      )}
    </>
  );
}

type ApprovalNode = 'gate_1_shotlist' | 'qa_publisher';

export function pendingApproval(ep: EpisodeDetail | null): ApprovalNode | null {
  const pending = (status?: string) =>
    status === 'pending_review' || status === 'pending' || status === 'waiting_gate' || status === 'pending_user_acceptance';
  const gate1 = ep?.gates?.gate_1_shotlist?.status;
  if (pending(gate1) && ep?.shotlist?.shots?.length) return 'gate_1_shotlist';
  if (gate1 === 'approved' && pending(ep?.gates?.gate_2_preview?.status) && currentReviewPreview(ep)) return 'qa_publisher';
  return null;
}

type Step = {
  title: string;
  icon: typeof Film;
  value: string | number;
  unit?: string;
  detail?: string;
  status: string;
  agent?: Pick<AgentRecord, 'id' | 'title' | 'summary' | 'percent'>;
  expanded?: boolean;
};

function workflowSteps(ep: EpisodeDetail | null): Record<CanvasNodeKey, Step> {
  const clips = ep?.media_inventory?.clips?.length || 0;
  const count = ep?.shotlist?.shots?.length || 0;
  const sheets = ep?.contact_sheets?.length || 0;
  const bpm = ep?.beats_summary?.bpm ?? ep?.shotlist?.bgm?.bpm;
  const exports = ep?.exports || [];
  const gate1 = ep?.gates?.gate_1_shotlist?.status;
  const gate2 = ep?.gates?.gate_2_preview?.status;
  const approval = pendingApproval(ep);
  const statusOf = (gate?: string) => {
    if (gate === 'approved') return 'completed';
    if (['revision_requested', 'changes_requested', 'rejected'].includes(gate || '')) return 'returned';
    return 'idle';
  };
  const agentStep = (id: AgentRecord['id'], info: Omit<Step, 'status'>): Step => {
    const agent = ep?.agents?.find((item) => item.id === id)
      ?? { id, title: info.title, summary: '待命', percent: 0, status: 'idle' };
    // A blocked render can retain waiting_gate after approval. The gate itself owns that state.
    const status = agent.status === 'waiting_gate' ? 'idle' : agent.status;
    return { ...info, agent, status, expanded: status === 'running' || status === 'failed' };
  };
  const qa = agentStep('qa_publisher', {
    title: 'QA · 闸门 2', icon: ShieldCheck, value: exports.length, unit: '版',
    detail: '视听质检、预览验收与发布',
  });
  if (!qa.expanded) {
    qa.status = approval === 'qa_publisher' ? 'waiting_gate' : statusOf(gate2);
    qa.expanded = qa.status === 'waiting_gate' || (qa.status === 'completed' && exports.length > 0 && !approval &&
      !ep?.agents?.some((a) => a.status === 'running' || a.status === 'failed'));
  }
  const freeframe = ep?.media_inventory?.episode_config?.freeframe_detected;
  const policy = ep?.freeframe_policy;
  const freeframeLabel = policy === 'continue_flat' ? '按平面放行' : policy === 'skip_freeframe' ? '已跳过' : '待选策略';
  return {
    input_media: {
      title: '原始素材', icon: Film, value: clips, unit: '段', status: clips ? 'completed' : 'idle',
      detail: ['只读原片与遥测输入', fmtTime(ep?.media_inventory?.episode_config?.total_duration_sec),
        ep?.use_hud && (ep.hud_sync?.verified ? 'HUD 已校时' : 'HUD 待校时')].filter(Boolean).join(' · '),
    },
    media_inspector: agentStep('media_inspector', {
      title: '体检', icon: Activity, value: sheets, unit: '张',
      detail: !ep?.media_inventory ? '待体检' : '接触表 · ' + (freeframe ? 'FreeFrame ' + freeframeLabel : '机内直出'),
    }),
    music_architect: agentStep('music_architect', {
      title: '音乐', icon: Music,
      value: Number.isFinite(bpm) ? Number(bpm.toFixed(1)) : '—', unit: 'BPM',
      detail: ep?.beats_summary?.track || ep?.shotlist?.bgm?.track || '待匹配曲目',
    }),
    visual_director: agentStep('visual_director', {
      title: '分镜', icon: Clapperboard, value: count, unit: '镜',
      detail: fmtTime(ep?.shotlist?.actual_total_sec) + ' · 1.0x 原速',
    }),
    gate_1_shotlist: {
      title: '闸门 1', icon: ShieldCheck, value: count, unit: '镜',
      detail: '核验分镜叙事、1.0x 原速与强拍对齐后放行渲染',
      status: approval === 'gate_1_shotlist' ? 'waiting_gate' : statusOf(gate1),
      expanded: approval === 'gate_1_shotlist',
    },
    render_engineer: agentStep('render_engineer', {
      title: '渲染', icon: Sliders, value: exports.length, unit: '版',
      detail: ep?.video_mode_meta?.description || '通透 HDR · 零假 ND',
    }),
    qa_publisher: qa,
  };
}

type StepData = {
  episode: EpisodeDetail | null;
  step: Step;
  onRunAgent: (id: string) => void;
  onQuickApproveGate1: () => void;
  onOpenTimeline: () => void;
  onSelectNode: (id: CanvasNodeKey) => void;
};

function WorkflowStep({ id, data, selected }: NodeProps<Node<StepData>>) {
  const { episode, step, onRunAgent, onQuickApproveGate1, onOpenTimeline, onSelectNode } = data;
  const { status, agent, expanded, icon: Icon } = step;
  const input = id === 'input_media';
  const output = id === 'qa_publisher';
  const gate = output || id === 'gate_1_shotlist';
  const complete = status === 'completed';
  const waiting = status === 'waiting_gate';
  const failed = status === 'failed';
  const running = status === 'running';
  const sheets = episode?.contact_sheets ?? [];
  const latest = output ? currentReviewPreview(episode) ?? episode?.exports?.at(-1) : undefined;
  const thumb = latest?.qa_frames?.[0]?.rel_path || latest?.qa_report?.qa_frames?.[0]?.rel_path;
  const lufs = latest?.qa_report?.loudness?.integrated_lufs;
  const detail = [agent?.title, step.detail, agent?.summary, status === 'returned' && '需修改'].filter(Boolean).join(' · ');
  const reveal = !selected && 'pointer-events-none opacity-0 group-hover:pointer-events-auto group-hover:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100';
  const run = agent && !running && (
    <button
      type="button"
      disabled={!episode}
      aria-label={`单独运行 ${agent.title}`}
      title={`单独运行 ${agent.title}`}
      onClick={(event) => { event.stopPropagation(); onRunAgent(agent.id); }}
      className={cn(
        'nodrag nopan inline-flex size-6 shrink-0 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] enabled:cursor-pointer disabled:opacity-40',
        expanded && reveal
      )}
    >
      <Play className="size-3 fill-current" />
    </button>
  );
  const quickApproval = id === 'gate_1_shotlist' && !complete && Boolean(episode?.shotlist?.shots?.length) && (
    <button
      type="button"
      aria-label="快捷批准分镜单"
      title="快捷批准分镜单（需确认）"
      onClick={(event) => { event.stopPropagation(); onQuickApproveGate1(); }}
      className="nodrag nopan grid size-7 cursor-pointer place-items-center rounded-lg text-[var(--text-secondary)] hover:bg-(--text-primary)/5 hover:text-[var(--text-primary)]"
    >
      <Check className="size-4" />
    </button>
  );
  const play = latest && (
    <button
      type="button"
      onClick={(event) => { event.stopPropagation(); onOpenTimeline(); }}
      className={cn(
        'nodrag nopan inline-flex cursor-pointer items-center justify-center rounded-full bg-(--text-primary)/90 text-[var(--canvas-bg)] transition-colors hover:bg-(--text-primary)',
        expanded ? 'absolute inset-0 m-auto size-10' : 'size-6'
      )}
      aria-label="进入影院时间线播放"
      title="在影院时间线中播放"
    >
      <Play className="size-4 fill-current" />
    </button>
  );
  const number = output && expanded && lufs != null ? Number(lufs).toFixed(1) : step.value;
  const unit = output && expanded && lufs != null ? 'LUFS' : step.unit;
  const metric = (
    <span className="inline-flex shrink-0 items-baseline gap-1 tabular-nums">
      <span className="text-metric font-medium">{number}</span>
      {unit && <span className="text-meta text-[var(--text-secondary)] max-xl:text-item">{unit}</span>}
    </span>
  );
  return (
    <div
      className="node-shell group tabular-nums"
      data-kind={gate ? 'gate' : undefined}
      data-selected={selected}
      data-status={status}
      title={detail}
    >
      {!input && <Handle type="target" position={Position.Left} />}
      {!expanded && (run || quickApproval || play) && (
        <div className={cn('absolute right-1 bottom-full z-10 flex items-center gap-1 pb-1', reveal)}>
          {play}{run}{quickApproval}
        </div>
      )}
      <div className={cn('node-inner', expanded ? 'space-y-2.5 p-3' : 'px-2 py-3')}>
        <div className={cn('flex items-center gap-1', !complete && !expanded && 'text-[var(--text-muted)]')}>
          {complete ? (
            <Check aria-label="已完成" className="size-4 shrink-0" />
          ) : failed ? (
            <CircleAlert className="size-4 shrink-0 text-(--accent-rose-text)" />
          ) : status === 'returned' ? (
            <CornerUpLeft aria-label="需修改" className="size-4 shrink-0" />
          ) : (
            <Icon className={cn('size-4 shrink-0', waiting && 'text-(--accent-amber-text)')} />
          )}
          <span className={cn('min-w-0 truncate font-medium', expanded ? 'text-base' : 'text-sm max-xl:text-item')}>
            {step.title}
          </span>
          <div className="ml-auto flex shrink-0 items-center gap-1.5">
            {!expanded ? metric : waiting ? (
              <span className="anim-pop text-sm font-medium text-(--accent-amber-text) max-xl:text-item">待审批</span>
            ) : failed ? (
              <span className="text-sm font-medium text-(--accent-rose-text) max-xl:text-item">失败</span>
            ) : running ? (
              <span className="text-metric font-medium text-(--accent-orange-text)">{agent?.percent}%</span>
            ) : null}
            {expanded && !failed && run}
          </div>
        </div>
        {input && (
          <>
            {sheets.length ? (
              <div className="mt-2 grid grid-cols-2 gap-1">
                {sheets.slice(0, 4).map((sheet) => (
                  <img key={sheet.name} src={mediaUrl(sheet.rel_path)} alt={sheet.name} width={80} height={45}
                    className="aspect-video h-auto w-full rounded object-cover bg-[var(--preview-surround)]" />
                ))}
              </div>
            ) : (
              <p className="mt-2 text-meta text-[var(--text-muted)] max-xl:text-item">点击配置素材目录并运行体检</p>
            )}
            <div className="mt-2 flex items-center gap-1 text-meta text-[var(--text-secondary)] max-xl:text-item">
              <Lock className="size-3.5" />只读
              <span className="ml-auto">{fmtTime(episode?.media_inventory?.episode_config?.total_duration_sec)}</span>
            </div>
          </>
        )}
        {expanded && (
          <>
            {output ? (
              <React.ViewTransition name="velocut-picture" enter="none" exit="none">
                <div className="relative aspect-video w-full overflow-hidden rounded-lg bg-[var(--preview-surround)]">
                  {thumb ? (
                    <img src={mediaUrl(thumb)} alt={latest?.filename || '成片预览'} width={320} height={180} className="size-full object-cover" />
                  ) : sheets.length ? (
                    <img src={mediaUrl(sheets[0].rel_path)} alt="素材接触表" className="size-full object-cover" />
                  ) : !latest && (
                    <span className="grid size-full place-items-center text-meta text-[var(--text-muted)] max-xl:text-item">
                      等待渲染生成预览
                    </span>
                  )}
                  {play}
                </div>
              </React.ViewTransition>
            ) : sheets.length > 0 && (
              <img src={mediaUrl(sheets[0].rel_path)} alt="素材接触表" className="h-20 w-full rounded-lg object-cover" />
            )}
            <div className="flex items-center justify-between gap-2">
              <span className="min-w-0 truncate text-meta text-[var(--text-secondary)] max-xl:text-item">
                {output ? latest?.filename || '尚无导出' : gate ? '分镜单' : step.detail}
              </span>
              {metric}
            </div>
            {running && agent && (
              <>
                <div className="truncate text-meta max-xl:text-item">{agent.summary}</div>
                <progress className="studio-progress block" value={agent.percent} max={100} aria-label={agent.title} />
              </>
            )}
            {failed && agent && (
              <>
                <div className="line-clamp-2 break-words text-meta text-(--accent-rose-text) max-xl:text-item">{agent.summary}</div>
                <SecondaryButton
                  onClick={(event) => { event.stopPropagation(); onRunAgent(agent.id); }}
                  className="nodrag nopan w-full max-xl:text-item"
                  aria-label={`重试 ${agent.title}`}
                >
                  <RotateCcw className="size-3.5" />重试
                </SecondaryButton>
              </>
            )}
            {waiting && (
              <div className="flex items-center gap-2">
                <SecondaryButton
                  onClick={(event) => { event.stopPropagation(); onSelectNode(id as CanvasNodeKey); }}
                  className="nodrag nopan flex-1 max-xl:text-item"
                >
                  去审批
                </SecondaryButton>
                {quickApproval}
              </div>
            )}
          </>
        )}
      </div>
      {!output && <Handle type="source" position={Position.Right} />}
    </div>
  );
}

const nodeTypes = { step: WorkflowStep };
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

const FIT_VIEW = { padding: 0.05 };
const COLUMNS: CanvasNodeKey[][] = [
  ['input_media'], ['media_inspector', 'music_architect'], ['visual_director'],
  ['gate_1_shotlist'], ['render_engineer'], ['qa_publisher'],
];
const LINKS: [CanvasNodeKey, CanvasNodeKey][] = [
  ['input_media', 'media_inspector'], ['input_media', 'music_architect'],
  ['media_inspector', 'visual_director'], ['music_architect', 'visual_director'],
  ['visual_director', 'gate_1_shotlist'], ['gate_1_shotlist', 'render_engineer'], ['render_engineer', 'qa_publisher'],
];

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
  const steps = useMemo(() => workflowSteps(episode), [episode]);
  const nodes = useMemo(() => {
    // Six columns, 24px connectors. Keep the graph within 1260px even when two
    // independent stages have failed, or a retry overlaps an earlier approval.
    const wide = COLUMNS.map((column) => column.some((key) => steps[key].expanded));
    const expandedCount = wide.filter(Boolean).length;
    const compact = expandedCount === 0 ? 180 : 170;
    const expanded = Math.floor((1140 - (COLUMNS.length - expandedCount) * compact) / Math.max(1, expandedCount));
    let x = 0;
    return COLUMNS.flatMap((column, index) => {
      const columnWidth = wide[index] ? expanded : compact;
      const center = x + columnWidth / 2;
      x += columnWidth + 24;
      return column.map((key, row): Node<StepData> => {
        const step = steps[key];
        const radius = wide[index] ? 145 : 52;
        return {
          id: key,
          type: 'step',
          position: { x: center, y: column.length === 1 ? 0 : row ? radius : -radius },
          origin: [0.5, 0.5],
          width: step.expanded ? expanded : compact,
          selected: selectedNode === key,
          ariaLabel: step.agent?.title || step.title,
          data: { episode, step, onRunAgent, onSelectNode, onQuickApproveGate1, onOpenTimeline },
        };
      });
    });
  }, [episode, steps, selectedNode, onRunAgent, onSelectNode, onQuickApproveGate1, onOpenTimeline]);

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

  const edges: Edge[] = useMemo(() => LINKS.map(([source, target]) => ({
    id: source + '-' + target, source, target, type: 'beam',
    data: { active: steps[target].status === 'running', completed: steps[target].status === 'completed' },
  })), [steps]);

  // Refit when a new episode or a change of density moves the columns, not on SSE ticks or selection.
  const { fitView } = useReactFlow();
  const width = useStore((s) => s.width);
  const height = useStore((s) => s.height);
  const layout = sizedNodes.every((n) => n.measured?.width === n.width) ? nodes.map((n) => n.width).join(',') : null;
  useEffect(() => {
    if (width && height && layout) void fitView(FIT_VIEW);
  }, [fitView, episode?.name, layout, width, height]);

  const navigate = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    if (!target.classList.contains('react-flow__node') || event.altKey || event.metaKey || event.ctrlKey) return;
    const key = target.dataset.id as CanvasNodeKey;
    const index = COLUMNS.findIndex((column) => column.includes(key));
    if (index < 0) return;
    let next: CanvasNodeKey | undefined;
    switch (event.key) {
      case ' ': case 'Enter': next = key; break;
      case 'ArrowLeft': next = COLUMNS[index - 1]?.[0]; break;
      case 'ArrowRight': next = COLUMNS[index + 1]?.[0]; break;
      case 'ArrowUp': next = COLUMNS[index][0]; break;
      case 'ArrowDown': next = COLUMNS[index][1]; break;
      default: return;
    }
    if (!next) return;
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.querySelector<HTMLElement>(`.react-flow__node[data-id="${next}"]`)?.focus();
    onSelectNode(next);
  };

  return (
    <div className="relative size-full" onKeyDownCapture={navigate}>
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
